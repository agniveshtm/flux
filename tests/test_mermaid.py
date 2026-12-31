"""The Mermaid renderer: vendored bundle, sanitising and the hidden window.

The real render needs a live WebView2 loop, which CI cannot start, so the
window is faked the same way `tests/test_pdf_print.py` fakes it: what is pinned
here is the page built for the window, the result parsing, the fallback for
every failure mode, the sanitizer that turns Mermaid's SVG into safe inline
markup, and the pinned bundle the frozen app ships.
"""

from __future__ import annotations

import hashlib
import pathlib
import re
import sys
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

from flux.services import mermaid

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = REPO_ROOT / "src" / "flux" / "assets"
BUNDLE = ASSETS / "mermaid.min.js"
LICENSE = ASSETS / "LICENSE-mermaid.txt"
SPEC = REPO_ROOT / "flux.spec"

# The pinned Mermaid 13.0.0 bundle from the npm tarball
# (sha1 196c2ac3a29a977d7751e90b69e96e0421119088).
BUNDLE_SHA256 = "bf855332d909c8a5ec994c173e012110dea009ff1fc5d562cd736a76d4971bc5"
BUNDLE_SIZE = 2661855

_GOOD_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" id="raw">'
    '<g id="A"><rect width="10" height="10" fill="url(#grad)"/></g>'
    '<linearGradient id="grad"></linearGradient>'
    '<text aria-labelledby="A">ok</text>'
    "</svg>"
)


def test_the_vendored_mermaid_bundle_is_pinned() -> None:
    assert BUNDLE.is_file(), "src/flux/assets/mermaid.min.js is missing"
    assert BUNDLE.stat().st_size == BUNDLE_SIZE
    assert hashlib.sha256(BUNDLE.read_bytes()).hexdigest() == BUNDLE_SHA256
    assert mermaid.MERMAID_VERSION == "13.0.0"
    # The bundle is text, so git's EOL conversion would rewrite its 523 LF
    # line endings on a Windows checkout and change both the size and digest;
    # .gitattributes has to keep it byte-exact.
    attributes = (REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.min.js binary" in attributes, (
        "the vendored Mermaid bundle must be marked binary so Windows "
        "checkouts keep its pinned bytes"
    )
    license_text = LICENSE.read_text(encoding="utf-8")
    assert "MIT License" in license_text
    assert "Knut Sveidqvist" in license_text


def test_the_bundle_is_bundled_and_found_in_both_layouts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    assert '("src/flux/assets", "flux/assets")' in SPEC.read_text(encoding="utf-8")
    assert mermaid.mermaid_bundle_path() == BUNDLE.resolve()

    fake = tmp_path / "meipass" / "flux" / "services" / "mermaid.py"
    monkeypatch.setattr(mermaid, "__file__", str(fake))
    assert mermaid.mermaid_bundle_path() == (
        tmp_path / "meipass" / "flux" / "assets" / "mermaid.min.js"
    ).resolve()


def test_mermaid_availability_needs_windows_webview_and_the_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    bundle = tmp_path / "mermaid.min.js"
    monkeypatch.setattr(mermaid, "mermaid_bundle_path", lambda: bundle)
    monkeypatch.setattr(mermaid.sys, "platform", "win32")
    monkeypatch.setattr(mermaid, "find_spec", lambda name: object())

    assert mermaid.mermaid_available() is False, "a missing bundle must disable Mermaid"
    bundle.write_text("bundle", encoding="utf-8")
    assert mermaid.mermaid_available() is True

    monkeypatch.setattr(mermaid, "find_spec", lambda name: None)
    assert mermaid.mermaid_available() is False, "without webview there is no window"
    monkeypatch.setattr(mermaid, "find_spec", lambda name: object())
    monkeypatch.setattr(mermaid.sys, "platform", "linux")
    assert mermaid.mermaid_available() is False, "only Windows has WebView2"


def test_the_page_embeds_the_bundle_and_escapes_the_fence_sources() -> None:
    html = mermaid._page_html(
        ["flowchart LR\n    A --> B\n", "</script><script>alert(1)</script><!--"],
        pathlib.Path("/opt/flux/assets/mermaid.min.js"),
    )

    assert "mermaid.min.js" in html
    assert "securityLevel: 'strict'" in html
    assert "theme: 'default'" in html and "theme: 'dark'" in html
    assert '"flux-mermaid-1"' in html and '"flux-mermaid-2"' in html
    # A fence containing a closing script tag cannot end the script element.
    assert "</script><script>alert(1)" not in html
    assert "<\\/script>" in html
    assert "<\\!--" in html


def _editable_svg(diagram_id: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" id="{diagram_id}">'
        f'<g id="node"><text>{diagram_id}</text></g></svg>'
    )


def test_render_diagrams_collects_results_and_destroys_the_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(mermaid.tempfile, "mkdtemp", lambda prefix="": str(staging))
    monkeypatch.setattr(mermaid, "mermaid_available", lambda: True)

    state: dict[str, object] = {}

    class _Events:
        def __init__(self) -> None:
            self.handlers: list = []
            self.loaded = self

        def __iadd__(self, handler):
            self.handlers.append(handler)
            for callback in self.handlers:
                callback()
            return self

    class _Window:
        def __init__(self, url: str) -> None:
            self.url = url
            self.events = _Events()
            self.destroyed = False
            self.evaluations = 0

        def evaluate_js(self, script: str):
            self.evaluations += 1
            return {
                "done": True,
                "results": {
                    "flux-mermaid-1": {
                        "light": _editable_svg("one-light"),
                        "dark": _editable_svg("one-dark"),
                    },
                    "flux-mermaid-2": {"error": "Parse error on line 1"},
                },
            }

        def destroy(self) -> None:
            self.destroyed = True

    windows: list[_Window] = []

    def create_window(*args, **kwargs):
        window = _Window(kwargs["url"])
        windows.append(window)
        page = pathlib.Path(url2pathname(urlparse(kwargs["url"]).path))
        state["page_text"] = page.read_text(encoding="utf-8")
        return window

    fake = type(sys)("webview")
    fake.create_window = create_window
    monkeypatch.setitem(sys.modules, "webview", fake)

    results = mermaid.render_diagrams(["flowchart LR\n    A --> B\n", "not mermaid"])

    assert len(windows) == 1
    assert windows[0].destroyed, "the hidden window must be destroyed"
    assert not staging.exists(), "the temporary page must be cleaned up"
    assert '"flux-mermaid-1"' in str(state["page_text"])
    assert "securityLevel: 'strict'" in str(state["page_text"])
    assert results[0] == (_editable_svg("one-light"), _editable_svg("one-dark"))
    assert results[1] is None, "a diagram that failed to parse must fall back"


def test_render_diagrams_falls_back_when_the_window_cannot_open(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(mermaid.tempfile, "mkdtemp", lambda prefix="": str(staging))
    monkeypatch.setattr(mermaid, "mermaid_available", lambda: True)

    class _BrokenWebview:
        @staticmethod
        def create_window(*args, **kwargs):
            raise RuntimeError("no WebView2 runtime")

    monkeypatch.setitem(sys.modules, "webview", _BrokenWebview)

    assert mermaid.render_diagrams(["flowchart LR\n    A --> B\n"]) == [None]
    assert not staging.exists()


def test_render_diagrams_times_out_to_fallbacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(mermaid.tempfile, "mkdtemp", lambda prefix="": str(staging))
    monkeypatch.setattr(mermaid, "mermaid_available", lambda: True)
    monkeypatch.setattr(mermaid, "MERMAID_TIMEOUT_SECONDS", 0.1)

    class _Events:
        def __init__(self) -> None:
            self.loaded = self

        def __iadd__(self, handler):
            handler()
            return self

    class _StuckWindow:
        def __init__(self) -> None:
            self.events = _Events()
            self.destroyed = False

        def evaluate_js(self, script: str):
            return {"done": False}

        def destroy(self) -> None:
            self.destroyed = True

    window = _StuckWindow()

    class _StuckWebview:
        @staticmethod
        def create_window(*args, **kwargs):
            return window

    monkeypatch.setitem(sys.modules, "webview", _StuckWebview)

    assert mermaid.render_diagrams(["flowchart LR\n    A --> B\n"]) == [None]
    assert window.destroyed
    assert not staging.exists()


def test_render_diagrams_is_empty_and_cheap_for_no_codes() -> None:
    assert mermaid.render_diagrams([]) == []


def test_sanitize_svg_strips_executable_content_and_external_urls() -> None:
    hostile = (
        '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)">'
        "<script>alert(2)</script>"
        "<foreignObject><div>html</div></foreignObject>"
        '<a href="https://evil.example/x"><text>kept</text></a>'
        "</svg>"
    )

    out = mermaid.sanitize_svg(hostile, "flux-mermaid-1-light")

    assert out is not None
    lowered = out.lower()
    assert "script" not in lowered
    assert "onload" not in lowered
    assert "foreignobject" not in lowered
    assert "evil.example" not in out
    assert "kept" in out
    assert 'id="flux-mermaid-1-light"' in out


def test_sanitize_svg_rejects_unsafe_markup_and_non_svg() -> None:
    assert mermaid.sanitize_svg(None, "x") is None
    assert mermaid.sanitize_svg("not xml at all", "x") is None
    assert mermaid.sanitize_svg("<html><body>x</body></html>", "x") is None
    unsafe_style = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<rect style="fill:url(https://evil.example/p.svg)"/>'
        "</svg>"
    )
    assert mermaid.sanitize_svg(unsafe_style, "x") is None
    imported = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<rect style="@import url(https://evil.example/x.css)"/>'
        "</svg>"
    )
    assert mermaid.sanitize_svg(imported, "x") is None
    escaped_style = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<rect style="fill: \\75rl(https://evil.example/p.svg)"/>'
        "</svg>"
    )
    assert mermaid.sanitize_svg(escaped_style, "x") is None


def test_sanitize_svg_rejects_external_urls_in_style_elements() -> None:
    """A `<style>` element's text is CSS too - an @import there is a fetch."""
    for css in (
        "@import url(https://evil.example/x.css);",
        "rect { fill: url(https://evil.example/p.svg); }",
        "rect { background: url('https://evil.example/p.png'); }",
        "rect { behavior: expression(alert(1)); }",
        # CSS escape decoding turns \75rl( into url( and \40 into @.
        "rect { fill: \\75rl(https://evil.example/p.svg); }",
        "\\40 import url(https://evil.example/x.css);",
        # No url() wrapper, still a fetch.
        'rect { background-image: image-set("https://evil.example/x.png" 1x); }',
        "rect { background: url(//evil.example/x.png); }",
    ):
        hostile = (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            f"<style>{css}</style><rect/></svg>"
        )
        assert mermaid.sanitize_svg(hostile, "x") is None, css

    safe = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        "<style>.node { fill: #ffffff; }</style><rect/></svg>"
    )
    out = mermaid.sanitize_svg(safe, "x")
    assert out is not None and ".node { fill: #ffffff; }" in out


def test_sanitize_svg_keeps_colliding_namespaced_ids_unique() -> None:
    """`a:b` and `a-b` clean to the same base, so the second gets a suffix."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" id="root">'
        '<g id="a:b" fill="url(#a:b)"/>'
        '<g id="a-b" fill="url(#a-b)"/>'
        '<text aria-labelledby="a:b a-b">labels</text>'
        "</svg>"
    )
    out = mermaid.sanitize_svg(svg, "flux-mermaid-1-light")

    assert out is not None
    ids = set(re.findall(r'(?<![-\w])id="([^"]+)"', out))
    assert len(ids) == 3, f"namespaced ids collided: {ids}"
    assert 'id="flux-mermaid-1-light-a-b"' in out
    assert 'id="flux-mermaid-1-light-a-b-2"' in out
    assert 'fill="url(#flux-mermaid-1-light-a-b)"' in out
    assert 'fill="url(#flux-mermaid-1-light-a-b-2)"' in out
    assert 'aria-labelledby="flux-mermaid-1-light-a-b flux-mermaid-1-light-a-b-2"' in out


def test_sanitize_svg_namespaces_ids_and_rewrites_their_references() -> None:
    out = mermaid.sanitize_svg(_GOOD_SVG, "flux-mermaid-1-light")

    assert out is not None
    assert 'id="flux-mermaid-1-light"' in out
    assert 'id="flux-mermaid-1-light-A"' in out
    assert 'id="flux-mermaid-1-light-grad"' in out
    assert 'fill="url(#flux-mermaid-1-light-grad)"' in out
    assert 'aria-labelledby="flux-mermaid-1-light-A"' in out


def test_read_results_maps_every_fence_and_drops_errors() -> None:
    parsed = mermaid._read_results(
        {
            "flux-mermaid-1": {"light": "<svg/>", "dark": "<svg/>"},
            "flux-mermaid-2": {"error": "bad"},
            "flux-mermaid-3": {"light": "<svg/>"},
        },
        3,
    )

    assert parsed == [("<svg/>", "<svg/>"), None, None]
    assert mermaid._read_results(None, 2) == [None, None]
