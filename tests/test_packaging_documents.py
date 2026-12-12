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
