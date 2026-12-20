"""PDF -> Markdown: what the structure inference recovers, and what it does not.

The fixtures are built by `pdf_fixture` with explicit font names - Helvetica for
body, Helvetica-Bold, Helvetica-Oblique and Courier - because the inference
reads the font to decide what is bold, italic and code. Every case here is one
row of issue #50's recovery table.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from flux.services.documents import pdf_to_markdown
from pdf_fixture import write_pdf


def _markdown(tmp_path: Path, runs: list[tuple], name: str = "doc.pdf") -> str:
    return pdf_to_markdown(write_pdf(tmp_path / name, runs))


def test_headings_come_from_font_size(tmp_path: Path) -> None:
    markdown = _markdown(
        tmp_path,
        [
            ("Document Title", 20, 72, 780),
            ("Body text of the document.", 10, 72, 740),
            ("A Section", 15, 72, 700),
            ("More body text here.", 10, 72, 660),
        ],
    )
    assert markdown.startswith("# Document Title")
    assert "## A Section" in markdown
    # The body text is not promoted to a heading.
    assert "Body text of the document." in markdown
    assert "### More body text here." not in markdown


def test_bold_italic_and_code_come_from_the_font_name(tmp_path: Path) -> None:
    markdown = _markdown(
        tmp_path,
        [
            ("A sentence with ", 10, 72, 720),
            ("bold words", 10, 180, 720, "bold"),
            (" and ", 10, 250, 720),
            ("italic words", 10, 280, 720, "italic"),
            (" plus ", 10, 350, 720),
            ("inlined", 10, 390, 720, "mono"),
            (" afterwards.", 10, 450, 720),
        ],
    )
    assert "**bold words**" in markdown
    assert "*italic words*" in markdown
    assert "`inlined`" in markdown


def test_a_monospace_block_becomes_a_fenced_code_block(tmp_path: Path) -> None:
    markdown = _markdown(
        tmp_path,
        [
            ("Intro prose.", 10, 72, 760),
            ("def f():", 10, 72, 720, "mono"),
            ("    return 1", 10, 72, 706, "mono"),
            ("Trailing prose.", 10, 72, 660),
        ],
    )
    assert "```\ndef f():" in markdown
    assert "return 1" in markdown
    assert markdown.count("```") == 2
    # Prose either side is not swallowed into the fence.
    assert "Intro prose." in markdown and "Trailing prose." in markdown


def test_lists_keep_their_markers_and_stay_tight(tmp_path: Path) -> None:
    markdown = _markdown(
        tmp_path,
        [
            ("Body text for size.", 10, 72, 760),
            ("- first bullet", 10, 72, 720),
            ("- second bullet", 10, 72, 706),
            ("1. numbered item", 10, 72, 680),
        ],
    )
    assert "- first bullet\n- second bullet" in markdown
    assert "1. numbered item" in markdown


def test_wrapped_lines_are_rejoined_into_one_paragraph(tmp_path: Path) -> None:
    markdown = _markdown(
        tmp_path,
        [
            ("Body text for size.", 10, 72, 780),
            ("A paragraph that wraps onto", 10, 72, 740),
            ("a second line here.", 10, 72, 726),
        ],
    )
    assert "A paragraph that wraps onto a second line here." in markdown
    # And the two lines are not separate paragraphs.
    assert "onto\n\na second" not in markdown


def test_a_hyphenated_word_split_across_lines_is_healed() -> None:
    # Exercised on the healer rather than through a PDF: PDFium reports a
    # trailing hyphen in this fixture's Helvetica as an unmappable control
    # character, so the hyphen is gone before the healer sees it. Real PDFs
    # carry the hyphen itself.
    from flux.services.documents import _append_wrapped

    paragraph = ["A word that is conver-"]
    _append_wrapped(paragraph, "ted back together.")
    assert paragraph == ["A word that is converted back together."]

    # An em dash is punctuation the author wrote and keeps its space.
    paragraph = ["A clause that ends with an em dash —"]
    _append_wrapped(paragraph, "and continues.")
    assert paragraph == [
        "A clause that ends with an em dash —",
        "and continues.",
    ]


def test_a_document_with_no_text_layer_returns_empty(tmp_path: Path) -> None:
    # A scan: a real page, but nothing to read. The converter turns this into
    # "no text found" rather than an empty .md file.
    assert _markdown(tmp_path, []) == ""


def test_control_characters_from_unmapped_glyphs_are_dropped(tmp_path: Path) -> None:
    # PDFium emits a C0 code for a glyph it cannot map; it must not reach the
    # converted text. (A hyphen in this fixture's Helvetica does exactly that.)
    markdown = _markdown(
        tmp_path,
        [("Body text for size.", 10, 72, 780), ("ends with a hyphen-", 10, 72, 740)],
    )
    assert "\x02" not in markdown
    assert "hyphen" in markdown


def test_h4_to_h6_are_not_recovered(tmp_path: Path) -> None:
    # A documented limit: h4-h6 are indistinguishable from body text by size,
    # so a slightly larger run stays prose rather than becoming a wrong heading.
    markdown = _markdown(
        tmp_path,
        [
            ("Body text for size.", 10, 72, 740),
            ("Slightly larger", 11, 72, 700),
        ],
    )
    assert "### Slightly larger" not in markdown
    assert "Slightly larger" in markdown


def test_glyph_level_runs_join_into_words(tmp_path: Path) -> None:
    """Chromium writes one text object per glyph; words must still join.

    The positions below are the ones measured from a real print of
    "# Quarterly Report": runs of one or two glyphs, the word space carried as
    a *trailing* space on the last glyph of the word ("y " then "R"), and the
    glyph boxes so tight that no gap shows where the space was. Joining runs
    with a space spelled every word out letter by letter; collapsing each run
    with split() glued the words together.
    """
    measured = [
        ("Q", 30.4, 75.0), ("u", 30.4, 91.7), ("a", 30.4, 104.1),
        ("r", 30.4, 116.4), ("t", 30.4, 124.6), ("e", 30.4, 133.2),
        ("rl", 30.4, 145.4), ("y ", 30.4, 158.7),
        ("R", 30.4, 170.2), ("e", 30.4, 190.4), ("po", 30.4, 202.6),
        ("r", 30.4, 229.0), ("t", 30.4, 237.2),
    ]
    runs = [("Body text for size.", 16.0, 74.9, 700)]
    for glyph, size, left in measured:
        runs.append((glyph, int(size), left, 760))

    markdown = pdf_to_markdown(write_pdf(tmp_path / "glyphs.pdf", runs))

    assert "# Quarterly Report" in markdown, markdown
    assert "QuarterlyReport" not in markdown
    assert "Q u a r t e r" not in markdown
