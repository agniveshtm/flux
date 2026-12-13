"""Converter tests for the document paths (Phase 3.0).

The Markdown slice is pinned the same way the image paths are: through the real
public entry point (`convert`), so filename reservation, format validation and
the batch loop are exercised together rather than around.

Two properties get their own tests because they are invisible in a happy-path
conversion and would be discovered as a vulnerability otherwise:

* raw HTML in a Markdown file is escaped on the way to HTML output (Flux is
  itself a WebView, so a converted document must not carry script), and
* the renderer is not imported on the app's startup path.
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
    render_html,
    render_text,
)
from flux.services.documents_converter import DocumentConverter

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
    return (converter or DocumentConverter()).convert(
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


def test_the_converter_declares_the_document_family(tmp_path: Path) -> None:
    converter = DocumentConverter()
    assert converter.kind == "document"
    assert converter.supported_input_formats == list(MARKDOWN_INPUT_FORMATS)
    assert converter.supported_output_formats == list(MARKDOWN_OUTPUT_FORMATS)
    # No codec choice inside a document, and no extra ring membership.
    assert converter.supported_output_codecs == {}
    assert converter.also_video_outputs == ()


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
    # GitHub Flavored Markdown, from mistune's bundled plugins.
    assert "<table>" in html
    assert 'type="checkbox"' in html or "checkbox" in html
    assert "<blockquote>" in html
    assert "<pre>" in html or "<code>" in html


def test_markdown_to_text_keeps_structure_without_markup(tmp_path: Path) -> None:
    source = _write(tmp_path, "notes.md", DOCUMENT)
    result = _convert(tmp_path, source, "txt")
    assert result.errors == []

    text = Path(result.output_paths[0]).read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines[0] == "Release notes"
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

    result = DocumentConverter().convert(
        [str(first), str(missing), str(second)],
        str(out),
        "html",
        {},
        lambda done, total: None,
        threading.Event(),
    )

    assert [Path(p).name for p in result.output_paths] == ["one.html", "two.html"]
    assert len(result.errors) == 1 and "gone.md" in result.errors[0]
    # The failure's reserved name does not outlive it.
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
    # Latin-1 bytes in a .md are common on Windows; failing the row over one
    # undecodable byte is the worse answer for a converter.
    path = tmp_path / "latin.md"
    path.write_bytes(b"# Caf\xe9\n")
    result = _convert(tmp_path, path, "txt")
    assert result.errors == []
    assert "Caf" in Path(result.output_paths[0]).read_text(encoding="utf-8")


def test_the_renderer_is_not_imported_on_the_startup_path() -> None:
    # The gate answers through importlib.util.find_spec, which does not execute
    # the module - so the app can decide whether document formats exist without
    # paying for the library at launch. A subprocess, because any other test in
    # this session may already have imported it.
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, flux.window; "
            "print('mistune' in sys.modules)",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "False", (
        "importing the app entry point pulled in the Markdown renderer; the "
        "gate must answer with find_spec so the library stays off the startup path"
    )


def test_a_build_without_the_renderer_declares_no_document_formats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "markdown_available", lambda: False)
    # The converter reads the gate through its own import, so patch there too.
    monkeypatch.setattr(
        "flux.services.documents_converter.markdown_available", lambda: False
    )

    converter = DocumentConverter()
    assert converter.supported_output_formats == []
    # Gated on having somewhere to convert to, like the video converter: no
    # targets means no `.md` row, and the picker entry never matches a real file.
    assert converter.supported_input_formats == []

    registry = ConverterRegistry()
    registry.register(converter)
    assert registry.supported_output_formats == []
    assert registry.supported_input_formats == []
    assert registry.supported_output_rings == {}


def test_rings_are_derived_from_the_converters_present() -> None:
    # The ring set used to be a literal {"image": [], "video": []}, which no
    # third family could ever join. Deriving it means a registry holding only a
    # document converter reports only a document ring - no empty video ring.
    class StubConverter(DocumentConverter):
        @property
        def kind(self) -> str:
            return "document"

    registry = ConverterRegistry()
    registry.register(StubConverter())

    rings = registry.supported_output_rings
    assert set(rings) == {"document"}
    assert rings["document"] == sorted(MARKDOWN_OUTPUT_FORMATS)
