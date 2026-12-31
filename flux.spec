# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the Flux Windows executable.
#
#   uv run pyinstaller flux.spec     -> dist/flux/flux.exe (onedir, windowed)
#
# The onedir layout is deliberate: a one-file build unpacks the whole Python
# payload to a temp directory on every launch, which costs seconds of startup
# and is the layout AV scanners treat most suspiciously. With onedir the
# payload is unpacked once at install time, beside the executable, and
# sys._MEIPASS points at dist/flux/_internal - so flux.main._bundled_path()
# keeps resolving flux/frontend and flux/assets unchanged.
#
# dist/flux/ is zipped into the portable download and is the input for
# installer/flux.iss, which packages it into dist/flux-setup-<ver>.exe. Both
# artifacts are published by .github/workflows/release.yml on every v* tag.

import os
from PyInstaller.utils.hooks import copy_metadata, collect_submodules

# pywebview resolves its platform backend by name at runtime (webview.util
# picks winforms/edgechromium/etc. after startup), so static analysis alone
# can miss webview.platforms.* imports and the frozen app would die with a
# "backend not found" error on launch. Collecting every submodule up front
# removes that race. webview's own bundled hook (webview/__pyinstaller) is
# auto-discovered via the pyinstaller40 entry point and adds the js/ and
# lib/ data files (WebView2 interop DLLs) on top of this.
# Pygments loads its lexers, formatters and styles by name at runtime, so the
# bytecode analysis cannot see the modules a code fence actually asks for and
# the frozen app would lose syntax highlighting. Collecting its submodules
# keeps every lexer in the bundle.
hiddenimports = collect_submodules("webview") + collect_submodules("pygments")

# pillow-heif's binaries do not sit inside the package directory, so
# PyInstaller's static analysis misses the libraries: on Windows both parts
# are at site-packages root (the native extension _pillow_heif.*.pyd and
# libheif-<hash>.dll - nothing references the DLL statically), and on Linux
# the extension is at root while libheif lives in pillow_heif.libs/ (the
# auditwheel layout, with a versioned .so name). Without this collection the
# frozen app would fail to open .heic files with a loader error that the
# release smoke test (flux.exe --version) does not catch.
# Executed by tests/test_packaging.py, which runs this function directly.
def _pillow_heif_binaries() -> list[tuple[str, str]]:
    """Locate pillow-heif's shared libraries for bundling.

    On a system without pillow-heif installed, returns []. PyInstaller builds
    without error; HEIF simply won't be available in the frozen app (matching
    the runtime availability gate in image_converter._heif_available()).
    """
    try:
        import pillow_heif
    except ModuleNotFoundError:
        return []

    site_pkgs = os.path.dirname(os.path.dirname(pillow_heif.__file__))
    binaries: list[tuple[str, str]] = []
    for entry in os.listdir(site_pkgs):
        if entry.startswith("_pillow_heif.") and entry.endswith((".pyd", ".so", ".dylib")):
            binaries.append((os.path.join(site_pkgs, entry), "."))
        elif entry.startswith("libheif-") and entry.endswith((".dll", ".so", ".dylib")):
            binaries.append((os.path.join(site_pkgs, entry), "."))
    # Linux: auditwheel moves the patched libraries into pillow_heif.libs/,
    # mirrored here so the loader's relative RPATH keeps resolving.
    libs_dir = os.path.join(site_pkgs, "pillow_heif.libs")
    if os.path.isdir(libs_dir):
        for entry in os.listdir(libs_dir):
            binaries.append((os.path.join(libs_dir, entry), "pillow_heif.libs"))
    return binaries


a = Analysis(
    ["src/flux/main.py"],
    # src-layout: tells the analyzer where the `flux` package lives.
    pathex=["src"],
    binaries=_pillow_heif_binaries(),
    datas=[
        # Runtime static files, looked up through flux.main._bundled_path().
        # Modules imported from the bundle get __file__ = <_MEIPASS>/flux/...,
        # so the "flux/" destination lines up with the source layout
        # (src/flux/...) for them. The entry script is the exception - PyInstaller
        # runs it with __file__ = <_MEIPASS>/main.py, one level above the
        # package - which is why _bundled_path anchors frozen runs at
        # sys._MEIPASS/"flux" instead of Path(__file__).parent. Keep both
        # sides in sync; tests/test_main.py pins the contract.
        ("src/flux/frontend", "flux/frontend"),
        ("src/flux/assets", "flux/assets"),
        # pyproject.toml carries the single version pin, and in a frozen build
        # it is the one flux.__version__ reads first: it has a single filename,
        # so an in-place upgrade overwrites it and it can never be shadowed by
        # a stale sibling the way a leftover flux-<old>.dist-info (which Inno
        # Setup does not delete on upgrade) shadows the new metadata - the
        # 0.6.0 -> 0.7.0 incident. The copy_metadata call below is the
        # fallback for a build whose bundled pyproject.toml is ever missing.
        ("pyproject.toml", "."),
        *copy_metadata("flux"),
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="flux",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    # GUI application: end users must not get a console window. A windowed
    # build still gets a working sys.stdout when the parent supplies a handle,
    # which is what the release smoke test relies on: -RedirectStandardOutput
    # gives the process a real stdout pipe, so `flux.exe --version` prints the
    # version on it and the workflow can assert the text, not just the exit
    # code. sys.stdout is None only when nothing provides a handle (Explorer).
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="src/flux/assets/favicon.ico",
)

# onedir: the executable plus its _internal payload, unpacked at build time
# instead of on every launch.
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="flux",
)