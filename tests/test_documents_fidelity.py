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
    # Fenced code keeps its language class and its indentation.
    assert 'class="language-python"' in html
    assert "    return 1" in html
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


def _corpus(name: str) -> str:
    return (CORPUS / name).read_text(encoding="utf-8")
