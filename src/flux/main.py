from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import NotRequired, TypedDict

import webview

from flux import __version__
from flux.window import FluxAPI

_CLI_USAGE = """\
usage: flux [--help] [--version]

A desktop app for file conversions.
"""


def _cli_print(text: str) -> None:
    """Best-effort stdout write for the informational CLI flags.

    The packaged build is a windowed (console-less) executable: sys.stdout
    exists there only while the parent supplies a handle. The release smoke
    test redirects the process stdout, so the version text is delivered; a
    plain launch (e.g. from Explorer) supplies none and sys.stdout is None.
    --version and --help must exit 0 in both cases, so a missing or unusable
    stream degrades to silence instead of a traceback that would fail the
    smoke test.
    """
    stream = getattr(sys, "stdout", None)
    if stream is None:
        return
    try:
        print(text, file=stream)
    except (OSError, ValueError):
        pass


def _handle_cli_flags(argv: list[str]) -> bool:
    """Handle --version/--help before any GUI work, and report if handled.

    The release workflow smoke-tests the built executable with --version:
    the flag path deliberately runs after the module-level imports so the
    test exercises the whole frozen import chain (webview, Pillow, the
    flux package) while never opening a window.
    """
    if "--version" in argv or "-V" in argv:
        _cli_print(f"flux {__version__}")
        return True
    if "--help" in argv or "-h" in argv:
        _cli_print(_CLI_USAGE)
        return True
    return False


def _debug_enabled() -> bool:
    """Whether FLUX_DEBUG asks for verbose diagnostics from a packaged build.

    The executable is windowed (console-less), so pywebview's debug output -
    and everything written by _log - reaches a terminal only when the process
    is launched with its std handles wired up (a developer prompt, or
    ``Start-Process -RedirectStandardError``). Setting FLUX_DEBUG=1 therefore
    costs nothing for end users and turns the built flux.exe into a debuggable
    build: ``webview.start(debug=True)`` plus the resolved-path logging below.
    """
    return os.environ.get("FLUX_DEBUG", "").strip().lower() in {"1", "true", "yes"}


def _log(text: str) -> None:
    """Best-effort stderr diagnostic line (no-op unless FLUX_DEBUG is set).

    sys.stderr is None when nothing supplies a handle (the usual Explorer
    launch of a windowed exe), so this must never raise - diagnostics are not
    worth crashing the app over.
    """
    if not _debug_enabled():
        return
    stream = getattr(sys, "stderr", None)
    if stream is None:
        return
    try:
        print(f"[flux] {text}", file=stream, flush=True)
    except (OSError, ValueError):
        pass


def _webview_storage_dir() -> Path:
    """The per-user directory WebView2 keeps its profile in.

    Everything the page stores with localStorage - the chosen output folder,
    the theme choice, the acknowledged release - lives in that profile. Under
    the default private mode WebView2 is handed a fresh temporary profile on
    every launch, so those values were silently wiped each time the app
    reopened. A stable per-user path is what makes "remembered" true.

    Windows follows the platform convention (LOCALAPPDATA, falling back to
    APPDATA and then the home directory); elsewhere it uses XDG_DATA_HOME with
    ~/.local/share as the fallback.
    """
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_DATA_HOME")
        root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "Flux" / "webview"


class _WebviewStartOptions(TypedDict):
    """The subset of ``webview.start()`` keyword arguments Flux sets.

    Typed rather than ``dict[str, object]`` so ``**options`` is checked
    against start()'s real signature - a plain dict widened every value to
    ``object`` and the unpacking was reported as a bad argument for ``func``.
    """

    private_mode: bool
    storage_path: NotRequired[str]


def _webview_start_options() -> _WebviewStartOptions:
    """The webview.start() options that make local storage persist.

    ``private_mode=False`` is the part that fixes the bug: without it cookies
    and localStorage are discarded when the window closes. ``storage_path``
    additionally keeps that profile in Flux's own directory instead of
    pywebview's shared default. If the directory cannot be created or written
    the option is dropped rather than raised - pywebview then falls back to
    its default profile location, and private mode is still off, so the value
    survives either way.
    """
    options: _WebviewStartOptions = {"private_mode": False}
    storage = _webview_storage_dir()
    try:
        storage.mkdir(parents=True, exist_ok=True)
        writable = os.access(storage, os.W_OK)
    except OSError:
        writable = False
    if writable:
        options["storage_path"] = str(storage)
    else:
        _log(f"webview storage not writable: {storage} (using the default profile)")
    return options


def _bundled_path(*parts: str) -> Path:
    """Resolve a data file shipped with the app, in source runs and frozen builds.

    ``flux.spec`` bundles the runtime data files with a ``flux/`` destination
    (``("src/flux/frontend", "flux/frontend")``), so inside a frozen build
    they sit at ``<sys._MEIPASS>/flux/...`` - the same position the package
    occupies in a source checkout (``src/flux/...``). In the onedir layout
    ``sys._MEIPASS`` is ``dist/flux/_internal``; in a one-file build it is the
    extraction directory, and this rule covers both.

    For every module imported out of the bundle, ``__file__`` points at exactly
    that package directory - *except for the entry script*. PyInstaller runs
    ``src/flux/main.py`` as ``__main__`` with ``__file__`` set to
    ``<sys._MEIPASS>/main.py``, one level *above* the package, so deriving the
    frontend/icon paths from ``Path(__file__).parent`` resolved to
    ``<sys._MEIPASS>/frontend/...`` in the packaged app: the files were in the
    bundle (under ``flux/``), the lookup missed them, and the window started on
    WebView2's ``ERR_FILE_NOT_FOUND`` page instead of the UI. Anchoring frozen
    runs at ``sys._MEIPASS / "flux"`` gives both layouts one rule.
    """
    if getattr(sys, "frozen", False):
        # sys._MEIPASS only exists in the frozen app (see flux.spec).
        base = Path(getattr(sys, "_MEIPASS")) / "flux"  # type: ignore[arg-type]
    else:
        base = Path(__file__).resolve().parent
    return base.joinpath(*parts)


def create_window() -> webview.Window | None:
    # The registry comes from FluxAPI's own default, which is the single place
    # every converter is registered. Building one here instead is how documents
    # once shipped without ever appearing in the app: main.py kept its own list,
    # the converter was added to the default, and every test passed because the
    # tests use the default. One builder, no second list to forget.
    api = FluxAPI()

    frontend_path = _bundled_path("frontend", "index.html")
    _log(f"frontend={frontend_path} exists={frontend_path.is_file()}")
    if not frontend_path.is_file():
        # Fail loudly instead of parking the user on an opaque
        # ERR_FILE_NOT_FOUND page: the windowed build shows this traceback in
        # a dialog (disable_windowed_traceback=False in flux.spec) and stderr
        # carries it whenever a handle is attached.
        raise FileNotFoundError(
            f"bundled frontend not found: {frontend_path} "
            f"(frozen={getattr(sys, 'frozen', False)}, __file__={__file__})"
        )
    window = webview.create_window(
        "Flux",
        url=frontend_path.as_uri(),
        # No js_api object: pywebview's bridge resolves an unknown function name
        # with a plain getattr chain over whatever was passed here
        # (webview/util.py js_bridge_call, get_nested_attribute) that does not
        # skip underscore-prefixed names, so handing over the whole FluxAPI made
        # _video_preview, _write_settings and _window.destroy callable from page
        # script. With js_api=None the only reachable functions are the ones
        # registered with window.expose() below (issue #75).
        js_api=None,
        width=900,
        height=600,
        min_size=(640, 400),
        text_select=False,
    )
    if window is not None:
        # Registered before webview.start(), so they are in the function list
        # pywebview injects into the page; expose() also pushes them to an
        # already-loaded page, which keeps this correct either way.
        window.expose(*api.exposed_bridge_methods())
        api.attach_window(window)
    return window


def main() -> None:
    if _handle_cli_flags(sys.argv[1:]):
        return
    create_window()
    icon_path = _bundled_path("assets", "favicon.ico")
    _log(f"icon={icon_path} exists={icon_path.is_file()}")
    webview.start(
        icon=str(icon_path),
        debug=_debug_enabled(),
        **_webview_start_options(),
    )


if __name__ == "__main__":
    main()