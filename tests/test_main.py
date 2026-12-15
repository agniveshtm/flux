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

def test_the_launched_app_carries_every_registered_converter(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real window must use the same registry the rest of the app builds.

    This is the bug this test exists for: `main.create_window()` used to build
    its own `ConverterRegistry` with the image and ffmpeg converters, while new
    families were registered in `FluxAPI._default_registry()`. Every test kept
    passing because the tests construct `FluxAPI()`, and the shipped app quietly
    offered none of the new formats - dropping a .md produced "Unsupported input
    format: md" in the real window and nowhere else.
    """
    from flux import main as flux_main
    from flux.window import FluxAPI

    captured: dict[str, object] = {}

    def fake_create_window(*args: object, **kwargs: object) -> None:
        # Returning None skips attach_window, so no GUI thread is started.
        captured.update(kwargs)
        return None

    monkeypatch.setattr(flux_main.webview, "create_window", fake_create_window)
    flux_main.create_window()

    api = captured["js_api"]
    assert isinstance(api, FluxAPI)

    default = FluxAPI().registry
    assert api.registry.supported_input_formats == default.supported_input_formats
    assert api.registry.supported_output_formats == default.supported_output_formats

    # And the document family really is in there when the libraries are - the
    # symptom the divergence produced was an empty matrix for `.md`/`.pdf`.
    if markdown_available():
        assert "md" in api.registry.supported_input_formats
        assert "html" in api.registry.supported_output_formats
    if pdf_available():
        assert "pdf" in api.registry.supported_input_formats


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
