"""Preview-bridge guards.

getFilePreview decodes through Pillow before it applies any size limit, so the
caps have to be enforced from the image header rather than after the fact -
otherwise a small file that decompresses to an enormous image defeats them.

It also only reads files the user picked or dropped this session, so every
test that expects a data URL (or an icon) admits its fixture through that same
door first: _select drives the real picker entry point and _drop drives the
real drop listener.
"""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from webview import dom as webview_dom

from flux import window as window_module
from flux.window import FluxAPI

# Not a valid JPEG (the bridge only base64s ffmpeg's stdout), but enough to
# assert the data-URL shape without spawning a real encode.
_FAKE_JPEG = b"\xff\xd8\xff\xe0fake-frame\xff\xd9"


def _completed(
    returncode: int = 0, stdout: bytes = b"", stderr: bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


@pytest.fixture
def api() -> FluxAPI:
    return FluxAPI()


@pytest.fixture(autouse=True)
def _clean_drop_queue() -> Any:
    """Give every test an empty pywebview drop queue.

    _dnd_state is process-global module state: a path one test queued would
    still be queued for the next (and the ledger the listener installs there
    remembers it), so the queue is swapped for a fresh one and put back.
    """
    original = webview_dom._dnd_state["paths"]
    webview_dom._dnd_state["paths"] = []
    try:
        yield
    finally:
        webview_dom._dnd_state["paths"] = original


def _write(path: Path, image: Image.Image) -> Path:
    image.save(path)
    return path


# --- stand-ins for the two pywebview surfaces the bridge touches ------------


class _StubDropTarget:
    """Accepts `events.drop += handler` the way pywebview's event node does."""

    def __init__(self, handlers: list[Any]) -> None:
        self._handlers = handlers

    def __iadd__(self, handler: Any) -> "_StubDropTarget":
        self._handlers.append(handler)
        return self


class _StubEvents:
    def __init__(self, handlers: list[Any]) -> None:
        self.drop = _StubDropTarget(handlers)


class _StubDocument:
    def __init__(self, handlers: list[Any]) -> None:
        self.events = _StubEvents(handlers)


class _StubDom:
    def __init__(self, handlers: list[Any]) -> None:
        self.document = _StubDocument(handlers)


class _StubWindow:
    """A pywebview window with no GUI: a fixed dialog answer and the drop node.

    pickFiles calls create_file_dialog, attach_drop_listener registers its
    handler on dom.document.events.drop, and _emit_dropped_paths calls
    evaluate_js - those three surfaces are all the selection binding uses.
    """

    def __init__(self, selection: list[str] | None = None) -> None:
        self.selection = selection or []
        self.drop_handlers: list[Any] = []
        self.dom = _StubDom(self.drop_handlers)
        self.scripts: list[str] = []

    def create_file_dialog(self, **kwargs: object) -> list[str]:
        return self.selection

    def evaluate_js(self, script: str) -> None:
        self.scripts.append(script)


def _select(api: FluxAPI, *paths: Path | str) -> None:
    """Admit `paths` through the real picker entry point.

    getFilePreview refuses anything the user did not choose this session, so a
    test whose subject is the preview itself has to put its fixture through
    that same door: the stub window answers the dialog and pickFiles records
    the selection exactly as it does on a desktop.
    """
    api._window = _StubWindow([str(path) for path in paths])
    result = api.pickFiles(len(paths) > 1)
    assert "paths" in result, result


def _attach(api: FluxAPI) -> _StubWindow:
    """A stub window with the drop listener registered on it."""
    window = _StubWindow()
    api._window = window
    api.attach_drop_listener(window)
    assert window.drop_handlers, "attach_drop_listener registered nothing"
    return window


def _deliver(window: _StubWindow, files: list[dict[str, Any]]) -> None:
    """Hand `files` to the registered drop handler as pywebview would."""
    window.drop_handlers[0].callback({"dataTransfer": {"files": files}})


def _bridge_drop_event(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply webview/util.py's js_bridge_call drop branch to `files`.

    That branch matches each file's name against the queued drops, stamps the
    queued path into pywebviewFullPath and removes the matched entry - and
    `continue`s past an unmatched file, leaving whatever pywebviewFullPath the
    page put there. Reproduced so the tests drive the listener with the event
    the real bridge would hand it.
    """
    for file in files:
        matched = [
            queued
            for queued in webview_dom._dnd_state["paths"]
            if urllib.parse.unquote(queued[0]) == file["name"]
        ]
        if matched:
            file["pywebviewFullPath"] = urllib.parse.unquote(matched[0][1])
            webview_dom._dnd_state["paths"].remove(matched[0])
    return files


def _drop(api: FluxAPI, *paths: Path | str) -> _StubWindow:
    """Deliver a genuine drop through the real listener, in pywebview's shape.

    Dropped rows are created without paths and only become previewable once
    Python pushes the real ones back (flux-dropped-paths), so the delivery
    itself is what has to admit them. A real drop reaches Python in two steps -
    the platform appends (basename, fullpath) to pywebview's drop queue
    (webview/platforms/edgechromium.py, FilesDropped), then webview/util.py
    stamps the queued path onto the page's file entries - and both are
    reproduced here, because the listener admits a path only if the platform
    queued it.
    """
    window = _attach(api)
    webview_dom._dnd_state["paths"] += [(Path(path).name, str(path)) for path in paths]
    files = _bridge_drop_event(
        [
            {"name": Path(path).name, "size": Path(path).stat().st_size}
            for path in paths
        ]
    )
    # A helper that produced unstamped entries would be exercising the forge
    # path instead of a real drop.
    assert all("pywebviewFullPath" in file for file in files), files
    _deliver(window, files)
    return window


def _forge_drop(api: FluxAPI, *paths: Path | str) -> _StubWindow:
    """Fire the handler with a drop event the page composed itself.

    Page script can post pywebviewEventHandler with type 'drop' and any file
    entries it likes; pywebview stamps pywebviewFullPath only for a name that
    matches a queued drop, so with nothing queued the path the page wrote is
    what reaches the listener.
    """
    window = _attach(api)
    _deliver(
        window,
        _bridge_drop_event(
            [
                {
                    "name": Path(path).name,
                    "pywebviewFullPath": str(path),
                    "size": Path(path).stat().st_size,
                }
                for path in paths
            ]
        ),
    )
    return window


def test_preview_returns_a_data_url(tmp_path: Path, api: FluxAPI) -> None:
    source = _write(tmp_path / "small.png", Image.new("RGB", (64, 64), (10, 120, 200)))

    _select(api, source)
    result = api.getFilePreview(str(source))

    assert "dataUrl" in result, result
    assert result["dataUrl"].startswith("data:image/")


def test_preview_thumbnails_to_the_requested_edge(
    tmp_path: Path, api: FluxAPI
) -> None:
    # Without the thumbnail the base64 payload would be the full-resolution
    # image, which is what made a large batch expensive to list.
    source = _write(tmp_path / "big.png", Image.new("RGB", (1600, 1200), (200, 30, 60)))

    _select(api, source)
    result = api.getFilePreview(str(source), {"maxEdge": 64})

    assert "dataUrl" in result, result


def test_oversized_image_is_rejected_before_decoding(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The ceiling is lowered rather than allocating a 40MP image: the guard reads
    # the dimensions from the header, so what is being tested is that it refuses
    # before calling load(), not that Pillow can allocate that much.
    monkeypatch.setattr(FluxAPI, "_PREVIEW_MAX_PIXELS", 100)

    source = _write(tmp_path / "large.png", Image.new("RGB", (200, 200), (5, 5, 5)))

    _select(api, source)
    result = api.getFilePreview(str(source))

    assert "dataUrl" not in result
    assert result.get("code") == "VALIDATION_ERROR"
    # Refused by the pixel guard, not by the selection gate: the file was
    # picked above, so this must be the "too large" refusal.
    assert "too large" in result.get("message", ""), result


def test_preview_preserves_transparency_as_png(tmp_path: Path, api: FluxAPI) -> None:
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    image.paste((255, 0, 0, 255), (0, 0, 32, 64))
    source = _write(tmp_path / "alpha.png", image)

    _select(api, source)
    result = api.getFilePreview(str(source))

    assert "dataUrl" in result, result
    assert result["dataUrl"].startswith("data:image/png")


def test_video_preview_returns_a_poster_frame_data_url(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Video rows used to land on the "!" fallback because the bridge refused
    # every non-image suffix. They now go through ffmpeg for one frame.
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"not a real video, ffmpeg is faked")

    calls: list[list[str]] = []
    kwargs_seen: list[dict[str, object]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(cmd)
        kwargs_seen.append(kwargs)
        return _completed(stdout=_FAKE_JPEG)

    monkeypatch.setattr(window_module, "locate_ffmpeg", lambda: Path("ffmpeg"))
    monkeypatch.setattr(window_module.subprocess, "run", fake_run)

    _select(api, source)
    result = api.getFilePreview(str(source), {"maxEdge": 128})

    assert "dataUrl" in result, result
    assert result["dataUrl"].startswith("data:image/jpeg;base64,")
    assert len(calls) == 1, calls
    cmd = calls[0]
    assert cmd[0] == "ffmpeg"
    assert cmd[cmd.index("-ss") + 1] == "1", "the poster frame should seek past the title card"
    # A media container can name sub-resources, so ffmpeg is told to read
    # only local files - and the option has to sit before -i to apply to the
    # input at all.
    assert "-protocol_whitelist" in cmd, cmd
    whitelist_at = cmd.index("-protocol_whitelist")
    assert cmd[whitelist_at + 1] == "file", cmd
    assert whitelist_at < cmd.index("-i"), cmd
    scale = cmd[cmd.index("-vf") + 1]
    assert "min(iw,128)" in scale and "min(ih,128)" in scale, scale
    assert "force_original_aspect_ratio=decrease" in scale, scale
    assert "-frames:v" in cmd and cmd[cmd.index("-frames:v") + 1] == "1"
    assert cmd[-1] == "pipe:1"
    # A windowed build has no console, so a console child would flash its own.
    # The preview must spawn ffmpeg with the no-window flag like every other
    # spawn in the app (tests/test_video_converter.py pins the ffmpeg side).
    assert kwargs_seen[0].get("creationflags") == window_module.NO_WINDOW_FLAGS


def test_video_preview_clamps_edges_before_running_ffmpeg(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    # maxEdge is bridge input, so an unbounded or nonsensical value must not
    # reach ffmpeg. <=0 follows the image path's "no size chosen" case (a
    # video has no stored still, so it becomes the thumbnail default), and
    # anything larger is held to the modal's 2048 ceiling.
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"not a real video")
    scales: list[str] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        scales.append(cmd[cmd.index("-vf") + 1])
        return _completed(stdout=_FAKE_JPEG)

    monkeypatch.setattr(window_module, "locate_ffmpeg", lambda: Path("ffmpeg"))
    monkeypatch.setattr(window_module.subprocess, "run", fake_run)

    _select(api, source)
    api.getFilePreview(str(source), {"maxEdge": 0})
    api.getFilePreview(str(source), {"maxEdge": -40})
    api.getFilePreview(str(source), {"maxEdge": 100_000})

    assert "min(iw,512)" in scales[0], scales[0]
    assert "min(iw,512)" in scales[1], scales[1]
    assert "min(iw,2048)" in scales[2], scales[2]


def test_video_preview_falls_back_to_the_first_frame(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A clip shorter than one second has no frame at 00:01, so the bridge
    # retries from the start rather than showing "!" for a valid file.
    source = tmp_path / "short.webm"
    source.write_bytes(b"not a real video")

    seeks: list[str] = []
    commands: list[list[str]] = []
    responses = iter(
        [
            _completed(returncode=1, stderr=b"no frame at 1s"),
            _completed(stdout=_FAKE_JPEG),
        ]
    )

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        seeks.append(cmd[cmd.index("-ss") + 1])
        commands.append(cmd)
        return next(responses)

    monkeypatch.setattr(window_module, "locate_ffmpeg", lambda: Path("ffmpeg"))
    monkeypatch.setattr(window_module.subprocess, "run", fake_run)

    _select(api, source)
    result = api.getFilePreview(str(source))

    assert result["dataUrl"].startswith("data:image/jpeg;base64,"), result
    assert seeks == ["1", "0"], seeks
    # The retry is a second ffmpeg spawn, so it needs the file-only protocol
    # whitelist too, again ahead of -i.
    for cmd in commands:
        assert cmd.index("-protocol_whitelist") < cmd.index("-i"), cmd


def test_video_preview_needs_ffmpeg(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "clip.mkv"
    source.write_bytes(b"not a real video")

    monkeypatch.setattr(window_module, "locate_ffmpeg", lambda: None)

    _select(api, source)
    result = api.getFilePreview(str(source))

    assert "dataUrl" not in result
    assert result.get("code") == "PREVIEW_UNAVAILABLE"


def test_video_preview_reports_ffmpeg_failure(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "broken.avi"
    source.write_bytes(b"not a real video")

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=20)

    monkeypatch.setattr(window_module, "locate_ffmpeg", lambda: Path("ffmpeg"))
    monkeypatch.setattr(window_module.subprocess, "run", fake_run)

    _select(api, source)
    result = api.getFilePreview(str(source))

    assert "dataUrl" not in result
    assert result.get("code") == "READ_ERROR"


def test_unknown_suffix_is_not_previewable(tmp_path: Path, api: FluxAPI) -> None:
    # The allowlist is a security boundary: a document must not be handed to
    # ffmpeg (or read) just because the row asked for a thumbnail. Selected
    # first, so the refusal is the allowlist's and not the selection gate's.
    source = tmp_path / "notes.txt"
    source.write_text("not a media file")

    _select(api, source)
    result = api.getFilePreview(str(source))

    assert "dataUrl" not in result
    assert result.get("code") == "VALIDATION_ERROR"


def test_video_preview_refuses_an_unselected_path_on_its_own(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The selection gate has to live in _video_preview, not only on its caller.

    pywebview resolves an unknown bridge function with a getattr chain over the
    js_api object (webview/util.py js_bridge_call), so this method used to be
    callable straight off the bridge as `_video_preview` - with the selection
    check left behind on getFilePreview, and a page-chosen path went to ffmpeg
    (issue #75). Called directly with a path the user never chose it must
    refuse, and must do so without locating or spawning ffmpeg at all.
    """
    source = tmp_path / "never-chosen.mp4"
    source.write_bytes(b"not a real video")

    def forbidden_spawn(
        *args: object, **kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        raise AssertionError("ffmpeg was spawned for a path the user never chose")

    located: list[int] = []
    monkeypatch.setattr(
        window_module, "locate_ffmpeg", lambda: located.append(1) or Path("ffmpeg")
    )
    monkeypatch.setattr(window_module.subprocess, "run", forbidden_spawn)

    result = api._video_preview(source, FluxAPI._PREVIEW_THUMB_MAX_EDGE)

    assert result.get("code") == "VALIDATION_ERROR", result
    assert "dataUrl" not in result
    assert located == [], "the selection gate must run before ffmpeg is even located"


def test_video_preview_refuses_a_non_video_suffix_on_its_own(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The suffix allowlist is the second gate, and _video_preview owns it too.

    A caller that reaches the private method with something the user did select
    but that is not a video container (a Markdown file, a document) must be
    refused rather than handing the path to ffmpeg.
    """
    source = tmp_path / "notes.txt"
    source.write_text("not a media file")

    def forbidden_spawn(
        *args: object, **kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        raise AssertionError("ffmpeg was spawned for a non-video suffix")

    monkeypatch.setattr(window_module, "locate_ffmpeg", lambda: Path("ffmpeg"))
    monkeypatch.setattr(window_module.subprocess, "run", forbidden_spawn)

    _select(api, source)
    result = api._video_preview(source, FluxAPI._PREVIEW_THUMB_MAX_EDGE)

    assert result.get("code") == "VALIDATION_ERROR", result
    assert "dataUrl" not in result


def test_documents_and_audio_answer_with_an_icon_not_an_error(
    tmp_path: Path, api: FluxAPI
) -> None:
    """A file with no thumbnail to draw gets an icon kind, not a failure.

    The row used to render its "preview failed" badge for every dropped
    Markdown file, PDF or audio file - a good file shown as broken. The bridge
    now names the icon instead, and still refuses a type it does not know.
    """
    document = tmp_path / "notes.md"
    document.write_text("# Title\n", encoding="utf-8")
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    page = tmp_path / "page.html"
    page.write_text("<p>hi</p>", encoding="utf-8")
    legacy = tmp_path / "page.htm"
    legacy.write_text("<p>hi</p>", encoding="utf-8")
    word = tmp_path / "doc.docx"
    word.write_bytes(b"PK\x03\x04")
    audio = tmp_path / "clip.mp3"
    audio.write_bytes(b"ID3")

    _select(api, document, pdf, page, legacy, word, audio)
    assert api.getFilePreview(str(document)) == {"icon": "document"}
    assert api.getFilePreview(str(pdf)) == {"icon": "document"}
    assert api.getFilePreview(str(page)) == {"icon": "document"}
    assert api.getFilePreview(str(legacy)) == {"icon": "document"}
    assert api.getFilePreview(str(word)) == {"icon": "document"}
    assert api.getFilePreview(str(audio)) == {"icon": "audio"}

    # A type the bridge does not know is still refused - the allowlist is the
    # boundary that stops the page reading arbitrary local files.
    unknown = tmp_path / "secrets.txt"
    unknown.write_text("nope", encoding="utf-8")
    _select(api, unknown)
    result = api.getFilePreview(str(unknown))
    assert result.get("code") == "VALIDATION_ERROR"
    assert "dataUrl" not in result and "icon" not in result


def test_unselected_path_is_refused(tmp_path: Path, api: FluxAPI) -> None:
    # The suffix allowlist alone let a script in the page read every image and
    # video the account could reach by naming its path. A file the user never
    # picked or dropped must be refused, with neither a data URL nor an icon
    # in the answer (the page should learn nothing about it).
    source = _write(tmp_path / "not-chosen.png", Image.new("RGB", (32, 32), (1, 2, 3)))

    result = api.getFilePreview(str(source))

    assert result.get("code") == "VALIDATION_ERROR", result
    assert "dataUrl" not in result and "icon" not in result


def test_picked_path_is_previewable(tmp_path: Path, api: FluxAPI) -> None:
    # The picker's answer is what admits a file: pickFiles records the dialog
    # selection, so the row the page builds from that answer can be previewed.
    source = _write(tmp_path / "picked.png", Image.new("RGB", (64, 64), (9, 9, 9)))

    _select(api, source)
    result = api.getFilePreview(str(source))

    assert result["dataUrl"].startswith("data:image/"), result


def test_dropped_path_is_previewable_after_delivery(
    tmp_path: Path, api: FluxAPI
) -> None:
    # The frontend re-requests a dropped row's preview when its path arrives
    # (flux-dropped-paths). That path came from the drop delivery, so the
    # delivery is what admits it - until it lands the file is not chosen.
    source = _write(tmp_path / "dropped.png", Image.new("RGB", (64, 64), (30, 60, 90)))

    assert api.getFilePreview(str(source)).get("code") == "VALIDATION_ERROR"

    window = _drop(api, source)

    result = api.getFilePreview(str(source))
    assert result["dataUrl"].startswith("data:image/"), result
    # The delivery still reached the page, which is what triggers the retry.
    assert any("flux-dropped-paths" in script for script in window.scripts), window.scripts


def test_a_forged_drop_path_is_neither_admitted_nor_announced(
    tmp_path: Path, api: FluxAPI
) -> None:
    """The path in a drop event is page input, not evidence (issue #74).

    Page script can post pywebviewEventHandler with type 'drop' and its own
    file entries, and pywebview stamps pywebviewFullPath only for a name that
    matches a queued drop - an unmatched entry keeps the path the page wrote
    (webview/util.py js_bridge_call). Trusting that path made every local image
    and video readable through getFilePreview, so a path the platform never
    queued must neither join the session selection nor reach the page.
    """
    forged = _write(tmp_path / "forged.png", Image.new("RGB", (64, 64), (7, 8, 9)))

    window = _forge_drop(api, forged)

    assert window.scripts == [], window.scripts
    result = api.getFilePreview(str(forged))
    assert result.get("code") == "VALIDATION_ERROR", result
    assert "dataUrl" not in result and "icon" not in result


def test_only_the_platform_queued_file_of_a_drop_is_admitted(
    tmp_path: Path, api: FluxAPI
) -> None:
    # A forged entry can ride along in a genuine drop event, where it would be
    # harder to spot than a wholly synthetic one. Only the file the platform
    # queued may be admitted and announced.
    genuine = _write(tmp_path / "genuine.png", Image.new("RGB", (64, 64), (1, 60, 1)))
    forged = _write(tmp_path / "forged.png", Image.new("RGB", (64, 64), (60, 1, 1)))

    window = _attach(api)
    webview_dom._dnd_state["paths"] += [(genuine.name, str(genuine))]
    _deliver(
        window,
        _bridge_drop_event(
            [
                {"name": genuine.name, "size": genuine.stat().st_size},
                {
                    "name": forged.name,
                    "pywebviewFullPath": str(forged),
                    "size": forged.stat().st_size,
                },
            ]
        ),
    )

    assert api.getFilePreview(str(genuine))["dataUrl"].startswith("data:image/")
    assert api.getFilePreview(str(forged)).get("code") == "VALIDATION_ERROR"
    announced = [script for script in window.scripts if "flux-dropped-paths" in script]
    assert len(announced) == 1, window.scripts
    assert json.dumps(str(genuine)) in announced[0], announced[0]
    assert json.dumps(str(forged)) not in announced[0], announced[0]
    assert json.dumps(forged.name) not in announced[0], announced[0]


def test_a_drop_path_is_admitted_only_once(tmp_path: Path, api: FluxAPI) -> None:
    # One OS drop is delivered once, so a later event naming the same file is a
    # replay rather than a second drop: the queued path is consumed by the
    # delivery that admitted it.
    source = _write(tmp_path / "once.png", Image.new("RGB", (64, 64), (5, 5, 50)))

    window = _drop(api, source)
    _deliver(
        window,
        [
            {
                "name": source.name,
                "pywebviewFullPath": str(source),
                "size": source.stat().st_size,
            }
        ],
    )

    announced = [script for script in window.scripts if "flux-dropped-paths" in script]
    assert len(announced) == 1, window.scripts


def test_drop_admission_fails_closed_without_the_platform_queue(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A pywebview whose drop queue is not where this expects it (a future
    # release moving it) leaves nothing to verify provenance against. The
    # listener then admits nothing - the rows still arrive name-only - instead
    # of falling back to trusting the event payload.
    source = _write(tmp_path / "unverifiable.png", Image.new("RGB", (64, 64), (3, 3, 3)))
    monkeypatch.setattr(webview_dom, "_dnd_state", {})

    window = _attach(api)
    _deliver(
        window,
        [
            {
                "name": source.name,
                "pywebviewFullPath": str(source),
                "size": source.stat().st_size,
            }
        ],
    )

    assert window.scripts == [], window.scripts
    assert api.getFilePreview(str(source)).get("code") == "VALIDATION_ERROR"


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows paths fold case")
def test_selection_match_ignores_windows_case(tmp_path: Path, api: FluxAPI) -> None:
    # The page echoes back the path Python gave it, but Windows paths are
    # case-insensitive: a request in a different case is still the same file
    # the user chose, so it must not be refused.
    source = _write(tmp_path / "case.png", Image.new("RGB", (32, 32), (4, 5, 6)))

    _select(api, source)
    result = api.getFilePreview(str(source).upper())

    assert result["dataUrl"].startswith("data:image/"), result


def test_large_max_edge_is_clamped_for_images(tmp_path: Path, api: FluxAPI) -> None:
    # maxEdge is page input, so images get the same 2048 ceiling as the video
    # path: without it a huge value made Pillow decode and re-encode at full
    # resolution onto the bridge. The source is larger than the ceiling so the
    # clamp is observable in the returned frame.
    source = _write(tmp_path / "huge.png", Image.new("RGB", (3000, 3000), (12, 34, 56)))

    _select(api, source)
    result = api.getFilePreview(str(source), {"maxEdge": 100_000})

    prefix, _, payload = result["dataUrl"].partition(",")
    assert prefix == "data:image/jpeg;base64", prefix
    frame = Image.open(io.BytesIO(base64.b64decode(payload)))
    assert max(frame.size) == FluxAPI._PREVIEW_FULL_MAX_EDGE, frame.size


def test_zero_max_edge_still_returns_the_stored_image(
    tmp_path: Path, api: FluxAPI
) -> None:
    # The clamp must not swallow the documented "maxEdge <= 0 means as stored"
    # case: the raw file comes back at its own size, not a 2048 render.
    source = _write(tmp_path / "stored.png", Image.new("RGB", (700, 500), (80, 90, 100)))

    _select(api, source)
    result = api.getFilePreview(str(source), {"maxEdge": 0})

    prefix, _, payload = result["dataUrl"].partition(",")
    assert prefix == "data:image/png;base64", prefix
    frame = Image.open(io.BytesIO(base64.b64decode(payload)))
    assert frame.size == (700, 500), frame.size


def test_a_null_max_edge_falls_back_to_the_thumbnail(
    tmp_path: Path, api: FluxAPI
) -> None:
    # `maxEdge: null` is not a number, but it used to collapse to 0 and select
    # the "as stored" branch - the one path the 2048 ceiling does not cover. A
    # null (or otherwise non-numeric) value now means the documented default,
    # the 512px thumbnail.
    source = _write(tmp_path / "null-edge.png", Image.new("RGB", (700, 500), (1, 2, 3)))

    _select(api, source)
    result = api.getFilePreview(str(source), {"maxEdge": None})

    prefix, _, payload = result["dataUrl"].partition(",")
    assert prefix == "data:image/jpeg;base64", prefix
    frame = Image.open(io.BytesIO(base64.b64decode(payload)))
    assert max(frame.size) == FluxAPI._PREVIEW_THUMB_MAX_EDGE, frame.size


def test_the_selection_recorder_is_not_an_attribute_of_the_bridge(
    api: FluxAPI,
) -> None:
    # pywebview only *lists* non-underscore functions for the bridge
    # (get_functions), but js_bridge_call falls back to a plain getattr() chain
    # on the api object for any function name the page sends (webview/util.py)
    # - so a method on FluxAPI, underscored or not, would be callable from page
    # script and could widen the access set itself. The recorder therefore has
    # to be a module function, not an attribute of the bridge object.
    for name in ("_remember_selected_paths", "_was_selected"):
        assert not hasattr(api, name), (
            f"{name} is reachable as an attribute of the bridge object; "
            "pywebview's js_bridge_call getattr() fallback would expose it"
        )


# --- remote and device paths are refused before any probe (issue #76) --------
#
# setOutputDir, openOutputDir, convert and the preview bridge all probed a
# page-supplied string with is_dir()/is_file() and answered only existence,
# which made them a filesystem oracle for any directory the account can read -
# and openOutputDir then handed the path to the OS to open. On Windows a UNC
# value is worse than an oracle: the probe opens an SMB session to the host it
# names and answers the challenge, which hands an attacker-run SMB server the
# logged-in user's NetNTLMv2 response to relay or crack offline.
#
# These tests assert the refusal happens *before* the probe, by making the
# probe itself fail the test: on Linux Path("\\\\host\\share").is_dir() is just a
# relative directory name rather than a UNC reference, so asserting only the
# error code would pass there without proving anything about Windows.


@pytest.fixture
def settings_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the durable settings file at a temp dir, and hand back its path.

    The same pair of roots tests/test_settings.py redirects: the platform picks
    between them, and faking sys.platform instead would take the Windows branch
    of everything else the bridge touches (shutil.which inside the ffmpeg
    probe). Without this, setOutputDir would write the real per-user settings.
    """
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return FluxAPI._settings_path()


def _forbid_filesystem_probes(monkeypatch: pytest.MonkeyPatch, *methods: str) -> None:
    """Make the named ``Path`` predicates raise if anything calls them."""

    for name in methods:
        def refuse(self: Path, _name: str = name) -> bool:
            raise AssertionError(f"probed a page-supplied path with Path.{_name}")

        monkeypatch.setattr(Path, name, refuse)


def test_set_output_dir_refuses_a_unc_path_before_probing(
    tmp_path: Path,
    settings_file: Path,
    api: FluxAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "converted"
    folder.mkdir()
    assert api.setOutputDir(str(folder)) == {"ok": True, "outputDir": str(folder)}

    _forbid_filesystem_probes(monkeypatch, "is_dir", "is_file")

    for value in ("\\\\host\\share\\x", "//host/share/x"):
        result = api.setOutputDir(value)

        assert result.get("code") == "VALIDATION_ERROR", result
        assert "local" in result.get("message", "").lower(), result
        assert result.get("details", {}).get("path") == value

    # Nothing was refused into storage, and the folder chosen above is still
    # the configured one.
    assert json.loads(settings_file.read_text(encoding="utf-8")) == {
        "outputDir": str(folder)
    }


def test_open_output_dir_refuses_a_unc_path_before_opening(
    api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    _forbid_filesystem_probes(monkeypatch, "is_dir", "is_file")

    opened: list[object] = []

    def forbidden_open(*args: object, **kwargs: object) -> None:
        opened.append(args)
        raise AssertionError("a remote path was handed to the OS to open")

    # os.startfile only exists on Windows; raising=False keeps the same test
    # valid on the platforms that open through subprocess instead.
    monkeypatch.setattr(window_module.os, "startfile", forbidden_open, raising=False)
    monkeypatch.setattr(window_module.subprocess, "run", forbidden_open)

    for value in ("\\\\host\\share\\x", "//host/share/x"):
        result = api.openOutputDir(value)

        assert result.get("code") == "VALIDATION_ERROR", result
        assert "local" in result.get("message", "").lower(), result
        assert result.get("details", {}).get("path") == value

    # The dict form the bridge is also called with is the same refusal.
    dict_form = api.openOutputDir({"path": "\\\\host\\share"})
    assert dict_form.get("code") == "VALIDATION_ERROR", dict_form
    assert opened == []


def test_convert_refuses_a_unc_output_dir_before_probing(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "photo.png"
    source.write_bytes(b"not really a png")

    _forbid_filesystem_probes(monkeypatch, "is_dir", "is_file")

    for value in ("\\\\host\\share\\out", "//host/share/out"):
        result = api.convert(
            files=[{"path": str(source)}],
            targetFormat="jpg",
            options={"outputDir": value},
        )

        assert result.get("code") == "VALIDATION_ERROR", result
        assert "jobId" not in result, result
        assert "local" in result.get("message", "").lower(), result
        assert result.get("details", {}).get("outputDir") == value

    # Refused in the entry method, so no job was queued for the worker thread
    # to probe from.
    assert api._jobs == {}


def test_convert_refuses_a_unc_input_path_before_probing(
    tmp_path: Path, api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "out"
    folder.mkdir()

    # Only the input probe is forbidden here: the local output folder above is
    # legitimately probed by the same call.
    _forbid_filesystem_probes(monkeypatch, "is_file")

    remote = "\\\\host\\share\\secret.png"
    result = api.convert(
        files=[{"path": str(tmp_path / "photo.png")}, {"path": remote}],
        targetFormat="jpg",
        options={"outputDir": str(folder)},
    )

    assert result.get("code") == "VALIDATION_ERROR", result
    assert "jobId" not in result, result
    assert "local" in result.get("message", "").lower(), result
    assert result.get("details", {}).get("path") == remote
    assert api._jobs == {}


def test_preview_refuses_a_unc_path_before_probing(
    api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    _forbid_filesystem_probes(monkeypatch, "is_file", "is_dir")

    for value in ("\\\\host\\share\\x.png", "//host/share/x.png"):
        result = api.getFilePreview(value)

        assert result.get("code") == "VALIDATION_ERROR", result
        assert "dataUrl" not in result and "icon" not in result
        assert result.get("details", {}).get("path") == value
        # The refusal is this guard's rather than the (also present) session
        # selection gate's - which is what proves the guard is what refused.
        assert "local" in result.get("message", "").lower(), result


def test_video_preview_refuses_a_unc_path_on_its_own(
    api: FluxAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_video_preview is reachable straight off the bridge, so it owns the guard.

    pywebview resolves an unknown bridge function with a getattr chain over the
    js_api object (webview/util.py js_bridge_call), so a page can call this
    method directly (issue #75). A remote path must be refused here too, and
    before ffmpeg is located or spawned.
    """
    located: list[int] = []

    def forbidden_spawn(
        *args: object, **kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        raise AssertionError("ffmpeg was spawned for a remote path")

    monkeypatch.setattr(
        window_module, "locate_ffmpeg", lambda: located.append(1) or Path("ffmpeg")
    )
    monkeypatch.setattr(window_module.subprocess, "run", forbidden_spawn)

    for value in ("\\\\host\\share\\x.mp4", "//host/share/x.mp4"):
        result = api._video_preview(Path(value), FluxAPI._PREVIEW_THUMB_MAX_EDGE)

        assert result.get("code") == "VALIDATION_ERROR", result
        assert "local" in result.get("message", "").lower(), result

    assert located == [], "the guard must run before ffmpeg is even located"


@pytest.mark.parametrize(
    ("value", "refused"),
    [
        # UNC in either separator spelling, and the mixed ones Windows also
        # resolves through the same redirector.
        ("\\\\host\\share\\x", True),
        ("//host/share/x", True),
        ("\\/host/share", True),
        ("/\\host/share", True),
        # The device namespaces are made of the same leading pair.
        ("\\\\?\\C:\\out", True),
        ("\\\\.\\NUL", True),
        # Drive-relative: resolves against a per-drive working directory
        # neither the user nor the app can name.
        ("C:out", True),
        ("C:", True),
        # A device name in a segment opens the device, extension or not.
        ("C:\\out\\NUL", True),
        ("C:\\out\\nul.txt", True),
        ("C:/out/COM1", True),
        # Leading whitespace is stripped before the test rather than hiding it.
        ("  \\\\host\\share  ", True),
        # Local forms keep working, including the POSIX absolute spelling
        # every Linux test path has.
        ("C:\\Users\\me\\out", False),
        ("/tmp/flux", False),
        ("converted", False),
        ("~/out", False),
        ("..\\out", False),
        # Root-relative on the current drive: local, and the same directory is
        # reachable as C:\Windows anyway.
        ("\\Windows", False),
        ("", False),
    ],
)
def test_the_remote_path_predicate(value: str, refused: bool) -> None:
    assert window_module._is_unc_or_device_path(value) is refused


def test_local_paths_still_pass_the_remote_path_guard(
    tmp_path: Path,
    settings_file: Path,
    api: FluxAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real session's paths must be untouched by the guard (issue #76).

    On Linux every one of them starts with a single "/" - a root, not a UNC
    reference - so this is the case a separator-counting mistake would break.
    """
    folder = tmp_path / "out"
    folder.mkdir()
    source = _write(tmp_path / "local.png", Image.new("RGB", (64, 64), (4, 8, 12)))

    assert window_module._is_unc_or_device_path(str(folder)) is False

    assert api.setOutputDir(str(folder)) == {"ok": True, "outputDir": str(folder)}

    opened: list[object] = []
    monkeypatch.setattr(
        window_module.os, "startfile", lambda path: opened.append(path), raising=False
    )
    monkeypatch.setattr(
        window_module.subprocess, "run", lambda args, **kwargs: opened.append(args)
    )
    assert api.openOutputDir(str(folder)) == {"opened": True}
    assert len(opened) == 1, opened

    _select(api, source)
    assert api.getFilePreview(str(source))["dataUrl"].startswith("data:image/")

    job = api.convert(
        files=[{"path": str(source)}],
        targetFormat="jpg",
        options={"outputDir": str(folder)},
    )
    assert "jobId" in job, job

    deadline = time.monotonic() + 30
    progress: dict[str, Any] = {}
    while time.monotonic() < deadline:
        progress = api.getProgress(job["jobId"])
        if progress.get("status") in {"complete", "error"}:
            break
        time.sleep(0.05)
    assert progress.get("status") == "complete", progress

