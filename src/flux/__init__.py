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
#   1. a pyproject.toml found relative to this file - the repository root in a
#      source checkout (`parents[2]`) and `<sys._MEIPASS>` in a frozen build
#      (`parents[1]`, where flux.spec bundles the pin, which is also what makes
#      `python -m flux` and a bare interpreter import work before `uv sync`);
#   2. the installed distribution's metadata (`importlib.metadata`) - present in
#      a venv and in the frozen build (flux.spec copies it in with
#      copy_metadata("flux")), and the only source in a site-packages install;
#   3. a pyproject.toml in the working directory.
#
# pyproject.toml deliberately outranks the metadata. In a frozen onedir
# install the metadata lives in a version-named `flux-<ver>.dist-info`
# directory, and an in-place upgrade copies the new one beside the old
# without deleting it (Inno Setup overwrites; it never removes renamed
# files), so both are present and importlib.metadata returns the
# alphabetically first - the *old* version, permanently. That is how a
# 0.6.0 -> 0.7.0 upgrade kept reporting 0.6.0: the code was new,
# __version__ was not. The installer's [InstallDelete] removes the old
# payload before copying now, but the version must not depend on that
# cleanup having run, so the single-name pyproject.toml - overwritten in
# place on every upgrade - is read first. Both are derived from the same
# pin, so which one answers is unobservable when the install is clean.

_DISTRIBUTION = "flux"
_PIN_PATTERN = re.compile(r'^version = "([^"]+)"', re.MULTILINE)


def _pyproject_candidates(init_file: Path | None = None) -> tuple[Path, ...]:
    """pyproject.toml locations relative to this module, per layout.

    Source checkout: ``src/flux/__init__.py`` -> ``<repo>/pyproject.toml``
    (``parents[2]``). Frozen build: modules sit at ``<_MEIPASS>/flux/``, so
    the pin flux.spec bundles at ``<_MEIPASS>/pyproject.toml`` is
    ``parents[1]`` - one level shallower than the source layout, which is
    why both are probed (a missing candidate is simply skipped).
    """
    here = Path(init_file or __file__).resolve()
    return (
        here.parents[1] / "pyproject.toml",
        here.parents[2] / "pyproject.toml",
    )


def _version_from_pyproject(candidates: tuple[Path, ...]) -> str:
    """The pin in the first readable candidate, or "" when none has one."""
    for candidate in candidates:
        try:
            match = _PIN_PATTERN.search(candidate.read_text(encoding="utf-8"))
        except OSError:
            continue
        if match:
            return match.group(1)
    return ""


def _pinned_version() -> str:
    # The bundled/source pyproject.toml first: one filename, overwritten in
    # place by every upgrade, so it cannot be shadowed by a stale sibling
    # the way a leftover flux-<old>.dist-info shadows new metadata (see the
    # header comment). The metadata remains the fallback for installs with
    # no pyproject.toml beside the package (a site-packages wheel install).
    bundled = _version_from_pyproject(_pyproject_candidates())
    if bundled:
        return bundled

    try:
        from importlib.metadata import version

        resolved = version(_DISTRIBUTION)
        if resolved:
            return resolved
    except Exception:  # noqa: BLE001 - PackageNotFoundError and friends
        pass

    from_cwd = _version_from_pyproject((Path(os.getcwd()) / "pyproject.toml",))
    if from_cwd:
        return from_cwd

    raise RuntimeError(
        "flux: no installed distribution metadata and no pyproject.toml to "
        "read the version from - run `uv sync` first"
    )


__version__ = _pinned_version()

__all__ = ["__version__"]
