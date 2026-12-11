"""The probe cache must notice a replaced binary by itself."""

from __future__ import annotations

import hashlib
import itertools
import os
import sys
from pathlib import Path

import pytest

import flux.services.ffmpeg as ffmpeg_module
from flux.services.ffmpeg import probe_encoders, probe_muxers

# Each stub written in this module gets a distinct mtime; see _write_stub.
_STUB_WRITES = itertools.count(1)


def _write_stub(directory: Path, encoders: str, muxers: str) -> Path:
    """A stand-in ffmpeg whose answers are baked into the file itself.

    The cache keys the *launcher*, and the launcher only embeds the stub's
    path - so rewriting the stub in place would leave the launcher byte- and
    size-identical, and on a coarse-timestamp filesystem the key would not
    change at all. Naming the stub after its content makes the launcher's own
    text (and size) change with the answers, which is the property the test
    needs to be deterministic rather than timing-dependent.
    """
    payload = (
        "import sys\n"
        f"ENCODERS = {encoders!r}\n"
        f"MUXERS = {muxers!r}\n"
        "if '-encoders' in sys.argv:\n"
        "    sys.stdout.write(ENCODERS)\n"
        "elif '-muxers' in sys.argv:\n"
        "    sys.stdout.write(MUXERS)\n"
    )
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]
    script = directory / f"ffmpeg_stub_{digest}.py"
    script.write_text(payload, encoding="utf-8")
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

    # The key watches (path, mtime, size), and two rewrites in the same second
    # can leave all three identical - a coarse-timestamp filesystem (a Windows
    # drive mounted into WSL, FAT) reports the same mtime, and the stub's hashed
    # name is the same length every time, so the launcher's size does not move
    # either. Stamping a distinct mtime makes the test exercise the
    # invalidation rather than the filesystem's clock resolution.
    stamp = 1_600_000_000 + next(_STUB_WRITES)
    os.utime(launcher, (stamp, stamp))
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

    # Replace the binary *at the same path*, with different answers. The stub's
    # content-derived name means the launcher's text and size change with it,
    # so the key changes even on a coarse-timestamp filesystem - no sleeping,
    # and no reliance on mtime resolution.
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


def test_a_changed_flux_ffmpeg_is_seen_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repointing FLUX_FFMPEG must not wait for the resolver's trust window.

    The resolver is memoised for speed, and the override value is part of that
    memo's identity for exactly this reason: without it, changing the variable
    would answer from the previous binary for up to a second, so the capability
    matrix would describe one build while conversions ran another.
    """
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    first = _write_stub(first_dir, " V....D from_first   x\n", "  E  mp4   x\n")
    second = _write_stub(second_dir, " V....D from_second   x\n", "  E  mkv   x\n")

    # A resolver that behaves like the real one: the variable decides the path,
    # and the function object itself never changes.
    def resolver():
        return {"first": first, "second": second}.get(
            os.environ.get("FLUX_FFMPEG", "")
        )

    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", resolver)
    monkeypatch.setenv("FLUX_FFMPEG", "first")
    assert probe_encoders() == frozenset({"from_first"})

    monkeypatch.setenv("FLUX_FFMPEG", "second")
    assert probe_encoders() == frozenset({"from_second"}), (
        "the memo answered from the old FLUX_FFMPEG target"
    )
    assert probe_muxers() == frozenset({"mkv"})


def test_an_explicit_probe_leaves_the_resolver_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Probing a path of your own must not become "what locate_ffmpeg says".

    The app probes with no argument and expects its own sidecar. A caller that
    passes a path - a test, a one-off check - must not leave that path behind as
    the resolved binary, or the next no-argument probe answers from a binary the
    app never chose.
    """
    app_dir = tmp_path / "app"
    other_dir = tmp_path / "other"
    app_dir.mkdir()
    other_dir.mkdir()
    app_binary = _write_stub(app_dir, " V....D app_encoder   x\n", "  E  mp4   x\n")
    other_binary = _write_stub(other_dir, " V....D other_encoder   x\n", "  E  mkv   x\n")

    monkeypatch.setattr(ffmpeg_module, "locate_ffmpeg", lambda: app_binary)

    assert probe_encoders(other_binary) == frozenset({"other_encoder"})
    assert probe_encoders() == frozenset({"app_encoder"}), (
        "the no-argument probe reused the caller's explicit path"
    )
    assert probe_muxers() == frozenset({"mp4"})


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
