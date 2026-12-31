"""The Markdown fidelity contract from issue #50, asserted on a corpus.

The printer never sees Markdown - only the HTML that `render_html` produces -
so **if the HTML is right, the renderer is right**. That is what makes almost
all of the fidelity checklist testable in CI, with no GUI: the corpus below
holds one file per area, and every row of the issue's element table is asserted
against its HTML here.

What cannot run in CI is the print itself and the round trip; those are pinned
around the seam (the HTML handed to the printer, the print stylesheet, failure
handling) and verified by hand on a desktop.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from flux.services.documents import render_html, render_text

REPO_ROOT = Path(__file__).resolve().parents[1]
CORPUS = Path(__file__).resolve().parent / "documents" / "corpus"


def _body(html: str) -> str:
    return html[html.index("<main>") : html.index("</main>")]


def test_every_corpus_file_renders() -> None:
    files = sorted(CORPUS.glob("*.md"))
    assert len(files) >= 3, f"the corpus lost its files: {files}"
    for path in files:
        html = render_html(path.read_text(encoding="utf-8"), path.stem)
        assert html.startswith("<!DOCTYPE html>")
        assert _body(html).strip(), f"{path.name} rendered an empty body"


def test_blocks_and_inline_elements_are_etched() -> None:
    html = _body(render_html(_corpus("elements.md"), "elements"))

    assert "<h1>Document title</h1>" in html
    assert "<h2>Section two</h2>" in html
    assert "<strong>strong</strong>" in html
    assert "<em>emphasis</em>" in html
    # Bold *and* italic together: the classic thing that quietly degrades.
    assert "<em><strong>both</strong></em>" in html
    assert "<del>struck</del>" in html
    assert "<code>inline code</code>" in html
    assert '<a href="https://example.com">link</a>' in html
    assert "<blockquote>" in html
    assert "<hr" in html
    assert "first bullet" in html and "second step" in html
    # Fenced code keeps its language class, its label chip and its indentation;
    # the tokens are coloured by Pygments, so the code is read back out of the
    # spans to prove nothing was dropped or reflowed.
    assert 'class="language-python"' in html
    assert 'data-lang="python"' in html
    assert '<span class="k">def</span>' in html
    block = html[
        html.index('<pre><code class="language-python">') : html.index("</code></pre>")
    ]
    assert "def f():\n    return 1\n" in re.sub(r"<[^>]+>", "", block)
    # Footnote reference and the note itself.
    assert "footnote-ref" in html
    assert "the footnote text" in html


def test_task_list_boxes_are_boxes_not_literal_text() -> None:
    html = _body(render_html(_corpus("elements.md"), "elements"))
    assert 'type="checkbox"' in html
    # The checked one carries `checked`; neither is the literal `[x]`.
    assert "checked" in html
    assert "[x]" not in html and "[ ]" not in html


def test_tables_keep_alignment_and_cells() -> None:
    html = _body(render_html(_corpus("tables.md"), "tables"))
    assert "<table>" in html and "</table>" in html
    assert 'style="text-align:left"' in html
    assert 'style="text-align:center"' in html
    assert 'style="text-align:right"' in html
    assert "alpha" in html and "22" in html


def test_raw_html_is_escaped_and_never_a_live_tag() -> None:
    html = render_html(_corpus("code-and-html.md"), "code-and-html")
    body = _body(html)
    assert "<script>" not in body
    assert "<img src=x" not in body
    assert "&lt;script&gt;" in body
    assert "&lt;img" in body


def test_remote_images_are_not_embedded_and_relative_ones_are() -> None:
    html = _body(render_html(_corpus("elements.md"), "elements"))
    # A relative path is a local file the user has beside the document.
    assert '<img src="images/shot.png"' in html

    remote = render_html("![tracker](https://tracker.example/p.png)\n", "t")
    assert "tracker.example" not in remote
    assert "[image: tracker]" in remote


def test_degenerate_url_forms_cannot_smuggle_a_remote_image() -> None:
    """Issue #57: a guard that only knows `http://` is not a guard.

    Browsers normalise `http:/host` and `http:host` to `http://host` per WHATWG
    URL parsing, so each of these was a live `<img>` pointing at the tracker.
    """
    for url in (
        "http:/tracker.example/p.png",
        "http:tracker.example/p.png",
        "https:/tracker.example/p.png",
        "//tracker.example/p.png",
        "\\/tracker.example/p.png",
        "\\\\tracker.example\\p.png",
        "/tracker.example/p.png",
    ):
        html = render_html(f"![tracker]({url})\n", "t")
        assert "tracker.example" not in html, f"{url} leaked into the output"
        assert "<img" not in html, f"{url} stayed a live image"
        assert "[image: tracker]" in html, f"{url} lost its alt text"

    # A non-network scheme never becomes a live src either, even though mistune's
    # own protocol filter is the only thing that used to stand in its way.
    script = render_html("![x](javascript:alert(1))\n", "t")
    assert "<img" not in script and "javascript:" not in script
    assert "[image: x]" in script

    # A Windows drive path is shaped exactly like a `c:` scheme, so it is alt
    # text too - mistune already refused to emit it as a src, so no image is
    # lost that was working before.
    drive = render_html("![x](C:\\Users\\me\\p.png)\n", "t")
    assert "<img" not in drive
    assert "[image: x]" in drive

    # A `data:` URI cannot phone home, but it is rejected all the same: one rule
    # with no allowlist is what makes the guard auditable.
    inline = render_html("![x](data:image/png;base64,AAAA)\n", "t")
    assert "<img" not in inline
    assert "base64" not in inline
    assert "[image: x]" in inline


def test_local_image_urls_stay_live_images() -> None:
    # The other half of the contract in #57: none of these has a scheme or a
    # leading slash, so none can resolve to a network fetch, and turning them
    # into text would break every README with a picture in it.
    for url in (
        "images/a.png",
        "./a.png",
        "../a.png",
        "a.png",
        "#anchor",
        "a.png?v=2",
        "images/a.png#frag",
    ):
        html = render_html(f"![shot]({url})\n", "t")
        assert f'<img src="{url}"' in html, f"{url} stopped being a live image"


def test_image_guards_hold_through_reference_links_and_entities() -> None:
    # mistune decodes entity and backslash escapes in a destination before the
    # renderer sees it, and reference definitions take the same path - so the
    # predicate has to be looking at the decoded URL, not the markup.
    for payload in (
        "![tracker][r]\n\n[r]: http:/tracker.example/p.png\n",
        "![tracker](http&#58;//tracker.example/p.png)\n",
        "![tracker](&sol;&sol;tracker.example/p.png)\n",
    ):
        html = render_html(payload, "t")
        assert "tracker.example" not in html, f"{payload!r} leaked into the output"
        assert "[image: tracker]" in html


def test_the_guard_strips_c0_controls_the_way_a_browser_does() -> None:
    # WHATWG URL parsing removes leading/trailing C0 controls and spaces and
    # strips tabs/newlines anywhere before reading the scheme. `.strip()` alone
    # leaves `\x01` in place, so `\x01http://host` used to pass the guard; the
    # predicate now applies both browser steps. Tested on the predicate
    # directly because mistune refuses control characters in a destination
    # before the renderer is ever called - the guard must not depend on that.
    from flux.services.documents import _is_remote_image

    for url in (
        "\x01http://host/x.png",
        "\x00//host/x.png",
        "\x1f/tracker.example/p.png",
        "http&#9;://host/x.png",
        " \x0bhttp://host/x.png",
    ):
        assert _is_remote_image(url) is True, f"{url!r} passed the guard"

    # The stripping must not swallow a legitimate relative path or filename.
    for url in ("images/a.png", "./a.png", "#anchor", "a.png?v=2"):
        assert _is_remote_image(url) is False, f"{url!r} was blocked"


def test_a_relative_image_path_survives_the_text_export() -> None:
    # The text export carries the alt text and nothing of the picture markup.
    text = render_text(_corpus("elements.md"))
    assert "inline code" in text
    assert "an image" in text
    assert "images/shot.png" not in text


def test_the_print_stylesheet_carries_the_layout_rules() -> None:
    html = render_html("x", "t")
    style = html[html.index("<style>") : html.index("</style>")]

    # A4 with margins.
    assert "@page { size: A4" in style
    # Shading survives printing; without this, header rows and code block
    # backgrounds vanish.
    assert "print-color-adjust: exact" in style
    # No clipping: long code lines wrap and cells break rather than overflow.
    assert "white-space: pre-wrap" in style
    assert "overflow-wrap: anywhere" in style
    # A heading is never the last thing on a page; rows do not split.
    assert "break-after: avoid" in style
    assert "break-inside: avoid" in style
    # Images never exceed the page.
    assert "max-width: 100%" in style


def test_the_base_tag_anchors_relative_images_to_the_source_directory() -> None:
    html = render_html("![x](images/a.png)", "t", base_dir=REPO_ROOT)
    href = REPO_ROOT.as_uri().rstrip("/") + "/"
    assert f'<base href="{href}">' in html

    # Without a base directory there is no base tag at all.
    assert "<base" not in render_html("x", "t")


# --- syntax highlighting (issue #68) ------------------------------------------


def test_highlighted_code_ships_light_dark_and_print_token_css() -> None:
    """Pygments' token rules are shipped for both themes, print forced light.

    The cascade is order-dependent on purpose: the light rules come first, the
    dark media block overrides the same specificity later, and the print block
    repeats the light rules last so a dark OS theme still prints light ink.
    """
    html = render_html("```python\ndef f():\n    return 1\n```\n", "t")
    style = html[html.index("<style>") : html.index("</style>")]

    light_rule = ".code-block .k { color: #008000"
    dark_rule = ".code-block .k { color: #66D9EF"
    light_at = style.index(light_rule)
    dark_at = style.index("@media (prefers-color-scheme: dark)")
    print_at = style.index("@media print")
    assert light_at < dark_at < print_at
    assert dark_rule in style[dark_at:print_at], "dark token CSS is missing"
    assert light_rule in style[print_at:], "print does not force the light tokens"
    # Print also resets the dark block backgrounds and rules, not just tokens.
    assert "code, pre, th { background: #f4f4f6; }" in style[print_at:]
    assert "blockquote { border-left-color: #d6d6dd; color: #55555e; }" in style[print_at:]
    # Pygments' generic lineno and bare pre rules are not shipped.
    assert "td.linenos" not in style
    assert "\n  pre { line-height" not in style


def test_unknown_language_falls_back_to_plain_code_with_a_chip() -> None:
    html = _body(render_html("```mermaid\nflowchart LR\n    A --> B\n```\n", "t"))

    assert 'data-lang="mermaid"' in html
    assert 'class="language-mermaid"' in html
    # No lexer for Mermaid, so the source is escaped text, not token spans.
    assert "<span" not in html
    assert "flowchart LR\n    A --&gt; B" in html


def test_highlighting_falls_back_to_plain_code_without_pygments(
    monkeypatch,
) -> None:
    from flux.services import documents

    real = documents.find_spec

    def without_pygments(name: str, *args: object, **kwargs: object) -> object:
        return None if name == "pygments" else real(name, *args, **kwargs)

    monkeypatch.setattr(documents, "find_spec", without_pygments)
    html = render_html("```python\ndef f():\n    return 1\n```\n", "t")

    assert 'data-lang="python"' in html
    assert '<span class="k">' not in html
    assert "def f():\n    return 1\n" in html
    # No token CSS is shipped when there is nothing to colour.
    assert ".code-block .k" not in html


def test_a_fenced_info_string_cannot_become_markup() -> None:
    html = render_html('```x"><script>alert(1)</script>\nx = 1\n```\n', "t")

    assert "<script" not in html
    assert 'onmouseover' not in html
    # The language token is reduced to identifier characters before it reaches
    # the class, the data-lang chip and the attribute values.
    assert 'data-lang="xscriptalert1script"' in html
    assert 'class="language-xscriptalert1script"' in html


# --- Mermaid diagrams (issue #68) ---------------------------------------------

_MERMAID_SOURCE = "```mermaid\nflowchart LR\n    A --> B\n```\n"


def _svg(label: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" id="generated">'
        f'<g id="node">{label}</g></svg>'
    )


def test_mermaid_blocks_become_inline_svg_pairs_with_deterministic_ids() -> None:
    calls: list[list[str]] = []

    def renderer(codes: list[str]):
        calls.append(list(codes))
        return [(_svg("light"), _svg("dark"))]

    html = _body(render_html(_MERMAID_SOURCE, "t", mermaid_renderer=renderer))

    assert calls == [["flowchart LR\n    A --> B\n"]]
    assert '<figure class="mermaid-diagram">' in html
    assert 'class="mermaid-light"' in html and 'class="mermaid-dark"' in html
    assert 'id="flux-mermaid-1-light"' in html
    assert 'id="flux-mermaid-1-dark"' in html
    assert 'id="flux-mermaid-1-light-node"' in html
    assert 'id="flux-mermaid-1-dark-node"' in html
    assert "<script" not in html
    assert 'data-lang="mermaid"' not in html


def test_multiple_mermaid_blocks_get_unique_ids_and_keep_order() -> None:
    source = _MERMAID_SOURCE + "\n```mermaid\npie\n    \"A\" : 1\n```\n"

    def renderer(codes: list[str]):
        assert len(codes) == 2
        return [(_svg("first"), _svg("first")), (_svg("second"), _svg("second"))]

    html = _body(render_html(source, "t", mermaid_renderer=renderer))

    assert html.count("<figure") == 2
    assert html.index('id="flux-mermaid-1-light"') < html.index(
        'id="flux-mermaid-2-light"'
    )


def test_mermaid_falls_back_to_source_on_every_renderer_failure() -> None:
    def raises(codes: list[str]):
        raise RuntimeError("WebView2 did not initialise")

    def short(codes: list[str]):
        return []

    def malformed(codes: list[str]):
        return [("not svg", "not svg")]

    def half_hostile(codes: list[str]):
        return [
            (
                '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
                "not svg",
            )
        ]

    for renderer in (raises, short, malformed, half_hostile):
        html = _body(render_html(_MERMAID_SOURCE, "t", mermaid_renderer=renderer))
        assert "mermaid-diagram" not in html
        assert 'data-lang="mermaid"' in html
        assert "flowchart LR" in html
        assert "<script" not in html


def test_mermaid_sanitizer_drops_script_from_an_otherwise_valid_pair() -> None:
    def renderer(codes: list[str]):
        return [
            (
                '<svg xmlns="http://www.w3.org/2000/svg" id="x" onload="alert(1)">'
                "<script>alert(2)</script><text>safe</text></svg>",
                '<svg xmlns="http://www.w3.org/2000/svg" id="y"><text>safe</text></svg>',
            )
        ]

    html = _body(render_html(_MERMAID_SOURCE, "t", mermaid_renderer=renderer))

    assert '<figure class="mermaid-diagram">' in html
    assert "alert" not in html and "onload" not in html
    assert "safe" in html


def test_the_mermaid_theme_swap_and_print_rules_are_in_the_stylesheet() -> None:
    html = render_html("x", "t")
    style = html[html.index("<style>") : html.index("</style>")]

    dark_at = style.index("@media (prefers-color-scheme: dark)")
    print_at = style.index("@media print")
    dark = style[dark_at:print_at]
    printed = style[print_at:]
    # Dark swaps the two diagrams; print forces the light one back.
    assert ".mermaid-light { display: none; }" in dark
    assert ".mermaid-dark { display: block; }" in dark
    assert ".mermaid-light { display: block; }" in printed
    assert ".mermaid-dark { display: none; }" in printed
    assert ".mermaid-diagram" in printed


def _corpus(name: str) -> str:
    return (CORPUS / name).read_text(encoding="utf-8")
