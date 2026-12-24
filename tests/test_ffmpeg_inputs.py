"""Every ffmpeg input the converters build is confined to the local filesystem.

A media file is not trusted to describe only itself. ffmpeg chooses a demuxer
by probing *content*, not by the extension Flux validated, so a file named
clip.mp4 whose bytes start with ``#EXTM3U`` is opened by the HLS demuxer - which
then fetches the segment URLs the playlist names. Nothing in Flux's own code
looks at the bytes, so the confinement has to come from the command line:
``-protocol_whitelist file`` *before* ``-i``, which leaves a URL named inside an
input able to resolve on the local filesystem and nowhere else.

Each builder is exercised end to end, against the real argv a process receives
(the stand-in ffmpeg records it), because asserting on a shared constant would
pass even if a builder dropped it from its command line.
"""

from __future__ import annotations

import ast
from pathlib import Path
from threading import Event

import pytest

import flux.services.audio_converter as audio_converter
import flux.services.ffmpeg as ffmpeg_module
import flux.services.image_converter as image_converter
import flux.services.video_converter as video_converter
import flux.window as window_module
from flux.services.audio_converter import FFmpegAudioConverter
from flux.services.ffmpeg import AUDIO_OUTPUT_FORMATS, VIDEO_OUTPUT_FORMATS
from flux.services.image_converter import PillowImageConverter
from flux.services.video_converter import FFmpegVideoConverter

# Both converters' capability sets, so every target either of them offers is
# available here and no branch of a command builder goes unexercised.
_FAKE_ENCODERS = (
    "Encoders:\n"
    " V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC\n"
    " V....D libvpx-vp9           Google VP9\n"
    " A....D aac                  AAC (Advanced Audio Coding)\n"
    " A....D libopus              libopus Opus\n"
    " A....D libmp3lame           libmp3lame MP3\n"
    " A....D pcm_s16le            PCM signed 16-bit little-endian\n"
    " A....D pcm_s16be            PCM signed 16-bit big-endian\n"
)

_FAKE_MUXERS = (
    "Formats:\n"
    "  E  avi              AVI (Audio Video Interleaved)\n"
    "  E  matroska         Matroska\n"
    "  E  mov              QuickTime / MOV\n"
    "  E  mp4              MP4 (MPEG-4 Part 14)\n"
    "  E  webm             WebM\n"
    "  E  mp3              MP3 (MPEG audio layer 3)\n"
    "  E  wav              WAV / WAVE (Waveform Audio)\n"
    "  E  aiff             Audio IFF\n"
    "  E  opus             Ogg Opus\n"
)


@pytest.fixture(autouse=True)
def _fresh_probe_cache():
    """No test may inherit -encoders state cached by another one."""
    ffmpeg_module.reset_probe_cache()
    yield
    ffmpeg_module.reset_probe_cache()


@pytest.fixture
def argv_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ffmpeg_launcher
) -> Path:
    """Point every converter and the probe at the stand-in, recording its argv."""
    launcher = ffmpeg_launcher()
    recording = tmp_path / "argv.txt"
    monkeypatch.setenv("FAKE_ARGV_FILE", str(recording))
    monkeypatch.setenv("FAKE_ENCODERS", _FAKE_ENCODERS)
    monkeypatch.setenv("FAKE_MUXERS", _FAKE_MUXERS)
    monkeypatch.setattr(audio_converter, "locate_ffmpeg", lambda: launcher)
    monkeypatch.setattr(video_converter, "locate_ffmpeg", lambda: launcher)
    monkeypatch.setattr(image_converter, "locate_ffmpeg", lambda: launcher)
    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: launcher)
    ffmpeg_module.reset_probe_cache()
    return recording


def _make_clip(directory: Path) -> Path:
    clip = directory / "clip.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypisom fake input, the fake never reads it")
    return clip


def _argv_of(recording: Path) -> list[str]:
    return recording.read_text(encoding="utf-8").splitlines()


def _assert_input_is_local(argv: list[str], source: Path) -> None:
    """The whitelist has to be in force for the input being opened.

    It is an input option, so it only applies to the -i that follows it: after
    that -i, or absent, ffmpeg is free to let whatever the file contains name a
    URL.
    """
    index = argv.index("-i")
    assert "-protocol_whitelist" in argv[:index], (
        f"no protocol whitelist before -i in {argv}"
    )
    assert argv[argv.index("-protocol_whitelist") + 1] == "file", argv
    assert argv[index + 1] == str(source), argv


@pytest.mark.parametrize("target", AUDIO_OUTPUT_FORMATS)
def test_audio_extraction_pins_its_input_to_local_files(
    argv_file: Path, tmp_path: Path, target: str
) -> None:
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = FFmpegAudioConverter().convert(
        input_paths=[str(clip)],
        output_dir=str(outdir),
        target_format=target,
        options={},
        progress_cb=lambda current, total: None,
        cancel_event=Event(),
    )

    assert not result.errors, result.errors
    _assert_input_is_local(_argv_of(argv_file), clip)


@pytest.mark.parametrize("target", VIDEO_OUTPUT_FORMATS)
def test_video_conversion_pins_its_input_to_local_files(
    argv_file: Path, tmp_path: Path, target: str
) -> None:
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = FFmpegVideoConverter().convert(
        input_paths=[str(clip)],
        output_dir=str(outdir),
        target_format=target,
        options={},
        progress_cb=lambda current, total: None,
        cancel_event=Event(),
    )

    assert not result.errors, result.errors
    _assert_input_is_local(_argv_of(argv_file), clip)


def test_frame_extraction_pins_its_input_to_local_files(
    argv_file: Path, tmp_path: Path
) -> None:
    # The video -> still path is its own subprocess.run call, not the shared
    # pump, so it needs its own check.
    clip = _make_clip(tmp_path)

    frame = PillowImageConverter._extract_video_frame(clip)
    try:
        _assert_input_is_local(_argv_of(argv_file), clip)
    finally:
        frame.unlink(missing_ok=True)


def test_video_to_gif_pins_its_input_to_local_files(
    argv_file: Path, tmp_path: Path
) -> None:
    clip = _make_clip(tmp_path)
    outdir = tmp_path / "out"
    outdir.mkdir()

    result = PillowImageConverter().convert(
        input_paths=[str(clip)],
        output_dir=str(outdir),
        target_format="gif",
        options={},
        progress_cb=lambda current, total: None,
        cancel_event=Event(),
    )

    assert not result.errors, result.errors
    _assert_input_is_local(_argv_of(argv_file), clip)


def _whitelists_input(node: ast.List) -> bool:
    """Whether one command-list literal carries the input whitelist."""
    for element in node.elts:
        if isinstance(element, ast.Constant) and element.value == "-protocol_whitelist":
            return True
        if isinstance(element, ast.Starred):
            target = element.value
            name = (
                target.id
                if isinstance(target, ast.Name)
                else target.attr
                if isinstance(target, ast.Attribute)
                else ""
            )
            if name == "INPUT_PROTOCOL_ARGS":
                return True
    return False


def test_no_converter_builds_an_ffmpeg_input_without_the_whitelist() -> None:
    """A fifth input cannot be added without the whitelist, exercised or not.

    The tests above cover the command lines that exist today. This one reads the
    converters' own source for list literals that name an input ("-i") and
    requires each to carry the whitelist as well - so a new input site fails
    here even if nobody remembers to extend the cases above. window.py is
    scanned too: its video preview builds a fifth -i and takes the same pair
    from INPUT_PROTOCOL_ARGS as the converters.
    """
    offenders: list[str] = []
    for module in (
        ffmpeg_module,
        audio_converter,
        video_converter,
        image_converter,
        window_module,
    ):
        source_path = Path(module.__file__)
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.List):
                continue
            names_input = any(
                isinstance(element, ast.Constant) and element.value == "-i"
                for element in node.elts
            )
            if names_input and not _whitelists_input(node):
                offenders.append(f"{source_path.name}:{node.lineno}")

    assert not offenders, (
        "ffmpeg input built without -protocol_whitelist file: " + ", ".join(offenders)
    )
