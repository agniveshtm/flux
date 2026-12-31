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
import io
import re
import unicodedata
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from importlib.util import find_spec
from urllib.parse import unquote

# .md is the everyday extension; .markdown is the unabbreviated one some editors
# still write. Both are the same format, and `md` is the canonical output-style
# name - the same relationship `jpg`/`jpeg` has in the image converter.
MARKDOWN_INPUT_FORMATS = ("md", "markdown")
PDF_INPUT_FORMATS = ("pdf",)
# .html and its old three-letter spelling .htm are one format read the same way.
HTML_INPUT_FORMATS = ("html", "htm")
DOCX_INPUT_FORMATS = ("docx",)

# HTML is the rich rendering of Markdown, so only the Markdown converter writes
# it. Plain text is a *different operation* with a different set of inputs - the
# same walk over Markdown, and text extraction from a PDF - so it has its own
# converter; `txt` can only have one writer (see the ADR of 2026-12-12).
MARKDOWN_OUTPUT_FORMATS = ("html",)
TEXT_OUTPUT_FORMATS = ("txt",)
# Markdown as an *output* only: inferred from a PDF, converted from HTML. A
# `.md` row never offers it back, because a file is never a target of itself.
MARKDOWN_SOURCE_OUTPUT_FORMATS = ("md",)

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


def html_reader_available() -> bool:
    """Whether HTML can be read into Markdown in this build.

    `markdownify` does the walk; BeautifulSoup is its parser and arrives with
    it. Gated like every other document library: a build without it simply
    offers no `.html` row instead of failing at conversion time.
    """
    try:
        return find_spec("markdownify") is not None
    except (ImportError, ValueError):
        return False


def docx_reader_available() -> bool:
    """Whether DOCX can be read into Markdown in this build.

    `mammoth` is the DOCX reader and it is pure Python - no lxml, no
    python-docx, no packaging hook. Its output goes through the same
    markdownify pipeline as the HTML input, so this row needs the HTML
    reader's library too: without it mammoth's HTML could not become Markdown.
    """
    try:
        return find_spec("mammoth") is not None and find_spec("markdownify") is not None
    except (ImportError, ValueError):
        return False


def highlight_available() -> bool:
    """Whether Pygments is installed in this build.

    Highlighting is an enhancement rather than a format gate: a build without
    Pygments still renders Markdown, HTML and PDF, it only leaves code blocks
    as plain monospace text. The probe follows the other document libraries
    and uses `find_spec` so Pygments stays off the startup path.
    """
    try:
        return find_spec("pygments") is not None
    except (ImportError, ValueError):
        return False


# Ceiling on what one document conversion will allocate. Readings that happen
# in a single allocation - a text file read whole, a DOCX whose OOXML parts the
# zip expands for mammoth - take their size from the file's author, and every
# conversion runs inside the one process that also drives the window, so an
# unbounded one takes the whole app's working set with it. 256 MB is far past
# any document a user converts on purpose and far short of what the process can
# afford, which is the same reasoning `window._MAX_PREVIEW_BYTES` follows.
DOCUMENT_MAX_BYTES = 256 * 1024 * 1024


class DocumentTooLargeError(ValueError):
    """A document is bigger than the conversion path will allocate for it.

    A ValueError rather than an OSError: the file was readable, so this is a
    refusal about its size and not a failed read, and the message names the
    limit rather than an errno.
    """


def _read_text_bounded(source: Path) -> str:
    """Read a whole text document, refusing one past `DOCUMENT_MAX_BYTES`.

    One bounded read, not `read_text()`: `read_text()` allocates the whole file
    before the caller gets a chance to look at its size. Reading `cap + 1`
    bytes is what tells the two cases apart - a shorter result is the whole
    file, anything longer is the refusal (the same test `window.py` makes on a
    preview).

    Decoding goes through a text wrapper so a normal-size file comes back
    exactly as `read_text` would have given it: the BOM dropped, undecodable
    bytes replaced, and universal newlines - a `.txt` written by a Windows
    editor is CRLF and the Markdown output is not.
    """
    cap = DOCUMENT_MAX_BYTES
    with source.open("rb") as handle:
        data = handle.read(cap + 1)
    if len(data) > cap:
        raise DocumentTooLargeError(f"document is larger than {cap} bytes")
    with io.TextIOWrapper(
        io.BytesIO(data), encoding="utf-8-sig", errors="replace"
    ) as text:
        return text.read()


def _check_docx_expansion(source: Path) -> None:
    """Refuse a DOCX whose parts would expand past the decompression cap.

    `mammoth.convert_to_html` hands the open file straight to `zipfile`,
    inflates each OOXML part and parses it into a full `xml.dom.minidom` tree
    (`mammoth/docx/xmlparser.py`), so a few-KB archive that describes gigabytes
    of parts is an allocation the author chose and the app pays for.

    The sum of the archive's *declared* `file_size`s is the number to bound,
    and it is a bound rather than a hint: CPython's `zipfile` truncates every
    member at exactly that count (`ZipExtFile._read1` slices `data[:self._left]`
    with `_left` seeded from `file_size`), so no part can inflate past what the
    central directory promises. A part that overstates its size is refused here
    before anything is inflated; one that understates it comes back short and
    fails zipfile's CRC check instead of exhausting memory.
    """
    cap = DOCUMENT_MAX_BYTES
    with zipfile.ZipFile(source) as archive:
        declared = sum(info.file_size for info in archive.infolist())
    if declared > cap:
        raise DocumentTooLargeError(
            f"the archive expands to more than {cap} bytes"
        )


def html_to_markdown(source: Path) -> str:
    """Reconstruct Markdown from an HTML document, pipe tables included.

    Only the body is read - a ``<head>`` carries the document title and the
    stylesheet, neither of which is content a reader wrote.
    """
    return _html_to_markdown(_read_text_bounded(source))


def docx_to_markdown(source: Path) -> str:
    """Reconstruct Markdown from a DOCX document through mammoth's HTML.

    mammoth maps Word's own styles onto semantic HTML - headings, bold and
    italic, bullet and numbered lists, tables - and the HTML reader that
    already exists does the rest, so DOCX and HTML share one Markdown pipeline.
    mammoth carries no native code: the 10.14 MB python-docx + lxml route is
    what a *writer* (``md -> docx``) would cost, not a reader.

    The archive is measured before it is parsed, because how much it expands is
    its author's choice and mammoth turns all of it into a DOM tree.
    """
    import mammoth

    _check_docx_expansion(source)
    with source.open("rb") as handle:
        result = mammoth.convert_to_html(handle)
    return _html_to_markdown(result.value)


def _html_to_markdown(html: str) -> str:
    """HTML to Markdown: the shared tail of the HTML and DOCX readers.

    `markdownify` converts the body: headings become ATX, lists keep their
    markers, code stays fenced, and a `<table>` comes back as a pipe table.
    Task-list checkboxes get their own converter because markdownify drops a
    bare `<input>` and a task list is not a bullet without its `[x]`/`[ ]`.
    """
    import markdownify
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    body = soup.body or soup

    class _Converter(markdownify.MarkdownConverter):
        def convert_input(self, el, text, parent_tags):  # noqa: N802 - API name
            if el.get("type") == "checkbox":
                return "[x] " if el.has_attr("checked") else "[ ] "
            return super().convert_input(el, text, parent_tags)

    text = _Converter(
        heading_style="ATX",
        bullets="-",
        wrap=False,
        # A DOCX table arrives as `<td>` cells only (mammoth never emits
        # `<th>`), so without this the pipe table gets an empty header row
        # above the data. An HTML table that has a `<thead>` is untouched.
        table_infer_header=True,
    ).convert(str(body))
    lines = [line.rstrip() for line in text.strip().splitlines()]
    return "\n".join(lines) + "\n"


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


def render_html(
    source: str,
    title: str,
    base_dir: Path | None = None,
    mermaid_renderer: Callable[[list[str]], list[tuple[str, str] | None]] | None = None,
) -> str:
    """Render Markdown to one standalone HTML document.

    Raw HTML in the source is **escaped, not passed through**. mistune leaves
    `<script>` and `<img onerror=...>` untouched by default, which is right for
    a general renderer and wrong here: Flux is itself a WebView with `FluxAPI`
    bound to it, so a converted document opened in a browser must not be able to
    carry script, and the app must never load one into its own page. Escaping
    costs nothing a Markdown author wants - GFM syntax all comes from the
    plugins, not from inline tags.

    `base_dir` is the directory of the source document. Relative image paths
    resolve against it (a `<base>` tag) rather than against wherever the output
    happens to land - that is what a user with an `images/` folder beside their
    README expects, and the print view needs the same anchor.

    The CSS is inlined because the output is a file the user opens somewhere
    else; a `<link>` would be a network request, and Flux promises none. For the
    same reason **remote images are not emitted as `<img>`** — see
    `_html_renderer`.

    A `mermaid` fence becomes an inline SVG pair (light and dark, swapped by CSS
    with print forced light) when `mermaid_renderer` is given and returns
    `(light_svg, dark_svg)` pairs; without a renderer - or when it raises,
    returns `None`, or produces markup the sanitizer rejects - the block stays
    the plain source code block. The renderer is injected so `render_html`
    itself stays synchronous and GUI-free; `MarkdownConverter` supplies the
    hidden-WebView2 one.
    """
    import mistune

    mermaid_blocks: list[str] | None = [] if mermaid_renderer is not None else None
    renderer = mistune.create_markdown(
        renderer=_html_renderer(mermaid_blocks), plugins=list(MARKDOWN_PLUGINS)
    )
    body = renderer(source)
    if mermaid_blocks:
        body = _inline_mermaid(body, mermaid_blocks, mermaid_renderer)
    base = ""
    if base_dir is not None:
        href = html.escape(base_dir.resolve().as_uri().rstrip("/") + "/", quote=True)
        base = f'<base href="{href}">\n'
    syntax_light, syntax_dark = _syntax_css()
    return _HTML_DOCUMENT.format(
        title=html.escape(title),
        base=base,
        body=body,
        syntax_light=syntax_light,
        syntax_dark=syntax_dark,
    )


# A scheme as WHATWG spells it: a letter, then scheme characters, then a colon.
# The colon may not be preceded by `/`, `?` or `#` (none is in the character
# class), so this only matches a colon sitting in the scheme position.
_URL_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*:")

# WHATWG URL parsing strips ASCII tab and newline from anywhere in the input
# before it looks for the scheme, so a browser reads `ht<tab>tp://host` as
# `http://host`. It also removes leading and trailing C0 controls and spaces
# (U+0000-U+0020) - `.strip()` alone would leave `\x01` in place, and a browser
# would not. Both steps run here for the same reason.
_URL_IGNORED = re.compile(r"[\t\n\r]")
_C0_AND_SPACE = "".join(chr(code) for code in range(0x21))


def _is_remote_image(url: object) -> bool:
    """Whether an image URL must not be emitted as a live ``<img>``.

    The test is scheme-aware, not prefix-literal. Matching only ``http://``,
    ``https://`` and ``//`` let the degenerate spellings through: browsers
    normalise ``http:/host`` and ``http:host`` to ``http://host`` per WHATWG URL
    parsing, so ``![x](http:/tracker.example/p.png)`` stayed a live ``<img>``
    and the exported file fetched the tracker the moment it was opened.

    A URL is therefore unsafe when it starts with a slash (either spelling) or
    carries a scheme before the first ``/``, ``?`` or ``#``. What survives is
    exactly the set of relative references that cannot become a network fetch:

    * live images: ``a.png``, ``images/a.png``, ``./a.png``, ``../a.png``,
      ``a.png?v=2``, ``#anchor`` — no colon precedes their first separator;
    * alt text: ``http://host``, ``http:/host``, ``https:/x``, ``http:host``,
      ``//host/x.png`` (protocol-relative — a UNC share under ``file:``),
      ``/x.png`` (resolves against the filesystem root, never the folder the
      user's images live in), the backslash spellings ``\\/host/x.png`` and
      ``\\\\host\\x.png``, and every non-network scheme such as ``javascript:``.

    The leading-slash test runs on the percent-decoded URL as well, because
    mistune quotes the destination before the renderer sees it: a leading
    backslash arrives as ``%5C`` and would slip past a test of the raw string.
    Decoding is deliberately *not* applied to the scheme test — an encoded colon
    is not a colon to a URL parser, so ``http%3A//host`` really is a relative
    filename and stays a live image.

    Two judgement calls, both settled towards the safe side:

    * A Windows drive path — ``C:\\x.png`` or ``C:/x.png`` — is shaped exactly
      like scheme ``c:`` and so becomes alt text, even though it is a local file
      the user may well own. Nothing is given up by that: mistune's own protocol
      filter already refuses a drive-letter src and writes ``#harmful-link``, so
      the image was a broken one before this guard ever saw it. Relative Windows
      paths (``images\\a.png``) are untouched, which is how a document on disk
      actually refers to its pictures.
    * ``data:`` URIs are rejected too, though they cannot phone home. One rule
      with no allowlist is what makes this auditable, and a conformance test can
      pin it; if a document ever needs an inline base64 image back, that is a
      deliberate change of this function, not a hole left open now.
    """
    text = _URL_IGNORED.sub("", str(url)).strip(_C0_AND_SPACE)
    # mistune decodes character entities and backslash escapes in a destination
    # before the renderer sees it, but that is a parser detail and not something
    # the guard should stand on: `http&#58;//host` is `http://host` to a browser
    # whichever side of the parse it is read from. An entity can also smuggle a
    # tab or a leading control, so the two WHATWG steps run again afterwards.
    text = html.unescape(text)
    text = _URL_IGNORED.sub("", text).strip(_C0_AND_SPACE)
    if not text:
        return False
    if text[0] in "/\\" or unquote(text)[:1] in {"/", "\\"}:
        return True
    return _URL_SCHEME.match(text) is not None


def _html_renderer(mermaid_blocks: list[str] | None = None):
    """mistune's HTML renderer, with remote images turned back into text.

    Escaping raw HTML is not enough on its own: `![x](https://tracker/p.png)` is
    *Markdown* markup, not inline HTML, so it renders as a live `<img>` — and
    opening the exported file then fetches that URL, telling a third party who
    read the document and from which address. A converted file must not phone
    home, so a remote image becomes its alt text, visibly marked as an image
    that was not embedded. A relative path is left alone: it is a local file the
    user already has, and it costs nothing.

    `_is_remote_image` is the only gate on the URL, and this override is the only
    place the URL is seen, so it is the single fix. mistune's own protocol filter
    is no substitute: it admits anything whose scheme is on its safe list, which
    a degenerate `http:/host` still is, and it is the reason the guard has to
    judge the shape of the URL itself rather than trust the destination.

    `escape=True` stays on the renderer, which is why it is constructed here
    rather than passed to `create_markdown` — an explicit renderer instance owns
    that decision.

    When `mermaid_blocks` is a list, a `mermaid` fence is collected there and
    replaced by an HTML comment placeholder that `render_html` swaps for the
    rendered SVG (or the plain code block when rendering fails). With `None`
    the fence renders like any other code block, which is what a direct
    `render_html` call without a renderer gets.
    """
    import mistune

    class _StandaloneRenderer(mistune.HTMLRenderer):
        def image(self, text: str, url: str, title: str | None = None) -> str:
            if _is_remote_image(url):
                label = mistune.util.escape((text or "").strip() or "image")
                return f"[image: {label}]"
            return super().image(text, url, title)

        def block_code(self, code: str, info: str | None = None) -> str:
            lang = _code_language(info)
            if mermaid_blocks is not None and lang.lower() == "mermaid":
                mermaid_blocks.append(code)
                return f"<!--flux-mermaid-{len(mermaid_blocks) - 1}-->"
            return _code_block_html(code, lang)

    return _StandaloneRenderer(escape=True)


# Fenced info strings are whatever the author typed after the backticks. A
# language name is an identifier (`python`, `c++`, `objective-c`); anything else
# is dropped so the token can sit in a class name and a `data-lang` chip without
# ever becoming markup. The cap keeps a pathological info string from bloating
# the exported document.
_CODE_LANGUAGE = re.compile(r"[^A-Za-z0-9_+.#-]")
_CODE_LANGUAGE_MAX = 32


def _code_language(info: str | None) -> str:
    """The language token of a fenced code block, or "" when it names none."""
    if not info:
        return ""
    stripped = info.strip()
    if not stripped:
        return ""
    token = stripped.split(None, 1)[0]
    return _CODE_LANGUAGE.sub("", token)[:_CODE_LANGUAGE_MAX]


def _code_block_html(code: str, lang: str) -> str:
    """One fenced code block: chip label, language class and highlights."""
    import mistune

    highlighted = _highlight_code(code, lang)
    if highlighted is None:
        highlighted = mistune.util.escape(code)
    attrs = ""
    code_class = ""
    if lang:
        label = html.escape(lang, quote=True)
        attrs = f' data-lang="{label}"'
        code_class = f' class="language-{label}"'
    return (
        f'<div class="code-block"{attrs}><pre><code{code_class}>'
        f"{highlighted}</code></pre></div>\n"
    )


def _inline_mermaid(
    body: str,
    codes: list[str],
    renderer: Callable[[list[str]], list[tuple[str, str] | None]] | None,
) -> str:
    """Replace Mermaid placeholders with inline SVG, or with the source block.

    Every failure - the renderer raising, returning short, returning a pair the
    sanitizer rejects - falls back to the plain Mermaid code block for that
    diagram alone, so one bad fence never loses the rest of the document.
    """
    outcomes: list[object] = [None] * len(codes)
    if renderer is not None:
        try:
            rendered = list(renderer(list(codes)))
        except Exception:  # noqa: BLE001 - a failed renderer falls back to source
            rendered = []
        if len(rendered) >= len(codes):
            outcomes = rendered
    for index, code in enumerate(codes):
        marker = f"<!--flux-mermaid-{index}-->"
        figure = _mermaid_figure(outcomes[index], index + 1)
        body = body.replace(marker, figure or _code_block_html(code, "mermaid"), 1)
    return body


def _mermaid_figure(outcome: object, index: int) -> str | None:
    """Wrap one rendered diagram, or None when it cannot be inlined safely."""
    if not isinstance(outcome, (tuple, list)) or len(outcome) != 2:
        return None
    light_raw, dark_raw = outcome
    from flux.services.mermaid import sanitize_svg

    light = sanitize_svg(light_raw, f"flux-mermaid-{index}-light")
    dark = sanitize_svg(dark_raw, f"flux-mermaid-{index}-dark")
    if light is None or dark is None:
        return None
    return (
        '<figure class="mermaid-diagram">'
        f'<div class="mermaid-light">{light}</div>'
        f'<div class="mermaid-dark">{dark}</div>'
        "</figure>\n"
    )


def _highlight_code(code: str, lang: str) -> str | None:
    """Highlight `code` as `lang` with Pygments, or None to keep it plain.

    None covers every reason the plain path is the right answer: no language
    was named, Pygments is not installed in this build, the language is one
    Pygments has no lexer for (Mermaid, for instance), or highlighting raised.
    Highlighting is an enhancement, so none of those may fail a conversion.
    """
    if not lang or not highlight_available():
        return None
    try:
        return _pygments_highlight(code, lang)
    except Exception:  # noqa: BLE001 - a highlighting failure is never a failed conversion
        return None


def _pygments_highlight(code: str, lang: str) -> str:
    """The literal-import half of `_highlight_code` (Pygments may raise)."""
    from pygments import highlight
    from pygments.formatters import HtmlFormatter
    from pygments.lexers import get_lexer_by_name

    lexer = get_lexer_by_name(lang, stripnl=False, ensurenl=False)
    return highlight(code, lexer, HtmlFormatter(nowrap=True))


def _token_css(style: str) -> str:
    """Pygments' token rules for `style`, scoped to `.code-block`.

    Only the `.code-block .<token>` lines are kept. `get_style_defs` also emits
    a bare `pre { line-height: ... }` and lineno helpers, which would override
    the exported document's own layout rules.
    """
    from pygments.formatters import HtmlFormatter

    rules: list[str] = []
    for line in HtmlFormatter(style=style).get_style_defs(".code-block").splitlines():
        line = line.strip()
        if line.startswith(".code-block ."):
            rules.append("  " + line)
    return "\n".join(rules)


def _syntax_css() -> tuple[str, str]:
    """The light and dark token stylesheets, or two empty strings.

    Property names are Pygments' own: `default` is the light theme the light
    document uses and `monokai` the dark one. A broken or missing Pygments
    yields no token CSS, matching the plain code blocks it produces.
    """
    if not highlight_available():
        return "", ""
    try:
        return _token_css("default"), _token_css("monokai")
    except Exception:  # noqa: BLE001 - styling is never a failed conversion
        return "", ""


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
{base}<title>{title}</title>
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
  .code-block {{ position: relative; margin: 0 0 1rem; }}
  .code-block pre {{ margin: 0; }}
  .code-block[data-lang] pre {{ padding-top: 1.6rem; }}
  .code-block[data-lang]::before {{
    content: attr(data-lang);
    position: absolute;
    top: 0.4rem;
    right: 0.6rem;
    font-family: ui-monospace, "SFMono-Regular", "Cascadia Code", Consolas, monospace;
    font-size: 0.7rem;
    line-height: 1.4;
    color: #6a6a75;
    background: #e6e6ec;
    padding: 0.05rem 0.4rem;
    border-radius: 0.25rem;
    pointer-events: none;
  }}
  {syntax_light}
  .mermaid-diagram {{ margin: 0 0 1rem; }}
  .mermaid-diagram svg {{ display: block; max-width: 100%; height: auto; margin: 0 auto; }}
  .mermaid-dark {{ display: none; }}
  blockquote {{ margin-left: 0; padding-left: 1rem; border-left: 3px solid #d6d6dd; color: #55555e; }}
  table {{ border-collapse: collapse; width: 100%; }}
  th, td {{ border: 1px solid #d6d6dd; padding: 0.4rem 0.6rem; text-align: left; }}
  th {{ background: #f4f4f6; }}
  img {{ max-width: 100%; }}
  @media (prefers-color-scheme: dark) {{
    body {{ color: #ececf1; background: #131316; }}
    a {{ color: #ff7d92; }}
    code, pre, th {{ background: #1e1e22; }}
    .code-block[data-lang]::before {{ color: #a9a9b4; background: #2a2a31; }}
    .mermaid-light {{ display: none; }}
    .mermaid-dark {{ display: block; }}
    {syntax_dark}
    blockquote {{ border-left-color: #3a3a42; color: #a9a9b4; }}
    th, td {{ border-color: #3a3a42; }}
  }}
  /* Printing is its own layout, and this block is the fidelity contract:
     A4 with sane margins, colours kept, nothing clipped, and no heading
     stranded at the bottom of a page. Declared after the dark-mode block so
     a dark OS theme does not produce a dark PDF - the two rules have the same
     specificity and this one wins by order. */
  @media print {{
    @page {{ size: A4; margin: 18mm; }}
    body {{ padding: 0; color: #111114; background: #ffffff; }}
    main {{ max-width: none; }}
    * {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
    a {{ color: #111114; text-decoration: underline; }}
    code, pre, th {{ background: #f4f4f6; }}
    .code-block[data-lang]::before {{ color: #6a6a75; background: #e6e6ec; }}
    .mermaid-light {{ display: block; }}
    .mermaid-dark {{ display: none; }}
    {syntax_light}
    blockquote {{ border-left-color: #d6d6dd; color: #55555e; }}
    th, td {{ border-color: #d6d6dd; }}
    h1, h2, h3, h4, h5, h6 {{ break-after: avoid; page-break-after: avoid; }}
    /* A code block wraps instead of clipping: a 200-character line is normal
       in configs and URLs, and a clipped document is a failed conversion. */
    pre {{ white-space: pre-wrap; overflow-wrap: anywhere; overflow: visible; }}
    /* Cells break rather than widening the table past the page. */
    table {{ table-layout: auto; width: 100%; }}
    th, td {{ overflow-wrap: anywhere; word-break: break-word; }}
    tr, img, pre, blockquote, li, .code-block, .mermaid-diagram {{ break-inside: avoid; page-break-inside: avoid; }}
    img {{ max-width: 100%; height: auto; }}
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


# --- PDF -> Markdown --------------------------------------------------------
#
# A PDF records glyphs at coordinates, not paragraphs, so nothing can be
# extracted *as* Markdown: structure has to be inferred from what the page
# actually says - font size for headings, font name for bold/italic and for
# monospace, line position for paragraphs, leading markers for lists. Every
# limit of that inference is documented in the PRD; what it recovers is pinned
# by the tests, against PDFs built to be deliberately plain.

# Font families whose presence means "this run is code".
_MONO_FAMILIES = ("courier", "mono", "consolas", "menlo", "monaco", "fixed", "cascadia")

# Bullets and numbered items, as they appear at the start of a drawn line.
_BULLET = re.compile(r"^\s*(?:[•·◦▪‣*-]|\(?\d{1,3}[.)])\s+")

# Hyphen characters a typesetter breaks a word on. Deliberately not the em or
# en dash: those are punctuation and keep their space.
_HYPHENS = ("-", "‐", "‑")

# Height relative to the body text -> heading level. A title at twice the body
# size is `#`, a section at 1.4x is `##`, a sub-heading at 1.15x is `###`.
# h4-h6 are indistinguishable from body by size alone and are not recovered.
_HEADING_RATIOS = ((1.8, 1), (1.35, 2), (1.12, 3))

# Smallest font, relative to the body text, that may set the nesting unit - the
# indent of the first list level that every deeper one is measured in.
#
# A line qualifies as indented on 1.2em of *its own* size, so a run drawn in a
# sub-point font at a sub-point indent clears that bar trivially. That line then
# becomes the divisor for every other item on the page, and one body-sized line
# indented 100pt comes back as `"\t" * (depth - 1)` for a depth the document's
# author picked - a string length, and so an allocation, chosen by the file.
#
# Half the body size is the floor because a real list's own text is set at body
# size: anything below half of it is small print, whose indent the item rule
# already reads as evidence too weak to order the page (see the caption case
# below). Both existing small-print fixtures sit exactly on the boundary and
# keep working, because a body-sized unit outranks them anyway.
_MIN_UNIT_SIZE_RATIO = 0.5

# Deepest nesting a page is read as. Eight levels is deeper than any document
# that renders usably as tab-indented Markdown, and the depth is a ratio of two
# measured numbers - so this is what keeps `"\t" * (depth - 1)` bounded whatever
# geometry the page declares, including a page whose body text is itself tiny.
_MAX_LIST_DEPTH = 8


@dataclass(frozen=True)
class _Run:
    """One drawn text object, with the style its font gives it."""

    text: str
    size: float
    bold: bool
    italic: bool
    mono: bool
    left: float
    right: float
    top: float
    # A font with no base and no family name. Chromium embeds its code face
    # that way, so an anonymous run on a page whose anonymous lines measure as
    # monospace is code even when the line is too short for the metrics to judge.
    anonymous: bool = False


def pdf_to_markdown(source: Path) -> str:
    """Reconstruct Markdown from a PDF's text layer.

    Returns an empty string for a document with no text layer at all (a scan),
    so the caller reports "no text found" rather than writing a blank file.
    """
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(str(source))
    try:
        pages = []
        for index in range(len(document)):
            page_markdown = _page_to_markdown(document[index])
            if page_markdown:
                pages.append(page_markdown)
    finally:
        document.close()
    return "\n\n".join(pages)


def _page_to_markdown(page: object) -> str:
    runs = _page_runs(page)
    if not runs:
        return ""

    body = _body_size(runs)
    groups = _group_lines(runs, body)
    anonymous_code = _anonymous_font_is_code(groups)
    lines = [_merge_line(group, anonymous_code) for group in groups]
    visible = [line for line in lines if line[0].strip()]
    if not visible:
        return ""

    blocks: list[tuple[str, str]] = []
    paragraph: list[str] = []
    code: list[tuple[str, float, float]] = []  # text, left edge, glyph cell
    previous_bottom: float | None = None
    # The body margin is the leftmost text on the page. It is deliberately not
    # the *most common* left edge: a list-heavy page has more items than prose,
    # and taking their indent as the margin would flatten every list to prose.
    margin = min(line[5] for line in visible)
    # The shallowest hanging indent is the first nesting level and deeper lines
    # nest in multiples of it. Measured rather than assumed to be N em, because
    # Chromium's list padding is a fixed pixel width, so the em step shrinks as
    # the font grows.
    indents = [
        (line[1], line[5] - margin)
        for line in visible
        if not line[2]
        and line[1] > 0
        and line[1] >= body * _MIN_UNIT_SIZE_RATIO
        and not _heading_level(line[1], body)
        and not _list_marker(line[0])
        and line[5] - margin >= line[1] * 1.2
    ]
    # The unit comes from body-sized lines where there are any: a small-print
    # line indented 20pt still clears an indented-line bar but is no list step,
    # and letting it set the unit would read a normal 28pt list indent as the
    # second level.
    body_sized = [indent for size, indent in indents if abs(size - body) < 0.5]
    units = body_sized or [indent for _size, indent in indents]
    first_level = min(units) if units else 0.0
    # A list item has to sit at least half a nesting step in. An 8pt caption
    # indented 12pt is indented for its own size (1.2em = 9.6pt) but is nowhere
    # near a list's step, so the step keeps small print as prose.
    item_indent = max(first_level * 0.5, 0.0)

    def flush_paragraph() -> None:
        if paragraph:
            blocks.append(("paragraph", " ".join(paragraph)))
            paragraph.clear()

    def flush_code() -> None:
        if code:
            base = min(left for _text, left, _cell in code)
            cells = sorted(cell for _text, _left, cell in code if cell > 0)
            cell = cells[len(cells) // 2] if cells else 0.0
            rendered = []
            for text, left, _cell in code:
                # Chromium draws no glyph for a code line's leading spaces, so
                # the indent is measured in glyph cells from the block's own
                # left edge. A line whose text already carries leading
                # whitespace came from a producer that did draw them.
                spaces = 0
                if cell > 0 and not text[:1].isspace():
                    spaces = max(0, int(round((left - base) / cell)))
                rendered.append(" " * spaces + text)
            blocks.append(("code", "\n".join(rendered)))
            code.clear()

    for text, size, mono_line, top, bottom, left, cell in lines:
        if not text.strip():
            # A zero-width run between two code lines (Chromium emits one) would
            # otherwise end the fenced block after a single line.
            continue
        level = _heading_level(size, body)
        if mono_line and not level:
            flush_paragraph()
            code.append((text, left, cell))
            previous_bottom = bottom
            continue
        flush_code()
        if level:
            flush_paragraph()
            # A heading is bold by size; wrapping it in ** ** as well would be
            # markup the reader never wrote.
            plain = text.replace("**", "").replace("`", "")
            blocks.append(("heading", f"{'#' * level} {plain}"))
            previous_bottom = bottom
            continue
        marker = _list_marker(text)
        if not marker and not mono_line and size > 0:
            # No marker in the text layer (Chromium draws `•` through CSS
            # ::marker), so the hanging indent is what says "list item". One em
            # of its own size, and at least half a nesting step, is the
            # threshold; deeper indents nest.
            indent = left - margin
            if indent >= max(size * 1.2, item_indent):
                depth = max(1, int(round(indent / first_level))) if first_level else 1
                depth = min(depth, _MAX_LIST_DEPTH)
                marker = "\t" * (depth - 1) + f"- {text}"
        if marker:
            flush_paragraph()
            blocks.append(("item", marker))
            previous_bottom = bottom
            continue
        if (
            paragraph
            and previous_bottom is not None
            and previous_bottom - top > body * 0.8
        ):
            flush_paragraph()
        _append_wrapped(paragraph, text)
        previous_bottom = bottom

    flush_paragraph()
    flush_code()
    return _join_blocks(blocks)


def _page_runs(page: object) -> list[_Run]:
    """Every text object on the page, with the style its font gives it."""
    from pypdfium2 import raw

    textpage = page.get_textpage()  # type: ignore[attr-defined]
    runs: list[_Run] = []
    for obj in page.get_objects(  # type: ignore[attr-defined]
        filter=[raw.FPDF_PAGEOBJ_TEXT], textpage=textpage
    ):
        try:
            raw = _strip_control(obj.extract())
            size = float(obj.get_font_size())
            font = obj.get_font()
            try:
                raw_names = " ".join(
                    filter(None, (font.get_base_name(), font.get_family_name()))
                )
                weight = font.get_weight() or 0
            finally:
                font.close()
            names = raw_names.lower()
            left, bottom, right, top = obj.get_bounds()
        except Exception:  # noqa: BLE001 - one bad object must not fail the page
            continue
        mono = any(family in names for family in _MONO_FAMILIES)
        # Code keeps its leading whitespace - indentation is the only structure
        # an indented block has in plain text - while prose collapses runs of
        # spaces the typesetter left behind. The spaces at the *edges* of a run
        # are kept as a marker: Chromium leaves the word space as a trailing
        # space on the last glyph's object ("y " then "R"), and collapsing the
        # run with split() drops it, gluing "Quarterly Report" together - the
        # glyph boxes are set too tight for a gap to show it.
        if mono:
            text = raw.rstrip()
        else:
            collapsed = " ".join(raw.split())
            leading = " " if raw[:1].isspace() else ""
            trailing = " " if raw[-1:].isspace() and collapsed else ""
            text = f"{leading}{collapsed}{trailing}"
        # Chromium writes the space between two words as its own text object,
        # so a whitespace-only run is a real space and not noise: dropping it
        # glued the words together ("QuarterlyReport") and no amount of gap
        # arithmetic could recover it - the glyphs are set kernel-tight around it.
        if not text.strip():
            if raw.strip() or not raw:
                continue
            text = " "
        if size <= 0:
            continue
        runs.append(
            _Run(
                text=text,
                size=size,
                bold=weight >= 600 or "bold" in names,
                italic="italic" in names or "oblique" in names,
                mono=mono,
                left=left,
                right=right,
                top=top,
                anonymous=not raw_names.strip(),
            )
        )
    return runs


def _style_key(run: _Run) -> tuple[bool, bool, bool]:
    return (run.bold, run.italic, run.mono)


def _styled(text: str, key: tuple[bool, bool, bool]) -> str:
    bold, italic, mono = key
    # A space at the edge of a span belongs outside the markers: "**bold **" is
    # not the emphasis the author wrote, "**bold** " is.
    lead = " " if text.startswith(" ") else ""
    trail = " " if text.endswith(" ") and text.strip() else ""
    core = text.strip()
    if not core:
        return text
    if mono:
        return f"{lead}`{core}`{trail}"
    if bold and italic:
        return f"{lead}***{core}***{trail}"
    if bold:
        return f"{lead}**{core}**{trail}"
    if italic:
        return f"{lead}*{core}*{trail}"
    return text


def _looks_monospace(ordered: list[_Run]) -> bool:
    """Whether a line was set in a monospace face - by its glyph advances.

    Chromium embeds the code font with an *empty* base and family name (and
    `FPDFFont_GetFlags` fails on it), so no font name can match and the metrics
    have to: every glyph of a monospace line advances the same distance, where a
    proportional line mixes narrow and wide glyphs. Four runs are the minimum a
    verdict is worth judging on; a shorter line of the anonymous font is left to
    `_anonymous_font_is_code`, which knows the font by then.
    """
    if len(ordered) < 4:
        return False
    advances = sorted(
        ordered[i + 1].left - ordered[i].left for i in range(len(ordered) - 1)
    )
    if advances[0] <= 0:
        return False
    # The space between two words advances further than a glyph does, so it is
    # filtered out before the spread is judged - "def f():" is monospace with or
    # without the gap in the middle of it.
    median = advances[len(advances) // 2]
    glyphs = [a for a in advances if 0.5 * median <= a <= 1.5 * median]
    if len(glyphs) < 3:
        return False
    mean = sum(glyphs) / len(glyphs)
    if mean <= 0:
        return False
    spread = (sum((a - mean) ** 2 for a in glyphs) / len(glyphs)) ** 0.5
    return spread / mean < 0.12


def _merge_line(
    runs: list[_Run], anonymous_code: bool = False
) -> tuple[str, float, bool, float, float, float, float]:
    """One drawn line as Markdown text, its largest size and its geometry.

    Adjacent runs that share a style are joined into one span, so a bold phrase
    split into three text objects by the typesetter does not come back as
    `**a** **b** **c**`. The returned geometry is ``(top, bottom, left, cell)``:
    the vertical and left edges of the line and, for a monospace line, the width
    of one glyph cell (0.0 when the line is too short to measure it).
    """
    ordered = sorted(runs, key=lambda run: run.left)
    # Chromium writes one text object per glyph, so the runs of a word arrive as
    # separate runs at successive x positions. A run is glued to the previous
    # one unless the gap between them is wide enough to be a space - the
    # typesetter already laid the line out, and the geometry is what says where
    # its spaces were. Joining with " " spelled every word out letter by letter.
    spans: list[list] = []  # [text, style key, previous right edge, size, gap before]
    for run in ordered:
        key = _style_key(run)
        if spans and spans[-1][1] == key:
            span = spans[-1]
            if run.left - span[2] > run.size * 0.25 and not span[0].endswith(" "):
                span[0] += " "
            span[0] += run.text
            span[2] = run.right
        else:
            # A style change inside a word ("un**believ**able") is a new span
            # with no gap before it; joining every span with a space spelled
            # that "un **believ** able". The same gap rule decides here.
            gap = bool(spans) and run.left - spans[-1][2] > run.size * 0.25
            spans.append([run.text, key, run.right, run.size, gap])
    mono_line = (
        all(run.mono for run in ordered)
        or _looks_monospace(ordered)
        or (anonymous_code and all(run.anonymous for run in ordered))
    )
    cell = _cell_advance(ordered) if mono_line else 0.0
    if mono_line:
        # Mono runs are concatenated, not spaced: a Chromium code line arrives
        # as one run per glyph, so joining them with " " spelled "d e f f ( ) :".
        # No gap heuristic either - in a monospace face the space is a real
        # glyph (carried as the edge-space marker), while the gap after a
        # narrow glyph like ":" would wrongly look like one. A code line keeps
        # its leading spaces (the indent of a print is recovered from the line's
        # x offset, not from the text layer).
        text = "".join(run.text for run in ordered).rstrip()
    else:
        pieces: list[str] = []
        for part, key, _right, _size, gap in spans:
            styled = _styled(part, key)
            if (
                gap
                and pieces
                and not styled.startswith(" ")
                and not pieces[-1].endswith(" ")
            ):
                pieces.append(" ")
            pieces.append(styled)
        # A span join can leave a doubled or edge space; prose is one line.
        text = " ".join("".join(pieces).split())
        # A space that survived between a styled span and its punctuation is a
        # run-boundary artefact - "**emphasis** ," - not something the author
        # typed, so it goes.
        text = re.sub(r" ([,.;:!?)\]])", r"\1", text)
    return (
        text,
        max(run.size for run in ordered),
        mono_line,
        max(run.top for run in ordered),
        min(run.top - run.size for run in ordered),
        min(run.left for run in ordered),
        cell,
    )


def _cell_advance(ordered: list[_Run]) -> float:
    """The width of one glyph cell on a monospace line, or 0.0 if unknown.

    A run can carry more than one glyph (Chromium keeps a word space on the run
    that precedes it, as a trailing space), so the distance to the next run is
    divided by the characters this one drew. The median ignores the kerning
    around punctuation.
    """
    advances = sorted(
        (ordered[index + 1].left - ordered[index].left) / len(ordered[index].text)
        for index in range(len(ordered) - 1)
        if ordered[index].text
    )
    advances = [advance for advance in advances if advance > 0]
    return advances[len(advances) // 2] if advances else 0.0


def _body_size(runs: list[_Run]) -> float:
    """The page's dominant font size, weighted by how much text carries it."""
    weights: dict[float, int] = {}
    for run in runs:
        key = round(run.size, 1)
        weights[key] = weights.get(key, 0) + len(run.text)
    if not weights:
        return 1.0
    return max(weights.items(), key=lambda item: item[1])[0] or 1.0


def _group_lines(runs: list[_Run], body: float) -> list[list[_Run]]:
    """Group runs into drawn lines, top to bottom."""
    ordered = sorted(runs, key=lambda run: (-run.top, run.left))
    groups: list[list[_Run]] = []
    current: list[_Run] = []
    for run in ordered:
        if current and abs(run.top - current[0].top) > body * 0.5:
            groups.append(current)
            current = []
        current.append(run)
    if current:
        groups.append(current)
    return groups


def _anonymous_font_is_code(groups: list[list[_Run]]) -> bool:
    """Whether the page's unnamed font is its code face.

    Chromium embeds the code font with an empty base and family name, so no font
    name can match. On a page where the anonymous lines measure as monospace
    (which only `_looks_monospace` can say for a line long enough to judge), the
    font itself is the code face - and every *other* anonymous line, including a
    one-glyph line like "}" that the metrics cannot judge, is code too.
    """
    for group in groups:
        if all(run.anonymous for run in group) and _looks_monospace(
            sorted(group, key=lambda run: run.left)
        ):
            return True
    return False


def _heading_level(size: float, body: float) -> int:
    if body <= 0:
        return 0
    ratio = size / body
    for minimum, level in _HEADING_RATIOS:
        if ratio >= minimum:
            return level
    return 0


def _list_marker(text: str) -> str:
    """The Markdown line for a list item, or "" when this is not one."""
    match = _BULLET.match(text)
    if not match:
        return ""
    body = text[match.end():].strip()
    if not body:
        return ""
    lead = match.group(0).strip()
    if lead[0].isdigit() or (lead[0] == "(" and lead[1:2].isdigit()):
        return f"{lead} {body}"
    return f"- {body}"


def _append_wrapped(paragraph: list[str], text: str) -> None:
    """Add a line to the paragraph, healing a hyphenated word split."""
    if paragraph and paragraph[-1].endswith(_HYPHENS):
        paragraph[-1] = paragraph[-1][:-1] + text
        return
    paragraph.append(text)


def _join_blocks(blocks: list[tuple[str, str]]) -> str:
    """Join blocks as Markdown: list items stay tight, code gets its fences."""
    out = ""
    previous_kind = ""
    for kind, text in blocks:
        rendered = f"```\n{text}\n```" if kind == "code" else text
        if not out:
            out = rendered
        elif kind == "item" and previous_kind == "item":
            out += "\n" + rendered
        else:
            out += "\n\n" + rendered
        previous_kind = kind
    return out
