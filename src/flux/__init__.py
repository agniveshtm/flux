"""flux - A Webview app built for file conversions."""

from __future__ import annotations

import os
import re
from pathlib import Path

# Runtime version of the application.
#
# There is exactly one pin now: pyproject.toml's `project.version`, which
# `uv version --bump` rewrites in pyproject.toml and uv.lock together. Every
# other place used to carry a copy - this file, the installer fallback, the
# release gate - and each bump was four hand edits that drifted whenever one was
# missed. So there is no literal to update here; the value is read, in order:
#
#   1. the installed distribution's metadata (`importlib.metadata`) - present in
#      a source checkout and in the frozen build (flux.spec copies it in with
#      copy_metadata("flux")), so it needs no data file of its own;
#   2. pyproject.toml at the repository root, for a source checkout with no
#      installed metadata - which is what makes `python -m flux` and a bare
#      interpreter import work before `uv sync`.
#
# Both are derived from the same pin, so which one answers is unobservable.

_DISTRIBUTION = "flux"
_PIN_PATTERN = re.compile(r'^version = "([^"]+)"', re.MULTILINE)


def _pinned_version() -> str:
    try:
        from importlib.metadata import version

        resolved = version(_DISTRIBUTION)
        if resolved:
            return resolved
    except Exception:  # noqa: BLE001 - PackageNotFoundError and friends
        pass

    # Source checkout: src/flux/__init__.py -> <repo>/pyproject.toml.
    candidates = (
        Path(__file__).resolve().parents[2] / "pyproject.toml",
        Path(os.getcwd()) / "pyproject.toml",
    )
    for candidate in candidates:
        try:
            match = _PIN_PATTERN.search(candidate.read_text(encoding="utf-8"))
        except OSError:
            continue
        if match:
            return match.group(1)

    raise RuntimeError(
        "flux: no installed distribution metadata and no pyproject.toml to "
        "read the version from - run `uv sync` first"
    )


__version__ = _pinned_version()

__all__ = ["__version__"]
