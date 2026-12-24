"""Phase 2.1 video conversion: parsing, capability gating, and the encode loop.

The encode loop is exercised end-to-end against a stand-in ffmpeg (a small
Python script behind a launcher) rather than a real binary, so the suite runs
identically on machines without one - which is the whole capability story:
no ffmpeg means no video formats, and every test here still has to hold. The
fake speaks the two surfaces the converter depends on:

* ``-encoders`` for the capability probe (which codec the build has decides
  both availability and the command line);
* ``-progress pipe:1`` on stdout plus ``Duration:`` on stderr for the bar,
  and stdin ``q`` for cancel.

It writes a large filler line per tick, so a stdout reader that stopped
draining would stall the test instead of hanging silently, and it self-exits
after 15 seconds no matter what, so a broken cancel chain fails rather than
freezes the suite.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile as _tempfile
import time
from pathlib import Path
from threading import Event

import pytest
from PIL import Image

import flux.services.ffmpeg as ffmpeg_module
import flux.services.image_converter as image_converter_module
import flux.services.video_converter as video_converter
from flux.converter import UnsupportedFormatError, reserve_unique_output
from flux.services.ffmpeg import (
    CANCEL_GRACE_SECONDS,
    VIDEO_INPUT_FORMATS,
    VIDEO_OUTPUT_CODECS,
    VIDEO_OUTPUT_FORMATS,
    available_video_codecs,
    error_from_stderr,
    parse_duration,
    parse_out_time,
    video_available,
    video_codec_for,
    video_encoder_for,
    video_output_available,
)
from flux.services.image_converter import PillowImageConverter
from flux.services.video_converter import (
    AVI_INDEX_RESERVE_BYTES,
    FFmpegVideoConverter,
    av1_crf,
    container_args,
    hevc_crf,
    video_audio_args,
    video_encode_args,
    vp9_crf,
    x264_crf,
)

# The fake's encoders listing. Every real preference-table entry appears, in
# the format ffmpeg -encoders prints (the regex in ffmpeg.py keys off it).
_ENCODERS_BOTH = (
    "Encoders:\n"
    " V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC\n"
    " V....D libvpx-vp9           Google VP9\n"
    " V....D libaom-av1           libaom AV1 (codec av1)\n"
    " V....D libx265              libx265 H.265 / HEVC (codec hevc)\n"
    " A....D aac                  AAC (Advanced Audio Coding)\n"
    " A....D libopus              libopus Opus\n"
    " A....D libmp3lame           libmp3lame MP3\n"
    " A....D pcm_s16le            PCM signed 16-bit little-endian\n"
)
# Both AV1 encoders present, which is how a build that carries SVT-AV1 looks:
# the preference table has to pick it over libaom rather than falling back to
# whichever one happens to be listed first.
_ENCODERS_AV1_TWINS = (
    "Encoders:\n"
    " V....D libaom-av1           libaom AV1 (codec av1)\n"
    " V....D libsvtav1            SVT-AV1 encoder (codec av1)\n"
    " A....D aac                  AAC (Advanced Audio Coding)\n"
)
# A build whose only MP4 video encoder is libx265: no libx264, no VP9, no AV1.
# That makes HEVC the container's *default* codec, which is the case that
# catches a tag decided from the request instead of from the resolved codec.
_ENCODERS_X265_ONLY = (
    "Encoders:\n"
    " V....D libx265              libx265 H.265 / HEVC (codec hevc)\n"
    " A....D aac                  AAC (Advanced Audio Coding)\n"
)
_ENCODERS_VP9_ONLY = (
    "Encoders:\n"
    " V....D libvpx-vp9           Google VP9\n"
    " A....D aac                  AAC (Advanced Audio Coding)\n"
    " A....D libopus              libopus Opus\n"
)
_ENCODERS_NO_OPUS = (
    "Encoders:\n"
    " V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC\n"
    " A....D aac                  AAC (Advanced Audio Coding)\n"
)
_ENCODERS_NEITHER = "Encoders:\n A....D aac   AAC (Advanced Audio Coding)\n"

# The fake's muxer listing, in the format ffmpeg -muxers prints. A real build
# names the MKV muxer "matroska"; the rest match their extension.
_MUXERS_ALL = (
    "Formats:\n"
    "  E  avi              AVI (Audio Video Interleaved)\n"
    "  E  matroska         Matroska\n"
    "  E  mov              QuickTime / MOV\n"
    "  E  mp4              MP4 (MPEG-4 Part 14)\n"
    "  E  webm             WebM\n"
    "  E  mp3              MP3 (MPEG audio layer 3)\n"
    "  E  wav              WAV / WAVE (Waveform Audio)\n"
)

_FAKE_FFMPEG = '''\
"""Stand-in ffmpeg for tests: same CLI surface, no codecs. See the module
docstring of tests/test_video_converter.py for the mode table."""
import os
import sys
import threading
import time

args = sys.argv[1:]
mode = os.environ.get("FAKE_FFMPEG_MODE", "normal")

argv_file = os.environ.get("FAKE_ARGV_FILE")
if argv_file:
    with open(argv_file, "w", encoding="utf-8") as fh:
        fh.write("\\n".join(args))

if "-encoders" in args:
    sys.stdout.write(os.environ.get("FAKE_ENCODERS", ""))
    sys.exit(0)

if "-muxers" in args:
    sys.stdout.write(os.environ.get("FAKE_MUXERS", ""))
    sys.exit(0)

output = args[-1]

if "-frames:v" in args:
    # The image converter's frame-extraction call.
    if mode == "frame_fail":
        print("no such file or directory", file=sys.stderr)
        print(output + ": Invalid data found when processing input", file=sys.stderr)
        sys.exit(1)
    with open(os.environ["FAKE_FRAME_PNG"], "rb") as src, open(output, "wb") as dst:
        dst.write(src.read())
    sys.exit(0)

# The encode call: announce the duration exactly as -loglevel info does, so
# the converter's ffprobe replacement has something to parse.
print("Duration: 00:00:02.00, start: 0.000000, bitrate: 1000 kb/s",
      file=sys.stderr, flush=True)

if mode == "stderr_flood":
    # A crafted input can make ffmpeg repeat a warning for the whole run, so
    # the log's length is the file's choice. The pump has to keep draining it -
    # a stalled reader blocks ffmpeg on a full pipe - while retaining only a
    # bounded tail, and the diagnosis printed last is still what comes out.
    for index in range(5000):
        print("[flood] line %d %s" % (index, "x" * 200), file=sys.stderr)
    print(output + ": Invalid data found when processing input",
          file=sys.stderr, flush=True)
    sys.exit(1)

# A video -> GIF encode: the caller hands a real animated template, so the
# output is a file the test can open and check frame count on. It still
# reports one in-file tick first, so the progress mapping gets exercised.
# The pause stands in for a real encode's startup time - without it the
# tick can reach the pump before the stderr reader has seen Duration, and
# a tick against an unknown duration is deliberately dropped.
if output.endswith(".gif") and os.environ.get("FAKE_GIF_TEMPLATE"):
    time.sleep(0.3)
    sys.stdout.write("out_time=00:00:01.00\\n")
    sys.stdout.flush()
    with open(os.environ["FAKE_GIF_TEMPLATE"], "rb") as src, open(output, "wb") as dst:
        dst.write(src.read())
    sys.exit(0)

if mode == "fail":
    print("[mov,mp4 @ 0x007f] moov atom not found", file=sys.stderr, flush=True)
    print(output + ": Invalid data found when processing input",
          file=sys.stderr, flush=True)
    sys.exit(1)

started = time.time()
saw_quit = threading.Event()


def watch_stdin():
    if sys.stdin.read(1):
        saw_quit.set()


threading.Thread(target=watch_stdin, daemon=True).start()

deadline = started + 15.0
while time.time() < deadline:
    elapsed = min(time.time() - started, 2.0)
    # Filler the size of a pipe buffer on every tick: a reader that stopped
    # draining blocks here, and the loop's deadline turns that into a failed
    # test rather than a hung suite.
    sys.stdout.write("filler=" + "x" * 65536 + "\\n")
    sys.stdout.write("out_time=00:00:%05.2f\\n" % elapsed)
    sys.stdout.flush()
    if mode == "ignore_q":
        if elapsed >= 1.0:
            sys.exit(255)
    elif mode == "hang_on_q":
        # Ignores "q" AND never leaves on its own: only a kill ends this
        # encode, so a test can watch the cancel chain work through its
        # rungs instead of the fake exiting underneath it.
        pass
    elif saw_quit.is_set() or elapsed >= 1.0:
        with open(output, "wb") as fh:
            fh.write(b"ftypisom fake-mp4 payload")
        sys.exit(0)
    time.sleep(0.05)
sys.exit(2)
'''


@pytest.fixture(autouse=True)
def _fresh_probe_cache():
    """No test may inherit -encoders state cached by another one."""
    ffmpeg_module.reset_probe_cache()
    yield
    ffmpeg_module.reset_probe_cache()


@pytest.fixture
def fake_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the converter at a fake binary and force video capability on."""
    script = tmp_path / "fake_ffmpeg.py"
    script.write_text(_FAKE_FFMPEG, encoding="utf-8")

    if sys.platform == "win32":
        # Popen runs .cmd through cmd.exe, which forwards %* verbatim.
        launcher = tmp_path / "ffmpeg.cmd"
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n',
            encoding="utf-8",
        )
    else:
        launcher = tmp_path / "ffmpeg"
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
            encoding="utf-8",
        )
        launcher.chmod(0o755)

    # The converter launches through its own locate_ffmpeg reference; the
    # capability probe launches through ffmpeg.py's. Point both at the fake,
    # and let the real -encoders parsing decide availability, so the gating
    # under test is the gating the app uses.
    monkeypatch.setattr(video_converter, "locate_ffmpeg", lambda: launcher)
    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: launcher)
    monkeypatch.setenv("FAKE_ENCODERS", _ENCODERS_BOTH)
    monkeypatch.setenv("FAKE_MUXERS", _MUXERS_ALL)
    ffmpeg_module.reset_probe_cache()
    return launcher


def _make_clip(directory: Path, name: str = "clip.mp4") -> Path:
    clip = directory / name
    clip.write_bytes(b"\x00\x00\x00\x18ftypisom fake input, the fake never reads it")
    return clip


def _convert(
    converter: FFmpegVideoConverter,
    input_paths: list[str],
    output_dir: Path,
    progress_cb=None,
    cancel_event: Event | None = None,
    target_format: str = "mp4",
    options: dict | None = None,
):
    return converter.convert(
        input_paths=input_paths,
        output_dir=str(output_dir),
        target_format=target_format,
        options=options or {},
        progress_cb=progress_cb or (lambda current, total: None),
        cancel_event=cancel_event or Event(),
    )


# --- progress parsing -------------------------------------------------------


def test_parse_out_time_reads_hh_mm_ss_only() -> None:
    # out_time_us and out_time_ms both carry microseconds - parsing the
    # ms-looking one would report progress 1000x too slow, which is why only
    # the plain out_time line is trusted.
    assert parse_out_time("out_time=00:00:01.500000\n") == pytest.approx(1.5)
    assert parse_out_time("frame=10\nout_time=00:01:03.250000\n") == pytest.approx(63.25)
    assert parse_out_time("out_time=01:00:00.000000") == pytest.approx(3600.0)
    # Sign lives on the hours field, so a rewound clock still goes negative.
    assert parse_out_time("out_time=-01:02:03.500000") == pytest.approx(-3476.5)

    assert parse_out_time("out_time=N/A\n") is None
    assert parse_out_time("out_time_us=1500000\nout_time_ms=1500000\n") is None
    assert parse_out_time("progress=end\n") is None


def test_parse_duration_reads_the_stderr_header() -> None:
    assert parse_duration(
        "Duration: 00:00:07.00, start: 0.000000, bitrate: 33 kb/s"
    ) == pytest.approx(7.0)
    assert parse_duration("Duration: 01:02:03.50, start: 0.000000, ...") == pytest.approx(
        3723.5
    )
    assert parse_duration("Input #0, mov,mp4, from 'clip.mp4':") is None
    assert parse_duration("") is None


# --- quality mappings -------------------------------------------------------


def test_x264_crf_maps_the_slider_window() -> None:
    assert x264_crf(None) == 23
    assert x264_crf(0) == 28
    assert x264_crf(50) == 23
    assert x264_crf(100) == 18
    # Out-of-range and nonsense values land on the default rather than
    # producing a CRF ffmpeg would reject.
    assert x264_crf(-20) == 28
    assert x264_crf(500) == 18
    assert x264_crf("fast") == 23


def test_vp9_crf_maps_the_slider_window() -> None:
    # VP9's CRF scale is 0-63, not x264's 0-51: the same slider has to mean
    # "quality", so each encoder gets its own window around its own default.
    assert vp9_crf(None) == 32
    assert vp9_crf(0) == 40
    assert vp9_crf(50) == 25
    assert vp9_crf(100) == 10
    # Nonsense lands mid-slider (the neutral 50), same as x264's default path.
    assert vp9_crf("fast") == 25


def test_av1_crf_maps_the_slider_into_its_own_window() -> None:
    # AV1 shares VP9's 0-63 scale but not its window: the researched range for
    # AV1 is 30-50, so the whole slider lives inside it. Unset is the slider's
    # own middle, so "Default" and "parked at 50" cannot produce two files.
    assert av1_crf(None) == 40
    assert av1_crf(0) == 50
    assert av1_crf(50) == 40
    assert av1_crf(100) == 30
    assert av1_crf("fast") == 40
    # Nonsense is clamped, never passed through: ffmpeg rejects -crf 500.
    assert av1_crf(500) == 30
    assert av1_crf(-20) == 50


def test_hevc_crf_maps_the_slider_into_its_own_window() -> None:
    # x265 is CRF 0-51 like x264, but its sane window is 18-30 and its unset
    # value is that window's middle (24) rather than x265's own 28 - one number
    # per slider position, as with AV1.
    assert hevc_crf(None) == 24
    assert hevc_crf(0) == 30
    assert hevc_crf(50) == 24
    assert hevc_crf(100) == 18
    assert hevc_crf("fast") == 24
    assert hevc_crf(500) == 18
    assert hevc_crf(-20) == 30
    # The three scales must stay distinct: collapsing any two would mean one
    # slider position writes two different qualities from the same number.
    assert x264_crf(None) != av1_crf(None)
    assert x264_crf(None) != hevc_crf(None)


def test_video_encode_args_is_one_table_per_encoder() -> None:
    x264 = video_encode_args("libx264", None)
    assert "-c:v" in x264 and x264[x264.index("-c:v") + 1] == "libx264"
    assert x264[x264.index("-crf") + 1] == "23"
    assert "-preset" in x264
    assert x264[x264.index("-pix_fmt") + 1] == "yuv420p"

    # -b:v 0 is how libvpx enters CRF mode; quality 100 must reach each
    # encoder's own best-quality floor, not a shared number.
    assert video_encode_args("libx264", 100)[video_encode_args("libx264", 100).index("-crf") + 1] == "18"
    vp9 = video_encode_args("libvpx-vp9", None)
    assert vp9[vp9.index("-c:v") + 1] == "libvpx-vp9"
    assert vp9[vp9.index("-crf") + 1] == "32"
    assert vp9[vp9.index("-b:v") + 1] == "0"

    with pytest.raises(UnsupportedFormatError):
        video_encode_args("mpeg4", None)


def test_av1_and_hevc_arg_rows_name_their_own_knobs() -> None:
    """Each new encoder's command line, and nothing borrowed from x264's.

    The two AV1 encoders spell their speed tier in opposite directions and only
    libaom needs -b:v 0 to be in CRF mode; x265 needs its stderr banner
    silenced or the shared engine's duration parse and error pick read a log
    full of multicoloured frame statistics.
    """
    aom = video_encode_args("libaom-av1", None)
    assert aom[aom.index("-c:v") + 1] == "libaom-av1"
    assert aom[aom.index("-crf") + 1] == "40"
    assert aom[aom.index("-b:v") + 1] == "0"
    assert aom[aom.index("-cpu-used") + 1] == "6"
    assert "-preset" not in aom

    svt = video_encode_args("libsvtav1", None)
    assert svt[svt.index("-c:v") + 1] == "libsvtav1"
    assert svt[svt.index("-crf") + 1] == "40"
    # SVT-AV1's CRF is constant-quality already, and its preset runs the other
    # way: one knob shared between the two would mean "8" encodes at two
    # different speeds.
    assert "-b:v" not in svt and "-cpu-used" not in svt
    assert svt[svt.index("-preset") + 1] == "8"

    x265 = video_encode_args("libx265", None)
    assert x265[x265.index("-c:v") + 1] == "libx265"
    assert x265[x265.index("-crf") + 1] == "24"
    assert x265[x265.index("-preset") + 1] == "medium"
    assert x265[x265.index("-x265-params") + 1] == "log-level=error"
    assert x265[x265.index("-pix_fmt") + 1] == "yuv420p"
    # The slider reaches each encoder's own floor, not a shared number.
    assert video_encode_args("libx265", 100)[
        video_encode_args("libx265", 100).index("-crf") + 1
    ] == "18"


def test_video_audio_args_pairs_each_container_with_its_codec() -> None:
    # WebM and MKV carry the royalty-free Opus pairing; the other three keep
    # AAC, the universally decodable one MP4 already used. This has to agree
    # with VIDEO_AUDIO_ENCODERS, which is what capability gating checks.
    assert video_audio_args("webm") == ["-c:a", "libopus", "-b:a", "128k"]
    assert video_audio_args("mkv") == ["-c:a", "libopus", "-b:a", "128k"]
    for target in ("mp4", "mov", "avi"):
        assert video_audio_args(target) == ["-c:a", "aac", "-b:a", "128k"]


def test_container_args_are_the_muxer_specific_flags() -> None:
    # +faststart only for MP4; MOV is the same command deliberately without
    # it. AVI reserves room for its OpenDML superindex; WebM/MKV need
    # nothing beyond the codec choice.
    assert container_args("mp4") == ["-movflags", "+faststart"]
    assert container_args("avi") == [
        "-reserve_index_space", str(AVI_INDEX_RESERVE_BYTES)
    ]
    for target in ("webm", "mkv", "mov"):
        assert container_args(target) == []


def test_hevc_is_tagged_hvc1_only_where_that_tag_exists() -> None:
    """MP4/MOV HEVC needs the hvc1 sample entry; Matroska has no such notion.

    ffmpeg's default tag is hev1, which QuickTime and Apple's players refuse to
    recognise - the file plays nowhere on the platform HEVC is most wanted on.
    """
    assert container_args("mp4", "hevc") == [
        "-movflags", "+faststart", "-tag:v", "hvc1",
    ]
    assert container_args("mov", "hevc") == ["-tag:v", "hvc1"]
    # Matroska/WebM carry no sample-entry tag, and the other codecs keep
    # ffmpeg's defaults.
    assert container_args("mkv", "hevc") == []
    for codec in (None, "h264", "vp9", "av1"):
        assert "-tag:v" not in container_args("mp4", codec)


def test_error_from_stderr_prefers_the_diagnosis() -> None:
    lines = [
        "frame=  10 fps=0.0 q=0.0 size=       0kB time=00:00:01",
        "something failed here",
        "trailer written",
    ]
    assert error_from_stderr(lines, 1) == "something failed here"
    assert error_from_stderr(["only chatter", ""], 7) == "only chatter"
    assert error_from_stderr([], 1) == "ffmpeg exited with code 1"


# --- capability gating ------------------------------------------------------


def test_converter_declares_formats_exactly_when_ffmpeg_can_encode() -> None:
    # The whole no-ffmpeg story in one assertion: without a capable build the
    # converter registers nothing, so the registry maps no formats and the UI
    # stays exactly as image-only as it was before Phase 2.1.
    converter = FFmpegVideoConverter()
    if video_available():
        assert converter.supported_output_formats == [
            fmt for fmt in VIDEO_OUTPUT_FORMATS if video_output_available(fmt)
        ]
        # GIF rides along as an input - gif -> mp4 is a video conversion -
        # but never as an output: the image converter writes GIF.
        assert set(converter.supported_input_formats) == set(VIDEO_INPUT_FORMATS) | {"gif"}
    else:
        assert converter.supported_output_formats == []
        assert converter.supported_input_formats == []


def test_convert_refuses_targets_it_cannot_write(
    fake_ffmpeg: Path, tmp_path: Path
) -> None:
    # Rejected before a single file is touched: a target outside
    # supported_output_formats must not reach the encode loop (where it would
    # fail much later and much less clearly). "flac" is an audio format this
    # converter never writes; "webm" is a valid video output now.
    converter = FFmpegVideoConverter()
    with pytest.raises(UnsupportedFormatError):
        _convert(converter, ["clip.mp4"], tmp_path, target_format="flac")


def test_flux_ffmpeg_env_override_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # vendor/README.md documents FLUX_FFMPEG as the escape hatch to a
    # system build; a locate_ffmpeg() that never read the variable would
    # make the documented knob a lie. It has to be checked first, before
    # the frozen/vendor/PATH order below it.
    override = tmp_path / "custom-ffmpeg.exe"
    override.write_text("", encoding="utf-8")
    monkeypatch.setenv("FLUX_FFMPEG", str(override))
    assert ffmpeg_module.locate_ffmpeg() == override

    # An override that resolves to nothing is honored as "missing" instead
    # of falling through to vendor/: a bad path must surface as video being
    # unavailable, not silently run a different binary than the one asked for.
    monkeypatch.setenv("FLUX_FFMPEG", str(tmp_path / "absent.exe"))
    assert ffmpeg_module.locate_ffmpeg() is None


def test_pick_encoder_follows_the_preference_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "fake_ffmpeg.py"
    script.write_text(_FAKE_FFMPEG, encoding="utf-8")
    if sys.platform == "win32":
        launcher = tmp_path / "ffmpeg.cmd"
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8"
        )
    else:
        launcher = tmp_path / "ffmpeg"
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8"
        )
        launcher.chmod(0o755)

    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: launcher)

    # Both encoders present: the table's first entry wins, which is the
    # current libx264-first contract of Phase 2.1.
    monkeypatch.setenv("FAKE_ENCODERS", _ENCODERS_BOTH)
    monkeypatch.setenv("FAKE_MUXERS", _MUXERS_ALL)
    ffmpeg_module.reset_probe_cache()
    assert ffmpeg_module.pick_encoder() == "libx264"
    assert ffmpeg_module.has_encoder("libx264")
    assert ffmpeg_module.video_available()

    # The LGPL build carries no libx264 at all: absence, not a fallback flag,
    # is what selects VP9 - and video still exists.
    monkeypatch.setenv("FAKE_ENCODERS", _ENCODERS_VP9_ONLY)
    ffmpeg_module.reset_probe_cache()
    assert ffmpeg_module.pick_encoder() == "libvpx-vp9"
    assert ffmpeg_module.video_available()

    # No MP4 encoder at all: unavailable, and every capability check agrees.
    # The probe still lists audio encoders - it reports the whole build - but
    # none of them is in the MP4 preference table.
    monkeypatch.setenv("FAKE_ENCODERS", _ENCODERS_NEITHER)
    ffmpeg_module.reset_probe_cache()
    assert ffmpeg_module.pick_encoder() is None
    assert not ffmpeg_module.video_available()
    assert not (
        set(VIDEO_OUTPUT_CODECS["mp4"]["h264"]) & ffmpeg_module.probe_encoders()
    )


def test_codec_gating_answers_per_container(fake_ffmpeg: Path) -> None:
    """Which codecs each container offers, on the fixture's encoder set.

    The fake build carries H.264, VP9, libaom AV1 and libx265 - the full matrix
    minus SVT-AV1 - so MP4 offers all four codecs, WebM the royalty-free pair,
    AVI only H.264. A codec a container does not list is never answered with a
    different encoder: that would hand back a file the user cannot tell apart
    from the one they asked for.
    """
    assert available_video_codecs("mp4") == ["h264", "vp9", "av1", "hevc"]
    assert available_video_codecs("webm") == ["vp9", "av1"]
    assert available_video_codecs("mkv") == ["h264", "vp9", "av1", "hevc"]
    assert available_video_codecs("mov") == ["h264", "hevc"]
    assert available_video_codecs("avi") == ["h264"]
    # Not a video output, and not a video codec: nothing to offer, and no
    # exception either - gating answers, it does not argue.
    assert available_video_codecs("gif") == []
    assert available_video_codecs("jpg") == []

    # No codec named means the container's default, i.e. the first entry.
    assert video_encoder_for("mp4") == "libx264"
    assert video_encoder_for("mp4", "av1") == "libaom-av1"
    assert video_encoder_for("mp4", "hevc") == "libx265"
    assert video_encoder_for("webm", "av1") == "libaom-av1"
    assert video_encoder_for("webm", "hevc") is None
    assert video_encoder_for("avi", "av1") is None
    assert video_encoder_for("AVI", " H264 ") == "libx264"

    converter = FFmpegVideoConverter()
    assert converter.supported_output_codecs == {
        "mp4": ["h264", "vp9", "av1", "hevc"],
        "webm": ["vp9", "av1"],
        "mkv": ["h264", "vp9", "av1", "hevc"],
        "mov": ["h264", "hevc"],
        "avi": ["h264"],
    }
    # The codec map can only ever name formats the converter offers, so the UI
    # cannot show a picker for a target that is not in the list.
    assert set(converter.supported_output_codecs) <= set(
        converter.supported_output_formats
    )


def test_the_codec_is_resolved_before_the_encoder_and_the_tag(
    fake_ffmpeg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A defaulted HEVC write is still tagged hvc1.

    On a build whose only MP4 encoder is libx265, HEVC is the container's
    *default* codec - nobody asks for it by name. Deciding the sample-entry tag
    from the (absent) request would write an MP4 that QuickTime refuses, which
    is why the codec is resolved first and the encoder follows it.
    """
    monkeypatch.setenv("FAKE_ENCODERS", _ENCODERS_X265_ONLY)
    ffmpeg_module.reset_probe_cache()
    argv_file = tmp_path / "argv.txt"
    monkeypatch.setenv("FAKE_ARGV_FILE", str(argv_file))
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    assert ffmpeg_module.video_codec_for("mp4") == "hevc"
    assert ffmpeg_module.video_encoder_for("mp4") == "libx265"

    result = _convert(FFmpegVideoConverter(), [str(clip)], outdir)

    assert not result.errors, result.errors
    argv = argv_file.read_text(encoding="utf-8").splitlines()
    assert argv[argv.index("-c:v") + 1] == "libx265"
    assert argv[argv.index("-tag:v") + 1] == "hvc1"


def test_video_codec_for_answers_the_resolved_codec(fake_ffmpeg: Path) -> None:
    # The resolver the tag and the encoder both key off: explicit names pass
    # through only when the container and the build can honour them, and the
    # no-codec case is answered as the container's own default.
    assert video_codec_for("mp4") == "h264"
    assert video_codec_for("webm") == "vp9"
    assert video_codec_for("mp4", "hevc") == "hevc"
    assert video_codec_for("mp4", " HEVC ") == "hevc"
    # Not a WebM codec, not an available encoder, not a container, not a codec
    # in any table: None each time, never a substitute.
    assert video_codec_for("webm", "hevc") is None
    assert video_codec_for("mp4", "prores") is None
    assert video_codec_for("gif") is None
    assert video_codec_for("mp4", "") is None


def test_svt_av1_wins_when_the_build_carries_both(
    fake_ffmpeg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The shipped gyan build has no SVT-AV1, so libaom is what runs there. On a
    # build with both, the preference table has to pick the fast one instead of
    # whichever -encoders happened to print first.
    monkeypatch.setenv("FAKE_ENCODERS", _ENCODERS_AV1_TWINS)
    ffmpeg_module.reset_probe_cache()

    assert video_encoder_for("mp4", "av1") == "libsvtav1"
    assert available_video_codecs("webm") == ["av1"]
    # No H.264/VP9/HEVC in that build at all: the containers that need them
    # stop being offered rather than advertising an encoder they cannot run.
    assert not video_output_available("avi")
    assert available_video_codecs("mov") == []


def test_a_codec_the_container_cannot_carry_is_refused_not_substituted(
    fake_ffmpeg: Path, tmp_path: Path
) -> None:
    """An unavailable codec is an error, not a silent re-encode.

    The UI only offers codecs from the same tables, so this is the API-boundary
    case: a stale page, or a direct bridge call. Writing H.264 into the WebM
    would look like success and be undetectable afterwards.
    """
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = _convert(
        FFmpegVideoConverter(),
        [str(clip)],
        outdir,
        target_format="webm",
        options={"codec": "hevc"},
    )

    assert not result.outputs
    assert result.errors == ["HEVC is not available for webm in this build."]
    assert list(outdir.iterdir()) == []


@pytest.mark.parametrize(
    ("target", "codec", "encoder", "flags"),
    [
        ("mp4", "av1", "libaom-av1", {"-b:v": "0", "-cpu-used": "6"}),
        ("mkv", "av1", "libaom-av1", {"-row-mt": "1"}),
        (
            "mp4",
            "hevc",
            "libx265",
            {"-tag:v": "hvc1", "-x265-params": "log-level=error"},
        ),
        ("mov", "hevc", "libx265", {"-tag:v": "hvc1"}),
        ("mkv", "hevc", "libx265", {"-x265-params": "log-level=error"}),
    ],
)
def test_the_chosen_codec_reaches_the_command_line(
    fake_ffmpeg: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    codec: str,
    encoder: str,
    flags: dict[str, str],
) -> None:
    """One row per container/codec pair, checked against the argv ffmpeg gets.

    The tables are the contract, and this is where the contract reaches a real
    process: the encoder, the codec's own knobs, and the sample-entry tag for
    HEVC in the ISO-BMFF containers.
    """
    argv_file = tmp_path / "argv.txt"
    monkeypatch.setenv("FAKE_ARGV_FILE", str(argv_file))
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = _convert(
        FFmpegVideoConverter(),
        [str(clip)],
        outdir,
        target_format=target,
        options={"codec": codec},
    )

    assert not result.errors, result.errors
    argv = argv_file.read_text(encoding="utf-8").splitlines()

    assert argv[argv.index("-c:v") + 1] == encoder
    for flag, value in flags.items():
        assert argv[argv.index(flag) + 1] == value, f"{flag} in {argv}"

    if target == "mkv":
        assert "-tag:v" not in argv, argv
        assert "-movflags" not in argv, argv
    if target == "mov":
        assert "-movflags" not in argv, argv


def test_every_ffmpeg_spawn_suppresses_the_console_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Console children must not flash a black shell in the windowed build.

    A packaged Flux has no console, so Windows gives every console child
    (-encoders, -muxers, each encode, taskkill on cancel) its own console
    window. That is the shell that flickers twice before the UI appears and
    once per conversion; every spawn passes the no-window flag instead.

    This half pins the two probes and the shared flag helper. The encode and
    kill launches are checked against their real call sites in the two tests
    below, because asserting on the helper alone would pass even if run_ffmpeg
    or taskkill dropped the flag.
    """
    runs: list[dict[str, object]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        runs.append(kwargs)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: Path("ffmpeg"))
    monkeypatch.setattr(ffmpeg_module.subprocess, "run", fake_run)
    ffmpeg_module.reset_probe_cache()

    ffmpeg_module.probe_encoders()
    ffmpeg_module.probe_muxers()

    assert len(runs) == 2, "both capability probes should spawn exactly once"
    for kwargs in runs:
        assert kwargs.get("creationflags") == ffmpeg_module.NO_WINDOW_FLAGS

    # run_ffmpeg keeps CREATE_NEW_PROCESS_GROUP for the CTRL_BREAK cancel rung
    # and adds the no-window flag on top of it.
    flags = ffmpeg_module.ffmpeg_popen_flags()
    assert flags & ffmpeg_module.NO_WINDOW_FLAGS == ffmpeg_module.NO_WINDOW_FLAGS
    if sys.platform == "win32":
        assert flags & subprocess.CREATE_NEW_PROCESS_GROUP

    ffmpeg_module.reset_probe_cache()


def test_run_ffmpeg_launches_with_the_no_window_flags(
    fake_ffmpeg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The caller boundary must pass the flags, not just the helper.

    Asserting on ffmpeg_popen_flags() alone proves the constant is right, not
    that run_ffmpeg uses it: a Popen call that dropped creationflags would
    still pass that test while every conversion flashed a console again. So
    Popen is intercepted at the real call site and its kwargs inspected.
    """
    launches: list[dict[str, object]] = []
    real_popen = subprocess.Popen

    def recording_popen(*args: object, **kwargs: object):
        launches.append(kwargs)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(ffmpeg_module.subprocess, "Popen", recording_popen)
    output = tmp_path / "out.mp4"

    ok, error = ffmpeg_module.run_ffmpeg(
        [str(fake_ffmpeg), "-progress", "pipe:1", "-y", str(output)],
        progress_cb=lambda current, total: None,
        cancel_event=Event(),
        expected_output=output,
    )

    assert ok, error
    assert len(launches) == 1, launches
    flags = launches[0].get("creationflags")
    assert isinstance(flags, int)
    assert flags & ffmpeg_module.NO_WINDOW_FLAGS == ffmpeg_module.NO_WINDOW_FLAGS
    if sys.platform == "win32":
        assert flags & subprocess.CREATE_NEW_PROCESS_GROUP


@pytest.mark.skipif(
    sys.platform != "win32", reason="taskkill is the Windows kill rung"
)
def test_the_kill_rung_suppresses_the_taskkill_console(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling must not flash a console either: taskkill is a console app.

    kill_process_tree runs when the first two cancel rungs fail, i.e. exactly
    when the user is already waiting on a wedged encode - a black shell there
    is the worst moment for one.
    """
    runs: list[dict[str, object]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        runs.append(kwargs)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    class _Proc:
        pid = 424242

        def kill(self) -> None:  # pragma: no cover - taskkill returns first
            raise AssertionError("taskkill should end the tree before proc.kill")

    monkeypatch.setattr(ffmpeg_module.subprocess, "run", fake_run)

    ffmpeg_module.kill_process_tree(_Proc())  # type: ignore[arg-type]

    assert len(runs) == 1, runs
    assert runs[0].get("creationflags") == ffmpeg_module.NO_WINDOW_FLAGS


def test_video_outputs_are_gated_per_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each container hinges on its own encoder *and* its paired audio encoder.

    A build can carry libx264 without libopus: MP4/MOV/AVI still work (AAC),
    but WebM/MKV must disappear rather than promise an Opus muxer the build
    cannot run. This is the per-output half of the capability story, distinct
    from the all-or-nothing video_available() gate.
    """
    script = tmp_path / "fake_ffmpeg.py"
    script.write_text(_FAKE_FFMPEG, encoding="utf-8")
    if sys.platform == "win32":
        launcher = tmp_path / "ffmpeg.cmd"
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8"
        )
    else:
        launcher = tmp_path / "ffmpeg"
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8"
        )
        launcher.chmod(0o755)
    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: launcher)

    monkeypatch.setenv("FAKE_ENCODERS", _ENCODERS_NO_OPUS)
    monkeypatch.setenv("FAKE_MUXERS", _MUXERS_ALL)
    ffmpeg_module.reset_probe_cache()
    # libx264 is present, so every AAC container survives; the Opus pairings
    # do not. "gif" is not an output here - the image converter writes it.
    assert FFmpegVideoConverter().supported_output_formats == ["mp4", "mov", "avi"]
    assert ffmpeg_module.video_output_available("webm") is False
    assert ffmpeg_module.video_output_available("mkv") is False
    # ...but video conversion as a whole still exists.
    assert ffmpeg_module.video_available()

    monkeypatch.setenv("FAKE_ENCODERS", _ENCODERS_NEITHER)
    ffmpeg_module.reset_probe_cache()
    assert FFmpegVideoConverter().supported_output_formats == []
    assert not ffmpeg_module.video_available()


def test_video_outputs_are_gated_on_the_muxer_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Encoders alone are not enough: the container's muxer must exist.

    A custom FLUX_FFMPEG build can compile libx264/libopus and still leave out
    the WebM muxer. The target must then disappear, or the matrix promises a
    file ffmpeg refuses to write.
    """
    script = tmp_path / "fake_ffmpeg.py"
    script.write_text(_FAKE_FFMPEG, encoding="utf-8")
    launcher = tmp_path / ("ffmpeg.cmd" if sys.platform == "win32" else "ffmpeg")
    if sys.platform == "win32":
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8"
        )
    else:
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8"
        )
        launcher.chmod(0o755)
    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: launcher)

    muxers_without_webm = _MUXERS_ALL.replace(
        "  E  webm             WebM\n", ""
    )
    monkeypatch.setenv("FAKE_ENCODERS", _ENCODERS_BOTH)
    monkeypatch.setenv("FAKE_MUXERS", muxers_without_webm)
    ffmpeg_module.reset_probe_cache()

    assert ffmpeg_module.video_output_available("webm") is False
    assert ffmpeg_module.video_output_available("mkv") is True  # matroska
    assert "webm" not in FFmpegVideoConverter().supported_output_formats
    assert "mkv" in FFmpegVideoConverter().supported_output_formats


# --- the encode loop --------------------------------------------------------


def test_convert_writes_an_output_and_reports_progress(
    fake_ffmpeg: Path, tmp_path: Path
) -> None:
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()
    seen: list[tuple[float, int]] = []

    result = _convert(
        FFmpegVideoConverter(),
        [str(clip)],
        outdir,
        progress_cb=lambda current, total: seen.append((current, total)),
    )

    assert not result.errors, result.errors
    assert result.outputs == [(str(clip), [str(outdir / "clip.mp4")])]
    assert (outdir / "clip.mp4").is_file()

    # Ticks inside the file are fractional, the file boundary is integral,
    # and the bar never runs backwards.
    currents = [current for current, _ in seen]
    assert currents, "no progress was reported"
    assert all(
        later >= earlier for earlier, later in zip(currents, currents[1:])
    ), f"progress went backwards: {currents}"
    assert any(isinstance(current, float) for current in currents), (
        f"no in-file fraction was reported: {currents}"
    )
    assert seen[-1] == (1, 1)


def test_batch_advances_monotonically_across_files(
    fake_ffmpeg: Path, tmp_path: Path
) -> None:
    alpha = _make_clip(tmp_path, "alpha.mp4")
    beta = _make_clip(tmp_path, "beta.mp4")
    outdir = tmp_path / "out"
    outdir.mkdir()
    seen: list[tuple[float, int]] = []

    result = _convert(
        FFmpegVideoConverter(),
        [str(alpha), str(beta)],
        outdir,
        progress_cb=lambda current, total: seen.append((current, total)),
    )

    assert not result.errors, result.errors
    assert [Path(output).name for output in result.output_paths] == [
        "alpha.mp4",
        "beta.mp4",
    ]
    currents = [current for current, _ in seen]
    assert all(
        later >= earlier for earlier, later in zip(currents, currents[1:])
    ), f"progress went backwards: {currents}"
    assert all(total == 2 for _, total in seen)
    # The second file starts from 1.0 and the batch ends on (2, 2).
    assert currents[-1] == 2


def test_rerun_deduplicates_the_output_name(
    fake_ffmpeg: Path, tmp_path: Path
) -> None:
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()
    converter = FFmpegVideoConverter()

    first = _convert(converter, [str(clip)], outdir)
    second = _convert(converter, [str(clip)], outdir)

    assert not first.errors and not second.errors
    assert (outdir / "clip.mp4").is_file()
    assert (outdir / "clip-1.mp4").is_file()


def test_reserve_unique_output_claims_names_without_a_probe_window(
    tmp_path: Path,
) -> None:
    # What closes the exists() race: the claim *creates* the file (O_EXCL),
    # so two concurrent jobs cannot both pass a probe-and-write and pick the
    # same name - the loser of the claim takes the next suffix instead of
    # letting ffmpeg's -y replace the winner's result.
    first = reserve_unique_output(tmp_path, "clip", "mp4", set())
    assert first == tmp_path / "clip.mp4"
    assert first.is_file()

    second = reserve_unique_output(tmp_path, "clip", "mp4", set())
    assert second == tmp_path / "clip-1.mp4"

    # A name an earlier file in the same batch claimed - and then unlinked
    # on failure - stays taken for the rest of the batch: without the
    # used_names check this claim would hand the dead file's name to a later
    # input, because the unlink put it back on disk as free.
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    third = reserve_unique_output(fresh, "clip", "mp4", {"clip.mp4"})
    assert third == fresh / "clip-1.mp4"


def test_cancel_removes_the_partial_output(
    fake_ffmpeg: Path, tmp_path: Path
) -> None:
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()
    cancel_event = Event()

    def cancel_on_first_tick(current, total) -> None:
        # Ticks inside the file are floats; the (index, total) boundary
        # calls are ints. The first float means the encode really started.
        if isinstance(current, float):
            cancel_event.set()

    result = _convert(
        FFmpegVideoConverter(),
        [str(clip)],
        outdir,
        progress_cb=cancel_on_first_tick,
        cancel_event=cancel_event,
    )

    assert result.errors == ["Conversion cancelled"]
    assert not result.outputs
    # "q" finalises the file on the real ffmpeg, and the converter removes it
    # anyway: a cancelled job must not leave something that looks finished.
    assert not (outdir / "clip.mp4").exists()


def test_exit_255_is_reported_as_a_cancel_not_a_failure(
    fake_ffmpeg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The CTRL_BREAK rung: the fake ignores "q" and leaves with ffmpeg's
    # graceful-abort code. Surfacing that as an error is exactly the bug the
    # report recorded - users pressing Cancel must not see a failure.
    monkeypatch.setenv("FAKE_FFMPEG_MODE", "ignore_q")
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()
    cancel_event = Event()

    def cancel_on_first_tick(current, total) -> None:
        if isinstance(current, float):
            cancel_event.set()

    started = time.monotonic()
    result = _convert(
        FFmpegVideoConverter(),
        [str(clip)],
        outdir,
        progress_cb=cancel_on_first_tick,
        cancel_event=cancel_event,
    )
    elapsed = time.monotonic() - started

    assert result.errors == ["Conversion cancelled"], result.errors
    assert all("code" not in error for error in result.errors), (
        f"exit 255 leaked into the message: {result.errors}"
    )
    # It exited by itself, so the kill rung of the chain never fired.
    assert elapsed < CANCEL_GRACE_SECONDS


def test_an_ignored_q_still_fires_the_interrupt_rung(
    fake_ffmpeg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The chain's middle rung. The fake receives "q" but keeps encoding and
    # never self-exits, so only the interrupt (spied on, and killing the
    # fake here so the rung is platform-independent) or the final kill can
    # end the job. A successful "q" write that skipped the interrupt would
    # leave this spy unfired and drag the job out to CANCEL_GRACE_SECONDS.
    monkeypatch.setenv("FAKE_FFMPEG_MODE", "hang_on_q")
    fired: list[int] = []

    def interrupt_then_kill(proc) -> None:
        fired.append(proc.pid)
        ffmpeg_module.kill_process_tree(proc)

    monkeypatch.setattr(ffmpeg_module, "send_interrupt", interrupt_then_kill)
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()
    cancel_event = Event()

    def cancel_on_first_tick(current, total) -> None:
        if isinstance(current, float):
            cancel_event.set()

    started = time.monotonic()
    result = _convert(
        FFmpegVideoConverter(),
        [str(clip)],
        outdir,
        progress_cb=cancel_on_first_tick,
        cancel_event=cancel_event,
    )
    elapsed = time.monotonic() - started

    assert result.errors == ["Conversion cancelled"], result.errors
    assert fired, "q was delivered but the interrupt rung never fired"
    # Interrupt + kill at the quit grace, not the grace-period kill path.
    assert elapsed < CANCEL_GRACE_SECONDS


def test_failed_encode_surfaces_the_diagnostic_line(
    fake_ffmpeg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_FFMPEG_MODE", "fail")
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = _convert(FFmpegVideoConverter(), [str(clip)], outdir)

    assert not result.outputs
    assert len(result.errors) == 1, result.errors
    assert result.errors[0].startswith("clip.mp4:")
    # The diagnosis, not the stats chatter before it.
    assert "Invalid data found" in result.errors[0]
    assert not (outdir / "clip.mp4").exists()


def test_a_stderr_flood_keeps_a_bounded_tail_and_the_diagnosis(
    fake_ffmpeg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The retained log is a bounded tail, and the tail error still comes out.

    ffmpeg repeats per-frame chatter for as long as the encode runs, so keeping
    the whole log is a per-conversion allocation the input sizes - and the only
    reader, error_from_stderr, looks at the last diagnostic line. Intercepting
    the hand-off is what makes the bound observable from outside run_ffmpeg;
    the returned message is what the user is actually shown.
    """
    monkeypatch.setenv("FAKE_FFMPEG_MODE", "stderr_flood")
    retained: list[list[str]] = []
    real_error_from_stderr = ffmpeg_module.error_from_stderr

    def recorder(lines: list[str], exit_code: int) -> str:
        retained.append(list(lines))
        return real_error_from_stderr(lines, exit_code)

    monkeypatch.setattr(ffmpeg_module, "error_from_stderr", recorder)

    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = _convert(FFmpegVideoConverter(), [str(clip)], outdir)

    assert not result.outputs
    assert len(result.errors) == 1, result.errors
    assert "Invalid data found" in result.errors[0]

    assert len(retained) == 1, retained
    assert len(retained[0]) == ffmpeg_module._STDERR_TAIL_LINES, (
        f"a 5000-line flood retained {len(retained[0])} lines"
    )
    assert "line 0 " not in retained[0][0], "the oldest lines should be gone"


def test_command_shape_matches_the_reported_flags(
    fake_ffmpeg: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    argv_file = tmp_path / "argv.txt"
    monkeypatch.setenv("FAKE_ARGV_FILE", str(argv_file))
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = _convert(FFmpegVideoConverter(), [str(clip)], outdir)

    assert not result.errors, result.errors
    argv = argv_file.read_text(encoding="utf-8").splitlines()

    for flag in (
        "-hide_banner", "-nostats", "-loglevel", "info", "-stats_period", "0.25",
        "-progress", "pipe:1", "-y", "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
    ):
        assert flag in argv, f"missing {flag} in {argv}"

    assert argv[argv.index("-i") + 1] == str(clip)
    assert argv[-1] == str(outdir / "clip.mp4")
    assert argv[argv.index("-c:v") + 1] in ("libx264", "libvpx-vp9")
    assert "-crf" in argv
    assert argv[argv.index("-pix_fmt") + 1] == "yuv420p"


@pytest.mark.parametrize(
    ("target", "video_encoder", "audio_encoder", "container_flag"),
    [
        ("mp4", "libx264", "aac", "-movflags"),
        ("webm", "libvpx-vp9", "libopus", None),
        ("mkv", "libx264", "libopus", None),
        ("mov", "libx264", "aac", None),
        ("avi", "libx264", "aac", "-reserve_index_space"),
    ],
)
def test_each_container_builds_its_own_command(
    fake_ffmpeg: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    video_encoder: str,
    audio_encoder: str,
    container_flag: str | None,
) -> None:
    """Every output must reach the encoder pair and muxer flags its table names.

    The fake build carries both video encoders and both audio pairs, so the
    chosen codecs are exactly the preference tables' first entries: libx264
    for four containers, VP9 for WebM, AAC for MP4/MOV/AVI and Opus for
    WebM/MKV. A shared codec path here would silently write the wrong mux.
    """
    argv_file = tmp_path / "argv.txt"
    monkeypatch.setenv("FAKE_ARGV_FILE", str(argv_file))
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = _convert(
        FFmpegVideoConverter(), [str(clip)], outdir, target_format=target
    )

    assert not result.errors, result.errors
    assert result.outputs == [(str(clip), [str(outdir / f"clip.{target}")])]
    argv = argv_file.read_text(encoding="utf-8").splitlines()

    assert argv[argv.index("-c:v") + 1] == video_encoder
    assert argv[argv.index("-c:a") + 1] == audio_encoder
    assert argv[-1] == str(outdir / f"clip.{target}")

    if container_flag is None:
        # Nothing container-specific: no faststart, no index reserve.
        assert "-movflags" not in argv, argv
        assert "-reserve_index_space" not in argv, argv
    else:
        assert container_flag in argv, f"missing {container_flag} in {argv}"
    if target == "mp4":
        assert argv[argv.index("-movflags") + 1] == "+faststart"
    if target == "avi":
        assert argv[argv.index("-reserve_index_space") + 1] == str(
            AVI_INDEX_RESERVE_BYTES
        )
    if video_encoder == "libvpx-vp9":
        # WebM only accepts VP9, and -b:v 0 is how libvpx enters CRF mode.
        assert argv[argv.index("-b:v") + 1] == "0"
        assert argv[argv.index("-deadline") + 1] == "good"
        assert argv[argv.index("-cpu-used") + 1] in {"2", "3", "4", "5"}


# --- frame extraction (video -> still) --------------------------------------


@pytest.fixture
def fake_frame(tmp_path: Path) -> Path:
    """A real PNG the fake hands to the image converter as 'the first frame'."""
    frame = tmp_path / "frame.png"
    Image.new("RGB", (32, 24), (200, 30, 60)).save(frame)
    return frame


@pytest.fixture
def fake_gif_template(tmp_path: Path) -> Path:
    """A real 2-frame GIF the fake writes in place of its encode output."""
    template = tmp_path / "template.gif"
    frames = [Image.new("RGB", (16, 16), color) for color in ("red", "blue")]
    frames[0].save(
        template,
        save_all=True,
        append_images=frames[1:],
        duration=100,
        loop=0,
    )
    return template


def test_video_input_converts_through_frame_extraction(
    fake_ffmpeg: Path,
    fake_frame: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The frame travels the ordinary Pillow pipeline afterwards, so the whole
    # quality/option machinery applies to a clip's first frame unchanged.
    monkeypatch.setenv("FAKE_FRAME_PNG", str(fake_frame))
    monkeypatch.setattr(image_converter_module, "locate_ffmpeg", lambda: fake_ffmpeg)
    monkeypatch.setattr(image_converter_module, "video_available", lambda: True)

    created: list[Path] = []
    real_named_temporary_file = _tempfile.NamedTemporaryFile

    def recorder(*args, **kwargs):
        handle = real_named_temporary_file(*args, **kwargs)
        created.append(Path(handle.name))
        return handle

    monkeypatch.setattr(_tempfile, "NamedTemporaryFile", recorder)

    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = PillowImageConverter().convert(
        input_paths=[str(clip)],
        output_dir=str(outdir),
        target_format="jpg",
        options={"quality": 70},
        progress_cb=lambda current, total: None,
        cancel_event=Event(),
    )

    assert not result.errors, result.errors
    output = outdir / "clip.jpg"
    assert output.is_file()
    with Image.open(output) as image:
        assert image.format == "JPEG"
        assert image.size == (32, 24)
    # The intermediate frame never outlives the conversion.
    assert created and not created[0].exists()


def test_failed_frame_extraction_is_reported_and_cleaned_up(
    fake_ffmpeg: Path,
    fake_frame: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAKE_FFMPEG_MODE", "frame_fail")
    monkeypatch.setenv("FAKE_FRAME_PNG", str(fake_frame))
    monkeypatch.setattr(image_converter_module, "locate_ffmpeg", lambda: fake_ffmpeg)
    monkeypatch.setattr(image_converter_module, "video_available", lambda: True)

    created: list[Path] = []
    real_named_temporary_file = _tempfile.NamedTemporaryFile

    def recorder(*args, **kwargs):
        handle = real_named_temporary_file(*args, **kwargs)
        created.append(Path(handle.name))
        return handle

    monkeypatch.setattr(_tempfile, "NamedTemporaryFile", recorder)

    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = PillowImageConverter().convert(
        input_paths=[str(clip)],
        output_dir=str(outdir),
        target_format="png",
        options={},
        progress_cb=lambda current, total: None,
        cancel_event=Event(),
    )

    assert not result.outputs
    assert len(result.errors) == 1, result.errors
    assert "Invalid data found" in result.errors[0]
    assert created and not created[0].exists(), (
        "a failed extraction left an empty frame behind"
    )


def test_frame_extraction_without_ffmpeg_is_a_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Capability gating again, from the image side: the message has to name
    # ffmpeg, because the fix is installing it, not changing a setting.
    monkeypatch.setattr(image_converter_module, "locate_ffmpeg", lambda: None)

    with pytest.raises(UnsupportedFormatError) as excinfo:
        PillowImageConverter._extract_video_frame(Path("clip.mp4"))

    assert "ffmpeg" in str(excinfo.value)


# --- GIF as a video format ---------------------------------------------------


def test_gif_input_converts_to_mp4_through_the_shared_pump(
    fake_ffmpeg: Path, tmp_path: Path
) -> None:
    # GIF is an input of the video converter (and not an output of it): the
    # same capability gate, matrix, and encode loop as any video container.
    # The fake never reads the input, so a bare GIF89a header is enough.
    gif = tmp_path / "anim.gif"
    gif.write_bytes(b"GIF89a fake animation source")
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = _convert(FFmpegVideoConverter(), [str(gif)], outdir)

    assert not result.errors, result.errors
    assert result.outputs == [(str(gif), [str(outdir / "anim.mp4")])]
    assert (outdir / "anim.mp4").is_file()


def test_video_to_gif_runs_the_palette_chain_and_writes_an_animation(
    fake_ffmpeg: Path,
    fake_gif_template: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The full video -> GIF path: image converter, ffmpeg branch, shared
    # pump. What makes it an *animation* rather than a first-frame still is
    # the palette chain on -vf - the report's split/palettegen/paletteuse -
    # plus -loop 0, and none of -frames:v (which is the still-frame path).
    monkeypatch.setenv("FAKE_GIF_TEMPLATE", str(fake_gif_template))
    argv_file = tmp_path / "argv.txt"
    monkeypatch.setenv("FAKE_ARGV_FILE", str(argv_file))
    monkeypatch.setattr(image_converter_module, "locate_ffmpeg", lambda: fake_ffmpeg)
    monkeypatch.setattr(image_converter_module, "video_available", lambda: True)

    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()
    seen: list[tuple[float, int]] = []

    result = PillowImageConverter().convert(
        input_paths=[str(clip)],
        output_dir=str(outdir),
        target_format="gif",
        options={},
        progress_cb=lambda current, total: seen.append((current, total)),
        cancel_event=Event(),
    )

    assert not result.errors, result.errors
    output = outdir / "clip.gif"
    assert output.is_file()
    with Image.open(output) as image:
        assert image.format == "GIF"
        assert getattr(image, "n_frames", 1) > 1

    argv = argv_file.read_text(encoding="utf-8").splitlines()
    assert argv[argv.index("-i") + 1] == str(clip)
    assert argv[-1] == str(output)
    filter_chain = argv[argv.index("-vf") + 1]
    assert "palettegen" in filter_chain and "paletteuse" in filter_chain
    assert "dither=sierra2_4a" in filter_chain, (
        "dither defaults to on, and on is the report's sierra2_4a"
    )
    assert "fps=" in filter_chain
    assert argv[argv.index("-loop") + 1] == "0"
    assert "-frames:v" not in argv

    # The pump's in-file tick arrives mapped onto the batch fraction, and
    # the file boundary closes it at (1, 1).
    currents = [current for current, _ in seen]
    assert currents and all(
        later >= earlier for earlier, later in zip(currents, currents[1:])
    ), f"progress went backwards: {currents}"
    assert any(isinstance(current, float) for current in currents)
    assert seen[-1] == (1, 1)

    # The dither option reaches the chain instead of the hardcoded default:
    # off is spelled "none", through the same on/off rule
    # _dither_option applies on Pillow's still-GIF path.
    second = PillowImageConverter().convert(
        input_paths=[str(clip)],
        output_dir=str(outdir),
        target_format="gif",
        options={"dither": False},
        progress_cb=lambda current, total: None,
        cancel_event=Event(),
    )
    assert not second.errors, second.errors
    second_argv = argv_file.read_text(encoding="utf-8").splitlines()
    second_chain = second_argv[second_argv.index("-vf") + 1]
    assert "dither=none" in second_chain, second_chain
    assert "dither=sierra2_4a" not in second_chain


def test_image_converter_advertises_gif_to_the_video_ring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The donut's ring membership is declared by the converter that writes
    # the format - GIF is written here from clips as well as from stills, so
    # it belongs to the video ring too. Gated exactly like everything video.
    monkeypatch.setattr(image_converter_module, "video_available", lambda: True)
    assert PillowImageConverter().also_video_outputs == ("gif",)

    monkeypatch.setattr(image_converter_module, "video_available", lambda: False)
    assert PillowImageConverter().also_video_outputs == ()

    assert FFmpegVideoConverter().also_video_outputs == ()
