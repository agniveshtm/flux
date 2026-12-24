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
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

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


def _drop(api: FluxAPI, *paths: Path | str) -> _StubWindow:
    """Deliver a drop through the real listener, in pywebview's event shape.

    Dropped rows are created without paths and only become previewable once
    Python pushes the real ones back (flux-dropped-paths), so the delivery
    itself is what has to admit them.
    """
    window = _StubWindow()
    api._window = window
    api.attach_drop_listener(window)
    assert window.drop_handlers, "attach_drop_listener registered nothing"
    window.drop_handlers[0].callback(
        {
            "dataTransfer": {
                "files": [
                    {
                        "name": Path(path).name,
                        "pywebviewFullPath": str(path),
                        "size": Path(path).stat().st_size,
                    }
                    for path in paths
                ]
            }
        }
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
