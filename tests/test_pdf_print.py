"""The HTML -> PDF print bridge, tested through a fake WebView2.

The real `CoreWebView2` cannot start in a headless process, but the rule that
broke it can be enforced by a fake: **every COM call must happen on the thread
that owns the control**. Here the fake control has its own UI thread, `loaded`
fires off it exactly as pywebview's does, and `PrintToPdfAsync` raises the same
message the real control raises if it is called from anywhere else.
"""

from __future__ import annotations

import queue
import sys
import threading
from pathlib import Path

import pytest

from flux.services import pdf_print
from flux.services.pdf_print import PrintError, html_to_pdf


class _Task:
    def __init__(self, *, faulted: bool = False) -> None:
        self.IsFaulted = faulted
        self.IsCompleted = True
        self.Exception = "boom" if faulted else None


class _UiThread:
    """A thread that stands in for the WebView2 UI thread."""

    def __init__(self) -> None:
        self.queue: queue.Queue = queue.Queue()
        self.ident: int = 0
        ready = threading.Event()

        def loop() -> None:
            self.ident = threading.get_ident()
            ready.set()
            while True:
                action, done = self.queue.get()
                try:
                    action()
                finally:
                    done.set()

        threading.Thread(target=loop, daemon=True).start()
        ready.wait(5)

    def call(self, action) -> None:
        """Run `action` on this thread and wait for it."""
        done = threading.Event()
        self.queue.put((action, done))
        done.wait(5)


class _Core:
    def __init__(self, output_path: Path, ui: _UiThread) -> None:
        self._output_path = output_path
        self._ui = ui
        self.calls = 0

    def PrintToPdfAsync(self, path: str) -> _Task:
        if threading.get_ident() != self._ui.ident:
            raise RuntimeError(
                "CoreWebView2 can only be accessed from the UI thread."
            )
        self.calls += 1
        Path(path).write_bytes(b"%PDF-1.4 printed\n")
        return _Task()


class _Control:
    """The WinForms control: owns the core and the thread it may be used from."""

    def __init__(self, core: _Core, ui: _UiThread) -> None:
        self._core = core
        self._ui = ui

    @property
    def InvokeRequired(self) -> bool:
        return threading.get_ident() != self._ui.ident

    def Invoke(self, action) -> None:
        self._ui.call(action)

    @property
    def CoreWebView2(self) -> _Core:
        # pywebview's own comment: it must be accessed from the main thread.
        if threading.get_ident() != self._ui.ident:
            raise RuntimeError(
                "CoreWebView2 can only be accessed from the UI thread."
            )
        return self._core


class _Events:
    def __init__(self) -> None:
        self._handlers: list = []
        self.loaded = self

    def __iadd__(self, handler):
        self._handlers.append(handler)
        # Fired on the *calling* thread - not the UI thread - which is what
        # pywebview does and what made the unmarshalled call fail in the app.
        for callback in self._handlers:
            callback()
        return self


class _Window:
    def __init__(self, control: _Control) -> None:
        self.events = _Events()
        self.destroyed = False

        class _EdgeChrome:
            webview = control

        self.native = _EdgeChrome()

    def destroy(self) -> None:
        self.destroyed = True


def _install_fake(monkeypatch: pytest.MonkeyPatch, output_path: Path) -> dict:
    state: dict = {}
    ui = _UiThread()
    state["ui"] = ui

    def create_window(*args, **kwargs):
        core = _Core(output_path, ui)
        control = _Control(core, ui)
        state["core"] = core
        window = _Window(control)
        state["window"] = window
        return window

    fake = type(sys)("webview")
    fake.create_window = create_window
    monkeypatch.setitem(sys.modules, "webview", fake)
    # pythonnet's System.Action is identity in the test: `Invoke` takes the
    # plain callable and runs it on the UI thread itself.
    fake_system = type(sys)("System")
    fake_system.Action = lambda fn: fn
    monkeypatch.setitem(sys.modules, "System", fake_system)
    monkeypatch.setattr(pdf_print, "print_available", lambda: True)
    return state


def test_the_com_control_is_only_touched_on_the_ui_thread(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "out.pdf"
    state = _install_fake(monkeypatch, out)

    # Called from this thread (not the control's UI thread), as `loaded` is.
    html_to_pdf("<h1>hi</h1>", out)

    assert out.read_bytes().startswith(b"%PDF")
    assert state["core"].calls == 1
    assert state["window"].destroyed


def test_a_faulted_task_is_reported_as_a_print_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "out.pdf"
    ui = _UiThread()

    class _FailingCore:
        def PrintToPdfAsync(self, path):
            return _Task(faulted=True)

    def create_window(*args, **kwargs):
        return _Window(_Control(_FailingCore(), ui))

    fake = type(sys)("webview")
    fake.create_window = create_window
    monkeypatch.setitem(sys.modules, "webview", fake)
    fake_system = type(sys)("System")
    fake_system.Action = lambda fn: fn
    monkeypatch.setitem(sys.modules, "System", fake_system)
    monkeypatch.setattr(pdf_print, "print_available", lambda: True)

    with pytest.raises(PrintError, match="could not print"):
        html_to_pdf("<h1>hi</h1>", out)


def test_printing_is_refused_when_the_build_cannot_print(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pdf_print, "print_available", lambda: False)
    with pytest.raises(PrintError, match="not available"):
        html_to_pdf("<h1>hi</h1>", tmp_path / "out.pdf")
