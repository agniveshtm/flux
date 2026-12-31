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

import ast
import re

from pathlib import Path

DOCUMENTS = (
    Path(__file__).resolve().parents[1] / "src" / "flux" / "services" / "documents.py"
)
SPEC = Path(__file__).resolve().parents[1] / "flux.spec"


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


def _import_lines_outside_functions(source: str, module: str) -> list[int]:
    """Lines where `module` is imported anywhere but inside a function body.

    A regex that only checks indentation is too weak, which is what a review
    caught: an import indented inside a **class body** or a module-level `if`
    block passes it, yet executes at import time like any module-scope import -
    exactly the startup cost the gate exists to avoid. Walking the AST and
    checking the parent node is the only way to say "this is in a function".
    """
    tree = ast.parse(source)
    parent: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[id(child)] = node

    offenders: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        if not any(name == module or name.startswith(f"{module}.") for name in names):
            continue
        if not isinstance(parent.get(id(node)), (ast.FunctionDef, ast.AsyncFunctionDef)):
            offenders.append(node.lineno)
    return offenders


def test_the_pdf_engine_is_imported_inside_functions_only() -> None:
    """`pdfium.dll` is collected only if the analysis reaches pypdfium2.

    Two modules read it - `documents.py` for text extraction and
    `image_converter.py` for rasterising a page - and both must do it with a
    literal in-function statement. A dynamic import compiles and passes every
    conversion test in a source checkout, while the frozen build ships no PDF
    engine at all: the formats would be offered and then fail.
    """
    for path in (DOCUMENTS, IMAGE_CONVERTER):
        source = path.read_text(encoding="utf-8")

        assert _import_lines_outside_functions(source, "pypdfium2") == [], (
            f"{path.name} imports pypdfium2 outside a function; the gate must "
            "answer with find_spec so the engine stays off the startup path"
        )
        # ...and it must actually import it somewhere, or the check above is
        # vacuously true and the frozen bundle silently ships no PDF engine.
        # The literal statement is what is pinned: a substring test is not
        # enough, because `find_spec("pypdfium2")` already puts the name in
        # the file and a dynamic import would satisfy it.
        assert re.search(r"^\s+import pypdfium2 as pdfium$", source, re.MULTILINE), (
            f"{path.name} must import pypdfium2 with a literal in-function "
            "statement for PyInstaller's analysis to collect the engine"
        )
        assert "importlib.import_module" not in source, (
            f"{path.name} must not reach the PDF engine dynamically"
        )


def test_the_renderer_is_imported_inside_a_function_only() -> None:
    """Same rule for mistune: `hook-mistune` collects its plugins off the back of it."""
    source = DOCUMENTS.read_text(encoding="utf-8")

    assert _import_lines_outside_functions(source, "mistune") == [], (
        "documents.py imports mistune outside a function; the gate must answer "
        "with find_spec so the renderer stays off the startup path"
    )


def test_the_html_reader_is_imported_inside_a_function_only() -> None:
    """markdownify and its BeautifulSoup parser must be reachable by analysis.

    Same rule as mistune: a literal in-function import is what lets PyInstaller
    collect the package and its parser. The literal is asserted positively
    because the outside-function check alone is vacuous: with no import
    statement at all it compared an empty list to an empty list, so a
    `__import__("markdownify")` would have passed it - verified, the test
    stayed green with exactly that substitution - and left the frozen build
    offering an `.html` row that cannot convert.
    """
    source = DOCUMENTS.read_text(encoding="utf-8")

    for module in ("markdownify", "bs4"):
        assert _import_lines_outside_functions(source, module) == [], (
            f"documents.py imports {module} outside a function; the gate must "
            "answer with find_spec so the reader stays off the startup path"
        )
    assert re.search(r"^\s+import markdownify$", source, re.MULTILINE), (
        "documents.py must import markdownify with a literal in-function "
        "statement for PyInstaller's analysis to collect it"
    )
    assert re.search(r"^\s+from bs4 import BeautifulSoup$", source, re.MULTILINE), (
        "documents.py must import BeautifulSoup with a literal in-function "
        "statement; markdownify's parser is collected off the back of it"
    )
    assert 'find_spec("markdownify")' in source, (
        "the HTML reader's gate must probe markdownify without importing it"
    )


def test_the_docx_reader_is_imported_inside_a_function_only() -> None:
    """mammoth is pure Python, so analysis is all it needs - if it can see it.

    No hook is required (the survey found none), which makes the literal
    in-function import the *only* thing that gets mammoth into the frozen
    bundle; a dynamic import would leave the `.docx` row offered and broken.
    The literal is asserted positively, for the same vacuity reason as the
    HTML reader: without an import statement the outside-function check has
    nothing to find and passes.
    """
    source = DOCUMENTS.read_text(encoding="utf-8")

    assert _import_lines_outside_functions(source, "mammoth") == [], (
        "documents.py imports mammoth outside a function; the gate must answer "
        "with find_spec so the reader stays off the startup path"
    )
    assert re.search(r"^\s+import mammoth$", source, re.MULTILINE), (
        "documents.py must import mammoth with a literal in-function statement "
        "for PyInstaller's analysis to collect it"
    )
    assert 'find_spec("mammoth")' in source, (
        "the DOCX reader's gate must probe mammoth without importing it"
    )


def test_the_highlighter_is_imported_inside_functions_only() -> None:
    """Pygments must stay off the startup path and be visible to analysis.

    The gate answers with `find_spec` like the other document libraries, so the
    literal imports live inside `_highlight_code` / `_token_css`; a module-level
    import would put Pygments on every launch even when no code is highlighted.
    """
    source = DOCUMENTS.read_text(encoding="utf-8")

    assert _import_lines_outside_functions(source, "pygments") == [], (
        "documents.py imports pygments outside a function; the gate must answer "
        "with find_spec so the highlighter stays off the startup path"
    )
    for statement in (
        r"^\s+from pygments import highlight$",
        r"^\s+from pygments\.formatters import HtmlFormatter$",
        r"^\s+from pygments\.lexers import get_lexer_by_name$",
    ):
        assert re.search(statement, source, re.MULTILINE), (
            f"documents.py must import pygments with a literal statement ({statement})"
        )
    # The imports live in `_pygments_highlight`, called inside the try/except of
    # `_highlight_code`, so a broken install still falls back to plain code.
    assert "def _pygments_highlight(" in source
    assert 'find_spec("pygments")' in source, (
        "the highlighter's gate must probe pygments without importing it"
    )


def test_spec_collects_pygments_submodules() -> None:
    """Pygments loads lexers, styles and formatters by name at runtime.

    Static analysis cannot see which modules a fence asks for, so the frozen
    build would silently lose highlighting without the collection the survey
    called for.
    """
    source = SPEC.read_text(encoding="utf-8")

    assert 'collect_submodules("pygments")' in source, (
        "flux.spec must collect pygments submodules for the frozen build"
    )
    assert 'collect_submodules("webview")' in source, (
        "flux.spec lost the webview collection while adding pygments"
    )
