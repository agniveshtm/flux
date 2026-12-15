"""Document conversion gates and renderers (Phase 3, Markdown first).

Capability gating follows `services/ffmpeg.py`: availability is a probed fact
and every format list in the app is derived from it, so a build without the
library offers no document formats instead of failing at conversion time.

The probe uses `importlib.util.find_spec`, which reports whether the package is
installed *without importing it*. That matters twice over: the library stays off
the startup path (it is imported inside the renderers, which run only when a
document is actually converted), and the gate needs no import to answer.
"""

from __future__ import annotations

import html
import unicodedata
from importlib.util import find_spec

# .md is the everyday extension; .markdown is the unabbreviated one some editors
# still write. Both are the same format, and `md` is the canonical output-style
# name - the same relationship `jpg`/`jpeg` has in the image converter.
MARKDOWN_INPUT_FORMATS = ("md", "markdown")
PDF_INPUT_FORMATS = ("pdf",)

# HTML is the rich rendering of Markdown, so only the Markdown converter writes
# it. Plain text is a *different operation* with a different set of inputs - the
# same walk over Markdown, and text extraction from a PDF - so it has its own
# converter; `txt` can only have one writer (see the ADR of 2026-12-12).
MARKDOWN_OUTPUT_FORMATS = ("html",)
TEXT_OUTPUT_FORMATS = ("txt",)

# Tables, strikethrough, task lists and footnotes are the parts of GitHub
# Flavored Markdown a README or a notes file actually uses, and mistune ships
# all four as optional plugins inside the package - no second dependency.
MARKDOWN_PLUGINS = ("table", "strikethrough", "task_lists", "footnotes")


def markdown_available() -> bool:
    """Whether the Markdown renderer is installed in this build."""
    try:
        return find_spec("mistune") is not None
    except (ImportError, ValueError):
        return False


def pdf_available() -> bool:
    """Whether the PDF reader is installed in this build."""
    try:
        return find_spec("pypdfium2") is not None
    except (ImportError, ValueError):
        return False


def pdf_to_text(source: Path) -> str:
    """Extract a PDF's text layer, page by page, in reading order.

    Returns an empty string when the document has no text layer at all - a
    scanned page is pixels, not characters. Callers must report that rather than
    write a blank file that looks like a successful conversion.

    The extraction itself is deliberately plain: text order within a page comes
    from the PDF, and no attempt is made to recover paragraphs or headings. That
    is the Markdown reconstruction's job (a later subphase), and mixing the two
    would make a "text" output full of invented structure.
    """
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(str(source))
    try:
        pages: list[str] = []
        for index in range(len(document)):
            text = document[index].get_textpage().get_text_range()
            if not text:
                continue
            # One blank line between pages, none inside them: a page break is
            # information, the trailing whitespace of a line is not.
            cleaned = "\n".join(
                line.rstrip() for line in _strip_control(text).splitlines()
            ).strip()
            if cleaned:
                pages.append(cleaned)
    finally:
        document.close()
    return "\n\n".join(pages)


def _strip_control(text: str) -> str:
    """Drop the control codes PDFium emits for glyphs it cannot map.

    An unmapped glyph comes back as a C0 control code rather than nothing, which
    would otherwise be written into the converted file.

    Only control codes are removed — `unicodedata.category` "Cc". `isprintable()`
    would be shorter but wrong: it also excludes Unicode *format* characters such
    as ZWNJ (U+200C) and ZWJ (U+200D), which are ordinary orthography in Persian,
    Arabic and every Indic script. Stripping those silently glues words together
    in the converted text, in exactly the documents whose text is hardest to
    check by eye.
    """
    return "".join(
        char
        for char in text
        if char in "\t\n\r" or unicodedata.category(char) != "Cc"
    )


def render_html(source: str, title: str) -> str:
    """Render Markdown to one standalone HTML document.

    Raw HTML in the source is **escaped, not passed through**. mistune leaves
    `<script>` and `<img onerror=...>` untouched by default, which is right for
    a general renderer and wrong here: Flux is itself a WebView with `FluxAPI`
    bound to it, so a converted document opened in a browser must not be able to
    carry script, and the app must never load one into its own page. Escaping
    costs nothing a Markdown author wants - GFM syntax all comes from the
    plugins, not from inline tags.

    The CSS is inlined because the output is a file the user opens somewhere
    else; a `<link>` would be a network request, and Flux promises none. For the
    same reason **remote images are not emitted as `<img>`** — see
    `_html_renderer`.
    """
    import mistune

    renderer = mistune.create_markdown(
        renderer=_html_renderer(), plugins=list(MARKDOWN_PLUGINS)
    )
    body = renderer(source)
    return _HTML_DOCUMENT.format(title=html.escape(title), body=body)


# Schemes that make an image a network fetch when the exported file is opened.
_REMOTE_IMAGE_PREFIXES = ("http://", "https://", "//")


def _is_remote_image(url: object) -> bool:
    return str(url).strip().lower().startswith(_REMOTE_IMAGE_PREFIXES)


def _html_renderer():
    """mistune's HTML renderer, with remote images turned back into text.

    Escaping raw HTML is not enough on its own: `![x](https://tracker/p.png)` is
    *Markdown* markup, not inline HTML, so it renders as a live `<img>` — and
    opening the exported file then fetches that URL, telling a third party who
    read the document and from which address. A converted file must not phone
    home, so a remote image becomes its alt text, visibly marked as an image
    that was not embedded. A relative path is left alone: it is a local file the
    user already has, and it costs nothing.

    `escape=True` stays on the renderer, which is why it is constructed here
    rather than passed to `create_markdown` — an explicit renderer instance owns
    that decision.
    """
    import mistune

    class _StandaloneRenderer(mistune.HTMLRenderer):
        def image(self, text: str, url: str, title: str | None = None) -> str:
            if _is_remote_image(url):
                label = mistune.util.escape((text or "").strip() or "image")
                return f"[image: {label}]"
            return super().image(text, url, title)

    return _StandaloneRenderer(escape=True)


def render_text(source: str) -> str:
    """Render Markdown to plain text, from the same parse.

    The AST is walked for text rather than the HTML being stripped, so there is
    no second renderer, no regex over markup, and no way for a tag to survive
    into the output as literal angle brackets.
    """
    import mistune

    tree = mistune.create_markdown(
        renderer="ast", plugins=list(MARKDOWN_PLUGINS)
    )(source)
    chunks: list[str] = []
    _walk(tree, chunks)
    return _tidy("".join(chunks))


# Block-level tokens that end a line in plain text. Inline tokens (emphasis,
# strong, link, codespan) contribute their text and nothing else.
_BLOCK_BREAK = frozenset(
    {
        "heading",
        "paragraph",
        "block_code",
        "block_quote",
        "list_item",
    }
)

# Raw-HTML tokens, discarded on the way to plain text (see _walk).
_HTML_TOKENS = frozenset({"block_html", "inline_html"})

# mistune's AST puts the header cells straight under `table_head` while body
# rows get a `table_row` wrapper, so both shapes have to be read as a row -
# otherwise the header renders as its cells glued together ("AB").
_TABLE_ROW_TOKENS = frozenset({"table_row", "table_head"})


def _walk(token: object, out: list[str]) -> None:
    if isinstance(token, list):
        for child in token:
            _walk(child, out)
        return
    if not isinstance(token, dict):
        return

    kind = token.get("type")
    if kind == "blank_line":
        return
    if kind == "linebreak":
        out.append("\n")
        return

    if kind in {"text", "codespan", "block_code"}:
        out.append(token.get("raw") or "")
    elif kind in _HTML_TOKENS:
        # Raw HTML is markup, not prose, so it is dropped rather than echoed.
        # A `.txt` can't execute anything, but a notes file that carries a
        # <script> block would otherwise turn into code in the middle of the
        # text, which is not what "plain text" means. HTML output escapes it
        # instead - see render_html.
        return
    elif kind in _TABLE_ROW_TOKENS:
        out.append(_table_row(token))
        out.append("\n")
        return

    children = token.get("children")
    if children:
        _walk(children, out)
    if _ends_block(kind):
        out.append("\n")


def _ends_block(kind: str) -> bool:
    # `task_lists` renames list_item to task_list_item, so matching the exact
    # names would silently glue a checklist to the block after it ("doneprint").
    # Any token that is an item of a list ends a line, whichever plugin named it.
    return kind in _BLOCK_BREAK or kind.endswith("list_item")


def _table_row(token: dict) -> str:
    cells: list[str] = []
    for child in token.get("children") or []:
        buffer: list[str] = []
        _walk(child.get("children") or [], buffer)
        cells.append("".join(buffer).strip())
    return " | ".join(cells)


def _tidy(text: str) -> str:
    """Trim trailing whitespace and blank runs, but **never** leading spaces.

    Fenced code arrives with its indentation intact and that is the only thing
    carrying its structure in plain text: stripping every line turned
    "    if True:" into "if True:" and made every Python sample in a converted
    README wrong. Prose never carries leading whitespace of its own — the block
    walk joins runs with single spaces — so leaving indentation alone costs
    nothing outside code.
    """
    lines = [line.rstrip() for line in text.splitlines()]
    # Collapse the runs of blank lines the block breaks leave behind, so the
    # output reads as a document rather than as markup with the tags removed.
    collapsed: list[str] = []
    for line in lines:
        if not line and (not collapsed or not collapsed[-1]):
            continue
        collapsed.append(line)
    while collapsed and not collapsed[-1]:
        collapsed.pop()
    if not collapsed:
        return ""
    return "\n".join(collapsed) + "\n"


_HTML_DOCUMENT = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{
    margin: 0;
    padding: 2.5rem 1.25rem;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 16px;
    line-height: 1.65;
    color: #17171a;
    background: #ffffff;
  }}
  main {{ max-width: 44rem; margin: 0 auto; }}
  h1, h2, h3, h4 {{ line-height: 1.25; margin: 2rem 0 0.75rem; }}
  h1 {{ font-size: 1.9rem; }}
  h2 {{ font-size: 1.45rem; }}
  h3 {{ font-size: 1.2rem; }}
  p, ul, ol, table, pre, blockquote {{ margin: 0 0 1rem; }}
  a {{ color: #c0304a; }}
  code {{
    font-family: ui-monospace, "SFMono-Regular", "Cascadia Code", Consolas, monospace;
    font-size: 0.9em;
    background: #f4f4f6;
    padding: 0.1em 0.3em;
    border-radius: 0.25rem;
  }}
  pre {{ background: #f4f4f6; padding: 1rem; border-radius: 0.5rem; overflow-x: auto; }}
  pre code {{ background: none; padding: 0; }}
  blockquote {{ margin-left: 0; padding-left: 1rem; border-left: 3px solid #d6d6dd; color: #55555e; }}
  table {{ border-collapse: collapse; width: 100%; }}
  th, td {{ border: 1px solid #d6d6dd; padding: 0.4rem 0.6rem; text-align: left; }}
  th {{ background: #f4f4f6; }}
  img {{ max-width: 100%; }}
  @media (prefers-color-scheme: dark) {{
    body {{ color: #ececf1; background: #131316; }}
    a {{ color: #ff7d92; }}
    code, pre, th {{ background: #1e1e22; }}
    blockquote {{ border-left-color: #3a3a42; color: #a9a9b4; }}
    th, td {{ border-color: #3a3a42; }}
  }}
</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
"""
