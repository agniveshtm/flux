"""HTML -> PDF through WebView2's own print engine.

Markdown -> PDF renders to HTML first (the same standalone document the HTML
target writes) and prints that through the WebView2 control the app already
ships, so the conversion costs no dependency and the PDF is laid out by the
engine Flux already runs.

Two things make this different from every other conversion in the app:

* it needs a **live GUI**. WebView2 is a COM control that initialises on the GUI
  thread, so this cannot run in a headless test process - the converter's own
  side is tested through an injected fake printer, and the real print is verified
  by hand on a desktop.
* the app's own window must never be navigated to a document, so printing
  happens in a **hidden second window**. Navigating the main webview would
  destroy the session, and it has `FluxAPI` bound to it.

The CDP remote-debugging port is deliberately *not* the mechanism: it is drivable
by any local process, so a packaged build must never open one just to print.
"""

from __future__ import annotations

import sys
import threading
import time
from importlib.util import find_spec
from pathlib import Path
from typing import Callable

# Long enough for a large document on a slow machine, short enough that a stuck
# WebView2 reports rather than hangs a worker thread forever.
PRINT_TIMEOUT_SECONDS = 60.0

_WINDOW_TITLE = "Flux print"


class PrintError(RuntimeError):
    """The document could not be printed."""


def print_available() -> bool:
    """Whether HTML -> PDF can be printed in this build at all.

    Every supported platform is Windows and the app *is* a WebView2 shell, so
    this only rules out a source checkout without pywebview and a mis-packaged
    build. It cannot tell whether WebView2 will initialise - that is only
    knowable by trying, and the app could not have drawn a window if it could
    not.
    """
    if sys.platform != "win32":
        return False
    try:
        return find_spec("webview") is not None
    except (ImportError, ValueError):
        return False


def _on_ui_thread(control: object, call: Callable[[], object]) -> object:
    """Run `call` on the thread that owns the WebView2 control.

    `CoreWebView2` is a COM object: pywebview marshals every one of its own
    calls through `control.Invoke` for that reason ("cookies must be accessed in
    the main thread"). The `loaded` event does not fire on that thread, so the
    print has to be marshalled too - otherwise the call dies with
    "CoreWebView2 can only be accessed from the UI thread".
    """
    from System import Action

    box: dict[str, object] = {}

    def run() -> None:
        try:
            box["value"] = call()
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            box["error"] = exc

    if getattr(control, "InvokeRequired", False):
        control.Invoke(Action(run))
    else:
        run()

    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box.get("value")


def html_to_pdf(html: str, output_path: Path) -> None:
    """Print `html` into `output_path`. Raises PrintError on any failure.

    Runs the print in a hidden window and waits for WebView2's asynchronous
    `PrintToPdfAsync` task. The print itself is marshalled onto the control's
    own thread; only the wait for the task runs on a worker, because blocking
    the UI thread would deadlock the loop the task needs to complete.
    """
    if not print_available():
        raise PrintError("Printing to PDF is not available in this build")

    import webview

    outcome: dict[str, object] = {}
    finished = threading.Event()

    try:
        window = webview.create_window(_WINDOW_TITLE, html=html, hidden=True)
    except Exception as exc:  # noqa: BLE001 - reported as a conversion error
        raise PrintError(f"Could not open the print view: {exc}") from exc

    def on_loaded() -> None:
        """Starts the print on the control's thread, waits for it on a worker."""
        control = window.native.webview

        def start_print() -> object:
            core = control.CoreWebView2
            if core is None:
                raise PrintError("WebView2 did not initialise")
            return core.PrintToPdfAsync(str(output_path))

        try:
            task = _on_ui_thread(control, start_print)
        except PrintError as exc:
            outcome["error"] = exc
            finished.set()
            return
        except Exception as exc:  # noqa: BLE001
            outcome["error"] = PrintError(f"Printing failed: {exc}")
            finished.set()
            return

        def wait_for_task() -> None:
            # Only reads the Task, which is thread-safe; no COM call is made
            # here, so this may run off the UI thread.
            try:
                deadline = time.monotonic() + PRINT_TIMEOUT_SECONDS
                while not task.IsCompleted:
                    if time.monotonic() > deadline:
                        raise PrintError("Printing timed out")
                    time.sleep(0.05)
                if task.IsFaulted:
                    raise PrintError(f"WebView2 could not print: {task.Exception}")
            except PrintError as exc:
                outcome["error"] = exc
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = PrintError(f"Printing failed: {exc}")
            finally:
                finished.set()

        threading.Thread(target=wait_for_task, daemon=True).start()

    window.events.loaded += on_loaded

    try:
        if not finished.wait(PRINT_TIMEOUT_SECONDS + 10):
            raise PrintError("The print view never loaded")
    finally:
        try:
            window.destroy()
        except Exception:  # noqa: BLE001
            pass

    error = outcome.get("error")
    if isinstance(error, PrintError):
        raise error
    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise PrintError("WebView2 reported success but wrote no file")
