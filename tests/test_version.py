"""The version has one pin: pyproject.toml's `project.version`.

`uv version --bump` rewrites pyproject.toml and uv.lock together. Everything
else derives from it:

* `flux.__version__` reads the pyproject.toml beside the package first and
  the installed distribution's metadata only as a fallback — so this test
  exercises the derivation rather than a second literal. The order matters:
  an in-place onedir upgrade leaves the old version-named
  `flux-<old>.dist-info` beside the new metadata and `importlib.metadata`
  returns the alphabetically first (oldest) one, which is how a 0.7.0
  install kept reporting 0.6.0. See
  `test_version_ignores_stale_metadata_from_an_in_place_upgrade`.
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

import pytest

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
    derivation reads the pyproject.toml beside the package first (a venv
    checkout and the frozen build, where flux.spec bundles it) with the
    distribution metadata as the fallback.
    """
    source = _init_source()
    assert not re.search(r'^__version__\s*=\s*"', source, re.MULTILINE), (
        "__init__.py pins __version__ to a literal; derive it from "
        "importlib.metadata / pyproject.toml instead"
    )
    assert "importlib.metadata" in source
    assert "_pinned_version" in source


def test_version_ignores_stale_metadata_from_an_in_place_upgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: a 0.6.0 -> 0.7.0 upgrade kept reporting 0.6.0.

    An onedir Inno upgrade copies ``flux-0.7.0.dist-info`` beside the
    leftover ``flux-0.6.0.dist-info`` (overwrites never delete renamed
    files), and ``importlib.metadata`` returns the alphabetically first
    distribution - the old version. With the metadata answering stale, the
    resolved version must still be the pin, because the single-name
    pyproject.toml is read first and is overwritten in place on upgrade.
    """
    monkeypatch.setattr("importlib.metadata.version", lambda name: "0.6.0")

    assert flux._pinned_version() == _pyproject_version()


def test_frozen_layout_probes_the_meipass_pyproject(tmp_path: Path) -> None:
    """Frozen modules sit one level shallower than a source checkout.

    ``<_MEIPASS>/flux/__init__.py`` puts the bundled pin at ``parents[1]``;
    the source layout's ``parents[2]`` would miss it (that miss is why the
    fallback never saved the 0.7.0 upgrade). Simulate the upgraded install
    tree - both dist-infos present, one bundled pyproject.toml - and pin
    both the candidate order and the value it resolves to.
    """
    meipass = tmp_path / "_internal"
    init = meipass / "flux" / "__init__.py"
    (meipass / "flux").mkdir(parents=True)
    (meipass / "flux-0.6.0.dist-info").mkdir()
    (meipass / "flux-0.7.0.dist-info").mkdir()
    (meipass / "pyproject.toml").write_text('version = "0.7.0"\n', encoding="utf-8")

    candidates = flux._pyproject_candidates(init)

    assert candidates[0] == (meipass / "pyproject.toml").resolve()
    assert flux._version_from_pyproject(candidates) == "0.7.0"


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

    pyproject.toml is bundled at the bundle root and read first in a frozen
    run (one filename, overwritten in place on upgrade, so a stale sibling
    dist-info cannot shadow it); copy_metadata("flux") puts the distribution
    metadata in the bundle as the fallback. Dropping either reintroduces the
    need for a literal pin - or the stale-metadata failure above.
    """
    source = SPEC.read_text(encoding="utf-8")
    assert 'copy_metadata("flux")' in source, (
        "flux.spec does not copy the flux distribution metadata into the bundle"
    )
    assert '("pyproject.toml", ".")' in source, (
        "flux.spec does not bundle pyproject.toml as the frozen build's "
        "primary version source"
    )
