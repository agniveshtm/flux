from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import weakref
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import webview
from webview.dom import DOMEventHandler

from flux import __version__
from flux.converter import (
    BaseConverter,
    ConverterRegistry,
    ConversionResult,
    UnsupportedFormatError,
    normalize_format,
)
from flux.services import (
    FFmpegAudioConverter,
    FFmpegVideoConverter,
    MarkdownConverter,
    PillowImageConverter,
    PlainTextConverter,
    ToMarkdownConverter,
    UpdateError,
    UpdateInfo,
    Updater,
)
from flux.services.ffmpeg import (
    INPUT_PROTOCOL_ARGS,
    NO_WINDOW_FLAGS,
    VIDEO_INPUT_FORMATS,
    locate_ffmpeg,
)
from flux.services.documents import (
    DOCX_INPUT_FORMATS,
    HTML_INPUT_FORMATS,
    MARKDOWN_INPUT_FORMATS,
    PDF_INPUT_FORMATS,
)
from flux.services.updater import sha256_file


@dataclass
class _Job:
    job_id: str
    thread: threading.Thread
    converter: BaseConverter
    cancel_event: threading.Event
    status: str = "pending"
    progress: int = 0
    output_paths: list[str] = field(default_factory=list)
    # (input, outputs) per input that produced anything, so the frontend can
    # match every output to the row that made it - an input can write several
    # files (one per page of a multi-page PDF) instead of guessing by list
    # position.
    outputs: list[tuple[str, list[str]]] = field(default_factory=list)
    error: str | None = None


def _dialog_paths(value: Any) -> list[str]:
    """Normalize a create_file_dialog selection to a list of usable paths.

    The selection type depends on the dialog and the backend: the WinForms
    implementation returns a bare string for a single-select OPEN dialog but a
    tuple for a multi-select one, and the FOLDER dialog is a re-purposed
    OpenFileDialog whose FileNames list is re-wrapped in a tuple
    (webview/platforms/winforms.py: OpenFolderDialog.show -> tuple(FileNames)).
    str() on that tuple produces repr text - "('C:\\\\dir',)", with every
    separator doubled - which no filesystem call accepts, so a selection must
    be unwrapped rather than stringified.
    """
    if isinstance(value, str):
        return [value] if value.strip() else []

    if isinstance(value, (list, tuple)):
        return [item for item in value if isinstance(item, str) and item.strip()]

    return []


def _first_path(value: Any) -> str | None:
    """The usable path from a dialog selection, or None when nothing was picked."""
    paths = _dialog_paths(value)
    return paths[0] if paths else None


def _selection_key(path: Any) -> str:
    """Canonical form of a path for the per-session "the user chose this" set.

    The page hands a preview request back the path string Python gave it, but
    not necessarily byte-identical: Windows paths are case-insensitive and the
    dialog, a drop delivery and the page can disagree on case or separators.
    normcase folds both; abspath/expanduser make relative and ~-prefixed forms
    comparable. Deliberately lexical - no filesystem access - so the check stays
    cheap on every row's request and still answers for a file deleted since it
    was picked.
    """
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))


# --- page-supplied path checks ----------------------------------------------

# Both separators are separators to Windows, so every spelling here has to be
# tested for both ("//host/share" reaches the same redirector as the
# backslashed form).
_SEPARATORS = ("\\", "/")

# Names Windows resolves to a device in *every* directory, so a path segment
# holding one opens the device rather than a file (C:\out\NUL is the NUL
# device, not a file called NUL). The trailing-extension spelling (NUL.txt)
# names the device too, hence the stem comparison at the call site.
_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{index}" for index in range(10)}
    | {f"LPT{index}" for index in range(10)}
)


def _is_unc_or_device_path(value: str) -> bool:
    """Whether `value` can name a remote share or a device instead of a local file.

    The page supplies every path these checks run on, and is_dir()/is_file()
    answer only existence - so probing the page's own string is a filesystem
    oracle over every directory the account can read, and openOutputDir() hands
    the same string to the OS to open in a file browser. Worse, on Windows a UNC
    value (``\\\\host\\share\\x``) makes the probe open an SMB session to the named
    server and answer its challenge, handing an attacker-run SMB server the
    logged-in user's NetNTLMv2 response to relay or crack offline (issue #76).

    Deliberately rejected:

    * A leading pair of separators in any spelling - ``\\\\host\\share`` is the
      UNC redirector, and ``\\\\?\\...`` / ``\\\\.\\...`` (the device namespaces)
      are made of the same leading pair. ``//host/share`` and mixed forms are
      the same call to Windows.
    * ``C:foo`` and ``C:`` - drive-relative, so it resolves against a per-drive
      working directory neither the user nor this app can name or show.
    * A segment naming a Windows device (``NUL``, ``CON``, ``COM1``, ...), which
      opens the device rather than a local file.

    Deliberately allowed, because none of them can name a remote resource:

    * POSIX absolute paths (``/tmp/x``): one leading slash is a root, not a UNC
      reference. Tests run on Linux, where ``str(tmp_path)`` looks like this.
    * Drive-absolute paths (``C:\\x``) and plain relative folder names, which is
      what the native picker and the settings panel actually hand over.
    * ``\\Windows`` (one leading backslash): root-relative on the *current*
      drive, so local - and refusing it would buy nothing, since the same
      directory is reachable as ``C:\\Windows``.

    The check is lexical and platform-independent on purpose: it has to refuse
    before any filesystem call, and identically on Linux - where
    ``Path('\\\\\\\\host\\\\share').is_dir()`` would merely be a relative directory
    that does not exist, so a platform-dependent guard would pass the Linux test
    suite while still leaking on Windows. It stops at naming a remote or device
    resource and does not attempt to canonicalise the Windows path grammar
    (trailing dots and spaces on segments are left alone).
    """
    candidate = value.strip()
    if not candidate:
        return False

    # The UNC/device prefix, whatever separators it is spelled with.
    if candidate[0] in _SEPARATORS and candidate[1:2] in _SEPARATORS:
        return True

    # A drive letter followed by a colon and then no separator: drive-relative
    # ("C:foo", or "C:" for the current directory of that drive). "C:\x" and
    # "C:/x" are drive-absolute and fall through.
    if (
        len(candidate) >= 2
        and candidate[0].isalpha()
        and candidate[1] == ":"
        and candidate[2:3] not in _SEPARATORS
    ):
        return True

    for segment in candidate.replace("/", "\\").split("\\"):
        # The stem, so both "NUL" and the "NUL.txt" spelling are caught; the
        # strip covers the trailing-space spelling Windows also resolves.
        if segment.split(".", 1)[0].strip().upper() in _DEVICE_NAMES:
            return True

    return False


# Files the user picked or dropped this session, per FluxAPI instance: the
# access set getFilePreview checks against.
#
# It deliberately lives at module level rather than as an attribute of FluxAPI.
# pywebview's bridge only *lists* non-underscore functions
# (webview/util.py get_functions skips names starting with "_"), but
# js_bridge_call falls back to a plain getattr chain on the api object for ANY
# function name the page sends - so a method on the object, underscored or not,
# is callable from script and could widen the set itself. A module function is
# not an attribute of the api object at all. The WeakKeyDictionary ties each
# set to its instance's lifetime, and the lock guards it because bridge calls
# and drop delivery arrive on different threads.
_SELECTED_PATHS: weakref.WeakKeyDictionary[Any, set[str]] = weakref.WeakKeyDictionary()
_SELECTED_LOCK = threading.Lock()


def _remember_selected_paths(api: Any, paths: Iterable[str]) -> None:
    """Record paths the user chose; getFilePreview refuses everything else."""
    with _SELECTED_LOCK:
        selected = _SELECTED_PATHS.setdefault(api, set())
        for path in paths:
            if isinstance(path, str) and path.strip():
                selected.add(_selection_key(path))


def _was_selected(api: Any, path: str) -> bool:
    """Whether the user picked or dropped `path` through this bridge instance."""
    with _SELECTED_LOCK:
        return _selection_key(path) in _SELECTED_PATHS.get(api, ())


# --- drop provenance --------------------------------------------------------
#
# The session selection set is the boundary between page script and local
# files, so the drop half cannot take the path in the event the page posts: a
# script can post pywebviewEventHandler with type 'drop' and its own file entry,
# and pywebview only overwrites pywebviewFullPath for a file name that matches
# an entry of its drop queue - an unmatched entry keeps the path the page wrote
# (webview/util.py js_bridge_call, the `continue` on an empty match). The queue
# itself cannot be consulted from the drop callback either: util.py removes the
# matched entry *before* it starts the handlers, so by then the genuine entry is
# already gone. What is left is to record the queue as the platform fills it.


def _queued_drop_path(entry: Any) -> str | None:
    """The filesystem path carried by one entry of pywebview's drop queue.

    webview/platforms/edgechromium.py (FilesDropped) queues ``(basename,
    fullpath)`` tuples, and webview/util.py unquotes the fullpath before
    handing it to the DOM handlers, so the queue has to be unquoted the same
    way here for the two sides to be comparable.
    """
    if isinstance(entry, (list, tuple)):
        if len(entry) < 2:
            return None
        raw = entry[1]
    else:
        raw = entry
    if not isinstance(raw, str):
        return None
    path = urllib.parse.unquote(raw)
    return path if path.strip() else None


class _DropProvenanceLedger(list):
    """The list that pywebview's drop queue holds, that also remembers its past.

    It stays a list so webview/util.py keeps working against it unchanged -
    iteration to match a dropped file, and ``remove()`` to consume the match -
    while every entry the platform appends is copied into a private record that
    ``remove()`` does not touch. That record is what the drop listener admits
    paths against, because util.py consumes the list entry before the handler
    runs.
    """

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        # Canonical path -> the queued paths spelling it, one per queued file so
        # a gesture that really did deliver the same file twice is admitted
        # twice.
        self._queued: dict[str, list[str]] = {}

    def __iadd__(self, entries: Iterable[Any]) -> "_DropProvenanceLedger":
        items = list(entries)
        self._record(items)
        super().__iadd__(items)
        return self

    def append(self, entry: Any) -> None:
        self._record([entry])
        super().append(entry)

    def extend(self, entries: Iterable[Any]) -> None:
        items = list(entries)
        self._record(items)
        super().extend(items)

    def _record(self, entries: list[Any]) -> None:
        with self._lock:
            for entry in entries:
                path = _queued_drop_path(entry)
                if path is not None:
                    self._queued.setdefault(_selection_key(path), []).append(path)

    def claim(self, path: str) -> str | None:
        """The queued path `path` came from, consuming it, or None.

        Consumed on use: a single OS drop is delivered once, so a later event
        offering the same path is a replay or a forgery rather than a second
        drop. What comes back is the platform's own spelling of the path, which
        is what the page is told about, not the spelling the event carried.
        """
        key = _selection_key(path)
        with self._lock:
            queued = self._queued.get(key)
            if not queued:
                return None
            path_spelled_by_platform = queued.pop()
            if not queued:
                del self._queued[key]
            return path_spelled_by_platform


_DROP_LEDGER_LOCK = threading.Lock()


def _drop_provenance_ledger() -> _DropProvenanceLedger | None:
    """Install (once) the recording list as pywebview's drop queue.

    Every pywebview module reaches the queue through the shared ``_dnd_state``
    dict, so replacing its ``paths`` value is enough for the platform's own
    appends to be recorded; the returned ledger is the same object on every
    later call, which keeps the install idempotent across attach calls.

    Returns None when pywebview's internals are not the shape this was written
    against (a future release moving the queue elsewhere). The caller then
    admits nothing rather than falling back to trusting the event payload.
    """
    try:
        from webview.dom import _dnd_state
    except Exception:
        return None
    if not isinstance(_dnd_state, dict):
        return None

    with _DROP_LEDGER_LOCK:
        current = _dnd_state.get("paths")
        if isinstance(current, _DropProvenanceLedger):
            return current
        if not isinstance(current, list):
            # Creating the key in a dict we do not recognise would widen a
            # pywebview invariant we cannot verify.
            return None
        ledger = _DropProvenanceLedger()
        # Entries the platform already queued are real drops too.
        ledger.extend(current)
        _dnd_state["paths"] = ledger
        return ledger


class FluxAPI:
    def __init__(
        self,
        registry: ConverterRegistry | None = None,
        window: Any | None = None,
    ) -> None:
        self.registry = registry or self._default_registry()
        self._window = window
        self._jobs: dict[str, _Job] = {}
        self._lock = threading.RLock()
        # Serialises the settings read-modify-write. Bridge calls arrive on
        # their own threads, so a Change and a Clear can overlap: both would
        # read the same file, write it, and the later replace would drop the
        # other's change.
        self._settings_lock = threading.Lock()

        # In-app update state (see the checkForUpdate/downloadUpdate/
        # installUpdate methods below). _download_lock is held for the whole
        # download so a double-clicked "Download update" starts one stream, and
        # _downloaded_update holds the installer path together with the
        # published digest it was verified against, which installUpdate checks
        # again at launch (issue #73). One attribute rather than two: a reader
        # takes the pair atomically instead of possibly pairing a new path with
        # the previous download's digest.
        self._updater = Updater(current_version=__version__)
        self._update_info: UpdateInfo | None = None
        self._downloaded_update: tuple[Path, str] | None = None
        self._download_lock = threading.Lock()
        self._update_last_emit = 0.0

    @staticmethod
    def _default_registry() -> ConverterRegistry:
        registry = ConverterRegistry()
        registry.register(PillowImageConverter())
        # No-ops without a capable ffmpeg build: the converters declare no
        # formats, so registration maps nothing and the UI stays image-only.
        registry.register(FFmpegVideoConverter())
        registry.register(FFmpegAudioConverter())
        # Same no-op shape one step further out: the document converters need a
        # Python library rather than an external binary, but they declare no
        # formats without one, so a build missing the renderer (or the PDF
        # reader) stays a two-kind app and its document ring never appears.
        # Three converters because `txt` and `md` each have two producers and
        # only one writer is allowed per output format: HTML comes from
        # Markdown, TXT from Markdown or a PDF, MD from a PDF, HTML or DOCX.
        registry.register(MarkdownConverter())
        registry.register(PlainTextConverter())
        registry.register(ToMarkdownConverter())
        return registry

    # The bridge surface the page is allowed to call (issue #75).
    #
    # pywebview's bridge resolves a function name the page sends with
    # `window._functions.get(name) or get_nested_attribute(window._js_api, name)`
    # (webview/util.py js_bridge_call) - a plain getattr chain over whatever was
    # passed as js_api, and unlike the list injected into the page
    # (get_functions) it does NOT skip underscore-prefixed names. Handing the
    # whole FluxAPI to create_window(js_api=...) therefore made every attribute
    # callable from script: _video_preview ran ffmpeg on a page-chosen path,
    # _write_settings replaced settings.json with page data and
    # _destroy_window_for_update (or `_window.destroy` through dotted traversal)
    # killed the process.
    #
    # So no js_api object is handed over at all and these methods are registered
    # one at a time with window.expose(), which pywebview consults first: a name
    # on this list is reachable and everything else resolves to nothing. The
    # list is explicit rather than "every public method" so a new method has to
    # be added here on purpose, and it is exactly what the page calls
    # (frontend/composables/useFlux.js callApi) - tests/test_main.py pins both
    # halves, including that the page never names a method missing from here.
    BRIDGE_METHODS: tuple[str, ...] = (
        "convert",
        "getProgress",
        "cancel",
        "getSupportedFormats",
        "pickFiles",
        "pickOutputDir",
        "openOutputDir",
        "getFilePreview",
        "getSettings",
        "setOutputDir",
        "checkForUpdate",
        "downloadUpdate",
        "installUpdate",
    )

    def exposed_bridge_methods(self) -> tuple[Any, ...]:
        """The bound methods to hand to ``window.expose()``, in allowlist order.

        Bound rather than resolved by name later, so the exposed set is fixed at
        launch time and a typo in BRIDGE_METHODS fails here rather than turning
        into a bridge call that only fails in the page.
        """
        return tuple(getattr(self, name) for name in self.BRIDGE_METHODS)

    def attach_window(self, window: Any) -> None:
        self._window = window
        # Registration must not run on the caller's thread: attach_window is
        # invoked before webview.start(), and evaluate_js blocks until the
        # page is ready - that would deadlock the GUI loop before it starts.
        threading.Thread(
            target=self.attach_drop_listener, args=(window,), daemon=True
        ).start()

    def attach_drop_listener(self, window: Any) -> None:
        """Register the Python-side drop listener that enables path delivery.

        WebView2 only forwards dropped files to the host (as CoreWebView2File
        AdditionalObjects) while pywebview has at least one Python-side DOM
        drop listener (webview/dom/element.py: Element.on('drop', ...)
        increments _dnd_state["num_listeners"]; webview/util.py consumes the
        delivered objects per drop event). When pywebview's document-level
        handler fires it attaches each file's real path as
        "pywebviewFullPath" inside the event dict passed to the callback
        below, so the listener pushes a flux-dropped-paths event back into
        the page (same pattern as _emit_progress) for the frontend to
        resolve its dropped rows. Without this registration, drops still
        work in the UI but arrive without filesystem paths and cannot be
        converted.

        The event is not evidence on its own, though: page script can post the
        same drop event, and pywebview leaves a client-supplied
        "pywebviewFullPath" alone for a file name it did not queue. So the
        queue is recorded as the platform fills it (see
        _drop_provenance_ledger) and a path is admitted only if the platform
        really delivered it (issue #74).
        """
        ledger = _drop_provenance_ledger()

        def on_drop(event: dict) -> None:
            try:
                # No queue to check against means nothing is provable, so
                # nothing is admitted; the rows still arrive name-only.
                if ledger is None:
                    return
                files = (event.get("dataTransfer") or {}).get("files") or []
                delivered = []
                for file in files:
                    if not isinstance(file, dict):
                        continue
                    path = file.get("pywebviewFullPath")
                    if not isinstance(path, str) or not path.strip():
                        continue
                    queued = ledger.claim(path)
                    if queued is None:
                        continue
                    delivered.append(
                        {
                            "name": file.get("name") or Path(queued).name,
                            "path": queued,
                            "size": file.get("size") or 0,
                        }
                    )
                if delivered:
                    # The page resolves the dropped rows against these paths
                    # and re-requests their previews, so they are user-chosen
                    # too and are admitted before they are announced.
                    _remember_selected_paths(
                        self, [entry["path"] for entry in delivered]
                    )
                    self._emit_dropped_paths(delivered)
            except Exception:
                # Never let a drop-delivery problem break the drop itself.
                return

        try:
            window.dom.document.events.drop += DOMEventHandler(
                on_drop, prevent_default=False, stop_propagation=False
            )
        except Exception:
            # A failed registration only means dropped files arrive without
            # paths (name-only rows); the native picker flow is unaffected.
            pass

    def _emit_dropped_paths(self, files: list[dict[str, Any]]) -> None:
        window = self._window
        if window is None:
            return
        script = (
            "window.dispatchEvent(new CustomEvent('flux-dropped-paths', "
            f"{{detail: {json.dumps({'files': files})}}})) "
        )
        try:
            window.evaluate_js(script)
        except Exception:
            return

    def convert(
        self,
        files: list[Any] | dict[str, Any] | None = None,
        targetFormat: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if isinstance(files, dict) and targetFormat is None:
            targetFormat = files.get("targetFormat")
            options = files.get("options") or {}
            files = files.get("files") or []

        if not isinstance(files, (list, tuple)) or not files:
            return self._error(
                "VALIDATION_ERROR",
                "Select at least one file to convert.",
            )

        if not isinstance(targetFormat, str) or not targetFormat.strip():
            return self._error(
                "VALIDATION_ERROR",
                "A target format is required.",
            )

        if not isinstance(options, dict):
            options = {}

        target = normalize_format(targetFormat)
        try:
            converter = self.registry.get_converter_for_format(target)
        except UnsupportedFormatError as exc:
            return self._error("UNSUPPORTED_FORMAT", str(exc), {"targetFormat": targetFormat})

        output_dir = options.get("outputDir") or options.get("output_dir")
        if not isinstance(output_dir, str) or not output_dir.strip():
            return self._error(
                "VALIDATION_ERROR",
                "An output directory is required.",
            )

        # Refused here, on the raw page-supplied string, before anything below
        # can probe it: a UNC value makes the is_dir() check open an SMB session
        # (see _is_unc_or_device_path).
        if _is_unc_or_device_path(output_dir):
            return self._error(
                "VALIDATION_ERROR",
                "Only local paths are accepted.",
                {"outputDir": output_dir},
            )

        input_paths = self._input_paths(files)
        if input_paths is None:
            return self._error(
                "VALIDATION_ERROR",
                "Each file must include a readable path.",
            )

        # The inputs are page-supplied too, and the worker thread probes them
        # (and hands them to a converter), so they get the same refusal up here
        # where it is immediate rather than an asynchronous job error.
        for input_path in input_paths:
            if _is_unc_or_device_path(input_path):
                return self._error(
                    "VALIDATION_ERROR",
                    "Only local paths are accepted.",
                    {"path": input_path},
                )

        output_directory = Path(output_dir).expanduser()
        if not output_directory.is_dir():
            return self._error(
                "VALIDATION_ERROR",
                "The output directory does not exist.",
                {"outputDir": output_dir},
            )

        job_id = uuid.uuid4().hex
        cancel_event = threading.Event()
        thread = threading.Thread(
            target=self._run_job,
            args=(
                job_id,
                converter,
                input_paths,
                str(output_directory),
                target,
                options,
                cancel_event,
            ),
            name=f"flux-convert-{job_id[:8]}",
            daemon=True,
        )
        job = _Job(
            job_id=job_id,
            thread=thread,
            converter=converter,
            cancel_event=cancel_event,
        )

        with self._lock:
            self._jobs[job_id] = job

        thread.start()
        return {"jobId": job_id}

    def getProgress(self, jobId: str) -> dict[str, Any]:
        if not isinstance(jobId, str):
            return self._error("NOT_FOUND", "Job not found.")

        with self._lock:
            job = self._jobs.get(jobId)
            if job is None:
                return self._error("NOT_FOUND", "Job not found.", {"jobId": jobId})

            response: dict[str, Any] = {
                "status": job.status,
                "progress": job.progress,
            }
            if job.output_paths:
                response["outputPaths"] = list(job.output_paths)
            if job.outputs:
                response["outputs"] = [
                    {"input": input_path, "outputs": list(output_paths)}
                    for input_path, output_paths in job.outputs
                ]
            if job.error:
                response["error"] = job.error

            if job.status in {"complete", "error"}:
                del self._jobs[jobId]

        return response

    def cancel(self, jobId: str) -> dict[str, Any]:
        if not isinstance(jobId, str):
            return self._error("NOT_FOUND", "Job not found.")

        with self._lock:
            job = self._jobs.get(jobId)
            if job is None:
                return self._error("NOT_FOUND", "Job not found.", {"jobId": jobId})

            if job.status in {"complete", "error"}:
                return self._error("ALREADY_COMPLETE", "Job is already complete.")

            job.cancel_event.set()

        return {"cancelled": True}

    def getSupportedFormats(self) -> dict[str, Any]:
        return {
            "input": self.registry.supported_input_formats,
            "output": self.registry.supported_output_formats,
            # Which converter writes each output format, so the UI can group
            # the formats it offers (image, video) without keeping its own
            # list of which is which.
            "kinds": self.registry.supported_output_kinds,
            # Which codecs each output can carry inside it (video only today,
            # and only the ones this build's ffmpeg can actually encode). The
            # options bar offers exactly this list for the targets in play, so
            # a codec the build lacks is never selectable.
            "codecs": self.registry.supported_output_codecs,
            # The input->target matrix itself, derived by the registry from
            # which converter reads which input. The frontend renders it as
            # given (and only falls back to deriving its own copy when this
            # key is absent, e.g. from the browser-dev mock), so a target
            # whose converter cannot read the input is never offered.
            "targets": self.registry.supported_targets_by_input,
            # The donut's ring membership - e.g. GIF sits in both rings
            # because it is written from stills and from clips alike. Like
            # kinds, this comes from the converters so the frontend never
            # keeps its own list of which format belongs where.
            "rings": self.registry.supported_output_rings,
        }

    # --- durable settings ---------------------------------------------------
    #
    # The chosen output folder is app state, not page state: it used to live
    # only in localStorage, which the embedded WebView treats as a `file://`
    # cache. That made "remembered" fragile - a cleared profile, a different
    # backend or private mode silently forgot it. The authoritative copy is a
    # small JSON file in the per-user data directory; the page keeps a copy in
    # localStorage purely to paint the value before the bridge answers.

    _SETTINGS_FILENAME = "settings.json"

    @staticmethod
    def _settings_path() -> Path:
        """Where the durable settings file lives, per platform."""
        if sys.platform == "win32":
            base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            root = Path(base) if base else Path.home() / "AppData" / "Local"
        else:
            base = os.environ.get("XDG_CONFIG_HOME")
            root = Path(base) if base else Path.home() / ".config"
        return root / "Flux" / FluxAPI._SETTINGS_FILENAME

    def _read_settings(self) -> dict[str, Any]:
        """The settings file's contents, or {} when missing or unreadable.

        A corrupt file is treated as empty rather than fatal: settings are a
        convenience, and refusing to start because a JSON file was truncated
        would be a worse bug than forgetting one folder.
        """
        try:
            raw = self._settings_path().read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_settings(self, data: dict[str, Any]) -> None:
        """Replace the settings file atomically (write-then-rename).

        The temp file is unique per write: a fixed ``settings.json.tmp`` would
        be clobbered by a concurrent caller, and one caller's ``os.replace``
        would then fail or publish the other's half-written contents. A crash
        mid-write still leaves the old file intact.
        """
        path = self._settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=path.name + ".",
            suffix=".tmp",
            dir=str(path.parent),
            delete=False,
        )
        temp_name = handle.name
        try:
            with handle:
                handle.write(json.dumps(data, indent=2) + "\n")
            os.replace(temp_name, path)
        finally:
            try:
                os.unlink(temp_name)
            except OSError:
                pass

    def getSettings(self) -> dict[str, Any]:
        """The remembered output folder, and whether it still exists.

        The path is returned even when the directory has gone: the settings
        screen should say "this folder is missing" instead of showing an empty
        field, so the user can see what happened and pick a new one.
        """
        stored = self._read_settings().get("outputDir")
        output_dir = stored.strip() if isinstance(stored, str) else ""
        exists = bool(output_dir) and Path(output_dir).expanduser().is_dir()
        return {"outputDir": output_dir, "outputDirExists": exists}

    def setOutputDir(self, path: str | dict[str, Any] | None = None) -> dict[str, Any]:
        """Remember (or clear, with "") the output folder.

        Only a directory that exists is accepted, so the file cannot become a
        store of unusable values; a folder that disappears later is reported by
        getSettings rather than rejected here.
        """
        if isinstance(path, dict):
            path = path.get("path")

        if path is not None and not isinstance(path, str):
            return self._error("VALIDATION_ERROR", "A folder path is required.")

        value = (path or "").strip()
        # Before the is_dir() probe: a UNC value would make that check open an
        # SMB session to the host it names (see _is_unc_or_device_path).
        if value and _is_unc_or_device_path(value):
            return self._error(
                "VALIDATION_ERROR", "Only local paths are accepted.", {"path": value}
            )

        if value and not Path(value).expanduser().is_dir():
            return self._error(
                "VALIDATION_ERROR", "Folder does not exist.", {"path": value}
            )

        # Read-modify-write under the lock: two bridge calls (Change then
        # Clear) must not interleave between the read and the replace.
        with self._settings_lock:
            data = self._read_settings()
            if value:
                data["outputDir"] = value
            else:
                data.pop("outputDir", None)

            try:
                self._write_settings(data)
            except OSError as exc:
                return self._error("READ_ERROR", str(exc), {"path": value})

        return {"ok": True, "outputDir": value}


    # --- session file selection ---------------------------------------------
    #
    # A row exists because the user picked or dropped its file, so that choice
    # is also the only filesystem access getFilePreview is allowed to perform.
    # Without it the suffix allowlist below is the whole boundary, and a script
    # running in the page could read every image and video the account can
    # reach by naming its path. Every place a user supplies a path goes through
    # the module-level _remember_selected_paths (see there for why it is not a
    # method): pickFiles records the dialog result and the drop listener
    # records the paths pywebview's drop queue actually delivered (and nothing
    # else the event claims). Nothing else needs to: convert()
    # and pickOutputDir() do not create rows, and an output path is never
    # previewed (the row keeps previewing its input).

    def pickFiles(self, multiple: bool | dict[str, Any] = True) -> dict[str, Any]:
        if isinstance(multiple, dict):
            multiple = bool(multiple.get("multiple", True))

        window = self._window or webview.active_window()
        if window is None:
            return self._error("CANCELLED", "File selection was cancelled.")

        selection = window.create_file_dialog(
            dialog_type=webview.FileDialog.OPEN,
            allow_multiple=bool(multiple),
            file_types=(
                # Kept in step with the converters' input formats by
                # tests/test_formats.py: a format missing here cannot be picked
                # through the native dialog at all. The video and document
                # entries are static like the image one, so a build without
                # ffmpeg or without the Markdown renderer still lists them -
                # harmless, because such a build's registry never admits the row
                # (same reasoning as .avif in the preview map).
                "Image files (*.jpg;*.jpeg;*.png;*.webp;*.ico;*.gif;*.avif;*.heic;*.heif)",
                "Video files (*.mp4;*.mov;*.mkv;*.avi;*.webm;*.m4v;*.wmv;*.flv;*.mpg;*.mpeg;*.mts;*.m2ts;*.ts;*.3gp;*.ogv)",
                "Document files (*.md;*.markdown;*.pdf;*.html;*.htm;*.docx)",
            ),
        )
        # Single-select yields a bare string while multi-select yields a tuple:
        # iterating the string would otherwise produce one "path" per character.
        paths = _dialog_paths(selection)
        if not paths:
            return self._error("CANCELLED", "File selection was cancelled.")

        # The rows the page builds from this answer get previews, so the
        # dialog result is what admits them to the preview bridge.
        _remember_selected_paths(self, paths)

        # Report name/size alongside the paths so the UI can render rows with
        # real sizes. A JS File object cannot be passed to Python: pywebview's
        # serializer only keeps own enumerable properties, and only dropped
        # files get a `pywebviewFullPath` attached.
        files = []
        for raw_path in paths:
            path = Path(raw_path)
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            files.append({"path": str(path), "name": path.name, "size": size})

        return {"paths": [file["path"] for file in files], "files": files}

    def pickOutputDir(self) -> dict[str, Any]:
        window = self._window or webview.active_window()
        if window is None:
            return self._error("CANCELLED", "Output directory selection was cancelled.")

        # The folder dialog returns a single-element tuple, not a path: it must
        # be unwrapped, because str() would store the tuple's repr - the value
        # that made every later conversion fail with "The output directory does
        # not exist" (and that older builds persisted to localStorage).
        path = _first_path(window.create_file_dialog(dialog_type=webview.FileDialog.FOLDER))
        if path is None:
            return self._error("CANCELLED", "Output directory selection was cancelled.")

        return {"path": path}

    def openOutputDir(self, path: str | dict[str, Any] | None = None) -> dict[str, Any]:
        if isinstance(path, dict):
            path = path.get("path")

        if not isinstance(path, str) or not path.strip():
            return self._error("VALIDATION_ERROR", "An output directory is required.")

        # This method both probes the directory and opens it, so a remote value
        # is refused before either (see _is_unc_or_device_path).
        if _is_unc_or_device_path(path):
            return self._error(
                "VALIDATION_ERROR", "Only local paths are accepted.", {"path": path}
            )

        output_directory = Path(path).expanduser()
        if not output_directory.is_dir():
            return self._error("VALIDATION_ERROR", "The output directory does not exist.")

        try:
            if sys.platform.startswith("win"):
                os.startfile(str(output_directory))
            elif sys.platform == "darwin":
                subprocess.run(["open", str(output_directory)], check=False)
            else:
                subprocess.run(["xdg-open", str(output_directory)], check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return self._error("OPEN_ERROR", str(exc), {"path": str(output_directory)})

        return {"opened": True}

    # Cap for getFilePreview: the file crosses the bridge as base64, so an
    # unbounded read lets the page exhaust memory with one huge file.
    _MAX_PREVIEW_BYTES = 32 * 1024 * 1024

    # Longest edge, in pixels, of a preview returned by default. Rows render a
    # 64x64 thumbnail and every row asks at once, so full-resolution previews
    # made peak memory scale with batch size while the extra pixels went
    # unseen. The modal passes _PREVIEW_FULL_MAX_EDGE for the on-demand view.
    _PREVIEW_THUMB_MAX_EDGE = 512
    _PREVIEW_FULL_MAX_EDGE = 2048

    # Ceiling on decoded pixels for a preview, applied from the header before
    # anything is loaded. ~6000x6000 is well beyond a normal camera photo while
    # capping the worst case at a few hundred MB rather than an unbounded
    # allocation; Image.MAX_IMAGE_PIXELS guards decompression bombs but sits
    # high enough to be no protection against a legitimately huge photo.
    _PREVIEW_MAX_PIXELS = 40_000_000

    # Read a file the user picked or dropped this session and return it as a
    # base64 data URL for preview rendering.
    #
    # `options` may be {"maxEdge": int} to bound the longest edge (default
    # _PREVIEW_THUMB_MAX_EDGE; values <= 0 mean "as stored", positive values are
    # held to _PREVIEW_FULL_MAX_EDGE). The image is decoded and re-encoded at
    # that size, so what crosses the bridge is a few KB rather than the whole
    # file.
    # The only suffixes the preview bridge will read. Kept in step with the
    # image inputs (tests/test_formats.py pins both directions) because this
    # list is one half of the security boundary - the other half is the
    # session's selection set (see _remember_selected_paths), which is what
    # stops the page reading arbitrary local files; this half stops it reading
    # a type Flux does not handle. And a format admitted here but not
    # there produces a preview for a file Flux then refuses to convert. .avif
    # stays even on a build without libavif: the map is static, and the path
    # is unreachable for a format the UI never admits as a row.
    #
    # Video suffixes are not in this map: they are not stills, so handing one
    # to <img> would only render a broken image. getFilePreview routes them to
    # _video_preview instead, which asks the bundled ffmpeg for one frame.
    _PREVIEW_MIME_TYPES = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".ico": "image/x-icon",
        ".avif": "image/avif",
        ".gif": "image/gif",
        ".heic": "image/heic",
        ".heif": "image/heif",
    }

    # Video inputs get a poster frame instead of a decoded still. This is the
    # same allowlist as the converters' video inputs, so the bridge can only
    # run ffmpeg against a container Flux would actually accept.
    _PREVIEW_VIDEO_SUFFIXES = frozenset(f".{fmt}" for fmt in VIDEO_INPUT_FORMATS)

    # Inputs that have no thumbnail to draw — a Markdown file and a PDF are
    # text, an audio file is sound — map to an icon kind instead. Without this
    # the row fell through to the "preview failed" badge, which reads like an
    # error on a perfectly good file. The map is only about what the UI draws:
    # it grants no access, and every suffix here is one the converters accept.
    _PREVIEW_ICON_KINDS = {
        **{
            f".{fmt}": "document"
            for fmt in (
                *MARKDOWN_INPUT_FORMATS,
                *PDF_INPUT_FORMATS,
                *HTML_INPUT_FORMATS,
                *DOCX_INPUT_FORMATS,
            )
        },
        ".mp3": "audio",
        ".wav": "audio",
        ".aiff": "audio",
        ".opus": "audio",
    }

    # A corrupt or very large video must not wedge a row's preview request:
    # ffmpeg gets one fast seek plus a fallback to the first frame inside this
    # budget.
    _VIDEO_PREVIEW_TIMEOUT = 20

    @staticmethod
    def _mime_type_for(suffix: str) -> str | None:
        """The previewable MIME type for a file suffix, or None if not an image."""
        return FluxAPI._PREVIEW_MIME_TYPES.get(str(suffix).lower())

    @staticmethod
    def _is_video_preview(suffix: str) -> bool:
        """Whether a suffix is a video container the preview bridge can read."""
        return str(suffix).lower() in FluxAPI._PREVIEW_VIDEO_SUFFIXES

    def _video_preview(self, file_path: Path, max_edge: int) -> dict[str, Any]:
        """Extract one frame from a video and return it as a JPEG data URL.

        Every video row used to fall back to the placeholder glyph because the
        bridge only decoded images. A poster frame is the useful thumbnail
        here: it goes through the same <img> path as a still, stays tiny on
        the bridge, and needs no player. The frame comes from one second in
        (a representative moment rather than a title card or a black first
        frame), falling back to 00:00 for clips shorter than that. Seeking
        before -i keeps it a fast seek rather than a decode from the start.

        The selection gate and the video-suffix allowlist are checked again
        here, not only on getFilePreview: pywebview resolves an unknown bridge
        function with a getattr chain over the js_api object
        (webview/util.py js_bridge_call), so this method used to be reachable
        from page script as `_video_preview` - and a check that only the public
        wrapper runs is no check at all (issue #75). The same two checks as the
        wrapper's, so an admitted row passes them twice harmlessly while any
        caller that skips the wrapper is refused before ffmpeg is even located.
        """
        # Ahead of the selection gate: this method is reachable straight off the
        # bridge (see the docstring above), so a remote value has to be refused
        # by this method too - and before the ffmpeg spawn below can be reached
        # with it.
        if _is_unc_or_device_path(str(file_path)):
            return self._error(
                "VALIDATION_ERROR",
                "Only local paths are accepted.",
                {"path": str(file_path)},
            )
        if not _was_selected(self, str(file_path)):
            return self._error(
                "VALIDATION_ERROR",
                "Only files selected in this session can be previewed.",
                {"path": str(file_path)},
            )
        if not self._is_video_preview(file_path.suffix):
            return self._error(
                "VALIDATION_ERROR",
                "Only image and video files can be previewed.",
                {"path": str(file_path)},
            )

        ffmpeg = locate_ffmpeg()
        if ffmpeg is None:
            return self._error(
                "PREVIEW_UNAVAILABLE",
                "Video previews need the bundled ffmpeg build.",
                {"path": str(file_path)},
            )

        try:
            requested = int(max_edge)
        except (TypeError, ValueError):
            requested = 0
        if requested <= 0:
            # The image path reads maxEdge <= 0 as "as stored". A video has no
            # stored still to return, so the honest equivalent is the row
            # thumbnail default rather than a 1-pixel frame.
            requested = self._PREVIEW_THUMB_MAX_EDGE
        # The modal's 2048 is the ceiling: it keeps one frame far below
        # _MAX_PREVIEW_BYTES (and keeps a caller-supplied huge maxEdge from
        # making ffmpeg allocate an enormous frame before the cap can run).
        edge = min(requested, self._PREVIEW_FULL_MAX_EDGE)
        data = b""
        last_error = "Could not read a frame from the video."
        for seek in ("1", "0"):
            cmd = [
                str(ffmpeg),
                "-hide_banner",
                "-nostats",
                "-loglevel", "error",
                # -ss before -i is a fast input seek. 1s avoids the usual
                # black/title first frame; 0s is the fallback for short clips.
                "-ss", seek,
                # A crafted container can name sub-resources (an HLS playlist,
                # a concat demuxer list) and ffmpeg would fetch them, so the
                # input is restricted to the `file` protocol. It applies to
                # the input, hence before -i (INPUT_PROTOCOL_ARGS is the same
                # pair every converter splats ahead of its own -i).
                *INPUT_PROTOCOL_ARGS,
                "-i", str(file_path),
                # One frame, no audio, fitted inside an edge x edge box with
                # the aspect ratio preserved. Both dimensions are capped, so a
                # portrait clip cannot derive a height past `edge`; min() on
                # each side keeps a small clip from being upscaled.
                "-frames:v", "1",
                "-an",
                "-vf",
                (
                    f"scale=w='min(iw,{edge})':h='min(ih,{edge})'"
                    ":force_original_aspect_ratio=decrease"
                ),
                "-q:v", "3",
                "-f", "image2pipe",
                "-vcodec", "mjpeg",
                "pipe:1",
            ]
            try:
                completed = subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=self._VIDEO_PREVIEW_TIMEOUT,
                    creationflags=NO_WINDOW_FLAGS,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return self._error(
                    "READ_ERROR",
                    str(exc) or exc.__class__.__name__,
                    {"path": str(file_path)},
                )
            if completed.returncode == 0 and completed.stdout:
                data = completed.stdout
                break
            stderr = (completed.stderr or b"").decode("utf-8", "replace").strip()
            if stderr:
                last_error = stderr.splitlines()[-1]

        if not data:
            return self._error("READ_ERROR", last_error, {"path": str(file_path)})
        if len(data) > self._MAX_PREVIEW_BYTES:
            return self._error(
                "VALIDATION_ERROR",
                "Video preview is too large.",
                {"path": str(file_path)},
            )

        b64 = base64.b64encode(data).decode("ascii")
        return {"dataUrl": f"data:image/jpeg;base64,{b64}"}

    def getFilePreview(
        self,
        path: str | dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if isinstance(path, dict):
            options = path
            path = path.get("path")

        if not isinstance(path, str) or not path.strip():
            return self._error("VALIDATION_ERROR", "A file path is required.")

        # Before every other check and before any filesystem call: a UNC value
        # makes the existence probe open an SMB session to the host it names
        # (see _is_unc_or_device_path).
        if _is_unc_or_device_path(path):
            return self._error(
                "VALIDATION_ERROR", "Only local paths are accepted.", {"path": path}
            )

        # Only files the user picked or dropped this session. The suffix
        # allowlist below narrows which *types* may be read, but on its own it
        # still lets a script in the page pull any image or video the account
        # can read; the session's selection is what binds a request to a file
        # the user actually handed Flux. Checked before the existence probe so
        # a refusal says nothing about whether an unchosen path exists.
        if not _was_selected(self, path):
            return self._error(
                "VALIDATION_ERROR",
                "Only files selected in this session can be previewed.",
                {"path": path},
            )

        file_path = Path(path).expanduser()
        if not file_path.is_file():
            return self._error("VALIDATION_ERROR", "File does not exist.", {"path": path})

        mime_type = self._mime_type_for(file_path.suffix)

        # Inputs with no thumbnail of their own answer with the icon the row
        # should draw instead of an error: a Markdown file, a PDF and an audio
        # file are good files with nothing to show, and the row used to render
        # the failure badge for them.
        icon_kind = self._PREVIEW_ICON_KINDS.get(file_path.suffix.lower())
        if icon_kind is not None:
            return {"icon": icon_kind}

        # Only known image and video types: the selection gate above says which
        # files, this allowlist says which kinds, so together the page cannot
        # read arbitrary local files (configs, documents, ...) through the
        # preview bridge. A video is decoded by ffmpeg into one frame, so its
        # suffix only needs to be one the converters accept.
        if mime_type is None and not self._is_video_preview(file_path.suffix):
            return self._error(
                "VALIDATION_ERROR",
                "Only image and video files can be previewed.",
                {"path": path},
            )

        max_edge = self._PREVIEW_THUMB_MAX_EDGE
        if isinstance(options, dict) and options.get("maxEdge") is not None:
            try:
                max_edge = int(options["maxEdge"])
            except (TypeError, ValueError):
                max_edge = self._PREVIEW_THUMB_MAX_EDGE
        # maxEdge is bridge input, so it gets the same ceiling as the video
        # path: without it a huge value made Pillow decode and re-encode at
        # full resolution through the bridge (the pixel count guard only
        # bounds the source, not what is sent back). A missing or non-numeric
        # value falls back to the thumbnail default rather than collapsing to
        # the "as stored" branch, which is only selected by an explicit <= 0.
        if max_edge > 0:
            max_edge = min(max_edge, self._PREVIEW_FULL_MAX_EDGE)

        if mime_type is None:
            return self._video_preview(file_path, max_edge)

        try:
            from io import BytesIO

            from PIL import Image, ImageOps

            with Image.open(file_path) as image:
                # Decoding happens in full before thumbnail() shrinks it, so a
                # small file that decompresses to an enormous image (a 40MP
                # photo, or a highly compressed one) would allocate hundreds of
                # MB in full-size form despite the preview cap. size is readable
                # from the header, so reject before load() rather than after.
                width, height = image.size
                if width * height > self._PREVIEW_MAX_PIXELS:
                    return self._error(
                        "VALIDATION_ERROR",
                        "Image is too large to preview.",
                        {"path": path},
                    )
                # Lets the JPEG decoder scale down during decode, so the full
                # resolution is never materialised. A no-op for other formats.
                if max_edge > 0:
                    image.draft("RGB", (max_edge, max_edge))
                image.load()
                decoded = ImageOps.exif_transpose(image)

            if max_edge > 0:
                decoded.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)

                buffer = BytesIO()
                # Transparency has no JPEG representation, so those images stay
                # PNG; everything else re-encodes far smaller as JPEG.
                has_alpha = "A" in decoded.getbands() or "transparency" in decoded.info
                if has_alpha:
                    decoded.convert("RGBA").save(buffer, format="PNG", optimize=True)
                    mime_type = "image/png"
                else:
                    decoded.convert("RGB").save(buffer, format="JPEG", quality=82)
                    mime_type = "image/jpeg"
                data = buffer.getvalue()
            else:
                with file_path.open("rb") as handle:
                    data = handle.read(self._MAX_PREVIEW_BYTES + 1)
                if len(data) > self._MAX_PREVIEW_BYTES:
                    return self._error(
                        "VALIDATION_ERROR", "File is too large to preview.", {"path": path}
                    )

            b64 = base64.b64encode(data).decode("ascii")
            data_url = f"data:{mime_type};base64,{b64}"
            return {"dataUrl": data_url}
        except Exception as exc:
            return self._error("READ_ERROR", str(exc), {"path": path})

    # ------------------------------------------------------------------
    # In-app updates
    #
    # The bell button in the header drives three bridge calls. All network
    # work happens on Python threads; progress and terminal states are
    # pushed back as `flux-update-progress` CustomEvents (same pattern as
    # `flux-progress`), because the download outlives any single call.
    # ------------------------------------------------------------------

    # Wall-clock minimum between download-progress events: evaluate_js
    # blocks for a round-trip per call, so per-chunk events are coalesced.
    _UPDATE_EMIT_INTERVAL = 0.15

    def checkForUpdate(self) -> dict[str, Any]:
        """Check GitHub for a newer release than the running build.

        Returns the UpdateInfo payload (always containing currentVersion so
        the frontend can render an up-to-date state), or an error object for
        network failures - which the frontend treats as "no news" rather than
        something to bother the user about.
        """
        try:
            info = self._updater.check()
        except UpdateError as exc:
            return self._error(exc.code, exc.message)
        self._update_info = info
        return info.to_dict()

    def downloadUpdate(self) -> dict[str, Any]:
        """Start streaming the release installer; progress arrives via events.

        A second call while a download is running reports `started: true`
        instead of failing, so a double-click cannot wedge the UI into an
        error state for an action that is already underway.
        """
        info = self._update_info
        if info is None or not info.available:
            return self._error("NO_UPDATE", "No update is available.")
        if not self._download_lock.acquire(blocking=False):
            return {"started": True}

        threading.Thread(target=self._run_download, args=(info,), daemon=True).start()
        return {"started": True}

    def _run_download(self, info: UpdateInfo) -> None:
        try:
            path = self._updater.download(info, progress_cb=self._download_progress)
        except UpdateError as exc:
            self._emit_update_progress(
                {"phase": "error", "progress": 0, "code": exc.code, "message": exc.message}
            )
        except Exception as exc:  # defensive: never leave the UI hanging
            self._emit_update_progress(
                {
                    "phase": "error",
                    "progress": 0,
                    "code": "UNKNOWN",
                    "message": str(exc) or exc.__class__.__name__,
                }
            )
        else:
            # The path and the digest the download was verified against - the
            # published one from the release metadata, not a re-hash of the
            # staged bytes - are stored as one pair, so installUpdate can never
            # read a new path beside the previous download's digest.
            self._downloaded_update = (path, self._updater.last_verified_sha256)
            self._emit_update_progress({"phase": "downloaded", "progress": 100})
        finally:
            self._download_lock.release()

    def _download_progress(self, received: int, total: int) -> None:
        now = time.monotonic()
        if now - self._update_last_emit < self._UPDATE_EMIT_INTERVAL:
            return
        self._update_last_emit = now
        percentage = round((received / total) * 100) if total else 0
        self._emit_update_progress(
            {
                "phase": "downloading",
                "progress": max(0, min(100, percentage)),
                "received": received,
                "total": total,
            }
        )

    def _emit_update_progress(self, detail: dict[str, Any]) -> None:
        window = self._window
        if window is None:
            return
        script = (
            "window.dispatchEvent(new CustomEvent('flux-update-progress', "
            f"{{detail: {json.dumps(detail)}}}))"
        )
        try:
            window.evaluate_js(script)
        except Exception:
            return

    def installUpdate(self) -> dict[str, Any]:
        """Run the downloaded installer and close the app.

        The installer replaces the very files this process is executing from,
        so the sequence is: start the setup unattended, then leave. Launching
        *before* the teardown matters - a timer scheduled at exit would be
        killed with the interpreter, and a launch strictly after exit would
        need a helper process.

        The flags are not decoration. Restart Manager scans for processes
        holding files the setup is about to write and, finding the still-live
        flux.exe, raises its own "close all applications" prompt - which
        /SILENT does NOT suppress: /SILENT hides the wizard and background
        window, but the progress window and every non-wizard prompt remain.
        Without /CLOSEAPPLICATIONS the upgrade therefore stalls on a dialog
        asking the user to close the app that is waiting on that dialog.
        /FORCECLOSEAPPLICATIONS lets it terminate the app instead of asking,
        which is safe because the app is about to exit regardless, and
        /NORESTARTAPPLICATIONS stops it being relaunched behind the new install
        (the .iss [Run] section owns relaunching). /NORESTART avoids a silent
        install raising a "Reboot now?" message box.
        """
        downloaded = self._downloaded_update
        if downloaded is None or not Path(downloaded[0]).is_file():
            return self._error("NOT_DOWNLOADED", "Download the update before installing it.")
        setup_path, expected = downloaded

        # Every release artifact is a Windows installer (installer/flux.iss), so
        # on any other platform there is nothing this action could run: refuse
        # instead of handing a foreign binary to the OS.
        if not sys.platform.startswith("win"):
            return self._error(
                "UNSUPPORTED_PLATFORM",
                "Installing an update from the app is only supported on Windows.",
            )

        # The download was verified when it landed, but the file then sat in the
        # temp directory until the user pressed install - anything with write
        # access there could have swapped it in between. Check it again at the
        # moment of launch, against the published digest the download was
        # verified against (issue #73).
        if not expected:
            return self._error(
                "NOT_VERIFIED",
                "The downloaded update has no verified checksum - download it again.",
            )
        try:
            actual = sha256_file(Path(setup_path))
        except OSError as exc:
            return self._error("INSTALL_ERROR", str(exc))
        if actual != expected:
            return self._error(
                "CHECKSUM_MISMATCH",
                "The downloaded update no longer matches its published checksum - "
                "download it again.",
            )

        # Windows-only from here on, so the unattended flags are unconditional.
        args = [
            str(setup_path),
            "/SILENT",
            "/CLOSEAPPLICATIONS",
            "/FORCECLOSEAPPLICATIONS",
            "/NORESTARTAPPLICATIONS",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
        ]
        kwargs: dict[str, Any] = {
            "creationflags": (
                subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            )
        }
        try:
            subprocess.Popen(args, **kwargs)
        except OSError as exc:
            return self._error("INSTALL_ERROR", str(exc))

        # Give the bridge response a moment to reach the page before the
        # window (and with it the JS context) goes away.
        threading.Thread(target=self._destroy_window_for_update, daemon=True).start()
        return {"installing": True}

    def _destroy_window_for_update(self) -> None:
        time.sleep(0.4)
        window = self._window
        if window is None:
            os._exit(0)
        try:
            window.destroy()
        except Exception:
            # Nothing left to run; a hard exit still lets the already-started
            # installer finish the upgrade instead of hanging on a wedged
            # teardown.
            os._exit(0)

    def _run_job(
        self,
        job_id: str,
        converter: BaseConverter,
        input_paths: list[str],
        output_dir: str,
        target_format: str,
        options: dict[str, Any],
        cancel_event: threading.Event,
    ) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "running"
            job.progress = 0

        self._emit_progress(job_id)

        # float values: the video converter reports fractions within a file,
        # and the percentage maths below works on either.
        def progress_callback(current: float, total: float) -> None:
            percentage = round((current / total) * 100) if total else 0
            with self._lock:
                current_job = self._jobs.get(job_id)
                if current_job is None:
                    return
                current_job.progress = max(0, min(100, percentage))
            self._emit_progress(job_id)

        try:
            result = converter.convert(
                input_paths=input_paths,
                output_dir=output_dir,
                target_format=target_format,
                options=options,
                progress_cb=progress_callback,
                cancel_event=cancel_event,
            )
            self._finish_job(job_id, result, cancel_event.is_set())
        except Exception as exc:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job.status = "error"
                    job.error = str(exc) or exc.__class__.__name__
                    job.progress = 100 if job.progress else 0
            self._emit_progress(job_id)

    def _finish_job(self, job_id: str, result: ConversionResult, cancelled: bool) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return

            job.output_paths = list(result.output_paths)
            job.outputs = list(result.outputs)
            errors = "; ".join(result.errors)
            if cancelled:
                job.status = "error"
                job.error = errors or "Conversion cancelled"
            elif result.output_paths:
                # Partial success: finish as complete so the successful
                # outputs still reach the frontend; failures stay in job.error.
                job.status = "complete"
                job.error = errors or None
                job.progress = 100
            elif result.errors:
                job.status = "error"
                job.error = errors
            else:
                job.status = "complete"
                job.error = None
                job.progress = 100

        self._emit_progress(job_id)

    def _emit_progress(self, job_id: str) -> None:
        window = self._window
        if window is None:
            return

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            payload = {
                "jobId": job_id,
                "status": job.status,
                "progress": job.progress,
                "outputPaths": list(job.output_paths),
                "outputs": [
                    {"input": input_path, "outputs": list(output_paths)}
                    for input_path, output_paths in job.outputs
                ],
                "error": job.error,
            }

        script = (
            "window.dispatchEvent(new CustomEvent('flux-progress', "
            f"{{detail: {json.dumps(payload)}}}))"
        )
        try:
            window.evaluate_js(script)
        except Exception:
            return

    @staticmethod
    def _input_paths(files: list[Any]) -> list[str] | None:
        paths: list[str] = []
        for file in files:
            # Annotated because the first branch assigns a str and the others
            # yield whatever the payload carried (a dict's "path", or an
            # attribute off a pywebview object); the isinstance check below is
            # what narrows it, so the variable cannot be inferred as str.
            path: Any
            if isinstance(file, str):
                path = file
            elif isinstance(file, dict):
                # Dropped files arrive without a path: the frontend resolves
                # them against pywebview's delivered path list before calling
                # (see consumeDroppedPaths), so only "path" is supported here.
                path = file.get("path")
            else:
                path = getattr(file, "path", None) or getattr(
                    file, "pywebviewFullPath", None
                )

            if not isinstance(path, str) or not path.strip():
                return None
            paths.append(path)
        return paths

    @staticmethod
    def _error(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
        response: dict[str, Any] = {"code": code, "message": message}
        if details:
            response["details"] = details
        return response


API = FluxAPI
FluxApi = FluxAPI