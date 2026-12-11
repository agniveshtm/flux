"""The probe cache must notice a replaced binary by itself."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import flux.services.ffmpeg as ffmpeg_module
from flux.services.ffmpeg import probe_encoders, probe_muxers


def _write_stub(directory: Path, encoders: str, muxers: str) -> Path:
    """A stand-in ffmpeg whose answers are baked into the file itself.

    The content carries the probe output, so the file's *size* and mtime change
    when the answers do - which is exactly what the cache key watches. One file
    replaced in place is the case the key exists for; a new path is the easy
    one.
    """
    script = directory / "ffmpeg_stub.py"
    script.write_text(
        "import sys\n"
        f"ENCODERS = {encoders!r}\n"
        f"MUXERS = {muxers!r}\n"
        "if '-encoders' in sys.argv:\n"
        "    sys.stdout.write(ENCODERS)\n"
        "elif '-muxers' in sys.argv:\n"
        "    sys.stdout.write(MUXERS)\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        launcher = directory / "ffmpeg.cmd"
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8"
        )
    else:
        launcher = directory / "ffmpeg"
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8"
        )
        launcher.chmod(0o755)
    return launcher


@pytest.fixture(autouse=True)
def _fresh_cache():
    ffmpeg_module.reset_probe_cache()
    yield
    ffmpeg_module.reset_probe_cache()


def test_a_replaced_binary_is_reprobed_without_a_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Swapping the sidecar must invalidate the cache on its own.

    This is the whole point of keying the cache by binary identity: replacing
    ``vendor/ffmpeg.exe`` (or repointing ``FLUX_FFMPEG``) used to leave the app
    answering from the old build until restart, and left tests reaching for
    ``reset_probe_cache()`` before every probe. Nothing here resets the cache.
    """
    first = _write_stub(tmp_path, " V....D libx264   x264\n", "  E  mp4   MP4\n")
    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: first)

    assert probe_encoders() == frozenset({"libx264"})
    assert probe_muxers() == frozenset({"mp4"})

    # Replace the binary *at the same path*, with different answers and a
    # different size. Dropping the trust window to zero is how "a second has
    # passed" is expressed without sleeping: the key is then recomputed on the
    # next call, exactly as it would be after the window expired.
    monkeypatch.setattr(ffmpeg_module, "_KEY_TRUST_SECONDS", 0.0)
    _write_stub(tmp_path, " V....D libx265   x265\n V....D libsvtav1  svt\n", "  E  mkv   MKV\n")

    assert probe_encoders() == frozenset({"libx265", "libsvtav1"}), (
        "the cache answered from the replaced binary's predecessor"
    )
    assert probe_muxers() == frozenset({"mkv"})


def test_a_different_path_is_reprobed_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new FLUX_FFMPEG or a test stand-in must not inherit another build's cache.

    The path is compared before the trust window is consulted, so this holds
    even within the same second - which is the case every test that points the
    probes at its own tmp directory hits.
    """
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()

    monkeypatch.setattr(
        ffmpeg_module, "locate_ffmpeg", lambda: _write_stub(one, " V....D a   a\n", "  E  x   x\n")
    )
    assert probe_encoders() == frozenset({"a"})

    monkeypatch.setattr(
        ffmpeg_module, "locate_ffmpeg",
        lambda: _write_stub(two, " V....D b   b\n", "  E  y   y\n"),
    )
    assert probe_encoders() == frozenset({"b"})
    assert probe_muxers() == frozenset({"y"})


def test_a_missing_binary_is_cached_and_clears_when_one_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No binary is an answer too - cached, and dropped once one shows up."""
    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: None)
    assert probe_encoders() == frozenset()
    assert probe_muxers() == frozenset()

    stub = _write_stub(tmp_path, " V....D libx264   x\n", "  E  mp4   x\n")
    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: stub)
    assert probe_encoders() == frozenset({"libx264"})
