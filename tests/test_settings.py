"""The output folder must survive a restart.

Issue #35: the path only lived in the page's localStorage, which the embedded
WebView treats as a file:// cache - clearing the profile, switching backend or
running private lost it. The authoritative copy is now a small JSON file in the
per-user data directory, and this suite pins the file's location, its tolerant
load, its atomic write and the "missing folder is reported, not erased"
behaviour.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import flux.window as window_module
from flux.window import FluxAPI


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the settings file at a temp dir and hand back its path."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    return tmp_path / "Flux" / "settings.json"


def test_settings_path_is_per_user(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    assert FluxAPI._settings_path() == tmp_path / "Flux" / "settings.json"

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    assert FluxAPI._settings_path() == tmp_path / "config" / "Flux" / "settings.json"


def test_a_fresh_install_has_no_output_folder(settings: Path) -> None:
    assert FluxAPI().getSettings() == {"outputDir": "", "outputDirExists": False}


def test_set_output_dir_round_trips(settings: Path, tmp_path: Path) -> None:
    folder = tmp_path / "converted"
    folder.mkdir()
    api = FluxAPI()

    assert api.setOutputDir(str(folder)) == {"ok": True, "outputDir": str(folder)}

    # What a later launch (or a rebuilt API) reads back.
    assert settings.is_file()
    assert json.loads(settings.read_text(encoding="utf-8")) == {"outputDir": str(folder)}
    assert api.getSettings() == {"outputDir": str(folder), "outputDirExists": True}


def test_set_output_dir_accepts_the_bridge_dict_form(
    settings: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "out"
    folder.mkdir()
    FluxAPI().setOutputDir({"path": str(folder)})
    assert FluxAPI().getSettings()["outputDir"] == str(folder)


def test_clearing_removes_the_key(settings: Path, tmp_path: Path) -> None:
    folder = tmp_path / "out"
    folder.mkdir()
    api = FluxAPI()
    api.setOutputDir(str(folder))

    api.setOutputDir("")

    assert api.getSettings()["outputDir"] == ""
    assert json.loads(settings.read_text(encoding="utf-8")) == {}


def test_a_missing_folder_is_reported_not_erased(
    settings: Path, tmp_path: Path
) -> None:
    # The settings screen must be able to say "this folder is gone" - it needs
    # the stored path to do that, so getSettings keeps returning it.
    folder = tmp_path / "gone"
    folder.mkdir()
    api = FluxAPI()
    api.setOutputDir(str(folder))

    folder.rmdir()

    assert api.getSettings() == {"outputDir": str(folder), "outputDirExists": False}


def test_a_nonexistent_folder_is_refused(settings: Path, tmp_path: Path) -> None:
    result = FluxAPI().setOutputDir(str(tmp_path / "nope"))
    assert result.get("code") == "VALIDATION_ERROR"
    assert not settings.exists()


def test_a_corrupt_settings_file_reads_as_empty(settings: Path) -> None:
    # A truncated JSON file must not stop the app; forgetting one folder is
    # the lesser bug.
    settings.parent.mkdir(parents=True)
    settings.write_text("{ not json", encoding="utf-8")
    assert FluxAPI().getSettings() == {"outputDir": "", "outputDirExists": False}


def test_writes_are_atomic(settings: Path, tmp_path: Path) -> None:
    # Written through a sibling temp file so a crash cannot leave a half
    # written file that then reads as corrupt.
    folder = tmp_path / "out"
    folder.mkdir()
    FluxAPI().setOutputDir(str(folder))

    assert not settings.with_name(settings.name + ".tmp").exists()
    assert json.loads(settings.read_text(encoding="utf-8")) == {"outputDir": str(folder)}
