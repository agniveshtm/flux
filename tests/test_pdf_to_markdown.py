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


def test_a_bullet_with_no_marker_is_read_from_the_hanging_indent(
    tmp_path: Path,
) -> None:
    """Chromium draws the bullet through CSS ::marker, not the text layer.

    The marker never reaches the PDF's text, so the only signal left is the
    hanging indent: body text sits at the page margin, a list item starts about
    one em further in.
    """
    runs = [
        ("Body text at the margin.", 10, 72, 760),
        ("first item", 10, 100, 730),
        ("second item", 10, 100, 716),
        ("Another body paragraph line here.", 10, 72, 680),
    ]
    markdown = pdf_to_markdown(write_pdf(tmp_path / "indent.pdf", runs))

    # Exact lines, not substrings: a leading tab would make a first-level item
    # a nested one, and "- first item" in "\t- first item" would still pass.
    assert markdown.splitlines() == [
        "Body text at the margin.",
        "",
        "- first item",
        "- second item",
        "",
        "Another body paragraph line here.",
    ]


def test_a_list_heavy_page_keeps_its_list(tmp_path: Path) -> None:
    """The margin is the leftmost text on the page, not the most common edge.

    Four items against one prose line make the items the modal left edge; taking
    that as the margin would leave every item with zero indent and flatten the
    whole page into one paragraph.
    """
    runs = [
        ("One intro line.", 10, 72, 760),
        ("alpha", 10, 100.4, 730),
        ("beta", 10, 100.4, 716),
        ("gamma", 10, 100.4, 702),
        ("delta", 10, 100.4, 688),
    ]
    markdown = pdf_to_markdown(write_pdf(tmp_path / "heavy.pdf", runs))

    assert markdown.splitlines() == [
        "One intro line.",
        "",
        "- alpha",
        "- beta",
        "- gamma",
        "- delta",
    ]


def test_nesting_depth_comes_from_the_measured_indent(tmp_path: Path) -> None:
    """One indent step is ~30pt at this size, not the 17.5pt a 1.75em divisor assumes.

    The first-level item's indent is the unit: a longer indent nests in multiples
    of it, which is what keeps "nested bullet" one level in rather than three.
    """
    runs = [
        ("Body text at the margin.", 10, 72, 760),
        ("first bullet", 10, 100.4, 730),
        ("nested bullet", 10, 129.2, 716),
        ("Another body line here.", 10, 72, 680),
    ]
    markdown = pdf_to_markdown(write_pdf(tmp_path / "nested.pdf", runs))

    assert markdown.splitlines() == [
        "Body text at the margin.",
        "",
        "- first bullet",
        "\t- nested bullet",
        "",
        "Another body line here.",
    ]


def test_a_small_print_line_stays_prose_and_sets_no_unit(tmp_path: Path) -> None:
    """An 8pt caption indented 12pt clears 1.2em of its own size but is no list.

    Twelve points is nowhere near a list's nesting step, so the line must stay a
    paragraph - and it must not become the unit either, or the normal 28pt
    first-level list indent would measure as two units and tab-nest.
    """
    runs = [
        ("Body text for size.", 16, 72, 790),
        ("Small print caption.", 8, 84, 760),
        ("first item", 16, 100.4, 720),
        ("nested item", 16, 129.2, 704),
        ("Another body line here.", 16, 72, 660),
    ]
    markdown = pdf_to_markdown(write_pdf(tmp_path / "smallprint.pdf", runs))

    assert markdown.splitlines() == [
        "Body text for size.",
        "",
        "Small print caption.",
        "",
        "- first item",
        "\t- nested item",
        "",
        "Another body line here.",
    ]


def test_a_small_print_item_does_not_set_the_nesting_unit(tmp_path: Path) -> None:
    """An indented 8pt line that does clear the step is still not the unit.

    At 20pt in it is a list item by the step rule, but the unit belongs to the
    body-sized list: without that, the nested 16pt item measures 57pt against a
    20pt unit and comes back three levels deep.
    """
    runs = [
        ("Body text for size.", 16, 72, 790),
        ("Small print indented 20.", 8, 92, 760),
        ("first item", 16, 100.4, 720),
        ("nested item", 16, 129.2, 704),
        ("Another body line here.", 16, 72, 660),
    ]
    markdown = pdf_to_markdown(write_pdf(tmp_path / "smallprint2.pdf", runs))

    assert markdown.splitlines() == [
        "Body text for size.",
        "",
        "- Small print indented 20.",
        "- first item",
        "\t- nested item",
        "",
        "Another body line here.",
    ]


def test_a_sub_point_line_cannot_set_the_nesting_unit(tmp_path: Path) -> None:
    """Issue #70: the nesting divisor is a measurement, and its scale was the page's.

    `first_level` is the smallest indent among the lines that clear 1.2em of
    their *own* size, so one run drawn at 0.1pt and sitting 0.9pt inside the
    margin became the unit for the whole page - and every later item's depth
    was then that 0.9pt measured into its own indent, which is a multiplier
    the file's author picks on `"\\t" * (depth - 1)`. Half the body size is the
    floor for a unit, so this line sets nothing: the caption is the remaining
    candidate and sets the scale, and a 6pt line indented 20,000pt is read at
    the first level instead of as deep as the ratio allows.
    """
    runs = [
        ("Body text at the margin.", 10, 72, 760),
        ("x", 0.1, 72.9, 740),
        ("far indented caption", 6, 20000, 700),
    ]
    markdown = pdf_to_markdown(write_pdf(tmp_path / "subpoint.pdf", runs))

    tabs = [len(line) - len(line.lstrip("\t")) for line in markdown.splitlines()]
    assert max(tabs) == 0, markdown
    assert markdown.splitlines()[-1] == "- far indented caption"


def test_nesting_depth_is_capped_however_far_a_line_is_indented(
    tmp_path: Path,
) -> None:
    """The depth is a ratio of two measured numbers, so the cap bounds the string.

    A line indented 40 steps in is read as eight: seven tabs is the deepest
    Markdown this recovers, and `"\\t" * (depth - 1)` can then never be longer
    than the cap however the page is drawn.
    """
    runs = [
        ("Body text for size.", 10, 72, 760),
        ("first item", 10, 100.4, 730),
        # Forty nesting steps at the measured 28.4pt first level.
        ("far item", 10, 72 + 28.4 * 40, 716),
    ]
    markdown = pdf_to_markdown(write_pdf(tmp_path / "deep.pdf", runs))

    assert markdown.splitlines() == [
        "Body text for size.",
        "",
        "- first item",
        "\t" * 7 + "- far item",
    ]


def test_a_style_change_inside_a_word_adds_no_space(tmp_path: Path) -> None:
    """A bold fragment in the middle of a word is one word, not three.

    The three runs are set where the typesetter put them: the bold run starts
    where the plain run ends, so there is no gap for a space.
    """
    runs = [
        ("Body text for size.", 10, 72, 760),
        ("A word with un", 10, 72, 720),
        ("believ", 10, 137, 720, "bold"),
        ("able inside it.", 10, 166, 720),
    ]
    markdown = pdf_to_markdown(write_pdf(tmp_path / "midword.pdf", runs))

    assert "A word with un**believ**able inside it." in markdown, markdown


def test_a_short_anonymous_font_line_is_still_code() -> None:
    """A one-glyph code line cannot be measured, so the page's font decides it.

    Chromium's code font has an empty base and family name and a closing brace
    is a single text object: the advance heuristic has nothing to judge. Once an
    anonymous line on the page measures as monospace, the font is the code face
    and the short line is code too - otherwise "}" ends the fence early.
    """
    from flux.services.documents import (
        _Run,
        _anonymous_font_is_code,
        _merge_line,
    )

    def run(text: str, left: float) -> _Run:
        return _Run(
            text=text, size=14.4, bold=False, italic=False, mono=False,
            left=left, right=left + 6.0, top=700.0, anonymous=True,
        )

    code_line = [run(ch, 72 + i * 6.0) for i, ch in enumerate("def f():")]
    brace = [run("}", 72.0)]

    assert _anonymous_font_is_code([code_line, brace]) is True
    assert _merge_line(brace, anonymous_code=True)[2] is True
    # Without an established anonymous code face a lone glyph is not code.
    assert _merge_line(brace)[2] is False


def test_code_indentation_comes_from_the_line_offset(tmp_path: Path) -> None:
    """Chromium draws no glyph for a code line's leading spaces.

    Indentation is only a position, so it is recovered in glyph cells from the
    block's own left edge - otherwise a fenced block comes back flush left.
    """
    runs = [
        ("Intro prose.", 10, 72, 760),
        ("de", 10, 72, 720, "mono"),
        ("f f():", 10, 84, 720, "mono"),
        ("if", 10, 96, 706, "mono"),
        (" True:", 10, 108, 706, "mono"),
        ("re", 10, 120, 692, "mono"),
        ("turn 1", 10, 132, 692, "mono"),
        ("Trailing prose.", 10, 72, 660),
    ]
    markdown = pdf_to_markdown(write_pdf(tmp_path / "cells.pdf", runs))

    assert (
        "```\ndef f():\n    if True:\n        return 1\n```" in markdown
    ), markdown
    assert "Intro prose." in markdown and "Trailing prose." in markdown


def test_a_monospace_line_is_detected_by_uniform_advances() -> None:
    """The embedded code font is anonymous, so the metrics have to say it.

    Chromium embeds the code font with an empty base and family name (and
    FPDFFont_GetFlags fails on it), so no font name can match. The heuristic is
    tested on runs directly: a monospace line advances the same distance per
    glyph, a proportional one does not.
    """
    from flux.services.documents import _Run, _looks_monospace

    def run(text: str, left: float) -> _Run:
        return _Run(
            text=text, size=14.4, bold=False, italic=False, mono=False,
            left=left, right=left + 5.0, top=700.0,
        )

    mono = [run(ch, 72 + i * 6.0) for i, ch in enumerate("def f():")]
    prose = [run(ch, x) for ch, x in zip("ilWm", (72.0, 76.0, 82.0, 99.0))]

    assert _looks_monospace(mono) is True
    assert _looks_monospace(prose) is False
    # Too few runs to judge.
    assert _looks_monospace(mono[:3]) is False
