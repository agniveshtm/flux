"""The version has one pin: pyproject.toml's `project.version`.

`uv version --bump` rewrites pyproject.toml and uv.lock together. Everything
else derives from it:

* `flux.__version__` reads the installed distribution's metadata, falling back
  to pyproject.toml — so this test exercises the derivation rather than a
  second literal.
* the installer takes `/DMyAppVersion` from the release tag, which the release
  workflow already checks against pyproject.toml.
* the release tag itself is verified by the workflow, and the built exe's
  `--version` output is smoke-tested in the same job.

There is nothing left to keep in agreement by hand, which is the point: before
this, four places carried the number and a bump that missed one shipped a
mislabelled installer. Deleting the fallback in `installer/flux.iss` is the
testable part of that — see tests/test_packaging.py.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

import flux

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
INIT = PYPROJECT.parent / "src" / "flux" / "__init__.py"
ISS = PYPROJECT.parent / "installer" / "flux.iss"
SPEC = PYPROJECT.parent / "flux.spec"


def _pyproject_version() -> str:
    match = re.search(
        r'^version = "([^"]+)"',
        PYPROJECT.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert match, "pyproject.toml does not declare a project version"
    return match.group(1)


@functools.lru_cache(maxsize=None)
def _init_source() -> str:
    return INIT.read_text(encoding="utf-8")


def test_package_version_matches_pyproject() -> None:
    assert flux.__version__ == _pyproject_version()


def test_version_is_a_release_style_number() -> None:
    # The updater only offers releases whose numeric core is newer than the
    # running build, so the shipped version must parse as one.
    from flux.services.updater import parse_version

    assert parse_version(flux.__version__), f"unparsable version: {flux.__version__}"


def test_init_declares_no_literal_version() -> None:
    """`__init__.py` derives the version; it must not pin one again.

    A literal here is exactly the second source of truth this change removes,
    and it fails silently in the one place nobody looks at a bump. The
    derivation is metadata first (present in a venv and in the frozen build,
    where flux.spec collects it) with pyproject.toml as the fallback.
    """
    source = _init_source()
    assert not re.search(r'^__version__\s*=\s*"', source, re.MULTILINE), (
        "__init__.py pins __version__ to a literal; derive it from "
        "importlib.metadata / pyproject.toml instead"
    )
    assert "importlib.metadata" in source
    assert "_pinned_version" in source


def test_installer_has_no_fallback_version() -> None:
    """flux.iss must not carry a literal MyAppVersion fallback.

    CI always passes /DMyAppVersion, so a fallback is never exercised by the
    release - it only serves manual local builds, and a stale one mislabels
    them. Removing it makes ISCC fail loudly instead, and test.yml already
    proves the definition path compiles.
    """
    source = ISS.read_text(encoding="utf-8")
    assert not re.search(
        r'#define\s+MyAppVersion\s+"[^"]+"', source, re.MULTILINE
    ), (
        "flux.iss carries a literal MyAppVersion fallback; the version comes "
        "from pyproject.toml via the release tag - remove the literal"
    )
    assert "#ifndef MyAppVersion" in source
    assert "#error" in source, (
        "a missing /DMyAppVersion must be a build error, not a silent default"
    )


def test_spec_ships_the_fallback_inputs() -> None:
    """The frozen build must be able to resolve the version without a literal.

    copy_metadata("flux") puts the distribution's metadata in the bundle, which
    importlib.metadata reads in a frozen run the same way it reads it in a venv;
    pyproject.toml is bundled as the fallback for a build made before that
    collection existed. Dropping either reintroduces the need for a literal pin.
    """
    source = SPEC.read_text(encoding="utf-8")
    assert 'copy_metadata("flux")' in source, (
        "flux.spec does not copy the flux distribution metadata into the bundle"
    )
    assert '("pyproject.toml", ".")' in source, (
        "flux.spec does not bundle pyproject.toml as the version fallback"
    )
