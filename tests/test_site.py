"""Tests for the generated project site (scripts/build-site.py).

The site is "generated, not edited": docs/index.html is a template whose version,
download links, SHA-256, format matrix and changelog all come from the sources
that own them. These tests build it from a fixed payload, prove the page is
filled and safe, and pin the workflow wiring that runs the build.
"""

from __future__ import annotations

import importlib.util
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

import site_fixture

REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build-site.py"
TEMPLATE = REPO_ROOT / "docs" / "index.html"
PAGES_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "pages.yml"
TEST_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "test.yml"

# The API host must never appear in the page. A compiled pattern, like the
# builder's own guard: a bare substring test on a hostname reads as URL
# sanitization to a scanner, and this is an assertion about generated HTML.
_API_HOST = re.compile(r"api\.github\.com", re.IGNORECASE)


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_site", BUILD_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


build_site = _load_builder()


@pytest.fixture
def payload_file(tmp_path: Path) -> Path:
    path = tmp_path / "payload.json"
    path.write_text(json.dumps(site_fixture.github_payload()), encoding="utf-8")
    return path


@pytest.fixture
def built(tmp_path: Path, payload_file: Path) -> tuple[str, Path, dict]:
    out = tmp_path / "_site"
    facts = build_site.build(out, TEMPLATE, payload_file)
    return (out / "index.html").read_text(encoding="utf-8"), out, facts


# --- the build itself ---------------------------------------------------------


def test_the_build_fills_every_placeholder_and_writes_the_assets(built) -> None:
    page, out, _ = built
    assert "{{" not in page, "a placeholder was left in the built page"
    assert not re.search(r"\{\{[A-Z][A-Z0-9_]*\}\}", page)
    for asset in ("logo.svg", "logo-dark.png", "logo-light.png"):
        assert (out / "assets" / asset).is_file(), f"{asset} was not copied beside the page"
    assert (out / "assets" / "fonts" / "Inter-Variable.ttf").is_file()


def test_only_the_assets_the_page_uses_are_published(built) -> None:
    """The deployed tree is the page plus what it references - nothing else."""
    _, out, _ = built
    published = sorted(
        str(path.relative_to(out)).replace("\\", "/")
        for path in out.rglob("*")
        if path.is_file()
    )
    assert published == [
        "assets/fonts/Inter-Variable.ttf",
        "assets/logo-dark.png",
        "assets/logo-light.png",
        "assets/logo.svg",
        "index.html",
        "screenshots/app-dark.png",
        "screenshots/app-light.png",
    ]


def test_the_version_comes_from_the_release_not_from_the_repository(built) -> None:
    page, _, facts = built
    assert facts["version"] == site_fixture.VERSION
    assert f'<span class="badge badge-accent">v{site_fixture.VERSION}</span>' in page
    assert f"<span>Flux {site_fixture.VERSION}</span>" in page
    assert "v0.9.0" in page  # the older release is in the changelog
    # The repository's own version is not what the page advertises.
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    repo_version = re.search(r'^version = "([^"]+)"', pyproject, re.M).group(1)
    assert f"Flux {repo_version}" not in page


def test_the_download_links_sizes_and_digest_are_the_release_assets(built) -> None:
    page, _, facts = built
    assert facts["download_url"].endswith(f"/{site_fixture.INSTALLER}")
    assert page.count(facts["download_url"]) >= 2  # hero button and the download card
    assert site_fixture.PORTABLE in page
    assert "50.0 MB" in page  # 52_428_800 bytes
    assert "32.0 MB" in page  # 33_554_432 bytes
    assert site_fixture.DIGEST in page


def test_assets_are_rewritten_to_the_deployed_layout(built) -> None:
    page, _, _ = built
    assert "../src/flux/assets/" not in page
    assert "../src/flux/frontend/assets/fonts/" not in page
    assert "assets/logo-dark.png" in page
    assert "url('assets/fonts/Inter-Variable.ttf')" in page


def test_drafts_and_prereleases_never_reach_the_page(built) -> None:
    page, _, facts = built
    assert [release["tag_name"] for release in facts["releases"]] == ["v1.2.3", "v0.9.0"]
    assert "Draft that must never ship" not in page
    assert "Prerelease that must never ship" not in page
    assert "2 published releases" in page


def test_release_bodies_are_escaped_and_rendered_as_lists(built) -> None:
    page, _, _ = built
    assert "<script>alert('xss')</script>" not in page
    assert "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;" in page
    assert "<strong>Shiny</strong>" in page
    assert "What&#x27;s Changed" not in page, "the markdown heading is structure, not a bullet"


def test_release_metadata_cannot_break_out_of_its_html_context(tmp_path: Path) -> None:
    """A tag, asset name or URL is escaped in every placeholder, not just in bodies."""
    payload = site_fixture.github_payload()
    payload["releases"][0]["tag_name"] = 'v1.2.3" onload="x'
    payload["releases"][0]["assets"][0]["browser_download_url"] = (
        'https://example.invalid/a.exe?x="><script>alert(1)</script>&y=1'
    )
    path = tmp_path / "payload.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    out = tmp_path / "_site"
    facts = build_site.build(out, TEMPLATE, path)
    page = (out / "index.html").read_text(encoding="utf-8")

    assert facts["version"] == '1.2.3" onload="x'
    assert "<script>alert(1)</script>" not in page
    assert 'onload="x' not in page
    assert "&quot;" in page
    assert "&amp;y=1" in page


def test_commits_are_baked_in_with_links_and_escaped_subjects(built) -> None:
    page, _, _ = built
    assert 'href="https://github.com/agniveshtm/flux/commit/abcdef1"' in page
    assert '<span class="sha">abcdef1</span>' in page or "abcdef1</a>" in page
    assert "feat(site): &lt;b&gt;bold&lt;/b&gt; idea" in page
    assert "longer body that must not show" not in page
    assert "The latest 2 commits" in page


def test_the_page_makes_no_client_side_api_calls(built) -> None:
    page, _, _ = built
    assert not _API_HOST.search(page)
    assert "fetch(" not in page
    assert "XMLHttpRequest" not in page
    assert "innerHTML" not in page
    # Two inline scripts remain: the anti-flash theme pick in the head and the
    # theme toggle in the body. The GitHub fetch/render script is gone.
    assert page.count("<script>") == 2


def test_a_release_without_an_installer_asset_fails_the_build(tmp_path: Path) -> None:
    payload = site_fixture.github_payload()
    for asset in payload["releases"][0]["assets"]:
        if asset["name"].endswith(".exe"):
            asset["name"] = "something-else.bin"
    path = tmp_path / "payload.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(build_site.SiteError, match="installer"):
        build_site.build(tmp_path / "_site", TEMPLATE, path)


def test_a_payload_with_no_published_release_fails_the_build(tmp_path: Path) -> None:
    path = tmp_path / "payload.json"
    path.write_text(json.dumps({"releases": [], "commits": []}), encoding="utf-8")
    with pytest.raises(build_site.SiteError, match="no published release"):
        build_site.build(tmp_path / "_site", TEMPLATE, path)


def test_the_command_line_prints_the_facts_and_writes_the_facts_file(
    tmp_path: Path, payload_file: Path, capsys
) -> None:
    out = tmp_path / "site"
    facts_file = tmp_path / "facts.json"
    code = build_site.main(
        ["--out", str(out), "--data", str(payload_file), "--facts", str(facts_file)]
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert f"built-site-version={site_fixture.VERSION}" in printed
    written = json.loads(facts_file.read_text(encoding="utf-8"))
    assert written["version"] == site_fixture.VERSION
    assert written["download_url"].endswith(site_fixture.INSTALLER)


def test_a_template_with_an_unknown_placeholder_is_refused(built) -> None:
    _, _, facts = built
    with pytest.raises(build_site.SiteError, match="NOT_A_REAL_PLACEHOLDER"):
        build_site.render("<p>{{NOT_A_REAL_PLACEHOLDER}}</p>", facts)


# --- the format matrix --------------------------------------------------------


def test_the_matrix_describes_the_shipped_build_on_any_machine() -> None:
    """30 / 20 / 312 is the Windows build with its bundled ffmpeg.

    The capability gates are answered from the ffmpeg tables and the print
    engine is assumed present, so a runner with no ffmpeg (CI) and a Windows
    machine with the sidecar compute the same matrix. If a converter is added
    or removed this number changes on purpose, with the docs.
    """
    formats = build_site.supported_formats()
    assert len(formats["input"]) == 30
    assert len(formats["output"]) == 20
    assert sum(len(v) for v in formats["targets"].values()) == 312
    assert "pdf" in formats["output"], "the print engine is part of the shipped build"
    assert {"mp4", "mp3", "aiff", "opus"} <= set(formats["output"])
    assert {"md", "pdf", "html", "docx"} <= set(formats["input"])


def test_every_input_reaches_at_least_one_target_and_never_itself() -> None:
    from flux.converter import normalize_format

    formats = build_site.supported_formats()
    for input_format, targets in formats["targets"].items():
        assert targets, f"{input_format} is offered with no target"
        assert normalize_format(input_format) not in targets
        assert set(targets) <= set(formats["output"])


def test_the_page_tables_carry_every_pair_from_the_registry(built) -> None:
    page, _, _ = built
    formats = build_site.supported_formats()

    rows: dict[str, list[str]] = {}
    for row in re.finditer(
        r'<tr><th scope="row">([A-Z0-9]+)</th>(.*?)</tr>', page, re.S
    ):
        rows[row.group(1).lower()] = re.findall(r"<td[^>]*>(.*?)</td>", row.group(2))

    assert set(rows) == set(formats["input"]), "a readable format is missing from its table"
    for input_format, cells in rows.items():
        assert cells, f"{input_format} rendered no cells"
        ticks = cells.count("&#10003;")
        assert ticks == len(formats["targets"][input_format]), (
            f"{input_format} shows {ticks} targets, the registry offers "
            f"{len(formats['targets'][input_format])}"
        )


def test_the_generated_counts_are_the_registry_counts(built) -> None:
    page, _, facts = built
    assert f"{facts['formats']['inputs']} readable formats, {facts['formats']['targets']} targets" in page
    assert f"{facts['formats']['pairs']} pairs" in page
    assert "30 readable formats, 20 targets" in page
    assert "312 pairs" in page


def test_the_dependencies_come_from_pyproject(built) -> None:
    page, _, _ = built
    assert "mammoth" in page and "pywebview" in page and "pypdfium2" in page
    assert "ffmpeg sidecar for video and audio" in page


def test_the_screenshots_are_published_and_swapped_by_theme(built) -> None:
    page, out, _ = built
    for name in ("app-light.png", "app-dark.png"):
        shot = out / "screenshots" / name
        assert shot.is_file(), f"{name} was not published"
        committed = REPO_ROOT / "docs" / "screenshots" / name
        assert committed.is_file() and committed.stat().st_size > 20_000, (
            f"docs/screenshots/{name} is missing or empty - run "
            "`node scripts/ui/capture-screenshots.js`"
        )
    assert '<img class="shot-light" src="screenshots/app-light.png"' in page
    assert '<img class="shot-dark" src="screenshots/app-dark.png"' in page
    template = _template()
    assert ".shot img.shot-dark { display: none; }" in template
    assert ".dark .shot img.shot-dark { display: block; }" in template
    assert ".dark .shot img.shot-light { display: none; }" in template


# --- the format donut ---------------------------------------------------------


def _donut_data(page: str) -> dict:
    match = re.search(
        r'<script type="application/json" id="format-donut-data">(.*?)</script>', page, re.S
    )
    assert match, "the page carries no donut data block"
    return json.loads(match.group(1))


def test_the_donut_draws_every_registry_ring_slice_for_slice(built) -> None:
    page, _, _ = built
    data = _donut_data(page)
    rings = build_site.supported_formats()["rings"]
    assert data["order"] == [kind for kind, ids in rings.items() if ids]
    for kind, ids in rings.items():
        entry = data["kinds"][kind]
        assert entry["formats"] == list(ids), f"{kind} ring format list drifted"
        assert [item["id"] for item in entry["slices"]] == list(ids)
        assert len(entry["slices"]) == len(ids)
        assert all(item["label"] == item["id"].upper() for item in entry["slices"])
        assert entry["count"] == len(ids)


def test_the_served_page_carries_the_whole_image_ring_without_javascript(built) -> None:
    page, _, _ = built
    data = _donut_data(page)
    image = data["kinds"]["image"]
    svg = page[page.index('<svg class="format-donut"'):]
    svg = svg[:svg.index("</svg>")]
    assert 'viewBox="-6 -6 112 112"' in svg
    assert 'aria-label="Target format (image)"' in svg
    options = re.findall(r'<path class="format-donut-hit"[^>]*role="option"', svg)
    assert len(options) == len(image["formats"])
    for fmt in image["formats"]:
        assert f'data-format="{fmt}"' in svg
        assert f">{fmt.upper()}</text>" in svg
    assert svg.count('aria-selected="true"') == 1
    assert 'class="format-donut-needle"' in svg
    assert "opacity:1" in svg, "the needle must be visible, pointing at the selection"
    # The caption under the ring names the same slice.
    assert f'<span class="donut-caption-text">{data["active"].upper()}</span>' in page
    assert f'{image["count"]} image formats' in page


def test_the_preselected_slice_is_the_default_target(built) -> None:
    page, _, facts = built
    data = _donut_data(page)
    assert data["opening"] == "image"
    assert data["active"] == "jpg"
    assert data["active"] in data["kinds"]["image"]["formats"]
    assert facts["formats"]["donut"]["data"] == data
    jpg = next(item for item in data["kinds"]["image"]["slices"] if item["id"] == "jpg")
    assert 'class="format-donut-slice is-selected" data-format="jpg"' in page
    assert 'class="format-donut-rim is-selected" data-format="jpg"' in page
    assert 'class="format-donut-label is-selected" data-format="jpg"' in page
    assert f"rotate({jpg['mid']}deg)" in page


def test_a_format_keeps_its_colour_across_the_rings(built) -> None:
    _, _, _ = built
    donut = build_site.format_facts()["donut"]["data"]
    by_format: dict[str, set[str]] = {}
    for entry in donut["kinds"].values():
        for item in entry["slices"]:
            by_format.setdefault(item["id"], set()).add(item["rim"])
    assert all(len(colours) == 1 for colours in by_format.values()), "a format changed colour"
    assert len({next(iter(c)) for c in by_format.values()}) == len(
        build_site.supported_formats()["output"]
    ), "two formats share a colour"
    rings = build_site.supported_formats()["rings"]
    assert "gif" in rings["image"] and "gif" in rings["video"], (
        "GIF is the registry's dual-ring member - the colour test needs it"
    )


def test_validate_catches_a_donut_that_drifts_from_the_registry(
    tmp_path: Path, payload_file: Path
) -> None:
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8")
    match = re.search(
        r'(<script type="application/json" id="format-donut-data">)(.*?)(</script>)', page, re.S
    )
    data = json.loads(match.group(2))
    data["kinds"]["image"]["slices"].pop()
    broken = page[:match.start(2)] + json.dumps(data) + page[match.end(2):]
    problems = build_site.validate(broken, out, facts)
    assert any("image slices" in problem for problem in problems)


def test_validate_catches_a_reordered_ring(tmp_path: Path, payload_file: Path) -> None:
    """The same slices in the wrong order is still a drift from the registry."""
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8")
    match = re.search(
        r'(<script type="application/json" id="format-donut-data">)(.*?)(</script>)', page, re.S
    )
    data = json.loads(match.group(2))
    data["kinds"]["image"]["slices"].reverse()
    broken = page[:match.start(2)] + json.dumps(data) + page[match.end(2):]
    problems = build_site.validate(broken, out, facts)
    assert any("registry's order" in problem for problem in problems)


def test_validate_catches_a_served_ring_without_its_slices(
    tmp_path: Path, payload_file: Path
) -> None:
    """A JS-off reader gets the server-rendered ring, so it is checked too."""
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8")
    broken = page.replace('class="format-donut-hit"', 'class="format-donut-well"')
    problems = build_site.validate(broken, out, facts)
    assert any("served donut draws" in problem for problem in problems)


def test_validate_catches_a_missing_donut(built) -> None:
    page, out, facts = built
    page = page.replace("format-donut-data", "format-ring-data")
    problems = build_site.validate(page, out, facts)
    assert any("format donut" in problem for problem in problems)


# --- the template stays a template --------------------------------------------


def _template() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


class _VisibleText(HTMLParser):
    """Collect the words a reader sees: no markup, no style or script bodies.

    A parser rather than a tag-stripping regex: a pattern that only matches a
    lower-case `<script>` would silently keep the body of a `<SCRIPT>` block,
    and the check it feeds would pass on text nobody reads.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._hidden = 0
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("style", "script"):
            self._hidden += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("style", "script") and self._hidden:
            self._hidden -= 1

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.chunks.append(data)


def _visible_text(markup: str) -> str:
    parser = _VisibleText()
    parser.feed(markup)
    parser.close()
    return "\n".join(parser.chunks)


def test_the_template_holds_no_hand_typed_version_or_format_facts() -> None:
    raw = _template()
    copy = _visible_text(raw)
    assert not re.search(r"\bv?\d+\.\d+\.\d+\b", copy), (
        "the template contains a literal version - it must come from the release"
    )
    assert not re.search(r"\b30\b|\b20\b|\b312\b", copy), (
        "the template contains a literal format count - it must come from the registry"
    )
    assert not re.search(r"\b(readable|inputs?|targets?|pairs?)\b[^<]{0,10}\b\d", copy), (
        "the template types a format count instead of using a placeholder"
    )
    assert '<table class="matrix">' not in raw, "the matrix must be generated"


def test_visible_text_ignores_style_and_script_bodies() -> None:
    """The reader-text helper must not leak script bodies, whatever the case."""
    markup = (
        "<p>30 readable formats</p>"
        "<style>.x { width: 20px; }</style>"
        "<SCRIPT>var matrix = '312 pairs';</SCRIPT>"
    )
    visible = _visible_text(markup)
    assert "30 readable formats" in visible
    assert "20px" not in visible
    assert "312" not in visible


def test_the_promo_video_does_not_load_until_played() -> None:
    """The privacy note promises the clip only loads on play - preload must agree."""
    template = _template()
    video = re.search(r"<video[^>]*>", template)
    assert video, "the promo video element is gone"
    assert 'preload="none"' in video.group(0)
    assert 'preload="metadata"' not in video.group(0)
    assert "only loads when you press play" in " ".join(_visible_text(template).split())


def test_the_hero_and_privacy_note_name_both_network_requests() -> None:
    text = " ".join(_visible_text(_template()).split())
    assert (
        "the only network requests it makes are the optional update check and an "
        "update you choose to download" in text
    ), "the hero must not claim the update check is the only request"


def test_the_template_does_not_fetch_github_from_the_browser() -> None:
    template = _template()
    assert not _API_HOST.search(template)
    assert "fetch(" not in template
    assert "Loading releases" not in template


def test_every_template_placeholder_is_one_the_builder_fills(built) -> None:
    page, _, _ = built
    assert "{{" not in page
    names = set(re.findall(r"\{\{([A-Z][A-Z0-9_]*)\}\}", _template()))
    assert {"VERSION", "DOWNLOAD_URL", "DOWNLOAD_SHA256", "FORMAT_MATRICES",
            "FORMAT_DONUT", "CHANGELOG_ENTRIES", "COMMITS", "DEPENDENCIES"} <= names


# --- validation ---------------------------------------------------------------


def _facts(tmp_path: Path, payload_file: Path) -> tuple[Path, dict]:
    out = tmp_path / "_site"
    facts = build_site.build(out, TEMPLATE, payload_file)
    return out, facts


def test_validate_accepts_the_built_page(tmp_path: Path, payload_file: Path) -> None:
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8")
    assert build_site.validate(page, out, facts) == []


def test_validate_catches_a_missing_local_asset(tmp_path: Path, payload_file: Path) -> None:
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8")
    (out / "assets" / "logo-dark.png").unlink()
    problems = build_site.validate(page, out, facts)
    assert any("assets/logo-dark.png" in problem for problem in problems)


def test_validate_catches_an_asset_named_only_inside_a_script(
    tmp_path: Path, payload_file: Path
) -> None:
    """The dark-mode logo is swapped in by script; it still has to be published."""
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8")
    (out / "assets" / "logo-light.png").unlink()
    problems = build_site.validate(page, out, facts)
    assert any("assets/logo-light.png" in problem for problem in problems)


def test_copying_assets_refuses_a_reference_with_no_source(tmp_path: Path) -> None:
    with pytest.raises(build_site.SiteError, match="assets/nope.png"):
        build_site.copy_assets(tmp_path, '<img src="assets/nope.png" alt="">')


def test_referenced_assets_ignores_urls_that_merely_contain_the_path() -> None:
    page = (
        '<link rel="icon" href="assets/logo.svg">'
        "<style>@font-face { src: url('assets/fonts/Inter-Variable.ttf'); }</style>"
        "<script>var LOGO = { light: 'assets/logo-light.png' };</script>"
        '<video><source src="https://github.com/user-attachments/assets/abc-123" type="video/mp4"></video>'
    )
    assert build_site.referenced_assets(page) == {
        "assets/logo.svg",
        "assets/fonts/Inter-Variable.ttf",
        "assets/logo-light.png",
    }


def test_validate_catches_a_leftover_placeholder(tmp_path: Path, payload_file: Path) -> None:
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8") + "\n<!-- {{VERSION}} -->"
    problems = build_site.validate(page, out, facts)
    assert any("{{VERSION}}" in problem for problem in problems)


def test_validate_catches_an_in_page_anchor_with_no_target(
    tmp_path: Path, payload_file: Path
) -> None:
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8") + '<a href="#nowhere">x</a>'
    problems = build_site.validate(page, out, facts)
    assert any("#nowhere" in problem for problem in problems)


def test_validate_catches_a_plaintext_link(tmp_path: Path, payload_file: Path) -> None:
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8") + '<a href="http://insecure.example/">x</a>'
    problems = build_site.validate(page, out, facts)
    assert any("plaintext" in problem for problem in problems)


def test_validate_catches_a_page_that_calls_the_github_api(
    tmp_path: Path, payload_file: Path
) -> None:
    out, facts = _facts(tmp_path, payload_file)
    page = (out / "index.html").read_text(encoding="utf-8") + "\n<script>fetch('https://api.github.com/x')</script>"
    problems = build_site.validate(page, out, facts)
    assert any("GitHub API" in problem for problem in problems)


# --- workflow wiring ----------------------------------------------------------


def test_pages_workflow_rebuilds_on_release_schedule_and_dispatch() -> None:
    text = PAGES_WORKFLOW.read_text(encoding="utf-8")
    assert "release:" in text and "types: [published]" in text
    assert "schedule:" in text and "cron:" in text
    assert "workflow_dispatch:" in text
    assert "branches: [main]" in text


def test_pages_workflow_rebuilds_when_the_release_workflow_succeeds() -> None:
    """A release published by release.yml does not raise `release: published`.

    GitHub suppresses events raised with the repository's GITHUB_TOKEN (except
    workflow_dispatch and repository_dispatch), so the release created by
    softprops/action-gh-release in release.yml never started pages.yml via the
    `release` trigger: v0.7.2's site stayed on v0.7.1 until a manual
    `workflow_dispatch` (run 52814859202) rebuilt it. `workflow_run` on
    release.yml is the trigger that actually fires, and it must accept only a
    successful run - a failed release gate completes the workflow too, with no
    release published.
    """
    text = PAGES_WORKFLOW.read_text(encoding="utf-8")
    on_block = text[text.index("on:"):text.index("permissions:")]
    assert "  workflow_run:" in on_block, "pages.yml has no workflow_run trigger"
    run_block = on_block[on_block.index("  workflow_run:"):on_block.index("  schedule:")]
    assert re.search(r"workflows:\s*\[release\]", run_block)
    assert "types: [completed]" in run_block
    build_job = text[text.index("\n  build:"):text.index("\n  deploy:")]
    guard = (
        "if: github.event_name != 'workflow_run' || "
        "github.event.workflow_run.conclusion == 'success'"
    )
    assert guard in build_job, "the build job does not gate on a successful release run"


def test_pages_workflow_builds_with_the_generator_not_by_hand() -> None:
    text = PAGES_WORKFLOW.read_text(encoding="utf-8")
    assert "scripts/build-site.py" in text
    assert "sed -e" not in text, "the workflow must not hand-rewrite the page any more"
    # The workflow names the generator, never the template: the builder owns
    # that path (a comment may still explain which file the template is).
    code = "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )
    assert "docs/index.html" not in code
    assert "GITHUB_TOKEN" in text, "the build needs the API data at deploy time"


def test_pages_workflow_covers_every_source_the_page_reads() -> None:
    """Every input the builder reads is a rebuild trigger, not just the template."""
    text = PAGES_WORKFLOW.read_text(encoding="utf-8")
    block = re.search(r"(?ms)^\s+paths:\n((?:[ \t]+- .*\n)+)", text)
    assert block, "pages.yml has no push paths block"
    listed = set(re.findall(r'-\s*"([^"]+)"', block.group(1)))
    expected = {
        "docs/**",
        "scripts/build-site.py",
        "pyproject.toml",
        "src/flux/converter.py",
        "src/flux/window.py",
        "src/flux/services/**",
        "src/flux/assets/**",
        "src/flux/frontend/assets/fonts/**",
        ".github/workflows/pages.yml",
    }
    missing = sorted(expected - listed)
    assert not missing, f"pages.yml does not rebuild on {missing}"


def test_the_post_deploy_smoke_check_tests_the_live_page_and_download() -> None:
    text = PAGES_WORKFLOW.read_text(encoding="utf-8")
    after_deploy = text[text.index("deploy-pages@"):]
    assert "Smoke-check" in after_deploy
    assert "curl" in after_deploy
    assert "assets/logo-dark.png" in after_deploy
    assert "releases/download" in after_deploy  # the installer URL on the live page
    assert "version" in after_deploy.lower()


def test_the_pull_request_check_builds_and_validates_the_site() -> None:
    text = TEST_WORKFLOW.read_text(encoding="utf-8")
    assert "scripts/build-site.py" in text
    assert "pull_request:" in text
