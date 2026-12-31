"""Packaging contracts: installer version, sidecar deployment and CIs.

The installer used to carry a #define fallback version for manual local builds.
CI always passes /DMyAppVersion, so the fallback was never exercised by a
release - and it drifted to 0.1.0 while the project was at 0.2.0, producing a
mislabelled flux-setup-<ver>.exe for anyone building locally. The version now
has one pin (pyproject.toml), the installer takes it from the tag via
/DMyAppVersion, and a missing definition is a build error rather than a silent
default. See tests/test_version.py for the pin itself.

The installer must also place ffmpeg.exe beside flux.exe: a frozen
build resolves the sidecar relative to sys.executable, so an installer that
packages only the Python exe silently downgrades installed copies to the
image-only app. Both workflows are pinned here because a release that forgets
to stage dist\\ffmpeg.exe fails at ISCC time and a PR that forgets the test
workflow's placeholder fails in CI.

Also covers flux.spec: pillow-heif's binaries sit at site-packages root rather
than inside the package, so PyInstaller's static analysis would miss them
without an explicit collection step - and a frozen exe missing libheif fails
to open .heic files with an error the release smoke test does not catch.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from flux.services import ffmpeg as ffmpeg_module

REPO_ROOT = Path(__file__).resolve().parents[1]
ISS = REPO_ROOT / "installer" / "flux.iss"
SPEC = REPO_ROOT / "flux.spec"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"
TEST_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "test.yml"


def test_installer_has_no_version_fallback() -> None:
    """flux.iss must not carry a literal version; the pin lives in pyproject.

    CI always passes /DMyAppVersion, so a fallback would never be exercised by
    a release - it only ever served manual local builds, and the last one to
    drift shipped a mislabelled setup. A missing definition now fails the
    build at ISCC time instead. The compile path with a value supplied is
    already exercised by test.yml's installer check.
    """
    source = ISS.read_text(encoding="utf-8")
    assert not re.search(
        r'#define\s+MyAppVersion\s+"[^"]+"', source
    ), (
        "installer/flux.iss carries a literal MyAppVersion fallback; the "
        "version comes from pyproject.toml via the release tag"
    )
    assert "#ifndef MyAppVersion" in source
    assert "#error" in source, (
        "a missing /DMyAppVersion must fail the build, not default silently"
    )


def test_installer_declares_the_built_architecture() -> None:
    # PyInstaller on x64 Python produces an x64 exe. ArchitecturesAllowed's
    # default depends on whether ISCC emits a 32-bit or 64-bit Setup - and on
    # 32-bit Setup it is x86compatible, which would install this x64 app on
    # 32-bit Windows. The pair below is Inno's own documented example for a
    # 64-bit-only app (x64 plus Arm64, which runs x64 under emulation).
    source = ISS.read_text(encoding="utf-8")
    assert "ArchitecturesAllowed=x64compatible" in source, (
        "installer/flux.iss does not restrict the install to x64-compatible "
        "systems; on a 32-bit Setup the default would allow 32-bit Windows"
    )
    assert "ArchitecturesInstallIn64BitMode=x64compatible" in source


_ISS_REGISTRY_FIELD = re.compile(r'(\w+):\s*(?:"([^"]*)"|([^;\r\n]*))')


def _iss_registry_entries() -> list[dict[str, str]]:
    """Parse [Registry] rows, keeping quoted values containing a semicolon.

    `ValueData: "{olddata};{app}"` has a `;` inside the quotes, so a naive
    split on `;` would cut the value in half.
    """
    source = ISS.read_text(encoding="utf-8")
    match = re.search(r"(?ms)^\[Registry\]\s*$(.*?)(?=^\[|\Z)", source)
    assert match, "[Registry] section not found in installer/flux.iss"
    entries: list[dict[str, str]] = []
    for line in match.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        fields: dict[str, str] = {}
        for field in _ISS_REGISTRY_FIELD.finditer(line):
            value = field.group(2) if field.group(2) is not None else field.group(3)
            fields[field.group(1)] = value.strip()
        if fields:
            entries.append(fields)
    return entries


def test_installer_adds_the_app_to_the_user_path() -> None:
    """Issue #85: an installed copy exposes `flux` on PATH in a new terminal.

    HKCU because the install itself is per-user (no UAC), REG_EXPAND_SZ so
    existing %VAR% entries keep expanding, and Checks so a reinstall or silent
    in-app update cannot append {app} twice. The empty-PATH case writes {app}
    alone: "{olddata};{app}" would put an empty element (the current directory)
    at the front of PATH.
    """
    source = ISS.read_text(encoding="utf-8")
    assert re.search(r"^ChangesEnvironment=yes\s*$", source, re.MULTILINE), (
        "the installer changes PATH but does not broadcast the change"
    )

    path_rows = [
        row
        for row in _iss_registry_entries()
        if row.get("Subkey") == "Environment" and row.get("ValueName") == "Path"
    ]
    assert len(path_rows) == 2, f"expected the two PATH rows, got {path_rows}"
    for row in path_rows:
        assert row.get("Root") == "HKCU", "PATH must be changed per-user; HKLM needs admin"
        assert row.get("ValueType") == "expandsz", (
            "PATH must stay REG_EXPAND_SZ or existing %VAR% entries stop expanding"
        )

    set_rows = [row for row in path_rows if row.get("ValueData") == "{app}"]
    add_rows = [row for row in path_rows if row.get("ValueData") == "{olddata};{app}"]
    assert len(set_rows) == 1 and len(add_rows) == 1, path_rows
    assert set_rows[0].get("Check") == "PathNeedsSet('{app}')"
    assert add_rows[0].get("Check") == "PathNeedsAdd('{app}')"

    code = source[source.index("[Code]"):]
    assert "function PathNeedsSet(" in code
    assert "function PathNeedsAdd(" in code
    # The membership test is delimited and case-insensitive, so a prefix such
    # as ...\Flux2 is not mistaken for ...\Flux and an update stays idempotent.
    assert "Uppercase(Param)" in code and "Uppercase(OrigPath)" in code


def test_installer_removes_the_path_entry_on_uninstall() -> None:
    """Uninstall must not leave a dangling {app} entry in the user PATH."""
    source = ISS.read_text(encoding="utf-8")
    code = source[source.index("[Code]"):]

    assert "procedure RemoveFromPath(" in code
    assert "procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep)" in code
    assert "CurUninstallStep = usUninstall" in code
    assert "RemoveFromPath(ExpandConstant('{app}'))" in code
    assert "Uppercase(Part) <> Uppercase(Entry)" in code, (
        "PATH entries are case-insensitive on Windows"
    )
    assert "RegWriteExpandStringValue(HKCU, 'Environment', 'Path', NewPath)" in code
    assert "RegDeleteValue(HKCU, 'Environment', 'Path')" in code, (
        "removing the last entry should delete the value, not leave it empty"
    )


def _iss_defines() -> dict[str, str]:
    """The #define constants the .iss uses for artifact names."""
    return dict(
        re.findall(
            r'^#define\s+(\w+)\s+"([^"]+)"',
            ISS.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
    )


def _iss_file_entries() -> list[dict[str, str]]:
    """Parse [Files] rows into {directive: value} maps.

    Comments are skipped and {#Define} placeholders are expanded, so the
    assertions compare real paths rather than Inno preprocessor syntax.
    """
    source = ISS.read_text(encoding="utf-8")
    match = re.search(r"(?ms)^\[Files\]\s*$(.*?)(?=^\[|\Z)", source)
    assert match, "[Files] section not found in installer/flux.iss"
    defines = _iss_defines()
    entries: list[dict[str, str]] = []
    for line in match.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        fields: dict[str, str] = {}
        for part in line.split(";"):
            key, sep, value = part.strip().partition(":")
            if sep:
                fields[key.strip()] = value.strip().strip('"')
        if "Source" in fields:
            fields["Source"] = re.sub(
                r"\{#(\w+)\}",
                lambda m: defines.get(m.group(1), m.group(0)),
                fields["Source"],
            )
            entries.append(fields)
    return entries


def test_installer_ships_ffmpeg_beside_flux() -> None:
    """The sidecar and the exe must land in the same directory.

    locate_ffmpeg() looks for ffmpeg.exe beside sys.executable, which in an
    installed copy is {app}\\flux.exe. A different DestDir (or no sidecar row
    at all) leaves installed builds image-only while every test still passes.

    The app itself ships as an onedir bundle, so its [Files] row is a wildcard
    over dist\\flux - the row has to recurse or the payload never lands.
    """
    defines = _iss_defines()
    assert defines.get("MyFfmpegExeName") == "ffmpeg.exe"
    entries = _iss_file_entries()
    app = [e for e in entries if e["Source"].endswith("dist\\flux\\*")]
    sidecar = [e for e in entries if e["Source"].endswith(defines["MyFfmpegExeName"])]

    assert len(app) == 1, f"expected one onedir app row, got {app}"
    assert len(sidecar) == 1, f"expected one ffmpeg.exe row, got {sidecar}"
    assert "recursesubdirs" in app[0].get("Flags", ""), (
        "the onedir payload is a subdirectory; without recursesubdirs the "
        "installed copy cannot import its own modules"
    )
    assert sidecar[0]["DestDir"] == app[0]["DestDir"] == "{app}"
    assert "ignoreversion" in sidecar[0].get("Flags", "")


def test_installer_deletes_the_previous_payload_before_copying() -> None:
    """An in-place upgrade must not leave the old build's files behind.

    Inno overwrites same-named files but never deletes ones the new build no
    longer ships, so the previous ``_internal`` payload survived every
    upgrade - including the old version-named ``flux-<ver>.dist-info`` whose
    presence made ``importlib.metadata`` return the old version and a
    0.7.0 install report 0.6.0. The [InstallDelete] row removes the payload
    before [Files] copies the new one; nothing user-owned lives under there.
    """
    source = ISS.read_text(encoding="utf-8")
    match = re.search(r"(?ms)^\[InstallDelete\]\s*$(.*?)(?=^\[|\Z)", source)
    assert match, "[InstallDelete] section not found in installer/flux.iss"
    body = "\n".join(
        line for line in match.group(1).splitlines() if not line.strip().startswith(";")
    )
    assert "filesandordirs" in body, "[InstallDelete] does not remove directories"
    assert r"{app}\_internal" in body, (
        "[InstallDelete] does not remove the previous onedir payload"
    )


def test_installer_shows_the_project_licence() -> None:
    """The setup must not install code without naming a licence.

    Flux is MIT and the bundled ffmpeg is GPLv3 (its text ships beside the
    binary). Without LicenseFile the wizard had no licence page at all.
    """
    source = ISS.read_text(encoding="utf-8")
    assert re.search(r"^LicenseFile=", source, re.MULTILINE), (
        "installer/flux.iss has no LicenseFile row"
    )


def test_installer_ships_the_sidecar_licence() -> None:
    """GPLv3's licence text must accompany the GPL ffmpeg binary."""
    defines = _iss_defines()
    entries = _iss_file_entries()
    licence = [e for e in entries if e["Source"].endswith(defines["MyFfmpegLicense"])]

    assert len(licence) == 1, f"no LICENSE-ffmpeg.txt row in [Files]: {entries}"
    assert licence[0]["DestDir"] == "{app}"


def test_frozen_ffmpeg_resolves_beside_the_executable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The installer's {app} row is correct because the code reads that dir.

    Pins the other half of the contract: if frozen resolution ever moved
    elsewhere (a _MEIPASS resource, say), shipping the sidecar beside flux.exe
    would silently stop working while every installer test stayed green.
    """
    # locate_ffmpeg uses the platform's executable name: ffmpeg.exe on
    # Windows (what the installer ships), ffmpeg elsewhere. This suite runs
    # on Ubuntu too, so name the stand-in the way the code actually probes.
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    sidecar = tmp_path / name
    sidecar.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "flux.exe"))
    monkeypatch.delenv("FLUX_FFMPEG", raising=False)

    assert ffmpeg_module.locate_ffmpeg() == sidecar


def test_release_workflow_stages_ffmpeg_before_compiling_the_installer() -> None:
    """ISCC reads dist\\ffmpeg.exe, which only exists after the staging step."""
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")

    assert "vendor\\ffmpeg.exe" in text, "release.yml never copies the sidecar"
    assert "dist\\ffmpeg.exe" in text, "release.yml never stages it into dist"
    assert text.index("vendor\\ffmpeg.exe") < text.index("installer\\flux.iss"), (
        "the sidecar is staged after ISCC runs"
    )


def test_test_workflow_stages_a_placeholder_sidecar_for_iscc() -> None:
    """The PR installer check needs a placeholder for every Source row."""
    text = TEST_WORKFLOW.read_text(encoding="utf-8")
    assert "dist\\ffmpeg.exe" in text, (
        "test.yml's ISCC check would fail on the sidecar [Files] row"
    )


def test_release_workflow_fetches_a_verified_ffmpeg() -> None:
    """A clean checkout has no gitignored sidecar; CI must fetch and verify it."""
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    readme = (REPO_ROOT / "vendor" / "README.md").read_text(encoding="utf-8")
    archive_digest = re.search(r"SHA-256 \| `([0-9a-f]+)`", readme)
    assert archive_digest, "vendor/README.md no longer pins the archive digest"

    assert "ffmpeg-9.0.2-essentials_build.zip" in text, "no pinned archive to fetch"
    assert archive_digest.group(1) in text, (
        "release.yml does not verify the archive against vendor/README.md"
    )
    assert "Get-FileHash" in text, "the download is not digest-checked"
    assert "vendor\\ffmpeg.exe" in text, "the verified binary is not staged"


def test_release_workflow_enforces_the_installer_size_cap() -> None:
    """The PRD's '<100 MB installer' criterion is decimal MB, not MiB."""
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    assert "100 * 1000 * 1000" in text, "no 100 MB cap in the release workflow"
    assert "100 * 1024 * 1024" not in text, "the size gate still uses MiB"


def test_release_workflow_publishes_the_optional_portable_sidecar() -> None:
    """A portable flux.exe has no ffmpeg beside it unless the asset is shipped."""
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    assert "dist/ffmpeg.exe" in text, (
        "portable downloads would stay image-only with no companion asset"
    )
    assert "vendor/LICENSE-ffmpeg.txt" in text, (
        "the GPLv3 sidecar is published without its licence text"
    )


def _spec_heif_binaries() -> list[tuple[str, str]]:
    """Execute flux.spec's _pillow_heif_binaries() for this platform.

    The function is extracted from the spec source rather than imported,
    because importing flux.spec would run PyInstaller's Analysis at module
    level. Executing the shipped function (rather than re-deriving its globs
    here) is what makes this a behavioural check: a regression in the spec's
    collection logic fails this test on both OS legs.
    """
    import os
    from typing import Any, Callable, cast

    source = SPEC.read_text(encoding="utf-8")
    match = re.search(
        r"(?ms)^def _pillow_heif_binaries\(\).*?(?=^\S|\Z)", source
    )
    assert match, "_pillow_heif_binaries not found in flux.spec"
    namespace: dict[str, Any] = {"os": os}
    exec(compile(match.group(0), str(SPEC), "exec"), namespace)
    fn = namespace["_pillow_heif_binaries"]
    assert callable(fn)
    return cast(Callable[[], list[tuple[str, str]]], fn)()


def _heif_available() -> bool:
    """Whether pillow-heif can be imported and registered."""
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        return True
    except Exception:
        return False


@pytest.mark.skipif(
    not _heif_available(),
    reason="pillow-heif is not installed; HEIF support is unavailable on this build",
)
def test_spec_collects_pillow_heif_binaries() -> None:
    """flux.spec must bundle pillow-heif's native extension and libheif.

    pillow-heif's libraries do not sit inside the package directory: on
    Windows both parts are at site-packages root (_pillow_heif.*.pyd and
    libheif-<hash>.dll); on Linux the extension is at root while libheif
    lives in pillow_heif.libs/ under a versioned name (auditwheel). PyInstaller's
    static analysis references the extension but not the library, so without
    the spec's explicit collection the frozen exe would fail to open .heic
    files while passing the --version smoke test.
    """
    binaries = _spec_heif_binaries()
    names = [Path(src).name for src, _dest in binaries]

    assert any(name.startswith("_pillow_heif.") for name in names), (
        f"no _pillow_heif native extension collected from {names}"
    )
    assert any("libheif" in name for name in names), (
        f"no libheif library collected from {names}"
    )
    for src, dest in binaries:
        assert Path(src).is_file(), f"collected binary does not exist: {src}"
        assert dest, f"collected binary has no destination: {src}"


def test_spec_builds_onedir_not_onefile() -> None:
    """Startup must not unpack the payload on every launch.

    A one-file build extracts its whole archive to a temp directory each time
    the app opens; onedir unpacks once at build time and runs from dist/flux.
    The spec is the only place that decides which, so it is pinned here.
    """
    source = SPEC.read_text(encoding="utf-8")
    assert "COLLECT(" in source, "flux.spec lost its onedir COLLECT step"
    assert "exclude_binaries=True" in source, (
        "EXE still embeds the binaries, so the build is back to one-file"
    )


def test_release_workflow_ships_the_onedir_build_as_a_zip() -> None:
    """flux.exe alone cannot run from an onedir build; the download is a zip."""
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    assert "dist\\flux\\flux.exe" in text, (
        "the smoke test still points at the one-file dist\\flux.exe"
    )
    assert "Compress-Archive" in text, "the portable onedir folder is never zipped"
    assert "dist/flux-windows-x64.zip" in text, "the portable archive is not published"


# --- release authorisation (issue #71) ----------------------------------------


def test_release_workflow_checks_the_tag_is_an_ancestor_of_main() -> None:
    """A tag on a side-branch commit must not publish a release.

    The workflow triggers on any `v*` tag and the tag/pyproject check is only
    about naming; without the ancestry guard a collaborator who can create a
    tag can publish unreviewed code - and every installed copy's updater then
    offers it (issue #71). The guard runs in the workflow the tagged commit
    carries, so it stops the ordinary case, not a tag author who rewrites
    release.yml; a repository ruleset on tag creation is the control for that.
    """
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    guard_at = text.index("Verify the tagged commit is on main")
    assert guard_at < text.index("\n  build-exe:")
    guard = text[guard_at:text.index("Verify tag matches pyproject.toml")]
    assert "git fetch" in guard and "+main:refs/remotes/origin/main" in guard
    # The polarity, not just the command: `if git merge-base ...` would accept
    # side-branch tags and reject main ones.
    assert 'if ! git merge-base --is-ancestor "$GITHUB_SHA" origin/main; then' in guard
    assert "exit 1" in guard, "the guard must fail the job, not just report"
    assert "continue-on-error" not in guard, (
        "a soft-failing guard cannot gate the release"
    )
    # A one-commit clone has no history to test ancestry against.
    assert "fetch-depth: 0" in text[:guard_at], "the guarding checkout is shallow"

    # The guard only gates the publish if the publish job actually needs it and
    # the job carrying it cannot fail softly.
    test_job = text[text.index("\n  test:"):text.index("\n  build-exe:")]
    assert "continue-on-error" not in test_job, "the test job must not fail softly"
    build_job = text[text.index("\n  build-exe:"):]
    assert re.search(r"^    needs:\s*test\s*$", build_job, re.M), (
        "build-exe does not depend on the test job, so a failed guard would "
        "not stop the publish"
    )


def test_the_publishing_job_names_the_release_environment() -> None:
    """The reviewer rule is configured on one environment, by name.

    Renaming it (to `staging`, say) would detach build-exe from the rule and
    leave the test passing; only the exact name pins the gate (issue #71).
    """
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    build = text[text.index("\n  build-exe:"):]
    assert re.search(r"^    environment:\s*release\s*$", build, re.M), (
        "build-exe must name the `release` environment - the one a "
        "required-reviewer protection rule is attached to in repository settings"
    )


def _guard_script() -> str:
    """The guard step's `run:` script exactly as release.yml carries it."""
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    start = text.index("Verify the tagged commit is on main")
    run_at = text.index("run: |", start)
    lines = text[run_at:].splitlines()[1:]
    body: list[str] = []
    indent: int | None = None
    for line in lines:
        if not line.strip():
            body.append("")
            continue
        current = len(line) - len(line.lstrip())
        if indent is None:
            indent = current
        if current < indent:
            break
        body.append(line[indent:])
    return "\n".join(body).strip() + "\n"


def _bash() -> str | None:
    """A POSIX shell to run the workflow's bash step with.

    Git for Windows ships one and is checked first: the `bash` that Windows
    puts on PATH is the WSL launcher, which is not the shell GitHub runs.
    """
    for candidate in (
        os.environ.get("GIT_BASH"),
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return shutil.which("bash")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "flux-test",
            "GIT_AUTHOR_EMAIL": "flux-test@example.invalid",
            "GIT_COMMITTER_NAME": "flux-test",
            "GIT_COMMITTER_EMAIL": "flux-test@example.invalid",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
    )
    return subprocess.run(
        ["git", *args], cwd=str(cwd), env=env, capture_output=True, text=True
    )


def _run_guard(checkout: Path) -> subprocess.CompletedProcess:
    """Run the workflow's own guard script against this checkout.

    The `run:` step is extracted from release.yml and executed as it stands -
    not a copy of its commands - so inverting the test or dropping the fetch
    fails here too. GITHUB_SHA is the checked-out commit, which is what
    actions/checkout leaves the tag pointing at.
    """
    bash = _bash()
    if bash is None:
        pytest.skip("no POSIX bash available to run the release workflow's guard step")
    (checkout / "guard.sh").write_text(_guard_script(), encoding="utf-8", newline="\n")
    env = dict(os.environ)
    env.update(
        {
            "GITHUB_SHA": _git(checkout, "rev-parse", "HEAD").stdout.strip(),
            "GITHUB_REF_NAME": "v9.9.9",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
    )
    return subprocess.run(
        [bash, "guard.sh"], cwd=str(checkout), env=env, capture_output=True, text=True
    )


def test_the_ancestry_guard_accepts_a_tag_on_main_and_rejects_a_side_branch(
    tmp_path: Path,
) -> None:
    """Run the workflow's guard script on a real repo: main passes, side fails."""
    remote = tmp_path / "remote.git"
    assert _git(tmp_path, "init", "--bare", str(remote)).returncode == 0

    work = tmp_path / "work"
    assert _git(tmp_path, "init", "-b", "main", str(work)).returncode == 0
    assert _git(work, "remote", "add", "origin", str(remote)).returncode == 0
    (work / "app.txt").write_text("v1\n", encoding="utf-8")
    assert _git(work, "add", "app.txt").returncode == 0
    assert _git(work, "commit", "-m", "on main").returncode == 0
    main_sha = _git(work, "rev-parse", "HEAD").stdout.strip()
    assert _git(work, "push", "origin", "main").returncode == 0

    assert _git(work, "checkout", "-b", "side").returncode == 0
    (work / "app.txt").write_text("unreviewed\n", encoding="utf-8")
    assert _git(work, "commit", "-am", "side branch work").returncode == 0
    side_sha = _git(work, "rev-parse", "HEAD").stdout.strip()
    assert _git(work, "push", "origin", "side").returncode == 0

    # Single-branch clones: the only origin/main these checkouts get is the one
    # the guard's own fetch creates, so dropping that fetch fails the test.
    on_main = tmp_path / "checkout-main"
    assert _git(
        tmp_path, "clone", "--branch", "side", "--single-branch", str(remote), str(on_main)
    ).returncode == 0
    assert _git(on_main, "checkout", main_sha).returncode == 0
    accepted = _run_guard(on_main)
    assert accepted.returncode == 0, (
        "a tag on a main commit must pass the guard:\n"
        + accepted.stdout + accepted.stderr
    )

    on_side = tmp_path / "checkout-side"
    assert _git(
        tmp_path, "clone", "--branch", "side", "--single-branch", str(remote), str(on_side)
    ).returncode == 0
    assert _git(on_side, "checkout", side_sha).returncode == 0
    rejected = _run_guard(on_side)
    assert rejected.returncode != 0, (
        "a tag on a side-branch commit passed the ancestry guard:\n"
        + rejected.stdout + rejected.stderr
    )
    assert "not on main" in rejected.stdout


# --- CI supply chain (issues #56, #59) ----------------------------------------

WORKFLOWS = REPO_ROOT / ".github" / "workflows"
FRONTEND = REPO_ROOT / "src" / "flux" / "frontend"


def _workflow(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def _workflow_code(name: str) -> str:
    """A workflow without its comment lines - what the runner actually executes."""
    lines = _workflow(name).splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


def _workflow_level_permissions(text: str) -> str:
    """The permissions block that applies to every job (before `jobs:`)."""
    match = re.search(r"(?ms)^permissions:\n((?:[ \t]+[^\n]*\n)+)", text)
    assert match, "workflow has no top-level permissions block"
    return match.group(1)


def test_every_action_is_pinned_to_a_commit_sha() -> None:
    """A tag is mutable; a release job holding contents: write must not trust one.

    The repository already SHA-pinned two actions and digest-verified ffmpeg;
    this pins the rule for the rest, so a `uses: actions/checkout@v4` cannot
    come back by habit.
    """
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        references = re.findall(r"uses:\s*([^@\s]+)@(\S+)", text)
        assert references, f"{path.name} has no actions at all - did the scan break?"
        for action, ref in references:
            hex_part = ref.split("#")[0].strip()
            assert re.fullmatch(r"[0-9a-f]{40}", hex_part), (
                f"{path.name}: {action}@{ref} is not pinned to a 40-character "
                "commit SHA"
            )
        # Every pin carries the release tag it corresponds to, so a reader (and
        # a future dependabot bump) can tell what the SHA is.
        for match in re.finditer(r"uses:\s*\S+@[0-9a-f]{40}\s*(#.*)?$", text, re.M):
            assert match.group(1), f"{path.name}: a SHA pin has no `# vX` comment"


def test_pages_deploy_privileges_live_only_on_the_deploy_job() -> None:
    """The build job uploads a folder; only the deploy job needs to publish."""
    text = _workflow("pages.yml")

    assert "pages" not in _workflow_level_permissions(text), (
        "pages: write is granted at workflow level, so the build job holds it"
    )
    assert "id-token" not in _workflow_level_permissions(text), (
        "id-token: write is granted at workflow level"
    )
    deploy_at = text.index("\n  deploy:")
    assert text.index("pages: write") > deploy_at, (
        "pages: write must sit inside the deploy job"
    )
    assert text.index("id-token: write") > deploy_at, (
        "id-token: write must sit inside the deploy job"
    )


def test_the_installer_toolchain_is_pinned_and_digest_verified() -> None:
    """The compiler that builds the setup is trusted the way ffmpeg is.

    The old `choco install innosetup` was unpinned and, because windows-latest
    already carries Inno Setup, never even ran - the image's own unpinned copy
    compiled the installer. Both workflows now download one pinned installer,
    check its SHA-256 and install it into a private folder.
    """
    digests = set()
    for name in ("release.yml", "test.yml"):
        text = _workflow(name)
        assert "choco install innosetup" not in _workflow_code(name), (
            f"{name} still installs Inno Setup unpinned through chocolatey"
        )
        assert "Get-FileHash -Algorithm SHA256" in text, (
            f"{name} downloads the compiler without hashing it"
        )
        assert "digest mismatch" in text, (
            f"{name} never fails the job on a digest mismatch"
        )
        assert "ISCC.exe" in text and "ISCC_PATH" in text, (
            f"{name} does not use the private install it just verified"
        )
        found = re.findall(r"innosetup-(\d+\.\d+\.\d+)\.exe", text)
        pinned = re.findall(r'\$digest\s*=\s*"([0-9a-f]{64})"', text)
        assert found and pinned, f"{name} lost its pinned installer version/digest"
        digests.add(pinned[0])
        assert f"is-{'_'.join(found[0].split('.'))}" in text, (
            f"{name} does not pin the release tag the installer comes from"
        )
    assert len(digests) == 1, (
        "release.yml and test.yml verify different Inno Setup digests; bump both"
    )


def test_the_css_job_installs_the_locked_tailwind_tree() -> None:
    """`npx --yes tailwindcss@x` pinned one package and resolved the rest live."""
    text = _workflow("test.yml")
    assert "npx --yes tailwindcss" not in _workflow_code("test.yml"), (
        "the CSS job still resolves Tailwind from the registry at build time"
    )
    assert "npm ci" in text, "the CSS job does not install from the lock file"
    assert "npx --no-install tailwindcss" in text, (
        "the rebuild is not restricted to the packages `npm ci` installed"
    )

    manifest = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((FRONTEND / "package-lock.json").read_text(encoding="utf-8"))
    version = manifest["devDependencies"]["tailwindcss"].lstrip("^~")
    locked = lock["packages"]["node_modules/tailwindcss"]
    assert locked["version"] == version, (
        f"package.json pins {version} but the lock resolves {locked['version']}"
    )
    assert locked.get("integrity"), "the locked Tailwind entry carries no integrity hash"
    assert "node_modules" in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8"), (
        "node_modules is not ignored, so a local CSS build risks committing it"
    )


# --- reproducible builds and token hygiene (issue #72) ------------------------


def test_every_uv_sync_honours_the_lockfile() -> None:
    """`uv sync` re-resolves whenever pyproject.toml and uv.lock disagree.

    Without --locked, a branch that edits a bound in pyproject.toml and never
    regenerates uv.lock stays green, and the release job resolves fresh
    versions inside the runner - so the installer can ship wheels whose hashes
    the committed pins never named. Every workflow that runs `uv sync` is
    scanned, the Pages build included: it imports the converter registry, so it
    installs the project too.
    """
    for name in ("release.yml", "test.yml", "pages.yml"):
        code = _workflow_code(name)
        syncs = [line for line in code.splitlines() if "uv sync" in line]
        assert syncs, f"{name}: the uv sync scan found nothing to check"
        for line in syncs:
            assert "--locked" in line, (
                f"{name}: `{line.strip()}` re-resolves inside the runner; "
                "every uv sync must pass --locked"
            )


def test_the_build_backend_is_pinned_to_an_exact_version() -> None:
    """The PEP 517 backend compiles the wheel the installer ships.

    `uv_build>=0.14.0,<0.15.0` was a range and uv.lock carries no uv-build
    entry, so nothing fixed which compiler version ran. An exact `==` pin is
    what uv honours: it uses its bundled backend when the running uv matches
    and downloads this pinned wheel otherwise, so the version is fixed either
    way.
    """
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    build = config["build-system"]
    assert build["build-backend"] == "uv_build"

    requirements = build["requires"]
    backend = [r for r in requirements if re.match(r"uv[-_]build(\W|$)", r)]
    assert len(backend) == 1, (
        f"expected exactly one uv_build build requirement, got {requirements}"
    )
    assert re.fullmatch(r"uv[-_]build==[0-9]+(?:\.[0-9]+)*", backend[0]), (
        f"build-system.requires {backend[0]!r} is not an exact `uv_build==X.Y.Z` "
        "pin; a range leaves the compiler that builds the shipped wheel unfixed"
    )


def _checkout_steps(text: str) -> list[str]:
    """Every actions/checkout step in a workflow, as its raw YAML block.

    A step's block runs from its `- uses:` line to the next line indented no
    further than that `- uses:`, so a `with:` under the checkout is inside the
    block and the following step's keys are not.
    """
    blocks: list[str] = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if "uses: actions/checkout@" not in line:
            continue
        indent = len(line) - len(line.lstrip())
        block = [line]
        for following in lines[index + 1 :]:
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            block.append(following)
        blocks.append("\n".join(block))
    return blocks


def test_the_release_checkouts_do_not_persist_the_token() -> None:
    """actions/checkout leaves the job token in .git/config by default.

    In build-exe, which holds contents: write, that is the publishing
    credential: uv sync, PyInstaller, the ffmpeg download and the Inno Setup
    install all run after the checkout, each able to read it off disk. Nothing
    in the release workflow needs git auth afterwards - the ancestry guard's
    fetch reaches the public repository anonymously.
    """
    text = _workflow("release.yml")
    steps = _checkout_steps(text)
    assert len(steps) >= 2, (
        f"expected one checkout per release job, found {len(steps)}"
    )
    for step in steps:
        assert re.search(r"^\s+persist-credentials:\s*false\s*$", step, re.M), (
            "a release.yml checkout keeps the job token in .git/config:\n" + step
        )

    build_steps = _checkout_steps(text[text.index("\n  build-exe:") :])
    assert build_steps, "the build-exe job has no checkout step to check"
