"""Converter tests for the document paths (Phase 3).

Two converters back this family, split by *output* rather than by input, because
the registry allows a single writer per format and `txt` has two legitimate
producers: the Markdown walk and PDF text extraction.

    MarkdownConverter   md, markdown      -> html
    PlainTextConverter  md, markdown, pdf -> txt

The conversion tests drive the real public entry point (`convert`), so
filename reservation, format validation and the batch loop are exercised
together. The tests that call `render_html` or `render_text` directly are
the ones about the renderer itself - escaping, remote images, indentation -
where routing a document through the batch loop would only add noise.

Properties that get their own tests because they are invisible in a happy path:
raw HTML is escaped and remote images are neutralised (Flux is itself a WebView),
code indentation survives a text export, neither library is imported on the
startup path, and a PDF with no text layer is refused rather than written blank.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

import pytest

from flux.converter import ConverterRegistry, UnsupportedFormatError
from flux.services import documents
from flux.services.documents import (
    MARKDOWN_INPUT_FORMATS,
    MARKDOWN_OUTPUT_FORMATS,
    PDF_INPUT_FORMATS,
    TEXT_OUTPUT_FORMATS,
    render_html,
    render_text,
)
from flux.services.documents_converter import (
    DocumentConverter,
    MarkdownConverter,
    PdfConverter,
    PlainTextConverter,
)
from flux.services.pdf_print import print_available
from pdf_fixture import write_pdf

REPO_ROOT = Path(__file__).resolve().parents[1]

DOCUMENT = """# Release notes

Some **bold** text, some *italic*, `inline code` and a [link](https://example.com).

| Format | Status |
| ------ | ------ |
| md     | new    |

- [x] shipped
- [ ] pending

> A quote.

```python
print("hi")
```
"""


def _convert(
    tmp_path: Path,
    source: Path,
    target: str,
    *,
    converter: DocumentConverter | None = None,
    cancel_event: threading.Event | None = None,
):
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    # The default converter follows the target, the way the registry routes it.
    if converter is None:
        converter = PlainTextConverter() if target == "txt" else MarkdownConverter()
    return converter.convert(
        [str(source)],
        str(out),
        target,
        {},
        lambda done, total: None,
        cancel_event or threading.Event(),
    )


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _document_pdf(tmp_path: Path, name: str = "report.pdf") -> Path:
    return write_pdf(
        tmp_path / name,
        [("Quarterly Report", 20, 72, 760), ("Body text of the report.", 10, 72, 700)],
    )


# --- what each converter declares ---------------------------------------------


def test_the_markdown_converter_writes_html_and_pdf() -> None:
    converter = MarkdownConverter()
    assert converter.kind == "document"
    assert converter.supported_input_formats == list(MARKDOWN_INPUT_FORMATS)
    expected = [*MARKDOWN_OUTPUT_FORMATS]
    if print_available():
        expected.append("pdf")
    assert converter.supported_output_formats == expected
    # No codec choice inside a document, and no extra ring membership.
    assert converter.supported_output_codecs == {}
    assert converter.also_video_outputs == ()


def test_the_plain_text_converter_reads_markdown_and_pdf() -> None:
    converter = PlainTextConverter()
    assert converter.kind == "document"
    assert converter.supported_input_formats == [
        *MARKDOWN_INPUT_FORMATS,
        *PDF_INPUT_FORMATS,
    ]
    assert converter.supported_output_formats == list(TEXT_OUTPUT_FORMATS)


# --- Markdown -----------------------------------------------------------------


def test_markdown_renders_to_a_standalone_html_document(tmp_path: Path) -> None:
    source = _write(tmp_path, "notes.md", DOCUMENT)
    result = _convert(tmp_path, source, "html")
    assert result.errors == []

    output = Path(result.output_paths[0])
    assert output.name == "notes.html"
    html = output.read_text(encoding="utf-8")

    # Standalone: no linked stylesheet, because the file is opened somewhere
    # else and Flux promises no network requests.
    assert html.startswith("<!DOCTYPE html>")
    assert "<style>" in html
    assert "<link" not in html
    assert "<title>notes</title>" in html
    assert "<table>" in html
    assert "<blockquote>" in html


def test_markdown_to_text_keeps_structure_without_markup(tmp_path: Path) -> None:
    source = _write(tmp_path, "notes.md", DOCUMENT)
    result = _convert(tmp_path, source, "txt")
    assert result.errors == []

    text = Path(result.output_paths[0]).read_text(encoding="utf-8")
    assert text.splitlines()[0] == "Release notes"
    assert "Some bold text, some italic, inline code and a link." in text
    # Table rows survive as pipe-separated lines, header included: mistune's
    # AST puts header cells directly under table_head with no table_row
    # wrapper, so this is also the regression test for that shape.
    assert "Format | Status" in text
    assert "md | new" in text
    assert 'print("hi")' in text
    assert "<" not in text, f"markup leaked into plain text: {text!r}"


def test_raw_html_is_escaped_in_html_output() -> None:
    payload = "<script>alert('xss')</script>\n\n<img src=x onerror=\"alert(1)\">\n"
    html = render_html(payload, "note")
    assert "<script>" not in html
    assert "<img" not in html
    assert "&lt;script&gt;" in html


def test_raw_html_is_dropped_from_text_output() -> None:
    # A .txt cannot execute anything, but echoing a script block into the middle
    # of someone's notes is not what "plain text" means either.
    text = render_text("<script>alert('xss')</script>\n\nreal prose\n")
    assert "alert('xss')" not in text
    assert "real prose" in text


def test_remote_images_do_not_become_live_images() -> None:
    # Escaping raw HTML is not enough on its own: a Markdown image is *Markdown*,
    # not inline HTML, so `![x](https://tracker/p.png)` renders as a live <img>.
    # Opening the exported file would then fetch that URL and tell a third party
    # who read the document and from where - a converted file must not phone home.
    html = render_html(
        "![tracking](https://tracker.example/pixel.png?user=abc)\n", "note"
    )
    assert "tracker.example" not in html
    assert "<img" not in html
    assert "[image: tracking]" in html


def test_a_relative_image_is_still_embedded() -> None:
    # A relative path is a local file the user already has; neutralising that too
    # would break every README with a screenshot in it.
    html = render_html("![shot](images/diagram.png)\n", "note")
    assert '<img src="images/diagram.png" alt="shot"' in html


def test_code_indentation_survives_the_text_export() -> None:
    # Fenced code's indentation is the only thing carrying its structure in a
    # text file: stripping every line turned "    if True:" into "if True:" and
    # made every Python sample in a converted README wrong.
    text = render_text("```python\ndef f():\n    if True:\n        return 1\n```\n")
    assert "    if True:" in text
    assert "        return 1" in text


def test_the_unabbreviated_extension_is_an_input_too(tmp_path: Path) -> None:
    source = _write(tmp_path, "notes.markdown", "# Title\n")
    result = _convert(tmp_path, source, "txt")
    assert result.errors == []
    assert Path(result.output_paths[0]).name == "notes.txt"


# --- PDF ----------------------------------------------------------------------


def test_pdf_text_is_extracted(tmp_path: Path) -> None:
    source = _document_pdf(tmp_path)
    result = _convert(tmp_path, source, "txt")

    assert result.errors == []
    output = Path(result.output_paths[0])
    assert output.name == "report.txt"
    text = output.read_text(encoding="utf-8")
    assert "Quarterly Report" in text
    assert "Body text of the report." in text


def test_a_pdf_with_no_text_layer_is_refused(tmp_path: Path) -> None:
    # A scan: a real page, but nothing to read. Writing an empty .txt would look
    # like a successful conversion of a document that came back blank.
    source = write_pdf(tmp_path / "scan.pdf", [])
    result = _convert(tmp_path, source, "txt")

    assert result.errors and "no text found" in result.errors[0]
    assert result.output_paths == []
    assert list((tmp_path / "out").iterdir()) == []


def test_a_broken_pdf_reports_rather_than_crashes(tmp_path: Path) -> None:
    source = tmp_path / "broken.pdf"
    source.write_bytes(b"not a pdf at all")
    result = _convert(tmp_path, source, "txt")
    assert result.errors and "could not read the PDF" in result.errors[0]


def test_a_pdf_cannot_be_rendered_to_html(tmp_path: Path) -> None:
    # HTML comes from Markdown only, so this pair does not exist. The registry
    # never offers it (a pdf row lists no document target but TXT), and asking
    # anyway reports the input as unsupported rather than half-rendering bytes
    # that are not Markdown.
    source = _document_pdf(tmp_path)
    result = _convert(tmp_path, source, "html")

    assert result.errors and "Unsupported input format: pdf" in result.errors[0]
    assert result.output_paths == []


# --- batch behaviour ----------------------------------------------------------


def test_an_unsupported_target_is_refused_not_guessed(tmp_path: Path) -> None:
    source = _write(tmp_path, "notes.md", "# Title\n")
    with pytest.raises(UnsupportedFormatError):
        _convert(tmp_path, source, "docx")


def test_an_unsupported_input_is_rejected(tmp_path: Path) -> None:
    source = _write(tmp_path, "notes.txt", "# Title\n")
    result = _convert(tmp_path, source, "html")
    assert result.errors and "Unsupported input format" in result.errors[0]
    assert result.output_paths == []


def test_a_batch_writes_each_file_and_survives_one_failure(tmp_path: Path) -> None:
    first = _write(tmp_path, "one.md", "# One\n")
    second = _write(tmp_path, "two.md", "# Two\n")
    missing = tmp_path / "gone.md"  # never created
    out = tmp_path / "out"
    out.mkdir()

    result = MarkdownConverter().convert(
        [str(first), str(missing), str(second)],
        str(out),
        "html",
        {},
        lambda done, total: None,
        threading.Event(),
    )

    assert [Path(p).name for p in result.output_paths] == ["one.html", "two.html"]
    assert len(result.errors) == 1 and "gone.md" in result.errors[0]
    assert sorted(p.name for p in out.iterdir()) == ["one.html", "two.html"]


def test_a_cancelled_batch_leaves_nothing_behind(tmp_path: Path) -> None:
    source = _write(tmp_path, "notes.md", "# Title\n")
    cancel = threading.Event()
    cancel.set()

    result = _convert(tmp_path, source, "html", cancel_event=cancel)

    assert result.errors == ["Conversion cancelled"]
    assert result.output_paths == []
    assert list((tmp_path / "out").iterdir()) == []


def test_a_byte_order_mark_does_not_reach_the_output(tmp_path: Path) -> None:
    path = tmp_path / "bom.md"
    path.write_bytes("# Title\n".encode("utf-8-sig"))
    result = _convert(tmp_path, path, "txt")
    assert result.errors == []
    assert Path(result.output_paths[0]).read_text(encoding="utf-8") == "Title\n"


def test_a_mis_encoded_file_still_converts(tmp_path: Path) -> None:
    path = tmp_path / "latin.md"
    path.write_bytes(b"# Caf\xe9\n")
    result = _convert(tmp_path, path, "txt")
    assert result.errors == []
    assert "Caf" in Path(result.output_paths[0]).read_text(encoding="utf-8")


# --- gating and rings ---------------------------------------------------------


def test_the_libraries_are_not_imported_on_the_startup_path() -> None:
    # Both gates answer through importlib.util.find_spec, which does not execute
    # the module - so the app decides which document formats exist without
    # paying for either library at launch. A subprocess, because another test in
    # this session may already have imported them.
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, flux.window; "
            "print('mistune' in sys.modules, 'pypdfium2' in sys.modules)",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "False False", (
        "importing the app entry point pulled in a document library; both gates "
        "must answer with find_spec so neither is on the startup path"
    )


def test_a_build_without_the_renderer_declares_no_markdown_formats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "markdown_available", lambda: False)
    # The converters read the gate through their own import, so patch there too.
    monkeypatch.setattr(
        "flux.services.documents_converter.markdown_available", lambda: False
    )

    assert MarkdownConverter().supported_output_formats == []
    assert MarkdownConverter().supported_input_formats == []

    # Plain text survives: the PDF reader is a separate library.
    text = PlainTextConverter()
    assert text.supported_output_formats == list(TEXT_OUTPUT_FORMATS)
    assert text.supported_input_formats == list(PDF_INPUT_FORMATS)


def test_a_build_without_the_pdf_reader_loses_only_the_pdf_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "flux.services.documents_converter.pdf_available", lambda: False
    )

    text = PlainTextConverter()
    assert text.supported_output_formats == list(TEXT_OUTPUT_FORMATS)
    assert text.supported_input_formats == list(MARKDOWN_INPUT_FORMATS)

    registry = ConverterRegistry()
    registry.register(MarkdownConverter())
    registry.register(text)
    assert "pdf" not in registry.supported_input_formats
    assert "md" in registry.supported_input_formats


def test_a_build_with_neither_library_registers_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("markdown_available", "pdf_available"):
        monkeypatch.setattr(f"flux.services.documents_converter.{name}", lambda: False)

    registry = ConverterRegistry()
    registry.register(MarkdownConverter())
    registry.register(PlainTextConverter())

    assert registry.supported_input_formats == []
    assert registry.supported_output_formats == []
    assert registry.supported_output_rings == {}


def test_rings_are_derived_from_the_converters_present() -> None:
    # The ring set used to be a literal {"image": [], "video": []}, which no
    # third family could ever join. Deriving it means a registry holding only
    # document converters reports only a document ring - no empty video ring.
    registry = ConverterRegistry()
    registry.register(MarkdownConverter())
    registry.register(PlainTextConverter())
    registry.register(PdfConverter())

    rings = registry.supported_output_rings
    assert set(rings) == {"document"}
    expected = set()
    for converter in (MarkdownConverter(), PlainTextConverter(), PdfConverter()):
        expected |= set(converter.supported_output_formats)
    assert rings["document"] == sorted(expected)

def test_format_characters_survive_text_extraction() -> None:
    """Only control codes are stripped, not Unicode format marks.

    ZWNJ (U+200C) and ZWJ (U+200D) are ordinary orthography in Persian, Arabic
    and every Indic script. `str.isprintable()` excludes them, so stripping
    non-printables that way would silently glue words together - in exactly the
    documents whose output nobody can proofread by eye.
    """
    from flux.services.documents import _strip_control

    persian = "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645"  # میخواهم, with ZWNJ
    assert _strip_control(persian) == persian
    # The C0 codes PDFium emits for unmappable glyphs still go.
    assert _strip_control("a\x02b\x1fc") == "abc"
    # Whitespace survives.
    assert _strip_control("a\tb\nc") == "a\tb\nc"


# --- Markdown -> PDF (the print seam) -----------------------------------------


def test_markdown_to_pdf_prints_the_rendered_html(tmp_path: Path) -> None:
    """The printer gets the same standalone HTML the HTML target writes.

    The real print needs a live WebView2, which no headless run can start, so
    the converter's side is exercised with an injected printer: what matters is
    that the HTML handed over carries the print stylesheet and the document's
    base directory, and that the file it produces is kept.
    """
    captured: dict[str, object] = {}

    def fake_printer(html: str, output_path: Path) -> None:
        captured["html"] = html
        output_path.write_bytes(b"%PDF-1.4 fake\n")

    source = _write(tmp_path, "notes.md", DOCUMENT)
    result = _convert(
        tmp_path, source, "pdf", converter=MarkdownConverter(printer=fake_printer)
    )

    assert result.errors == []
    output = Path(result.output_paths[0])
    assert output.name == "notes.pdf"
    assert output.read_bytes().startswith(b"%PDF")
    html = captured["html"]
    assert isinstance(html, str)
    assert "@media print" in html and "size: A4" in html
    assert "<base href=" in html, "relative images need the source directory anchor"


def test_a_failed_print_leaves_no_file_behind(tmp_path: Path) -> None:
    from flux.services.pdf_print import PrintError

    def broken_printer(html: str, output_path: Path) -> None:
        raise PrintError("WebView2 did not initialise")

    source = _write(tmp_path, "notes.md", "# Title\n")
    result = _convert(
        tmp_path, source, "pdf", converter=MarkdownConverter(printer=broken_printer)
    )

    assert result.errors and "WebView2 did not initialise" in result.errors[0]
    assert result.output_paths == []
    assert list((tmp_path / "out").iterdir()) == []


def test_pdf_output_is_not_offered_when_printing_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "flux.services.documents_converter.print_available", lambda: False
    )
    converter = MarkdownConverter()
    assert "pdf" not in converter.supported_output_formats
    assert converter.supported_output_formats == list(MARKDOWN_OUTPUT_FORMATS)


def test_the_pdf_converter_reads_pdf_and_writes_markdown() -> None:
    converter = PdfConverter()
    assert converter.kind == "document"
    assert converter.supported_input_formats == list(PDF_INPUT_FORMATS)
    assert converter.supported_output_formats == ["md"]


def test_pdf_becomes_markdown_end_to_end(tmp_path: Path) -> None:
    source = _document_pdf(tmp_path)
    result = _convert(tmp_path, source, "md", converter=PdfConverter())

    assert result.errors == []
    output = Path(result.output_paths[0])
    assert output.name == "report.md"
    markdown = output.read_text(encoding="utf-8")
    assert markdown.startswith("# Quarterly Report")
    assert "Body text of the report." in markdown


def test_a_scanned_pdf_writes_no_markdown(tmp_path: Path) -> None:
    source = write_pdf(tmp_path / "scan.pdf", [])
    result = _convert(tmp_path, source, "md", converter=PdfConverter())
    assert result.errors and "no text found" in result.errors[0]
    assert result.output_paths == []
