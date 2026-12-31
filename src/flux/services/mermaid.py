"""Mermaid diagrams -> inline SVG through a hidden WebView2 window.

A ```` ```mermaid ```` block has no Pygments lexer, so leaving it as source makes
an exported document look unfinished next to GitHub or Obsidian. The Mermaid
bundle is vendored beside the other assets (`src/flux/assets/mermaid.min.js`,
pinned version and digest in `tests/test_documents_fidelity.py`) - no CDN, per
the offline-first rule - and rendering runs in a hidden WebView2 window so the
exported HTML/PDF carries plain SVG with no script in it.

The page is loaded from a temporary `file://` URL rather than `html=` because
WebView2's `NavigateToString` refuses documents over 2 MB and the bundle is
2.6 MB. The window is destroyed and the temporary folder removed whatever
happens, and any rendering failure returns `None` for that diagram so the
caller can fall back to the source code block.

Like `pdf_print`, this needs the app's live GUI loop: a headless test process
cannot initialise WebView2, so the renderer is tested through a fake window and
the real render is verified by hand.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from importlib.util import find_spec
from pathlib import Path

# The vendored bundle. Kept as an explicit version so the pinned digest and the
# provenance note in docs/timeline.md have one name to point at.
MERMAID_VERSION = "13.0.0"
MERMAID_BUNDLE_NAME = "mermaid.min.js"

# Long enough for a large document on a slow machine, short enough that a stuck
# WebView2 reports rather than hangs a worker thread forever.
MERMAID_TIMEOUT_SECONDS = 60.0

_WINDOW_TITLE = "Flux mermaid"

_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_NS = "http://www.w3.org/1999/xlink"

# Elements that can execute or embed content. Mermaid's strict security level
# does not emit them, and the sanitizer drops them anyway so the exported HTML
# stays script-free whatever the bundle does.
_FORBIDDEN_TAGS = frozenset(
    {"script", "foreignobject", "iframe", "object", "embed"}
)

# Attributes whose value is a URL. Only a same-document fragment is kept: the
# exported file must not fetch anything, matching the remote-image guard.
_URL_ATTRS = frozenset({"href", "src", "xlink:href"})

# Attributes holding a list of element ids (space-separated).
_ID_LIST_ATTRS = frozenset({"aria-labelledby", "aria-describedby", "aria-controls", "for"})

_ID_SAFE = re.compile(r"[^A-Za-z0-9_.-]")
_URL_REF = re.compile(
    r"""url\(\s*(?P<quote>['"]?)#(?P<id>[A-Za-z0-9_.:-]+)(?P=quote)\s*\)"""
)
_STYLE_UNSAFE = re.compile(r"""(?:url\(\s*['"]?(?!#))|@import|javascript:|expression\(""", re.I)


def mermaid_bundle_path() -> Path:
    """Path to the vendored Mermaid bundle, in a checkout and in the bundle.

    A module inside the package gets `__file__ = <_MEIPASS>/flux/services/
    mermaid.py` in the frozen build and `src/flux/services/mermaid.py` in the
    checkout, so `parents[1] / "assets"` lands on the bundled assets either way
    (flux.spec copies `src/flux/assets` to `flux/assets`).
    """
    return Path(__file__).resolve().parents[1] / "assets" / MERMAID_BUNDLE_NAME


def mermaid_available() -> bool:
    """Whether Mermaid diagrams can be rendered in this build at all.

    Same capability shape as `pdf_print.print_available`: a hidden WebView2
    window needs Windows and pywebview, and the vendored bundle has to exist.
    It does not probe whether WebView2 will actually initialise - only trying
    can answer that, and a failure falls back to the source code block.
    """
    if sys.platform != "win32":
        return False
    try:
        if find_spec("webview") is None:
            return False
    except (ImportError, ValueError):
        return False
    return mermaid_bundle_path().is_file()


def _local_name(name: str) -> str:
    return name.rsplit("}", 1)[-1].rsplit(":", 1)[-1].lower()


class _DropElement(Exception):
    """A subtree the sanitizer removes without rejecting the whole diagram."""


class _UnsafeSvg(Exception):
    """Mermaid produced something the sanitizer refuses to inline."""


def _style_has_url(value: str) -> bool:
    """Whether a CSS value can fetch something or run code.

    CSS backslash escapes (`\\75rl(` is `url(`) are how a sanitizer that only
    checks literal `url(` gets bypassed, so any backslash in a style is refused
    outright - Mermaid's generated styles use none. `//` covers protocol-
    relative and `image-set()` URLs that have no `url(...)` wrapper.
    """
    if "\\" in value or "//" in value:
        return True
    return _STYLE_UNSAFE.search(value) is not None


def _sanitize_element(element: ET.Element) -> None:
    """Strip executable/embedded content and external URLs from a subtree."""
    tag = _local_name(element.tag)
    if tag in _FORBIDDEN_TAGS:
        raise _DropElement(tag)
    if tag == "style" and _style_has_url("".join(element.itertext())):
        raise _UnsafeSvg("style")
    for name in list(element.attrib):
        local = _local_name(name)
        value = element.attrib[name]
        if local.startswith("on"):
            del element.attrib[name]
            continue
        if local in _URL_ATTRS:
            if not value.strip().startswith("#"):
                del element.attrib[name]
            continue
        if local == "style" and _style_has_url(value):
            raise _UnsafeSvg("style")
    for child in list(element):
        try:
            _sanitize_element(child)
        except _DropElement:
            element.remove(child)


def _namespace_ids(root: ET.Element, diagram_id: str) -> None:
    """Make every id deterministic and unique across one exported document.

    Multiple diagrams share one HTML page, so a Mermaid-generated id (`A`,
    `color-0`, ...) would collide with the next diagram's. References are
    rewritten with the ids: `url(#id)`, `href="#id"` and the space-separated
    `aria-labelledby` style attributes. Two original ids can collapse onto the
    same cleaned base (`a:b` and `a-b` both become `a-b`), so a suffix keeps the
    namespaced ids distinct.
    """
    mapping: dict[str, str] = {}
    used = {diagram_id}
    for element in root.iter():
        old = element.attrib.get("id")
        if old is None:
            continue
        if element is root:
            new = diagram_id
        else:
            base = f"{diagram_id}-{_ID_SAFE.sub('-', old)}"
            new = base
            suffix = 2
            while new in used:
                new = f"{base}-{suffix}"
                suffix += 1
            used.add(new)
        mapping[old] = new
        element.attrib["id"] = new
    root.attrib.setdefault("id", diagram_id)

    if not mapping:
        return

    def rewrite_url(match: re.Match[str]) -> str:
        old = match.group("id")
        new = mapping.get(old)
        if new is None:
            return match.group(0)
        quote = match.group("quote")
        return f"url({quote}#{new}{quote})"

    for element in root.iter():
        for name, value in list(element.attrib.items()):
            local = _local_name(name)
            updated = _URL_REF.sub(rewrite_url, value)
            if local in _ID_LIST_ATTRS:
                updated = " ".join(mapping.get(part, part) for part in updated.split())
            if local in _URL_ATTRS and updated.startswith("#"):
                updated = "#" + mapping.get(updated[1:], updated[1:])
            if updated != value:
                element.attrib[name] = updated


def sanitize_svg(markup: str | None, diagram_id: str) -> str | None:
    """Return `markup` as safe inline SVG with `diagram_id` as its root id.

    None means "do not inline this": malformed XML, a non-SVG root, or anything
    that tried to embed content or load a URL. Rejecting the whole diagram is
    the conservative answer - the caller falls back to the source code block.
    """
    if not markup or not isinstance(markup, str):
        return None
    try:
        root = ET.fromstring(markup)
    except ET.ParseError:
        return None
    if _local_name(root.tag) != "svg":
        return None
    try:
        _sanitize_element(root)
    except _UnsafeSvg:
        return None
    _namespace_ids(root, diagram_id)
    ET.register_namespace("", _SVG_NS)
    ET.register_namespace("xlink", _XLINK_NS)
    try:
        return ET.tostring(root, encoding="unicode")
    except (ET.ParseError, ValueError):
        return None


def _page_html(codes: list[str], bundle: Path) -> str:
    """The hidden window's page: the bundle, the fences, and the render loop.

    The fence sources travel as JSON inside a script element, so `</` and `<!--`
    are escaped - otherwise a fence containing `</script>` would end the script
    element and turn the Markdown author's text into page markup.
    """
    inputs = [
        {"id": f"flux-mermaid-{index}", "code": code}
        for index, code in enumerate(codes, start=1)
    ]
    payload = (
        json.dumps(inputs)
        .replace("</", "<\\/")
        .replace("<!--", "<\\!--")
    )
    bundle_uri = html.escape(bundle.resolve().as_uri(), quote=True)
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{_WINDOW_TITLE}</title></head>
<body>
<script>window.__fluxMermaid = {{done: false}};</script>
<script src="{bundle_uri}"></script>
<script>
(async () => {{
  const inputs = {payload};
  const results = {{}};
  try {{
    mermaid.initialize({{startOnLoad: false, securityLevel: 'strict', theme: 'default'}});
    for (const item of inputs) {{
      results[item.id] = {{}};
      try {{
        const out = await mermaid.render(item.id + '-light', item.code);
        results[item.id].light = out.svg;
      }} catch (error) {{
        results[item.id].error = String(error && error.message || error);
      }}
    }}
    mermaid.initialize({{startOnLoad: false, securityLevel: 'strict', theme: 'dark'}});
    for (const item of inputs) {{
      if (results[item.id].error !== undefined) continue;
      try {{
        const out = await mermaid.render(item.id + '-dark', item.code);
        results[item.id].dark = out.svg;
      }} catch (error) {{
        delete results[item.id].light;
        results[item.id].error = String(error && error.message || error);
      }}
    }}
    window.__fluxMermaid = {{done: true, results}};
  }} catch (error) {{
    window.__fluxMermaid = {{done: true, error: String(error && error.stack || error)}};
  }}
}})();
</script>
</body>
</html>
"""


def _read_results(
    results: object, count: int
) -> list[tuple[str, str] | None]:
    """Turn the page's result map into one (light, dark) pair per fence."""
    if not isinstance(results, dict):
        return [None] * count
    parsed: list[tuple[str, str] | None] = []
    for index in range(1, count + 1):
        entry = results.get(f"flux-mermaid-{index}")
        if not isinstance(entry, dict) or entry.get("error") is not None:
            parsed.append(None)
            continue
        light = entry.get("light")
        dark = entry.get("dark")
        if not isinstance(light, str) or not isinstance(dark, str):
            parsed.append(None)
            continue
        parsed.append((light, dark))
    return parsed


def render_diagrams(codes: list[str]) -> list[tuple[str, str] | None]:
    """Render every Mermaid source in one hidden WebView2 window.

    Returns one `(light_svg, dark_svg)` pair per input, in order, or `None` for
    a diagram that failed to parse or render. A build that cannot render, a
    window that never loads and a timed-out page all return `[None] * n`, so
    the caller can keep the source block for every diagram.
    """
    count = len(codes)
    if count == 0:
        return []
    if not mermaid_available():
        return [None] * count

    try:
        import webview
    except Exception:  # noqa: BLE001 - a broken webview install falls back to source
        return [None] * count

    bundle = mermaid_bundle_path()
    staging = Path(tempfile.mkdtemp(prefix="flux-mermaid-"))
    page = staging / "diagrams.html"
    try:
        try:
            page.write_text(_page_html(codes, bundle), encoding="utf-8")
        except OSError:
            return [None] * count
        loaded = threading.Event()

        def on_loaded() -> None:
            loaded.set()

        try:
            window = webview.create_window(
                _WINDOW_TITLE, url=page.resolve().as_uri(), hidden=True
            )
        except Exception:  # noqa: BLE001 - a failed window falls back to source
            return [None] * count
        try:
            window.events.loaded += on_loaded
            if not loaded.wait(MERMAID_TIMEOUT_SECONDS):
                return [None] * count
            deadline = time.monotonic() + MERMAID_TIMEOUT_SECONDS
            state: object = None
            while time.monotonic() < deadline:
                try:
                    state = window.evaluate_js("window.__fluxMermaid")
                except Exception:  # noqa: BLE001 - the page may not accept eval yet
                    state = None
                if isinstance(state, dict) and state.get("done"):
                    break
                time.sleep(0.05)
            else:
                return [None] * count
            return _read_results(state.get("results"), count)
        finally:
            try:
                window.destroy()
            except Exception:  # noqa: BLE001 - the window is going away anyway
                pass
    finally:
        shutil.rmtree(staging, ignore_errors=True)
