"""Locate the bundled ffmpeg binary and probe its capabilities.

This module is the only place that knows where ffmpeg lives, mirroring the
resolve-through-one-helper pattern of flux.main._bundled_path(). Every other
module asks locate_ffmpeg() for the path.

The binary ships as an Inno Setup sibling of flux.exe (not inside the PyInstaller
payload), so in a frozen build it sits beside sys.executable. In a source checkout
it is in vendor/. If neither is found, shutil.which() provides a dev-convenience
fallback.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from threading import Event, Thread
from typing import Callable

# The codecs each video container can carry, and the encoders that produce
# each codec - both lists in preference order, where the first one the shipped
# ffmpeg build provides wins. The containers were always capable of carrying
# more than the single codec the release shipped; a codec is a property of a
# stream rather than of a file extension, so Phase 2.3 (AV1) and 2.4 (HEVC)
# extend *this* table and leave the input->target matrix and the format donut
# their original shape. What the user picks inside a container is the codec.
#
# Codec order is the contract twice over: the first codec with an encoder is
# the container's default (what an untouched UI means, and what every caller
# that predates codecs gets), and the UI lists the surviving codecs in it.
#
# Deliberate omissions: HEVC in AVI (no player pairing in the wild), AV1 in
# MOV (QuickTime has no decoder), and libopenh264 as an H.264 fallback (it is
# bitrate-driven, not CRF, so it does not fit the quality-slider contract).
VIDEO_OUTPUT_CODECS: dict[str, dict[str, tuple[str, ...]]] = {
    "mp4": {
        "h264": ("libx264",),
        "vp9": ("libvpx-vp9",),
        # libsvtav1 first: same bitstream family, an order of magnitude
        # faster than libaom, and absent from the shipped build, so the
        # preference falls through to libaom here and picks svt on a build
        # that carries it.
        "av1": ("libsvtav1", "libaom-av1"),
        "hevc": ("libx265",),
    },
    "webm": {
        "vp9": ("libvpx-vp9",),
        "av1": ("libsvtav1", "libaom-av1"),
    },
    "mkv": {
        "h264": ("libx264",),
        "vp9": ("libvpx-vp9",),
        "av1": ("libsvtav1", "libaom-av1"),
        "hevc": ("libx265",),
    },
    "mov": {
        "h264": ("libx264",),
        "hevc": ("libx265",),
    },
    "avi": {
        "h264": ("libx264",),
    },
}

# The order the UI (and tests) list video outputs in: the researched matrix's
# order, not alphabetically sorted registry output.
VIDEO_OUTPUT_FORMATS: tuple[str, ...] = tuple(VIDEO_OUTPUT_CODECS)

# Audio codec paired with each video container. WebM/MKV carry Opus (the
# royalty-free pairing the report recommends); MP4/MOV/AVI keep AAC, the
# universally decodable one. Both are gated: the container is not offered
# unless the build has this encoder too.
VIDEO_AUDIO_ENCODERS: dict[str, tuple[str, ...]] = {
    "mp4": ("aac",),
    "webm": ("libopus",),
    "mkv": ("libopus",),
    "mov": ("aac",),
    "avi": ("aac",),
}

# Audio-extraction targets and their encoders, in preference order. WAV and
# AIFF are uncompressed PCM (lossless, so the quality slider does not apply);
# MP3 is libmp3lame and Opus is libopus. Each target is offered only when its
# encoder is actually in the build.
AUDIO_OUTPUT_ENCODERS: dict[str, tuple[str, ...]] = {
    "mp3": ("libmp3lame",),
    "wav": ("pcm_s16le",),
    # Big-endian PCM: AIFF is the Apple counterpart of WAV, and its sample
    # format is the difference.
    "aiff": ("pcm_s16be",),
    "opus": ("libopus",),
}

AUDIO_OUTPUT_FORMATS: tuple[str, ...] = tuple(AUDIO_OUTPUT_ENCODERS)

# The muxer each output extension uses (`ffmpeg -muxers` names it). Encoder
# availability alone is not enough: a custom FLUX_FFMPEG build can carry the
# codecs but be compiled without a muxer, and advertising that target would
# promise a conversion ffmpeg cannot finish. MKV's muxer is called
# "matroska"; the rest match their extension.
VIDEO_OUTPUT_MUXERS: dict[str, str] = {
    "mp4": "mp4",
    "webm": "webm",
    "mkv": "matroska",
    "mov": "mov",
    "avi": "avi",
}

AUDIO_OUTPUT_MUXERS: dict[str, str] = {
    "mp3": "mp3",
    "wav": "wav",
    "aiff": "aiff",
    # `.opus` is Ogg Opus, whose muxer ffmpeg calls "opus" - not "ogg", which
    # writes a `.ogg` file and would misname the output.
    "opus": "opus",
}

# Container suffixes ffmpeg decodes. These are converter *input* formats -
# the video converter transcodes them, and the image converter pulls a still
# frame out of them. Audio extraction reads the same containers, so these are
# also the audio converter's only inputs (a still has no audio stream).
VIDEO_INPUT_FORMATS = (
    "mp4", "mov", "mkv", "avi", "webm", "m4v",
    "wmv", "flv", "mpg", "mpeg", "mts", "m2ts", "ts", "3gp", "ogv",
)

# The options every input a converter opens has to carry.
#
# ffmpeg picks a demuxer by probing *content*, not by the extension the caller
# checked: a file named clip.mp4 whose bytes are an HLS playlist is opened by
# the HLS demuxer, which then fetches the segment URLs the playlist names - a
# media file pointing Flux's ffmpeg at an attacker's host (blind SSRF/beacon).
# -protocol_whitelist is an input option, so it belongs immediately before -i
# and applies to that one input; pinning it to `file` means a URL named inside
# the input can resolve on the local filesystem and nowhere else. Every input
# Flux opens is a local path, so nothing legitimate is lost.
INPUT_PROTOCOL_ARGS: tuple[str, ...] = ("-protocol_whitelist", "file")

# Probe results, keyed by the binary they came from: (path, mtime_ns, size).
#
# The key is what makes this a cache rather than a liability. Every capability
# question in the app funnels through these two functions - a cold startup asks
# probe_encoders() ~3,200 times and probe_muxers() ~1,200 - and without the
# cached answer each of those would be a subprocess spawn: one probe measures
# 78 ms and 43 ms here, so an uncached startup would spend minutes in the
# capability check alone. Caching by binary identity means the trade is never
# "stale results or slow results": point FLUX_FFMPEG somewhere else, drop in a
# new ffmpeg.exe, or rebuild one with different flags, and the next call sees a
# different key and re-probes by itself. A missing binary keys as ("", 0, 0),
# so installing one later is picked up the same way.
_ProbeKey = tuple[str, int, int]
_ENCODERS_CACHE: tuple[_ProbeKey, frozenset[str]] | None = None
_MUXERS_CACHE: tuple[_ProbeKey, frozenset[str]] | None = None

_MISSING_KEY: _ProbeKey = ("", 0, 0)

# How long a resolved *path* is trusted before locate_ffmpeg runs again.
#
# Locating costs ~1.1 ms per call here (Path(__file__).resolve()), and the probe
# functions are called thousands of times per startup, so the path lookup is
# memoised. Only the path: the key itself is recomputed on every call from one
# os.stat (~29 us), because memoising that too would mean a sidecar replaced in
# place kept answering from the old build until the window expired - which is
# exactly the staleness this whole scheme exists to remove.
#
# The memo's identity is everything the resolved path depends on: the
# FLUX_FFMPEG value and the resolver function object (a test monkeypatching
# locate_ffmpeg misses immediately). What remains is a file replaced in place
# AND the same FLUX_FFMPEG AND under a second since the last lookup - and the
# per-call stat catches that on the next probe of that path anyway.
_KEY_TRUST_SECONDS = 1.0
# (checked_at, FLUX_FFMPEG, locate_ffmpeg, resolved_path)
_locate_cache: tuple[float, str, object, Path | None] | None = None


def _key_of(ffmpeg: Path | None) -> _ProbeKey:
    """The identity of one binary: (path, mtime_ns, size), or the missing key.

    mtime alone is not enough - a test writes several stand-ins into one tmp
    directory and coarse filesystem timestamps can land two in a single tick -
    so the size is part of it. os.stat on the string path avoids the
    Path.resolve() round trip, which is the expensive half of this call.
    """
    if ffmpeg is None:
        return _MISSING_KEY
    path = str(ffmpeg)
    try:
        info = os.stat(path)
    except OSError:
        return _MISSING_KEY
    return (path, info.st_mtime_ns, info.st_size)


def _resolve(ffmpeg: Path | None) -> tuple[Path | None, _ProbeKey]:
    """The binary to probe and its key.

    An explicit ``ffmpeg`` argument is keyed directly and never touches the
    resolver's memo: otherwise one caller probing a path of its own would leave
    that path behind as "what locate_ffmpeg says", and the next no-argument
    probe - the app's own - would answer from a binary it never chose.
    """
    global _locate_cache
    if ffmpeg is not None:
        return ffmpeg, _key_of(ffmpeg)

    override = os.environ.get("FLUX_FFMPEG", "").strip()
    resolver = locate_ffmpeg
    now = time.monotonic()
    cached = _locate_cache
    if (
        cached is not None
        and cached[1] == override
        and cached[2] is resolver
        and now - cached[0] < _KEY_TRUST_SECONDS
    ):
        found = cached[3]
    else:
        found = resolver()
        _locate_cache = (now, override, resolver, found)
    # Recomputed every call, never memoised - see _KEY_TRUST_SECONDS.
    return found, _key_of(found)


def probe_encoders(ffmpeg: Path | None = None) -> frozenset[str]:
    """Return the encoder names the ffmpeg build provides, cached per binary.

    A single probe gives both the "is video available at all?" boolean and the
    per-codec set. If ffmpeg is missing or the probe fails, returns an empty
    set - which causes the video converter to register no formats.

    The answer is cached against the binary's identity rather than for the
    lifetime of the process, so replacing the sidecar (or pointing
    ``FLUX_FFMPEG`` elsewhere) is picked up without a restart or a manual
    ``reset_probe_cache()``.
    """
    global _ENCODERS_CACHE
    ffmpeg, key = _resolve(ffmpeg)
    if _ENCODERS_CACHE is not None and _ENCODERS_CACHE[0] == key:
        return _ENCODERS_CACHE[1]

    if ffmpeg is None:
        _ENCODERS_CACHE = (key, frozenset())
        return _ENCODERS_CACHE[1]

    try:
        result = subprocess.run(
            [str(ffmpeg), "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=NO_WINDOW_FLAGS,
        )
        encoders = frozenset(
            match.group(1) for match in _ENCODER_LINE.finditer(result.stdout)
        )
    except (OSError, subprocess.SubprocessError):
        encoders = frozenset()

    _ENCODERS_CACHE = (key, encoders)
    return encoders

# Windows gives a console child of a console-less (windowed) process its own
# console window, which flashes on screen for the life of the child. Every
# ffmpeg and taskkill spawn here passes this: without it a packaged build shows
# a black shell once per capability probe at startup (two, for -encoders and
# -muxers) and again for every conversion, preview and cancel. The value is 0
# off Windows, so the kwarg is always safe to pass.
NO_WINDOW_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def ffmpeg_popen_flags() -> int:
    """CreateProcess flags for a long-running ffmpeg encode.

    The no-window flag removes the console a windowed build would otherwise
    show; CREATE_NEW_PROCESS_GROUP (Windows only) is what makes CTRL_BREAK
    deliverable as the middle rung of the cancel chain. The two combine: the
    flag hides the console without affecting signal delivery to the group.
    """
    flags = NO_WINDOW_FLAGS
    if sys.platform == "win32":
        flags |= subprocess.CREATE_NEW_PROCESS_GROUP
    return flags

# ffmpeg -encoders output format: "<VAS> <name> <description>"
# e.g. " V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC"
_ENCODER_LINE = re.compile(r"^\s*[VAS][.\w]*\s+(\S+)", re.MULTILINE)

# ffmpeg -muxers output format: "<flags> <name> <description>"
# e.g. "  E  mp4              MP4 (MPEG-4 Part 14)"
_MUXER_LINE = re.compile(r"^\s*[D. ]E[d. ]\s+(\S+)", re.MULTILINE)


def locate_ffmpeg() -> Path | None:
    """Find the ffmpeg binary, or None if unavailable.

    Resolution order:
    1. FLUX_FFMPEG: an explicit override - a path or a bare command name
       (documented in vendor/README.md for pointing Flux at a system build).
       An unresolvable override is honored as "missing" rather than silently
       falling through, so a bad path surfaces as video being unavailable
       instead of the wrong binary running.
    2. Frozen build: ffmpeg.exe beside sys.executable (Inno Setup sibling).
    3. Source checkout: vendor/ffmpeg.exe at the repo root.
    4. PATH (dev convenience only; not a supported deployment).
    """
    override = os.environ.get("FLUX_FFMPEG", "").strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate
        found = shutil.which(override)
        return Path(found) if found else None

    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"

    if getattr(sys, "frozen", False):
        candidate = Path(sys.executable).parent / name
        if candidate.is_file():
            return candidate

    # src/flux/services/ffmpeg.py -> repo root is parents[3]
    candidate = Path(__file__).resolve().parents[3] / "vendor" / name
    if candidate.is_file():
        return candidate

    found = shutil.which("ffmpeg")
    return Path(found) if found else None


def has_encoder(name: str) -> bool:
    """Whether the ffmpeg build provides a specific encoder."""
    return name in probe_encoders()


def probe_muxers(ffmpeg: Path | None = None) -> frozenset[str]:
    """Return the muxer names the ffmpeg build provides, cached per binary.

    Mirrors probe_encoders, including the keying: an empty set means ffmpeg is
    missing or the probe failed, and a different binary re-probes rather than
    answering from another build's cache. Gating treats an empty set as
    "unknown" rather than "nothing muxes", so a failed probe does not hide every
    format on a build whose encoders were already confirmed (see _has_muxer).
    """
    global _MUXERS_CACHE
    ffmpeg, key = _resolve(ffmpeg)
    if _MUXERS_CACHE is not None and _MUXERS_CACHE[0] == key:
        return _MUXERS_CACHE[1]

    if ffmpeg is None:
        _MUXERS_CACHE = (key, frozenset())
        return _MUXERS_CACHE[1]

    try:
        result = subprocess.run(
            [str(ffmpeg), "-hide_banner", "-muxers"],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=NO_WINDOW_FLAGS,
        )
        muxers = frozenset(
            match.group(1) for match in _MUXER_LINE.finditer(result.stdout)
        )
    except (OSError, subprocess.SubprocessError):
        muxers = frozenset()

    _MUXERS_CACHE = (key, muxers)
    return muxers


def _has_muxer(name: str) -> bool:
    """Whether a muxer is usable, tolerating a failed/empty probe.

    A real build reports its muxers, so a missing one hides its target. An
    empty set means the probe itself failed or ffmpeg is absent; in that case
    the encoder gate is already authoritative, and failing closed here would
    turn a transient probe problem into every conversion target vanishing.
    """
    muxers = probe_muxers()
    return not muxers or name in muxers


def _pick_encoder(encoders: tuple[str, ...]) -> str | None:
    """The first encoder of a preference table that the build provides."""
    available = probe_encoders()
    for name in encoders:
        if name in available:
            return name
    return None


def pick_encoder() -> str | None:
    """The MP4 encoder this build will use, or None if it has none.

    Kept as the MP4-shaped default for the image converter's capability gate
    and for callers that predate per-target selection. New code should ask
    for the encoder of the target (and codec) it is about to write.
    """
    return video_encoder_for("mp4")


def available_video_codecs(target_format: str) -> list[str]:
    """The codecs this build can write into one container, in table order.

    The first entry is the container's default codec. An empty list means the
    container is unknown - a known container always keeps whatever codecs its
    encoders survived the probe.
    """
    table = VIDEO_OUTPUT_CODECS.get(str(target_format).strip().lower())
    if not table:
        return []
    return [codec for codec, encoders in table.items() if _pick_encoder(encoders)]


def video_codec_for(target_format: str, codec: str | None = None) -> str | None:
    """The codec that will actually be written into a container, or None.

    This is the *resolved* answer, and it exists because the encoder alone is
    not enough: whether HEVC needs an ``hvc1`` sample entry depends on the
    codec, so a caller that only knows the encoder has to guess. Resolving the
    codec first means the default path (no codec named) is just as explicit as
    the requested one - a build whose only MP4 encoder is libx265 defaults to
    ``hevc`` and gets tagged accordingly.

    ``None`` means the codec cannot be honoured: the container is unknown, the
    codec does not belong in it, or this build has no encoder for it. Nothing
    silently degrades into a different codec, because a user who asks for HEVC
    and receives H.264 has no way to notice.
    """
    table = VIDEO_OUTPUT_CODECS.get(str(target_format).strip().lower())
    if not table:
        return None
    if codec is not None:
        requested = str(codec).strip().lower()
        encoders = table.get(requested)
        return requested if encoders and _pick_encoder(encoders) else None
    # No codec named: the container's default, i.e. the first entry the build
    # can actually encode.
    for name, encoders in table.items():
        if _pick_encoder(encoders):
            return name
    return None


def video_encoder_for(target_format: str, codec: str | None = None) -> str | None:
    """The encoder that will write one codec into one container, or None.

    Same contract as video_codec_for, one level down: the container's default
    codec when none is named, the requested codec's encoder otherwise, and
    None rather than a substitute when that codec cannot be honoured.
    """
    resolved = video_codec_for(target_format, codec)
    if resolved is None:
        return None
    table = VIDEO_OUTPUT_CODECS[str(target_format).strip().lower()]
    return _pick_encoder(table[resolved])


def audio_encoder_for(target_format: str) -> str | None:
    """The encoder a specific audio-extraction target will use, or None."""
    table = AUDIO_OUTPUT_ENCODERS.get(str(target_format).strip().lower())
    return _pick_encoder(table) if table else None


def video_output_available(target_format: str) -> bool:
    """Whether one video container can be written by this build.

    All three parts matter: the container needs at least one video codec whose
    encoder is present, the audio encoder its muxer is paired with, and the
    muxer itself. Advertising WebM on a build without libopus - or without the
    webm muxer - would promise a file ffmpeg cannot finish. A container that
    survives this can still lose individual codecs (available_video_codecs);
    the container is offered, with fewer choices inside it.
    """
    key = str(target_format).strip().lower()
    if key not in VIDEO_OUTPUT_CODECS:
        return False
    return (
        video_encoder_for(key) is not None
        and _pick_encoder(VIDEO_AUDIO_ENCODERS[key]) is not None
        and _has_muxer(VIDEO_OUTPUT_MUXERS[key])
    )


def audio_output_available(target_format: str) -> bool:
    """Whether one audio-extraction target can be written by this build."""
    key = str(target_format).strip().lower()
    if key not in AUDIO_OUTPUT_ENCODERS:
        return False
    return audio_encoder_for(key) is not None and _has_muxer(AUDIO_OUTPUT_MUXERS[key])


def video_available() -> bool:
    """Whether video conversion is possible on this system at all."""
    return any(video_encoder_for(target) is not None for target in VIDEO_OUTPUT_FORMATS)


def audio_available() -> bool:
    """Whether audio extraction is possible on this system at all."""
    return any(audio_output_available(target) for target in AUDIO_OUTPUT_FORMATS)


def reset_probe_cache() -> None:
    """Forget the cached -encoders/-muxers results so the next probe re-runs.

    A different or replaced binary is already detected on its own - the cache is
    keyed by the binary's path, mtime and size - so this is only needed when the
    *same* binary starts reporting something new, which in practice means a test
    changing FAKE_ENCODERS/FAKE_MUXERS behind a fixed stand-in.
    """
    global _ENCODERS_CACHE, _MUXERS_CACHE, _locate_cache
    _ENCODERS_CACHE = None
    _MUXERS_CACHE = None
    # The memoised path goes too: "forget what you think you know" should not
    # leave a resolved location behind for the next probe to trust.
    _locate_cache = None


# --- running one ffmpeg process ---------------------------------------------

# ffmpeg -progress emits "key=value" lines; only out_time is needed, and only
# in its HH:MM:SS.ffffff form (out_time_ms is a misnomer carrying microseconds).
_PROGRESS_OUT_TIME = re.compile(
    r"^out_time=(-?\d+):(\d{2}):(\d{2}(?:\.\d+)?)$", re.MULTILINE
)

# ffmpeg prints "Duration: HH:MM:SS.ss, start: ..." to stderr at -loglevel
# info; -nostats suppresses the separate human-readable stats line so this
# text stays a small, stable log.
_DURATION = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")

# ffmpeg's graceful-abort code (q on stdin, or CTRL_BREAK handled by its
# Windows console handler). A cancellation, not a failure.
_EXIT_CANCELLED = 255

# How long a cancelled ffmpeg gets to honour "q" before the process tree is
# killed outright. Generous: the stdin check runs at most every 100 ms, so
# anything still alive after this has lost its stdin and is wedged.
CANCEL_GRACE_SECONDS = 10.0

# How long a successful "q" gets before the cancel chain falls back to
# CTRL_BREAK. Short: real ffmpeg reads stdin within a tick, so a process
# still running past this has ignored the polite request.
_QUIT_GRACE_SECONDS = 2.0

# How much of ffmpeg's stderr one run retains.
#
# The log has to be drained for the whole run - a reader that stopped draining
# would block ffmpeg on a full pipe and cancel would never reach it - but the
# only consumer is error_from_stderr, which reads the last diagnostic line.
# Retaining the whole log is therefore a per-conversion allocation whose size
# the input chooses: a crafted file makes ffmpeg repeat a warning per frame and
# the list grows for the length of the encode. A few hundred lines is orders of
# magnitude more than the tail reader looks at, and bounded regardless of how
# long the run is.
_STDERR_TAIL_LINES = 200


def parse_out_time(block: str) -> float | None:
    """Elapsed encode time in seconds from an -progress line, or None.

    Accepts any key=value block; returns None for N/A, missing or
    unparseable values so a malformed tick is skipped rather than fatal.
    """
    match = _PROGRESS_OUT_TIME.search(block)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def parse_duration(stderr_text: str) -> float | None:
    """Total input duration in seconds from ffmpeg's stderr, or None.

    This is the ffprobe replacement: one regex over the log ffmpeg already
    writes, instead of shipping a second 134 MB binary.
    """
    match = _DURATION.search(stderr_text)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def error_from_stderr(stderr_lines: list[str], exit_code: int) -> str:
    """The most useful line of ffmpeg's log for a failed run.

    Prefer a line that reads like a diagnosis (the last one wins, since
    ffmpeg reports the fatal problem after the setup chatter), then fall
    back to the last non-empty line, then to the exit code.
    """
    lines = [line.strip() for line in stderr_lines if line.strip()]
    markers = ("error", "invalid", "no such", "not found", "does not",
               "failed", "unable", "unknown", "denied", "unsupported")
    for line in reversed(lines):
        lowered = line.lower()
        if any(marker in lowered for marker in markers):
            return line
    if lines:
        return lines[-1]
    return f"ffmpeg exited with code {exit_code}"


def write_quit_command(proc: subprocess.Popen) -> bool:
    """Write ffmpeg's quit command to stdin. True if it was delivered.

    The primary cancel path: ffmpeg returns AVERROR_EXIT, so the partial
    file is finalised and playable, and the exit code is 0.
    """
    try:
        if proc.stdin is None:
            return False
        proc.stdin.write(b"q")
        proc.stdin.flush()
        return True
    except (OSError, ValueError):
        # Broken pipe: the process is already gone or its stdin is closed.
        return False


def send_interrupt(proc: subprocess.Popen) -> bool:
    """CTRL_BREAK (Windows) / SIGINT (POSIX) as the cancel fallback.

    CTRL_BREAK only reaches a child created with CREATE_NEW_PROCESS_GROUP
    (see run_ffmpeg), and takes the same graceful path as "q" - exit 255
    with a finalised file. Returns False when nothing could be delivered.
    """
    try:
        if sys.platform == "win32":
            import signal

            proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            import signal

            proc.send_signal(signal.SIGINT)
        return True
    except (OSError, ValueError, AttributeError):
        return False


def kill_process_tree(proc: subprocess.Popen) -> None:
    """Last resort: end the process *tree*.

    Popen.kill() on Windows is only terminate() - it stops the direct child
    and leaves anything it spawned behind - so taskkill /F /T is what the
    report verified for the final step of the cancel chain.
    """
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
                creationflags=NO_WINDOW_FLAGS,
            )
            return
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def run_ffmpeg(
    cmd: list[str],
    *,
    progress_cb: Callable[[float, float], None],
    cancel_event: Event,
    completed_before: float = 0.0,
    total: float = 1.0,
    expected_output: Path | None = None,
) -> tuple[bool, str | None]:
    """Run one ffmpeg process with progress and cancellation. (ok, error).

    The shared engine behind every ffmpeg invocation that has to report a
    moving bar and stop on Cancel - MP4 encodes (video_converter) and
    video-to-GIF encodes (image_converter) both build their command line and
    hand it here, so the researched behaviours live in exactly one place:

    * stdout must be drained continuously or ffmpeg blocks on the write and
      never reaches its keyboard-interaction check - cancel would never fire;
      lines are CR-stripped before matching because a wrapper on Windows may
      emit CRLF where ffmpeg itself writes LF.
    * progress comes from -progress pipe:1 out_time lines as a ratio against
      the Duration parsed from stderr - completed_before + elapsed/duration,
      so a multi-file batch advances monotonically across file boundaries.
    * cancellation runs on three rungs: "q" on stdin (exit 0, primary),
      CTRL_BREAK (exit 255, fallback when stdin is gone or q is ignored),
      and a process-tree kill after CANCEL_GRACE_SECONDS. Exit 0 on the
      cancel path or 255 from ffmpeg both mean "cancelled", never "error" -
      surfacing 255 as a failure shows users a bogus error on Cancel.

    A cancelled run returns (True, None): the caller keys off its own
    cancel_event, which is what distinguishes the two success shapes.
    """
    creationflags = ffmpeg_popen_flags()

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
    except OSError as exc:
        return False, f"Failed to start ffmpeg: {exc}"

    # Shared state between the three helper threads and the wait loop.
    # duration is filled in by the stderr reader as soon as ffmpeg prints
    # the input header; cancelled_at marks when the user asked to stop.
    state: dict[str, object] = {"duration": None, "cancelled_at": None, "done": False}
    stderr_lines: list[str] = []

    def report_progress(elapsed: float | None) -> None:
        duration = state["duration"]
        if elapsed is None or not duration or duration <= 0:
            return
        fraction = min(max(elapsed / float(duration), 0.0), 1.0)
        try:
            progress_cb(completed_before + fraction, total)
        except Exception:
            # A UI callback must never be able to kill a reader thread:
            # a dead stdout reader is exactly the undrained-pipe stall
            # that makes cancel stop working.
            pass

    def read_stdout() -> None:
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if line.startswith("out_time="):
                    report_progress(parse_out_time(line))
        except (OSError, ValueError):
            pass

    def read_stderr() -> None:
        try:
            assert proc.stderr is not None
            for raw_line in proc.stderr:
                text = raw_line.decode("utf-8", errors="replace")
                stderr_lines.append(text)
                # Only the tail is kept (see _STDERR_TAIL_LINES); the log is
                # still drained line by line, so nothing blocks the pipe.
                overflow = len(stderr_lines) - _STDERR_TAIL_LINES
                if overflow > 0:
                    del stderr_lines[:overflow]
                if state["duration"] is None:
                    duration = parse_duration(text)
                    if duration is not None:
                        state["duration"] = duration
        except (OSError, ValueError):
            pass

    stdout_thread = Thread(target=read_stdout, daemon=True)
    stderr_thread = Thread(target=read_stderr, daemon=True)
    stdout_thread.start()
    stderr_thread.start()

    def watch_cancel() -> None:
        while not state["done"]:
            if not cancel_event.wait(0.1):
                continue
            state["cancelled_at"] = time.monotonic()
            if write_quit_command(proc):
                # "q" only asks ffmpeg to stop. Give it a beat to obey, and
                # drop to the CTRL_BREAK rung only if it is still running -
                # otherwise an ignored "q" would leave the chain one rung
                # short and the job would wait out the whole cancel grace
                # against the final kill alone.
                deadline = time.monotonic() + _QUIT_GRACE_SECONDS
                while not state["done"] and time.monotonic() < deadline:
                    time.sleep(0.1)
                if state["done"]:
                    break
            send_interrupt(proc)
            break

    cancel_thread = Thread(target=watch_cancel, daemon=True)
    cancel_thread.start()

    # Wait with a deadline so a cancel that ffmpeg ignores still ends in
    # a kill instead of a hung job; normal encodes wait indefinitely.
    exit_code: int | None = None
    while exit_code is None:
        try:
            exit_code = proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            cancelled_at = state["cancelled_at"]
            if cancelled_at is not None and (
                time.monotonic() - float(cancelled_at) > CANCEL_GRACE_SECONDS
            ):
                kill_process_tree(proc)
                try:
                    exit_code = proc.wait(timeout=CANCEL_GRACE_SECONDS)
                except subprocess.TimeoutExpired:
                    # Nothing left to do but report the failure.
                    exit_code = -1

    state["done"] = True
    stdout_thread.join(timeout=5)
    stderr_thread.join(timeout=5)
    try:
        if proc.stdin is not None:
            proc.stdin.close()
    except (OSError, ValueError):
        pass

    if state["cancelled_at"] is not None or exit_code == _EXIT_CANCELLED:
        # Cancelled: either the graceful "q" (0) or CTRL_BREAK (255)
        # path, both of which finalise the file. The caller keys off its
        # own cancel_event and cleans the partial output up.
        return True, None

    if exit_code != 0:
        return False, error_from_stderr(stderr_lines, int(exit_code))

    if expected_output is not None and not expected_output.is_file():
        return False, "ffmpeg reported success but produced no output file."

    return True, None
