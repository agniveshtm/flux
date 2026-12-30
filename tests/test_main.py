"""The bundled resources must resolve where flux.spec actually puts them.

The v0.1.0 release built fine but its window opened on WebView2's
ERR_FILE_NOT_FOUND page: the entry script resolved the frontend with
Path(__file__).parent, which inside a one-file build is the archive root
(<_MEIPASS>/main.py) rather than the package directory the data files are
bundled under (<_MEIPASS>/flux/...). _bundled_path is the single resolver;
these tests pin its source-tree branch, its frozen branch, and the
flux.spec destination the frozen branch depends on.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from flux.main import _bundled_path
from flux.services.documents import markdown_available, pdf_available

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_frontend_index_resolves_in_source_tree() -> None:
    assert _bundled_path("frontend", "index.html").is_file()


def test_window_icon_resolves_in_source_tree() -> None:
    assert _bundled_path("assets", "favicon.ico").is_file()


def test_frozen_build_resolves_under_meipass_flux(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # In the one-file build the entry script's __file__ sits at the archive
    # root, so resolution must be anchored at <_MEIPASS>/flux - the directory
    # flux.spec bundles the data files into - not at Path(__file__).parent.
    bundled = tmp_path / "flux" / "frontend"
    bundled.mkdir(parents=True)
    (bundled / "index.html").write_text("<html></html>", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    resolved = _bundled_path("frontend", "index.html")
    assert resolved == bundled / "index.html"
    assert resolved.is_file()


def test_spec_bundles_data_where_frozen_resolver_looks() -> None:
    # The frozen branch of _bundled_path hardcodes the "flux/" destination;
    # if flux.spec ever moves the data files, this test fails before a
    # release can ship a window that only shows ERR_FILE_NOT_FOUND again.
    spec = (REPO_ROOT / "flux.spec").read_text(encoding="utf-8")
    assert '("src/flux/frontend", "flux/frontend")' in spec
    assert '("src/flux/assets", "flux/assets")' in spec


class _RecordingWindow:
    """Just enough of pywebview's Window to record what the bridge received.

    ``expose`` keys each function by ``func.__name__`` (webview/window.py
    Window.expose), so the mapping built here is the one js_bridge_call later
    looks candidates up in.
    """

    def __init__(self) -> None:
        self.exposed: dict[str, Any] = {}

    def expose(self, *functions: Any) -> None:
        for function in functions:
            self.exposed[getattr(function, "__name__")] = function


def _launch_bridge(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, Any], _RecordingWindow]:
    """Run the real main.create_window() and report what it handed pywebview.

    Two surfaces are captured: the keyword arguments of webview.create_window
    (which is where a js_api object would be passed) and the functions the
    returned window was given through expose(). attach_window is stubbed out:
    it starts a GUI thread against a real window and nothing about the bridge
    handover depends on it.
    """
    from flux import main as flux_main
    from flux import window as flux_window

    captured: dict[str, Any] = {}
    stub = _RecordingWindow()

    def fake_create_window(*args: object, **kwargs: object) -> _RecordingWindow:
        captured.update(kwargs)
        return stub

    monkeypatch.setattr(flux_main.webview, "create_window", fake_create_window)
    monkeypatch.setattr(
        flux_window.FluxAPI, "attach_window", lambda self, window: None
    )
    flux_main.create_window()
    return captured, stub


def test_the_launched_app_carries_every_registered_converter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real window must use the same registry the rest of the app builds.

    This is the bug this test exists for: `main.create_window()` used to build
    its own `ConverterRegistry` with the image and ffmpeg converters, while new
    families were registered in `FluxAPI._default_registry()`. Every test kept
    passing because the tests construct `FluxAPI()`, and the shipped app quietly
    offered none of the new formats - dropping a .md produced "Unsupported input
    format: md" in the real window and nowhere else.

    The contract changed with issue #75: FluxAPI is no longer handed to
    pywebview as js_api (every one of its attributes was callable from page
    script through util.py's getattr fallback), so what the page can ask for is
    read back from the exposed getSupportedFormats instead of off a captured
    js_api object - the same registry answers either way.
    """
    from flux.window import FluxAPI

    captured, window = _launch_bridge(monkeypatch)

    assert captured.get("js_api") is None, (
        "the FluxAPI object is reachable from page script again; expose the "
        "public bridge methods instead of passing js_api"
    )
    assert "getSupportedFormats" in window.exposed, sorted(window.exposed)
    formats = window.exposed["getSupportedFormats"]()

    default = FluxAPI().registry
    assert formats["input"] == default.supported_input_formats
    assert formats["output"] == default.supported_output_formats
    # The whole matrix, not just the format lists: the frontend renders
    # targets/rings/kinds from this same answer.
    assert formats["targets"] == default.supported_targets_by_input
    assert formats["kinds"] == default.supported_output_kinds
    assert formats["rings"] == default.supported_output_rings

    # And the document family really is in there when the libraries are - the
    # symptom the divergence produced was an empty matrix for `.md`/`.pdf`.
    if markdown_available():
        assert "md" in formats["input"]
        assert "html" in formats["output"]
    if pdf_available():
        assert "pdf" in formats["input"]


def test_the_bridge_exposes_only_the_public_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exactly the allowlisted public methods, and nothing else (issue #75).

    pywebview only *lists* non-underscore functions for the page, but
    js_bridge_call falls back to getattr() on the js_api object for any name the
    page sends - underscored or not. Passing no js_api and registering an
    explicit allowlist with expose() means an unlisted name resolves to nothing;
    this pins that the exposed set is the allowlist, that the allowlist has no
    private name in it, and that every entry really is a public callable.
    """
    from flux.window import FluxAPI

    captured, window = _launch_bridge(monkeypatch)

    assert captured.get("js_api") is None
    assert set(window.exposed) == set(FluxAPI.BRIDGE_METHODS)
    assert not [name for name in window.exposed if name.startswith("_")], sorted(
        window.exposed
    )

    api = FluxAPI()
    for name in FluxAPI.BRIDGE_METHODS:
        assert not name.startswith("_"), name
        # A typo in the allowlist would otherwise only surface as a missing
        # function inside the page.
        assert callable(getattr(api, name, None)), f"{name} is not a FluxAPI method"
    # Every exposed entry keeps the name pywebview will file it under.
    for name, function in window.exposed.items():
        assert getattr(function, "__name__", None) == name, name


def test_the_allowlist_covers_every_remote_method_the_page_calls() -> None:
    """The allowlist is derived from the page, so a new callApi cannot be forgotten.

    The bundled frontend is the only script that talks to the bridge, and
    useFlux.js names every function it calls in a callApi('name', ...) string.
    If a name there is missing from BRIDGE_METHODS, that button silently fails
    in the packaged app - the same shape of bug as main.py keeping its own
    converter list.
    """
    import re

    from flux.window import FluxAPI

    source = (
        REPO_ROOT / "src" / "flux" / "frontend" / "composables" / "useFlux.js"
    ).read_text(encoding="utf-8")
    called = set(re.findall(r"callApi\(\s*'([A-Za-z0-9_]+)'", source))

    # A pattern that stopped matching would make the comparison below vacuous.
    assert "convert" in called and "getFilePreview" in called, called
    missing = called - set(FluxAPI.BRIDGE_METHODS)
    assert not missing, (
        f"the page calls {sorted(missing)}, which the bridge allowlist does not "
        "expose; add them to FluxAPI.BRIDGE_METHODS"
    )


def test_the_bridge_cannot_resolve_a_private_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unlisted name must resolve to nothing inside pywebview's own resolver.

    This drives the real js_bridge_call against the exact objects the launched
    app gives pywebview (`window._functions` from expose(), `window._js_api`
    from create_window) instead of trusting the wiring: with the old
    js_api=api handover, `_video_preview` resolves to a bound method here and
    would run ffmpeg on a page-chosen path.
    """
    import threading

    from webview.util import js_bridge_call

    from flux import window as flux_window

    called = threading.Event()

    def spy(*args: object, **kwargs: object) -> dict[str, str]:
        called.set()
        return {"dataUrl": "data:image/jpeg;base64,spy"}

    monkeypatch.setattr(flux_window.FluxAPI, "_video_preview", spy)
    captured, recording = _launch_bridge(monkeypatch)

    class _BridgeWindow:
        """The two attributes js_bridge_call resolves a function name from."""

        def __init__(self, functions: dict[str, Any], js_api: Any) -> None:
            self._functions = functions
            self._js_api = js_api

        def evaluate_js(self, script: str) -> None:
            pass

    bridge = _BridgeWindow(dict(recording.exposed), captured.get("js_api"))

    for name in ("_video_preview", "_write_settings", "_window.destroy"):
        js_bridge_call(bridge, name, ["C:/any/path.mp4", 64], "value-1")

    assert not called.wait(0.5), (
        "a private method was reachable through pywebview's bridge resolver"
    )


def test_main_does_not_build_its_own_registry() -> None:
    """One place builds the registry, so a new family cannot be forgotten.

    A behavioural test above proves today's list matches; this one stops the
    second list from coming back, which is the shape of the original bug.
    """
    source = (REPO_ROOT / "src" / "flux" / "main.py").read_text(encoding="utf-8")
    assert "ConverterRegistry()" not in source, (
        "main.py builds its own registry again; register the converter in "
        "FluxAPI._default_registry() so the app and the tests see the same list"
    )
