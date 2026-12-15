"""Packaging contract for the Markdown renderer (Phase 3.0).

mistune needs no spec collection: pyinstaller-hooks-contrib ships
hook-mistune, which pulls `mistune.plugins` in because mistune >= 3.0 loads its
plugins indirectly. Two things have to hold for that to work, and neither fails
loudly if it slips:

* the package must be imported with a **literal import statement** inside a
  function, so PyInstaller's bytecode analysis reaches it - an
  `importlib.import_module("mistune")` would be invisible to the analysis and
  the frozen app would offer document formats at runtime and then fail to
  render, or advertise none at all;
* the gate must **not** import it on the startup path, so `find_spec` is what
  answers availability (pinned behaviourally in test_documents_converter.py).
"""

from __future__ import annotations

import re

from pathlib import Path

DOCUMENTS = (
    Path(__file__).resolve().parents[1] / "src" / "flux" / "services" / "documents.py"
)


def test_the_renderer_is_imported_statically_so_pyinstaller_collects_it() -> None:
    source = DOCUMENTS.read_text(encoding="utf-8")

    assert re.search(r"^\s+import mistune$", source, re.MULTILINE), (
        "documents.py must import mistune with a literal statement inside a "
        "function; a dynamic import is invisible to PyInstaller's analysis and "
        "the frozen build would ship no renderer"
    )
    assert "importlib.import_module" not in source, (
        "a dynamic import here cannot be collected by the PyInstaller hook"
    )


def test_the_gate_answers_without_importing_the_package() -> None:
    source = DOCUMENTS.read_text(encoding="utf-8")

    assert "find_spec(" in source, (
        "availability must be probed with importlib.util.find_spec, which does "
        "not execute the module"
    )
    # A module-level import would put the renderer back on the startup path.
    assert not re.search(r"^import mistune$", source, re.MULTILINE), (
        "mistune must not be imported at module scope; the app decides whether "
        "document formats exist before anything is rendered"
    )

IMAGE_CONVERTER = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "flux"
    / "services"
    / "image_converter.py"
)


def test_the_pdf_engine_is_imported_statically_in_both_readers() -> None:
    """`pdfium.dll` is collected only if the analysis reaches pypdfium2.

    Two modules import it - `documents.py` for text extraction and
    `image_converter.py` for rasterising a page - and both must do it with a
    literal in-function statement. A dynamic import compiles and passes every
    conversion test in a source checkout, while the frozen build ships no PDF
    engine at all: the formats would be offered and then fail.
    """
    for path in (DOCUMENTS, IMAGE_CONVERTER):
        source = path.read_text(encoding="utf-8")
        assert re.search(r"^\s+import pypdfium2 as \w+$", source, re.MULTILINE), (
            f"{path.name} must import pypdfium2 with a literal statement inside "
            "a function so hook-pypdfium2_raw collects pdfium.dll"
        )
        assert not re.search(r"^import pypdfium2", source, re.MULTILINE), (
            f"{path.name} must not import pypdfium2 at module scope; the gate "
            "answers without loading the PDF engine"
        )
        assert "importlib.import_module" not in source, (
            f"{path.name} must not reach the PDF engine dynamically"
        )
