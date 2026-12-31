"""Document conversion: Markdown out of PDF, HTML or DOCX, and Markdown into HTML/PDF.

Three converters, not one, because the registry allows a single writer per
output format and `txt` and `md` both have two legitimate producers: the
Markdown walk (the same parse that feeds HTML) and document reading (PDF text
extraction, HTML and DOCX converted back). Splitting by *output* keeps that rule
while leaving the input→target matrix identical from the user's side — a `.md`
row still offers HTML, PDF and TXT, a `.pdf` row offers Markdown, TXT and
stills, an `.html` or `.docx` row offers Markdown.

    MarkdownConverter    md, markdown      ->  html, pdf
    PlainTextConverter   md, markdown, pdf ->  txt
    ToMarkdownConverter  pdf, html, htm, docx ->  md

All three declare `kind="document"`, so they share one donut ring.
"""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Callable

from flux.converter import (
    BaseConverter,
    ConversionResult,
    UnsupportedFormatError,
    convert_files,
    normalize_format,
)
from flux.services.documents import (
    DOCX_INPUT_FORMATS,
    HTML_INPUT_FORMATS,
    MARKDOWN_INPUT_FORMATS,
    MARKDOWN_OUTPUT_FORMATS,
    MARKDOWN_SOURCE_OUTPUT_FORMATS,
    PDF_INPUT_FORMATS,
    TEXT_OUTPUT_FORMATS,
    DocumentTooLargeError,
    _read_text_bounded,
    docx_reader_available,
    docx_to_markdown,
    html_reader_available,
    html_to_markdown,
    markdown_available,
    pdf_available,
    pdf_to_markdown,
    pdf_to_text,
    render_html,
    render_text,
)
from flux.services.mermaid import mermaid_available, render_diagrams
from flux.services.pdf_print import PrintError, html_to_pdf, print_available


class DocumentConverter(BaseConverter):
    """Shared shape for the document family: batching, naming and cleanup.

    Rendering and extraction live in `services/documents.py`; running a batch
    through `convert_files()` is what gives documents the same unique-naming and
    cleanup-on-failure behaviour the image and video families already have.
    """

    @property
    def kind(self) -> str:
        return "document"

    def _convert_batch(
        self,
        *,
        input_paths: list[str],
        output_dir: str,
        target_format: str,
        encode_one: Callable[[Path, Path], tuple[bool, str | None]],
        progress_cb: Callable[[float, float], None],
        cancel_event: Event,
    ) -> ConversionResult:
        target = normalize_format(target_format)
        if target not in self.supported_output_formats:
            raise UnsupportedFormatError(f"Unsupported output format: {target_format}")

        return convert_files(
            input_paths=input_paths,
            output_dir=output_dir,
            target_format=target,
            allowed_input_formats=self.supported_input_formats,
            encode_one=lambda source, output_path, before, total: encode_one(
                source, output_path
            ),
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )


class MarkdownConverter(DocumentConverter):
    """Markdown to one standalone HTML document, or to a PDF of it."""

    def __init__(
        self,
        printer: Callable[[str, Path], None] | None = None,
        mermaid_renderer: Callable[[list[str]], list[tuple[str, str] | None]] | None = None,
    ) -> None:
        # Injected so the converter's own side is testable without a GUI: the
        # real printer needs a live WebView2, which a headless run cannot start,
        # and the Mermaid renderer needs a hidden WebView2 window.
        self._printer = printer
        self._mermaid_renderer = mermaid_renderer

    @property
    def supported_input_formats(self) -> list[str]:
        # Gated on having somewhere to convert *to*, the same rule the video
        # converter uses: a build whose renderer is missing gets an empty input
        # list, so the matrix never offers a `.md` row with no targets.
        if not self.supported_output_formats:
            return []
        return list(MARKDOWN_INPUT_FORMATS)

    @property
    def supported_output_formats(self) -> list[str]:
        if not markdown_available():
            return []
        formats = list(MARKDOWN_OUTPUT_FORMATS)
        # PDF output is a *print* of the HTML rendering, so it needs both the
        # renderer and a working print engine; a build that can render but not
        # print simply offers one fewer target. An injected printer *is* a
        # working print engine, so it counts on its own.
        if self._printer is not None or print_available():
            formats.append("pdf")
        return formats

    def convert(
        self,
        input_paths: list[str],
        output_dir: str,
        target_format: str,
        options: dict,
        progress_cb: Callable[[float, float], None],
        cancel_event: Event,
    ) -> ConversionResult:
        del options  # documents have no encoder settings
        return self._convert_batch(
            input_paths=input_paths,
            output_dir=output_dir,
            target_format=target_format,
            encode_one=self._encode,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

    def _encode(self, source: Path, output_path: Path) -> tuple[bool, str | None]:
        try:
            text = _read_markdown(source)
        except (OSError, DocumentTooLargeError) as exc:
            return False, f"could not read {source.name}: {exc}"

        try:
            # base_dir: relative image paths resolve against the source
            # document's directory, not the output folder - the same anchor the
            # print view needs.
            mermaid_renderer = self._mermaid_renderer
            if mermaid_renderer is None and mermaid_available():
                mermaid_renderer = render_diagrams
            rendered = render_html(
                text,
                source.stem,
                base_dir=source.parent,
                mermaid_renderer=mermaid_renderer,
            )
        except Exception as exc:  # noqa: BLE001 - reported as a conversion error
            return False, f"{source.name}: could not render: {exc}"

        if normalize_format(output_path.suffix) == "pdf":
            return _print_to_pdf(rendered, output_path, self._printer)
        return _write_text(rendered, output_path)


class ToMarkdownConverter(DocumentConverter):
    """PDF, HTML or DOCX to Markdown.

    One writer for `md`: Markdown is an *output* only here, so a `.md` row
    never offers it back (a file is never a target of itself). A PDF's
    structure is inferred from the page; an HTML document or a DOCX is
    converted back by markdownify (mammoth turns a DOCX into the HTML that
    markdownify reads). Each input is gated on its own libraries, so a build
    with the HTML reader but no PDF engine still converts HTML and the other
    way round.
    """

    @property
    def supported_input_formats(self) -> list[str]:
        if not self.supported_output_formats:
            return []
        formats: list[str] = []
        if pdf_available():
            formats += list(PDF_INPUT_FORMATS)
        if html_reader_available():
            formats += list(HTML_INPUT_FORMATS)
        if docx_reader_available():
            formats += list(DOCX_INPUT_FORMATS)
        return formats

    @property
    def supported_output_formats(self) -> list[str]:
        if not (
            pdf_available() or html_reader_available() or docx_reader_available()
        ):
            return []
        return list(MARKDOWN_SOURCE_OUTPUT_FORMATS)

    def convert(
        self,
        input_paths: list[str],
        output_dir: str,
        target_format: str,
        options: dict,
        progress_cb: Callable[[float, float], None],
        cancel_event: Event,
    ) -> ConversionResult:
        del options
        return self._convert_batch(
            input_paths=input_paths,
            output_dir=output_dir,
            target_format=target_format,
            encode_one=self._encode,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

    def _encode(self, source: Path, output_path: Path) -> tuple[bool, str | None]:
        suffix = normalize_format(source.suffix)
        if suffix in HTML_INPUT_FORMATS:
            try:
                markdown = html_to_markdown(source)
            except OSError as exc:
                return False, f"could not read {source.name}: {exc}"
            except Exception as exc:  # noqa: BLE001 - a broken HTML file
                return False, f"could not read the HTML ({exc})"
            if not markdown.strip():
                return False, "no text found in this HTML"
            return _write_text(markdown, output_path)

        if suffix in DOCX_INPUT_FORMATS:
            try:
                markdown = docx_to_markdown(source)
            except OSError as exc:
                return False, f"could not read {source.name}: {exc}"
            except Exception as exc:  # noqa: BLE001 - not a DOCX at all
                return False, f"could not read the DOCX ({exc})"
            if not markdown.strip():
                return False, "no text found in this DOCX"
            return _write_text(markdown, output_path)

        try:
            markdown = pdf_to_markdown(source)
        except Exception as exc:  # noqa: BLE001 - a broken or encrypted PDF
            return False, f"could not read the PDF ({exc})"
        if not markdown.strip():
            return False, "no text found in this PDF"
        return _write_text(markdown + "\n", output_path)


class PlainTextConverter(DocumentConverter):
    """Markdown or PDF to plain text.

    Each input family is gated on its own library: a build with the PDF reader
    but no Markdown renderer still converts PDFs, and one with neither declares
    nothing at all, so the format never reaches the UI.
    """

    @property
    def supported_input_formats(self) -> list[str]:
        if not self.supported_output_formats:
            return []
        formats: list[str] = []
        if markdown_available():
            formats += list(MARKDOWN_INPUT_FORMATS)
        if pdf_available():
            formats += list(PDF_INPUT_FORMATS)
        return formats

    @property
    def supported_output_formats(self) -> list[str]:
        if not (markdown_available() or pdf_available()):
            return []
        return list(TEXT_OUTPUT_FORMATS)

    def convert(
        self,
        input_paths: list[str],
        output_dir: str,
        target_format: str,
        options: dict,
        progress_cb: Callable[[float, float], None],
        cancel_event: Event,
    ) -> ConversionResult:
        del options
        return self._convert_batch(
            input_paths=input_paths,
            output_dir=output_dir,
            target_format=target_format,
            encode_one=self._encode,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

    def _encode(self, source: Path, output_path: Path) -> tuple[bool, str | None]:
        if normalize_format(source.suffix) in PDF_INPUT_FORMATS:
            return _pdf_to_text_file(source, output_path)

        try:
            text = _read_markdown(source)
        except (OSError, DocumentTooLargeError) as exc:
            return False, f"could not read {source.name}: {exc}"
        return _write_text(render_text(text), output_path)


def _pdf_to_text_file(source: Path, output_path: Path) -> tuple[bool, str | None]:
    try:
        text = pdf_to_text(source)
    except Exception as exc:  # noqa: BLE001 - a broken or encrypted PDF
        return False, f"could not read the PDF ({exc})"
    if not text.strip():
        # A scan has no text layer. Writing an empty file would look like a
        # successful conversion of a document that simply came back blank.
        return False, "no text found in this PDF"
    return _write_text(text + "\n", output_path)


def _read_markdown(source: Path) -> str:
    """Read a Markdown file.

    Decoded as `utf-8-sig` so a byte-order mark from a Windows editor is dropped
    instead of becoming a stray character, and with `errors="replace"` so a file
    in some other encoding still converts - failing the row over one
    mis-encoded byte is the worse answer for a converter.

    Bounded at `documents.DOCUMENT_MAX_BYTES`: the read is one allocation of the
    file's own size, and the size is the author's to choose.
    """
    return _read_text_bounded(source)


def _print_to_pdf(
    html: str,
    output_path: Path,
    printer: Callable[[str, Path], None] | None,
) -> tuple[bool, str | None]:
    try:
        (printer or html_to_pdf)(html, output_path)
    except PrintError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001 - reported as a conversion error
        return False, f"could not print {output_path.name}: {exc}"
    return True, None


def _write_text(text: str, output_path: Path) -> tuple[bool, str | None]:
    try:
        output_path.write_text(text, encoding="utf-8")
    except OSError as exc:
        return False, f"could not write {output_path.name}: {exc}"
    return True, None
