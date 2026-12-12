"""Shared fixtures for the ffmpeg-backed converter tests.

Two things were duplicated across test_video_converter.py and
test_audio_converter.py before this file existed: the stand-in ffmpeg's source
string, and the launcher that runs it (a `.cmd` on Windows, a `#!/bin/sh` script
elsewhere). Both files wrote it out inline, four times each, which made every
gating test start with twelve lines of platform plumbing before it said anything
about encoders.

Keeping one copy here matters for a second reason: the launcher is the only
place the fake's *invocation* is described, so a change to how a stand-in
binary is started is one edit rather than eight that agree by luck.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

# Stand-in for the shipped sidecar: same CLI surface, no codecs. It answers the
# two probes and the encode call, and it writes whatever it was given as its
# final argument so a caller can prove a file came out.
#
# The exact source used by the video tests lives in that module (it has a
# progress/cancel mode table); this is the smaller one the audio and capability
# tests need, promoted here so both can share the launcher that runs it.
FAKE_FFMPEG_STUB = '''\
"""Stand-in ffmpeg: same CLI surface, no codecs."""
import os
import sys
import time

args = sys.argv[1:]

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

if os.environ.get("FAKE_FFMPEG_MODE") == "fail":
    print("[mp3 @ 0x007f] Error while opening encoder", file=sys.stderr, flush=True)
    print(output + ": Invalid argument", file=sys.stderr, flush=True)
    sys.exit(1)

print("Duration: 00:00:02.00, start: 0.000000, bitrate: 128 kb/s",
      file=sys.stderr, flush=True)
time.sleep(0.2)
sys.stdout.write("out_time=00:00:01.00\\n")
sys.stdout.flush()

with open(output, "wb") as dst:
    dst.write(b"fake audio bytes")
sys.exit(0)
'''


def make_launcher(directory: Path, script_source: str) -> Path:
    """Write a fake ffmpeg script plus the launcher that runs it.

    Popen runs a `.cmd` through cmd.exe on Windows, which forwards %* verbatim;
    elsewhere a shebang'd shell script does the same with "$@". The launcher is
    what gets pointed at - not the .py - so the converter's argv and exit codes
    travel exactly as they would to the real binary.
    """
    script = directory / "fake_ffmpeg.py"
    script.write_text(script_source, encoding="utf-8")

    if sys.platform == "win32":
        launcher = directory / "ffmpeg.cmd"
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n',
            encoding="utf-8",
        )
    else:
        launcher = directory / "ffmpeg"
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
            encoding="utf-8",
        )
        launcher.chmod(0o755)
    return launcher


@pytest.fixture
def ffmpeg_launcher(tmp_path: Path):
    """Factory: `ffmpeg_launcher(source)` -> a launcher path in this test's tmp.

    A factory rather than a fixture that always writes the same script, because
    the video tests need their larger fake (progress ticking, cancel modes) and
    the audio ones do not.
    """

    def build(source: str = FAKE_FFMPEG_STUB, name: str = "fake") -> Path:
        directory = tmp_path / name
        directory.mkdir(exist_ok=True)
        return make_launcher(directory, source)

    return build
