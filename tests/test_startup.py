"""Startup must keep the page's localStorage between launches.

The settings screen's output folder, the theme choice and the acknowledged
release all live in localStorage. WebView2 only keeps that data when it is
given a non-private profile, and pywebview defaults to private mode - so every
launch used a fresh temporary profile and the "remembered" folder was gone by
the next one. These tests pin the profile location and the start() options
that make it stick.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import flux.main as main_module
from flux.main import _webview_start_options, _webview_storage_dir


def test_storage_dir_is_per_user_and_app_specific(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Windows convention: LOCALAPPDATA, then APPDATA. The directory is
    # app-specific so Flux never shares a WebView2 profile with pywebview's
    # default, which any other pywebview app on the machine could also use.
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    assert _webview_storage_dir() == tmp_path / "Flux" / "webview"

    monkeypatch.delenv("LOCALAPPDATA")
    assert _webview_storage_dir() == tmp_path / "roaming" / "Flux" / "webview"


def test_storage_dir_follows_xdg_off_windows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert _webview_storage_dir() == tmp_path / "Flux" / "webview"


def test_start_options_turn_private_mode_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The bug being pinned: webview.start() defaults to private_mode=True, so
    # WebView2 used a temporary profile and localStorage was wiped on every
    # launch - which is why the settings screen showed no folder after reopen.
    profile = tmp_path / "profile"
    monkeypatch.setattr(main_module, "_webview_storage_dir", lambda: profile)

    options = _webview_start_options()

    assert options["private_mode"] is False
    assert options.get("storage_path") == str(profile)
    assert profile.is_dir(), "the profile directory should be created up front"


def test_start_options_survive_an_unusable_storage_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # An unwritable location must not crash startup, and must not silently
    # fall back to private mode: dropping storage_path lets pywebview use its
    # own default profile while persistence still works.
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setattr(main_module, "_webview_storage_dir", lambda: blocker)

    options = _webview_start_options()

    assert options == {"private_mode": False}


def test_main_starts_webview_with_persistent_storage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started: dict[str, object] = {}
    monkeypatch.setattr(main_module, "create_window", lambda: None)
    monkeypatch.setattr(
        main_module.webview, "start", lambda **kwargs: started.update(kwargs)
    )
    monkeypatch.setattr(main_module, "_webview_storage_dir", lambda: tmp_path / "p")

    main_module.main()

    assert started["private_mode"] is False
    assert started["storage_path"] == str(tmp_path / "p")
