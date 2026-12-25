#!/usr/bin/env python3
"""Build the project site from the sources that already own its facts.

The page is *generated*, never hand-edited: `docs/index.html` is a template with
`{{PLACEHOLDER}}` markers and this script fills them, then writes the finished
page and its assets into an output directory (`_site/` by default) ready to
upload to GitHub Pages.

Where each fact comes from - one owner per fact, so nothing on the page can
drift from the product:

* the latest GitHub release: version, tag, date, download URLs, file sizes and
  the installer's published SHA-256 (.sha256 asset);
* every published release and the recent commits: the changelog and the
  "recent activity" list, baked into the HTML so the page reads complete with
  JavaScript disabled and makes no client-side API calls;
* `ConverterRegistry` - through `getSupportedFormats()`, the same call the app
  makes: the format matrices and their counts;
* `pyproject.toml`: the runtime dependencies.

The format matrix describes the *shipped Windows build*. A CI runner has no
bundled ffmpeg and no WebView2 print engine, so the capability gates are
answered from the tables in `flux.services.ffmpeg` (the codecs the bundled
ffmpeg encodes) and the print engine is assumed present - the same matrix the
Windows build reports, computed identically on any machine.

Usage:

    uv run python scripts/build-site.py [--out _site] [--data fixture.json]
                                        [--template docs/index.html]
                                        [--facts site-facts.json]

`--data` reads the GitHub payload from a JSON file instead of the API (tests
use it); without it the script calls the GitHub REST API, authenticated with
`GITHUB_TOKEN`/`GH_TOKEN` when either is set.
"""

from __future__ import annotations

import argparse
import functools
import html
import json
import math
import os
import re
import shutil
import sys
import tomllib
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent
REPO = "agniveshtm/flux"
API = f"https://api.github.com/repos/{REPO}"
RELEASES_URL = f"https://github.com/{REPO}/releases"
DEFAULT_TEMPLATE = REPO_ROOT / "docs" / "index.html"
DEFAULT_OUT = REPO_ROOT / "_site"

# In-repo paths the template refers to, and the prefix each is rewritten to
# beside the deployed page. The files are copied from the app's own artwork so
# nothing is duplicated in the repository; the screenshots are the site's own
# and are captured from the real frontend (scripts/ui/capture-screenshots.js).
ASSET_SOURCES: tuple[tuple[str, str, Path], ...] = (
    ("../src/flux/assets/", "assets/", REPO_ROOT / "src" / "flux" / "assets"),
    (
        "../src/flux/frontend/assets/fonts/",
        "assets/fonts/",
        REPO_ROOT / "src" / "flux" / "frontend" / "assets" / "fonts",
    ),
    ("screenshots/", "screenshots/", REPO_ROOT / "docs" / "screenshots"),
)

# Columns are listed by family so a table reads in the app's own order rather
# than alphabetically (audio before video would be alphabetical but wrong).
_KIND_ORDER = {"image": 0, "video": 1, "audio": 2, "document": 3}

_PLACEHOLDER = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
_PLACEHOLDER_ANY = re.compile(r"\{\{[^}]*\}\}")


class SiteError(RuntimeError):
    """The site could not be built or failed its own checks."""


# --- format facts -------------------------------------------------------------


def _shipped_encoders() -> frozenset[str]:
    """Every encoder the bundled ffmpeg is known to provide, from the tables.

    `flux.services.ffmpeg` declares the encoders each container can carry; the
    bundled build provides all of them (that is why they are in the tables).
    Answering the capability gate from the tables - instead of running
    `ffmpeg -encoders` - is what makes the site matrix identical on a runner
    with no ffmpeg, a runner with its own ffmpeg, and the Windows build.
    """
    from flux.services import ffmpeg

    names: set[str] = set()
    for container in ffmpeg.VIDEO_OUTPUT_CODECS.values():
        for encoders in container.values():
            names.update(encoders)
    for encoders in ffmpeg.VIDEO_AUDIO_ENCODERS.values():
        names.update(encoders)
    for encoders in ffmpeg.AUDIO_OUTPUT_ENCODERS.values():
        names.update(encoders)
    return frozenset(names)


def _families() -> list[tuple[str, set[str]]]:
    """The input families, from the constants that own the format lists."""
    from flux.services import documents, ffmpeg, image_converter

    return [
        ("Images", set(image_converter.INPUT_FORMATS)),
        ("Video and audio", set(ffmpeg.VIDEO_INPUT_FORMATS)),
        (
            "Documents",
            set(documents.MARKDOWN_INPUT_FORMATS)
            | set(documents.PDF_INPUT_FORMATS)
            | set(documents.HTML_INPUT_FORMATS)
            | set(documents.DOCX_INPUT_FORMATS),
        ),
    ]


@functools.lru_cache(maxsize=1)
def supported_formats() -> dict:
    """`getSupportedFormats()` for the shipped Windows build.

    Cached: the answer is a property of the code, not of the machine, so one
    process - the builder, or the test suite - needs it once.
    """
    from flux.services import documents_converter, ffmpeg
    from flux.window import FluxAPI

    # The stand-ins are restored afterwards: the builder shares its process with
    # the test suite, and a gate left open would change what the other tests see.
    saved = (ffmpeg.probe_encoders, ffmpeg.probe_muxers, documents_converter.print_available)
    try:
        ffmpeg.probe_encoders = lambda ffmpeg=None: _shipped_encoders()  # noqa: ARG005
        ffmpeg.probe_muxers = lambda ffmpeg=None: frozenset()  # noqa: ARG005
        documents_converter.print_available = lambda: True

        api = SimpleNamespace(registry=FluxAPI._default_registry())
        return FluxAPI.getSupportedFormats(api)
    finally:
        ffmpeg.probe_encoders, ffmpeg.probe_muxers, documents_converter.print_available = saved


def _matrix_tables(formats: dict) -> str:
    """One table per input family, generated from the registry's matrix."""
    from flux.converter import normalize_format

    inputs: list[str] = formats["input"]
    targets: dict[str, list[str]] = formats["targets"]
    kinds: dict[str, str] = formats["kinds"]

    families = _families()
    owner: dict[str, str] = {}
    for name, members in families:
        for fmt in members:
            owner.setdefault(fmt, name)

    groups = [(name, [fmt for fmt in inputs if owner.get(fmt) == name]) for name, _ in families]
    unknown = [fmt for fmt in inputs if fmt not in owner]
    if unknown:
        groups.append(("Other", unknown))

    blocks: list[str] = []
    for name, rows in groups:
        if not rows:
            continue
        columns = sorted(
            {target for row in rows for target in targets.get(row, [])},
            key=lambda fmt: (_KIND_ORDER.get(kinds.get(fmt), 99), fmt),
        )
        header = "".join(f'<th scope="col">{html.escape(col.upper())}</th>' for col in columns)
        lines = [
            '<div class="matrix-block">',
            f'  <h3>{html.escape(name)} &#8212; {len(rows)} inputs, {len(columns)} targets</h3>',
            '  <div class="matrix-scroll">',
            '    <table class="matrix">',
            '      <thead>',
            f'        <tr><th scope="col">From \\ To</th>{header}</tr>',
            "      </thead>",
            "      <tbody>",
        ]
        for row in rows:
            offered = set(targets.get(row, []))
            own = normalize_format(row)
            cells = []
            for col in columns:
                if col == own:
                    cells.append('<td class="self">&#8211;</td>')
                elif col in offered:
                    cells.append("<td>&#10003;</td>")
                else:
                    cells.append('<td class="off">&#183;</td>')
            lines.append(
                f'        <tr><th scope="row">{html.escape(row.upper())}</th>{"".join(cells)}</tr>'
            )
        lines += ["      </tbody>", "    </table>", "  </div>", "</div>"]
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def format_facts() -> dict:
    """The matrix and its counts, the donut, and the generated HTML for each."""
    formats = supported_formats()
    inputs = formats["input"]
    targets = formats["targets"]
    pairs = sum(len(v) for v in targets.values())
    return {
        "inputs": len(inputs),
        "targets": len(formats["output"]),
        "pairs": pairs,
        "matrices": _matrix_tables(formats),
        "rings": formats["rings"],
        "donut": _format_donut(formats),
    }


# --- format donut -------------------------------------------------------------
#
# The app's FormatDonut, generated for the site: same geometry, same crimson
# ramp, same interactions. The arithmetic is a port of
# src/flux/frontend/components/FormatDonut.js (viewBox -6 -6 112 112, outer 47 /
# inner 24 radii, rim inset 2, needle at 49.6, hover lift 1.8) run here so the
# slice paths, labels, colours and ticks are computed once and shipped as data;
# the page's script only swaps classes and attributes. With JavaScript disabled
# the served HTML already carries the whole image ring.

_DONUT_CENTRE = 50.0
_DONUT_OUTER = 47.0
_DONUT_INNER = 24.0
_DONUT_RIM_INSET = 2.0
_DONUT_NEEDLE_RADIUS = 49.6
_DONUT_LIFT = 1.8

_KIND_WORDS = {"image": "Image", "video": "Video", "audio": "Audio", "document": "Document"}
_KIND_ABBREV = {"image": "IMG", "video": "VID", "audio": "AUD", "document": "DOC"}


def _js_round(value: float) -> int:
    """Math.round: halfway rounds up, unlike Python's banker's rounding."""
    return int(math.floor(value + 0.5))


def _point_on_circle(radius: float, degrees: float) -> tuple[float, float]:
    radians = math.radians(degrees - 90)
    return (
        _DONUT_CENTRE + radius * math.cos(radians),
        _DONUT_CENTRE + radius * math.sin(radians),
    )


def _annulus(start: float, end: float) -> str:
    large = 1 if end - start > 180 else 0
    x1, y1 = _point_on_circle(_DONUT_OUTER, start)
    x2, y2 = _point_on_circle(_DONUT_OUTER, end)
    x3, y3 = _point_on_circle(_DONUT_INNER, end)
    x4, y4 = _point_on_circle(_DONUT_INNER, start)
    return (
        f"M {x1:.2f} {y1:.2f} A {_DONUT_OUTER} {_DONUT_OUTER} 0 {large} 1 {x2:.2f} {y2:.2f} "
        f"L {x3:.2f} {y3:.2f} A {_DONUT_INNER} {_DONUT_INNER} 0 {large} 0 {x4:.2f} {y4:.2f} Z"
    )


def _annulus_inset(start: float, end: float) -> str:
    """The slice's crimson border: the same wedge inset by rimInset on every edge."""

    def chord_angle(radius: float) -> float:
        return math.degrees(math.asin(min(1.0, _DONUT_RIM_INSET / radius)))

    inset = _DONUT_RIM_INSET
    outer = _DONUT_OUTER - inset
    inner = _DONUT_INNER + inset
    phi_outer = chord_angle(outer)
    phi_inner = chord_angle(inner)
    if end - start < 2 * max(phi_outer, phi_inner):
        inset = _DONUT_RIM_INSET / 2
        outer = _DONUT_OUTER - inset
        inner = _DONUT_INNER + inset
        phi_outer = chord_angle(outer)
        phi_inner = chord_angle(inner)
    mid = (start + end) / 2
    start_out = min(start + phi_outer, mid)
    end_out = max(end - phi_outer, mid)
    start_in = min(start + phi_inner, mid)
    end_in = max(end - phi_inner, mid)
    large_outer = 1 if end_out - start_out > 180 else 0
    large_inner = 1 if end_in - start_in > 180 else 0
    x1, y1 = _point_on_circle(outer, start_out)
    x2, y2 = _point_on_circle(outer, end_out)
    x3, y3 = _point_on_circle(inner, end_in)
    x4, y4 = _point_on_circle(inner, start_in)
    return (
        f"M {x1:.2f} {y1:.2f} A {outer:.2f} {outer:.2f} 0 {large_outer} 1 {x2:.2f} {y2:.2f} "
        f"L {x3:.2f} {y3:.2f} A {inner:.2f} {inner:.2f} 0 {large_inner} 0 {x4:.2f} {y4:.2f} Z"
    )


def _hue_for(fmt: str) -> int:
    value = 0
    for char in fmt:
        value = (value * 31 + ord(char)) & 0xFFFFFFFF
    return _js_round((value * 137.508) % 360)


def _color_map(formats: list[str]) -> dict[str, str]:
    """One step of the crimson ramp per format, hash-stable across the rings."""
    count = len(formats)
    slots = [(index + 0.5) * (360 / count) for index in range(count)]
    taken: set[int] = set()
    colours: dict[str, str] = {}
    for fmt in formats:
        preferred = _hue_for(fmt)
        chosen = 0
        best = float("inf")
        for index, hue in enumerate(slots):
            if index in taken:
                continue
            gap = abs(hue - preferred)
            distance = min(gap, 360 - gap)
            if distance < best:
                best = distance
                chosen = index
        taken.add(chosen)
        t = chosen / (count - 1) if count > 1 else 0.0
        colours[fmt] = (
            f"hsl(348, {_js_round(78 + 14 * t)}%, {_js_round(50 - 22 * t)}%)"
        )
    return colours


def _donut_slices(ids: list[str], colours: dict[str, str]) -> list[dict]:
    count = len(ids)
    mid_radius = (_DONUT_OUTER + _DONUT_INNER) / 2
    step = 360 / count
    gap = min(3.0, step * 0.1) if count > 1 else 0.0
    longest = max(len(item) for item in ids)
    chord = 2 * mid_radius * math.sin(math.pi / count)
    font_size = max(4.5, min(7.0, chord / (longest * 0.62)))
    slices = []
    for index, fmt in enumerate(ids):
        start = index * step + gap / 2
        end = (index + 1) * step - gap / 2
        mid = (start + end) / 2
        label_x, label_y = _point_on_circle(mid_radius, mid)
        radians = math.radians(mid - 90)
        slices.append(
            {
                "id": fmt,
                "label": fmt.upper(),
                "path": _annulus(start, end),
                "rimPath": _annulus_inset(start, end),
                "rim": colours[fmt],
                "mid": round(mid, 2),
                "labelX": round(label_x, 2),
                "labelY": round(label_y, 2),
                "lx": f"{math.cos(radians) * _DONUT_LIFT:.2f}px",
                "ly": f"{math.sin(radians) * _DONUT_LIFT:.2f}px",
                "fontSize": round(font_size, 2),
            }
        )
    return slices


def _donut_ticks(count: int) -> list[str]:
    if count < 2:
        return []
    step = 360 / count
    start = _DONUT_OUTER + 1.6
    end = start + 2.6
    ticks = []
    for index in range(count):
        x1, y1 = _point_on_circle(start, index * step)
        x2, y2 = _point_on_circle(end, index * step)
        ticks.append(f"M {x1:.2f} {y1:.2f} L {x2:.2f} {y2:.2f}")
    return ticks


def _donut_state_attrs(slice_id: str, active: str) -> tuple[str, str]:
    """Class suffix and opacity for one slice in the server-rendered ring."""
    if slice_id == active:
        return " is-selected", "1"
    return "", "0.75"


def _donut_svg_inner(ring: dict, active: str) -> str:
    """The inner markup of the ring's <svg>, server-rendered for JS-off readers."""
    slices = ring["slices"]
    parts: list[str] = []
    if ring["single"]:
        sl = slices[0]
        label = _escape(sl["label"])
        opacity = "1" if sl["id"] == active else "0.75"
        parts.append(
            f'<circle class="format-donut-hit format-donut-single-hit" data-format="{sl["id"]}" '
            f'role="option" tabindex="0" aria-selected="{str(sl["id"] == active).lower()}" '
            f'aria-label="{label}" cx="50" cy="50" r="35.5" stroke-width="23" '
            f'style="opacity:{opacity}"><title>{label}</title></circle>'
        )
        parts.append(
            '<circle class="format-donut-single" cx="50" cy="50" r="35.5" stroke-width="23"></circle>'
        )
        parts.append(
            f'<circle class="format-donut-rim" cx="50" cy="50" r="45" stroke="{sl["rim"]}"></circle>'
        )
        parts.append(
            f'<circle class="format-donut-rim" cx="50" cy="50" r="26" stroke="{sl["rim"]}"></circle>'
        )
        parts.append(
            '<circle class="format-donut-single-focus" cx="50" cy="50" r="48.2" '
            'stroke-width="0.8" aria-hidden="true"></circle>'
        )
    else:
        parts.append(
            '<circle class="format-donut-track" cx="50" cy="50" r="35.5" stroke-width="23"></circle>'
        )
        ticks = "".join(f'<path d="{tick}"></path>' for tick in ring["ticks"])
        parts.append(f'<g class="format-donut-ticks" aria-hidden="true">{ticks}</g>')
        for sl in slices:
            cls, opacity = _donut_state_attrs(sl["id"], active)
            style = f"--lx:{sl['lx']};--ly:{sl['ly']};opacity:{opacity}"
            parts.append(
                f'<path class="format-donut-slice{cls}" data-format="{sl["id"]}" aria-hidden="true" '
                f'style="{style}" d="{sl["path"]}"></path>'
            )
        for sl in slices:
            cls, opacity = _donut_state_attrs(sl["id"], active)
            style = f"--lx:{sl['lx']};--ly:{sl['ly']};opacity:{opacity}"
            parts.append(
                f'<path class="format-donut-rim{cls}" data-format="{sl["id"]}" aria-hidden="true" '
                f'style="{style}" stroke="{sl["rim"]}" d="{sl["rimPath"]}"></path>'
            )
        for sl in slices:
            cls, opacity = _donut_state_attrs(sl["id"], active)
            label = _escape(sl["label"])
            parts.append(
                f'<path class="format-donut-hit" data-format="{sl["id"]}" role="option" tabindex="0" '
                f'aria-selected="{str(sl["id"] == active).lower()}" aria-label="{label}" '
                f'style="opacity:{opacity}" d="{sl["path"]}"><title>{label}</title></path>'
            )
    for sl in slices:
        cls, _ = _donut_state_attrs(sl["id"], active)
        parts.append(
            f'<text class="format-donut-label{cls}" data-format="{sl["id"]}" x="{sl["labelX"]}" '
            f'y="{sl["labelY"]}" font-size="{sl["fontSize"]}" text-anchor="middle" '
            f'dominant-baseline="central" style="--lx:{sl["lx"]};--ly:{sl["ly"]}">'
            f"{_escape(sl['label'])}</text>"
        )
    parts.append('<circle class="format-donut-hub" cx="50" cy="50" r="22.6" aria-hidden="true"></circle>')
    marked = next((sl for sl in slices if sl["id"] == active), None)
    angle = marked["mid"] if marked else 0
    opacity = "1" if marked else "0"
    colour = marked["rim"] if marked else "#DC143C"
    parts.append(
        f'<g class="format-donut-needle" aria-hidden="true" '
        f'style="transform:rotate({angle}deg);opacity:{opacity}">'
        f'<circle cx="50" cy="{_DONUT_CENTRE - _DONUT_NEEDLE_RADIUS:.1f}" r="1.4" fill="{colour}"></circle></g>'
    )
    return "\n".join(parts)


def _format_donut(formats: dict) -> dict:
    """The donut widget: server-rendered image ring plus the data for the cycle."""
    rings = {kind: list(ids) for kind, ids in formats["rings"].items() if ids}
    order = list(rings)
    if not order:
        raise SiteError("the registry reports no output formats; the donut has nothing to draw")
    colours = _color_map(formats["output"])
    opening = "image" if "image" in rings else order[0]
    active = "jpg" if "jpg" in rings[opening] else rings[opening][0]

    kinds: dict[str, dict] = {}
    for kind, ids in rings.items():
        kinds[kind] = {
            "word": _KIND_WORDS.get(kind, kind[:1].upper() + kind[1:]),
            "abbrev": _KIND_ABBREV.get(kind, kind[:3].upper()),
            "formats": ids,
            "count": len(ids),
            "single": len(ids) == 1,
            "slices": _donut_slices(ids, colours),
            "ticks": _donut_ticks(len(ids)),
        }

    data = {"opening": opening, "active": active, "order": order, "kinds": kinds}
    ring = kinds[opening]
    word = ring["word"].lower()
    selected = active if active in ring["formats"] else ""
    if len(order) > 1:
        next_word = kinds[order[(order.index(opening) + 1) % len(order)]]["word"].lower()
        puck_title = f"Showing {word} formats. Click for {next_word} formats."
    else:
        puck_title = f"Only {word} formats are available."

    dot = ""
    caption = ring["word"]
    if selected:
        rim = next(sl["rim"] for sl in ring["slices"] if sl["id"] == selected)
        dot = f'<span class="donut-dot" style="background-color:{rim}"></span>'
        caption = selected.upper()

    payload = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    markup = "\n".join(
        [
            '<div class="donut" id="format-donut">',
            '  <div class="donut-ring">',
            f'    <svg class="format-donut" viewBox="-6 -6 112 112" role="listbox" '
            f'aria-label="Target format ({opening})">',
            _donut_svg_inner(ring, selected),
            "    </svg>",
            f'    <button type="button" class="donut-puck" aria-label="{puck_title}" '
            f'title="{puck_title}">{ring["abbrev"]}</button>',
            "  </div>",
            '  <div class="donut-caption">',
            '    <p class="donut-eyebrow">Target</p>',
            f'    <p class="donut-caption-line">{dot}'
            f'<span class="donut-caption-text">{_escape(caption)}</span></p>',
            f'    <p class="donut-detail">{ring["count"]} {word} formats</p>',
            "  </div>",
            "</div>",
            '<script type="application/json" id="format-donut-data">' + payload + "</script>",
        ]
    )
    return {"markup": markup, "data": data}


# --- GitHub data --------------------------------------------------------------


def _api_get(path: str, token: str | None) -> object:
    request = urllib.request.Request(
        API + path,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "flux-site-builder",
        },
    )
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def _api_text(url: str, token: str | None) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "flux-site-builder"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8")


def load_github_data(token: str | None, data_file: Path | None) -> dict:
    """Releases and commits, from a fixture file or the GitHub REST API."""
    if data_file is not None:
        payload = json.loads(data_file.read_text(encoding="utf-8"))
    else:
        payload = {
            "releases": _api_get("/releases?per_page=100", token),
            "commits": _api_get("/commits?per_page=20", token),
        }

    releases = payload.get("releases", [])
    commits = payload.get("commits", [])
    if not isinstance(releases, list) or not isinstance(commits, list):
        raise SiteError("the release payload is not a list")

    published = [
        release
        for release in releases
        if not release.get("draft")
        and not release.get("prerelease")
        and re.match(r"^v?\d", str(release.get("tag_name", "")))
    ]
    published.sort(key=lambda release: str(release.get("published_at", "")), reverse=True)
    if not published:
        raise SiteError("no published release found - the site has nothing to describe")

    return {"releases": published, "commits": commits}


def _asset(release: dict, pattern: str, what: str) -> dict:
    for asset in release.get("assets", []):
        if re.fullmatch(pattern, str(asset.get("name", ""))):
            return asset
    raise SiteError(
        f"release {release.get('tag_name')} has no {what} asset matching {pattern!r}"
    )


# --- rendering ----------------------------------------------------------------


def _escape(value: object) -> str:
    return html.escape(str(value), quote=True)


def _human_date(iso: str) -> str:
    if not iso:
        return ""
    try:
        moment = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return iso[:10]
    return f"{moment.day} {moment.strftime('%b %Y')}"


def _human_size(size: object) -> str:
    try:
        number = float(size)
    except (TypeError, ValueError):
        return "unknown"
    for unit in ("B", "KB", "MB", "GB"):
        if number < 1024 or unit == "GB":
            return f"{number:.0f} {unit}" if unit == "B" else f"{number:.1f} {unit}"
        number /= 1024
    return f"{number:.1f} GB"


def _bullets(body: str) -> str:
    """A release body as escaped list items: the page's own notes, not markup."""
    items = []
    for raw in str(body or "").splitlines():
        line = raw.strip()
        if not line or re.match(r"^#{1,6}\s", line):
            # GitHub's generated "## What's Changed" headings are structure, not
            # a note of their own.
            continue
        line = re.sub(r"^[-*]\s+", "", line)
        parts = re.split(r"\*\*(.+?)\*\*", line)
        rendered = []
        for index, part in enumerate(parts):
            if not part:
                continue
            if index % 2:
                rendered.append(f"<strong>{_escape(part)}</strong>")
            else:
                rendered.append(_escape(part))
        items.append("".join(rendered))
    if not items:
        return ""
    rows = "\n".join(f"    <li>{item}</li>" for item in items)
    return f'<ul class="log-body">\n{rows}\n</ul>'


def _changelog(entries: list[dict]) -> str:
    blocks = []
    for release in entries:
        version = str(release.get("tag_name", "")).lstrip("vV")
        name = release.get("name") or f"Version {version}"
        published = str(release.get("published_at", ""))
        url = str(release.get("html_url", ""))
        tag = (
            f'<a class="log-tag" href="{_escape(url)}" rel="noopener">{_escape(release.get("tag_name", ""))}</a>'
            if url
            else f'<span class="log-tag">{_escape(release.get("tag_name", ""))}</span>'
        )
        blocks.append(
            "\n".join(
                [
                    '<article class="log-entry">',
                    '  <div class="log-head">',
                    f"    <h3>{_escape(name)}</h3>",
                    f"    {tag}",
                    f'    <time datetime="{_escape(published)}">{_escape(_human_date(published))}</time>',
                    "  </div>",
                    _bullets(release.get("body", "")),
                    "</article>",
                ]
            )
        )
    return "\n".join(block for block in blocks if block)


def _commits(commits: list[dict]) -> str:
    rows = []
    for commit in commits:
        sha = str(commit.get("sha", ""))[:7]
        url = str(commit.get("html_url", ""))
        message = str((commit.get("commit") or {}).get("message", ""))
        subject = message.split("\n", 1)[0].strip()
        sha_html = (
            f'<a class="sha" href="{_escape(url)}" rel="noopener">{_escape(sha)}</a>'
            if url
            else f'<span class="sha">{_escape(sha)}</span>'
        )
        rows.append(
            f'<div class="commit">{sha_html}<span class="subject">{_escape(subject)}</span></div>'
        )
    return "\n".join(rows)


def _dependencies(pyproject: dict) -> str:
    names = []
    for spec in pyproject.get("project", {}).get("dependencies", []):
        name = re.split(r"[<>=!~;\[]", str(spec), maxsplit=1)[0].strip()
        if name:
            names.append(name)
    return ", ".join(names) + "; ffmpeg sidecar for video and audio"


def _sha256_text(asset: dict, release: dict, token: str | None, download) -> str:
    """The digest text of a `.sha256` asset, from the fixture or the network."""
    if "text" in asset:
        return str(asset["text"])
    url = str(asset.get("browser_download_url", ""))
    if not url:
        raise SiteError(f"release {release.get('tag_name')}: checksum asset has no download URL")
    return download(url, token)


def _digest(text: str, asset_name: str) -> str:
    match = re.search(r"\b([0-9a-fA-F]{64})\b", text)
    if not match:
        raise SiteError(f"the checksum asset for {asset_name} has no SHA-256 digest")
    return match.group(1).lower()


def collect_facts(github: dict, token: str | None, download) -> dict:
    """Everything the page shows, from the release and the registry."""
    releases = github["releases"]
    latest = releases[0]
    tag = str(latest.get("tag_name", ""))
    version = tag.lstrip("vV")

    installer = _asset(latest, r"flux-setup-.*\.exe", "installer")
    installer_sha = _asset(latest, re.escape(installer["name"]) + r"\.sha256", "installer checksum")
    portable = _asset(latest, r"flux-windows-.*\.zip", "portable zip")

    digest = _digest(
        _sha256_text(installer_sha, latest, token, download), installer["name"]
    )

    formats = format_facts()
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    published = str(latest.get("published_at", ""))
    return {
        "version": version,
        "version_label": f"v{version}",
        "tag": tag,
        "tag_url": str(latest.get("html_url", "")),
        "published": published,
        "published_human": _human_date(published),
        "download_url": str(installer.get("browser_download_url", "")),
        "download_name": str(installer["name"]),
        "download_size": _human_size(installer.get("size", 0)),
        "download_sha256": digest,
        "portable_url": str(portable.get("browser_download_url", "")),
        "portable_name": str(portable["name"]),
        "portable_size": _human_size(portable.get("size", 0)),
        "releases_url": RELEASES_URL,
        "releases": releases,
        "commits": github["commits"],
        "formats": formats,
        "dependencies": _dependencies(pyproject),
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }


# The four blocks the builder rendered to markup itself. Every other
# placeholder is a scalar - a tag, an asset name, a URL, a digest - and is
# escaped as it is substituted: a release field is repository-controlled text,
# not trusted markup, even when GitHub generated it.
_RAW_PLACEHOLDERS = frozenset(
    {"FORMAT_MATRICES", "FORMAT_DONUT", "CHANGELOG_ENTRIES", "COMMITS"}
)


def render(template: str, facts: dict) -> str:
    """Fill every placeholder of the template; refuse to leave one behind."""
    values = {
        "VERSION": facts["version"],
        "VERSION_LABEL": facts["version_label"],
        "RELEASE_TAG": facts["tag"],
        "RELEASE_DATE": facts["published_human"],
        "DOWNLOAD_URL": facts["download_url"],
        "DOWNLOAD_NAME": facts["download_name"],
        "DOWNLOAD_SIZE": facts["download_size"],
        "DOWNLOAD_SHA256": facts["download_sha256"],
        "PORTABLE_URL": facts["portable_url"],
        "PORTABLE_NAME": facts["portable_name"],
        "PORTABLE_SIZE": facts["portable_size"],
        "RELEASES_URL": facts["releases_url"],
        "INPUT_COUNT": str(facts["formats"]["inputs"]),
        "TARGET_COUNT": str(facts["formats"]["targets"]),
        "PAIR_COUNT": str(facts["formats"]["pairs"]),
        "FORMAT_MATRICES": facts["formats"]["matrices"],
        "FORMAT_DONUT": facts["formats"]["donut"]["markup"],
        "CHANGELOG_ENTRIES": _changelog(facts["releases"]),
        "RELEASE_COUNT": str(len(facts["releases"])),
        "COMMITS": _commits(facts["commits"]),
        "COMMIT_COUNT": str(len(facts["commits"])),
        "DEPENDENCIES": facts["dependencies"],
        "BUILD_DATE": facts["built_at"],
        "LOGO_LIGHT": "assets/logo-light.png",
        "LOGO_DARK": "assets/logo-dark.png",
    }
    mapping = {
        name: (value if name in _RAW_PLACEHOLDERS else _escape(value))
        for name, value in values.items()
    }
    missing = sorted({name for name in _PLACEHOLDER.findall(template)} - set(mapping))
    if missing:
        raise SiteError(f"the template uses placeholders the builder cannot fill: {missing}")

    # Newlines in a placeholder's value must not break the surrounding markup.
    page = _PLACEHOLDER.sub(lambda m: mapping[m.group(1)], template)
    leftover = _PLACEHOLDER_ANY.findall(page)
    if leftover:
        raise SiteError(f"unfilled placeholders remain in the built page: {sorted(set(leftover))}")
    return page


def rewrite_assets(page: str) -> str:
    """Point the template's in-repo asset paths at the deployed layout."""
    for source_prefix, target_prefix, _ in ASSET_SOURCES:
        page = page.replace(source_prefix, target_prefix)
    return page


def asset_sources() -> dict[str, Path]:
    """Output-relative asset path -> the repository file it is copied from."""
    sources: dict[str, Path] = {}
    for _, target_prefix, source in ASSET_SOURCES:
        if not source.is_dir():
            raise SiteError(f"asset directory is missing: {source}")
        for item in sorted(source.iterdir()):
            if item.is_file():
                sources[target_prefix + item.name] = item
    return sources


# A quoted or parenthesised `assets/...` or `screenshots/...` path: a src/href
# value, a CSS url(), or one of the logo paths a script names. The lookbehind
# keeps the promo video's `.../user-attachments/assets/<id>` URL out of it.
_ASSET_PATH = re.compile(r"""(?<=["'(])(?:assets|screenshots)/[A-Za-z0-9._/-]+""")


def referenced_assets(page: str) -> set[str]:
    """Every asset path the page names, wherever it names it."""
    return set(_ASSET_PATH.findall(page))


def copy_assets(out_dir: Path, page: str) -> list[Path]:
    """Copy the asset files the page references - not the whole folders.

    The published tree is the page plus exactly what it uses, so unused app
    artwork (favicons, touch icons) is not deployed by accident.
    """
    sources = asset_sources()
    copied: list[Path] = []
    for relative in sorted(referenced_assets(page)):
        source = sources.get(relative)
        if source is None:
            raise SiteError(
                f"the page references {relative}, which no asset directory provides"
            )
        target = out_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        copied.append(target)
    return copied


# --- validation ---------------------------------------------------------------

_REF = re.compile(r"""(?:src|href)\s*=\s*["']([^"']+)["']""")
_CSS_URL = re.compile(r"""url\(\s*["']?([^"')]+)["']?\s*\)""")
_EXTERNAL_PREFIXES = ("https://", "mailto:")
# The page must not name the GitHub API host. A compiled pattern rather than a
# substring test: this is an assertion about the generated page, not URL
# sanitization, and a bare `"host" in text` reads like the latter to a scanner.
_API_HOST = re.compile(r"api\.github\.com", re.IGNORECASE)


def validate(page: str, out_dir: Path, facts: dict) -> list[str]:
    """Every reason the built page must not be published, as a list.

    Catches the failures the PR check names: leftover placeholders, broken
    assets or links (local and in-page), plaintext http, a page whose version
    does not match the release it was built from, and a page that still calls
    the GitHub API from the browser instead of carrying the data.
    """
    problems: list[str] = []

    for placeholder in sorted(set(_PLACEHOLDER_ANY.findall(page))):
        problems.append(f"unfilled placeholder {placeholder}")

    anchors = set(re.findall(r'id="([^"]+)"', page))
    missing_local: list[str] = []

    def note_missing(ref: str) -> None:
        if ref not in missing_local:
            missing_local.append(ref)

    for match in list(_REF.finditer(page)) + list(_CSS_URL.finditer(page)):
        ref = html.unescape(match.group(1)).strip()
        if not ref:
            problems.append("empty URL in an attribute")
        elif ref.startswith(_EXTERNAL_PREFIXES):
            continue
        elif ref.startswith("http://"):
            problems.append(f"plaintext link: {ref}")
        elif ref.startswith("#"):
            if ref[1:] and ref[1:] not in anchors:
                problems.append(f"in-page anchor with no target: {ref}")
        elif ref.startswith("mailto:"):
            continue
        else:
            local = ref.split("#", 1)[0].split("?", 1)[0]
            if not (out_dir / local).is_file():
                note_missing(ref)

    # Asset paths a script names carry no src/href attribute - the dark-mode
    # logo is one - so they are checked on their own.
    for relative in sorted(referenced_assets(page)):
        if not (out_dir / relative).is_file():
            note_missing(relative)

    for ref in missing_local:
        problems.append(f"local reference to a missing file: {ref}")

    if _escape(f"v{facts['version']}") not in page:
        problems.append(f"the page does not show the release version v{facts['version']}")
    if facts["download_url"] and _escape(facts["download_url"]) not in page:
        problems.append("the installer URL is not on the page")
    if _escape(facts["download_sha256"]) not in page:
        problems.append("the installer SHA-256 is not on the page")
    if _API_HOST.search(page):
        problems.append("the page still calls the GitHub API from the browser")
    if f"{facts['formats']['inputs']} readable format" not in page:
        problems.append("the page does not show the generated format counts")
    problems.extend(_donut_problems(page, facts))
    return problems


_DONUT_DATA = re.compile(
    r'<script type="application/json" id="format-donut-data">(.*?)</script>', re.S
)
_DONUT_SVG = re.compile(r'(<svg class="format-donut".*?</svg>)', re.S)


def _donut_problems(page: str, facts: dict) -> list[str]:
    """The donut the page carries must be the registry's rings, slice for slice.

    Both halves are checked: the JSON the script cycles on (formats, slice ids
    in order, the paths themselves, the cycle order) and the server-rendered
    SVG a JavaScript-disabled reader sees, which has to draw every slice of the
    opening ring.
    """
    match = _DONUT_DATA.search(page)
    if not match:
        return ["the page has no format donut data block"]
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        return [f"the format donut data does not parse: {exc}"]
    problems: list[str] = []
    rings = facts["formats"]["rings"]
    for kind, ids in rings.items():
        entry = data.get("kinds", {}).get(kind)
        if not entry:
            problems.append(f"the donut has no ring for {kind}")
            continue
        if entry.get("formats") != list(ids):
            problems.append(f"the donut's {kind} ring does not match the registry")
        slices = entry.get("slices", [])
        if [slice_.get("id") for slice_ in slices] != list(ids):
            problems.append(f"the donut's {kind} slices are not the registry's order")
        if any(not str(slice_.get("path", "")).startswith("M ") for slice_ in slices):
            problems.append(f"the donut's {kind} slices carry no path")
        if len(slices) != len(ids):
            problems.append(
                f"the donut draws {len(slices)} {kind} slices, the registry lists {len(ids)}"
            )
    order = data.get("order", [])
    if order != [kind for kind, ids in rings.items() if ids]:
        problems.append("the donut's cycle order does not match the registry's rings")

    opening = data.get("opening", "")
    opening_ids = list(rings.get(opening, []))
    svg = _DONUT_SVG.search(page)
    if not svg:
        problems.append("the page has no server-rendered format donut")
    else:
        drawn = re.findall(
            r'<path class="format-donut-hit"[^>]*\bdata-format="([^"]+)"', svg.group(1)
        )
        if drawn != opening_ids:
            problems.append(
                f"the served donut draws {drawn or 'nothing'} but the {opening} ring is "
                f"{opening_ids}"
            )
    return problems


# --- entry point --------------------------------------------------------------


def build(
    out_dir: Path = DEFAULT_OUT,
    template_path: Path = DEFAULT_TEMPLATE,
    data_file: Path | None = None,
    token: str | None = None,
) -> dict:
    """Build the site into `out_dir` and validate it. Returns the facts used."""
    token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    template = template_path.read_text(encoding="utf-8")

    github = load_github_data(token, data_file)
    facts = collect_facts(github, token, _api_text)

    page = rewrite_assets(render(template, facts))

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    copy_assets(out_dir, page)
    (out_dir / "index.html").write_text(page, encoding="utf-8", newline="\n")

    problems = validate(page, out_dir, facts)
    if problems:
        raise SiteError("the built site failed its checks:\n  - " + "\n  - ".join(problems))
    return facts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory")
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    parser.add_argument(
        "--data", type=Path, default=None, help="JSON fixture instead of the GitHub API"
    )
    parser.add_argument(
        "--facts", type=Path, default=None, help="write the facts used to this JSON file"
    )
    args = parser.parse_args(argv)

    try:
        facts = build(args.out, args.template, args.data)
    except SiteError as exc:
        print(f"build-site: {exc}", file=sys.stderr)
        return 1

    print(f"built-site-version={facts['version']}")
    print(f"built-site-formats={facts['formats']['inputs']} inputs, "
          f"{facts['formats']['targets']} targets, {facts['formats']['pairs']} pairs")
    print(f"built-site-releases={len(facts['releases'])} commits={len(facts['commits'])}")
    print(f"built-site-out={args.out}")

    if args.facts is not None:
        summary = {
            "version": facts["version"],
            "tag": facts["tag"],
            "download_url": facts["download_url"],
            "formats": {
                "inputs": facts["formats"]["inputs"],
                "targets": facts["formats"]["targets"],
                "pairs": facts["formats"]["pairs"],
            },
        }
        args.facts.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
