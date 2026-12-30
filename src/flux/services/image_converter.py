from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path
from threading import Event
from typing import Callable

from PIL import Image, ImageOps, features

from flux.converter import BaseConverter, ConversionResult, UnsupportedFormatError, normalize_format, reserve_unique_output
from flux.services.documents import PDF_INPUT_FORMATS, pdf_available
from flux.services.ffmpeg import (
    INPUT_PROTOCOL_ARGS,
    NO_WINDOW_FLAGS,
    VIDEO_INPUT_FORMATS,
    locate_ffmpeg,
    run_ffmpeg,
    video_available,
)

def _avif_available() -> bool:
    """Whether this Pillow build can encode AVIF.

    Pillow has carried a libavif-backed AVIF plugin since 11.3, so a current
    build encodes it without any extra dependency (and, importantly, without
    growing the installer). Older or trimmed builds do not, and offering AVIF
    in the UI only to fail at save time would be worse than not offering it -
    so the format list itself is capability-driven and the frontend never shows
    a target this build cannot write.
    """
    try:
        return bool(features.check("avif"))
    except Exception:
        return False


def _heif_available() -> bool:
    """Whether pillow-heif is installed and its opener registered.

    Unlike AVIF, HEIF requires a second runtime dependency: Pillow has no
    native HEIF support, so pillow-heif registers an opener for .heic/.heif
    files at import time. A build without the dependency simply does not offer
    the format — the same capability-gate pattern as AVIF, so the UI never
    shows a target this build cannot write.

    Side effect: calling this registers the opener with Pillow (once), which
    is required for HEIF I/O anyway. The gate and the registration are the
    same operation because there is no way to check HEIF support without
    installing the plugin first.
    """
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        return True
    except Exception:
        return False


# The formats this converter can actually read and write. The frontend derives
# its whole input->target matrix from getSupportedFormats(), so these two tuples
# - not any frontend table - are the single source of truth for what Flux
# supports. Each Phase 1.1 format adds itself here when its encoder lands.
INPUT_FORMATS = ("jpg", "jpeg", "png", "webp", "ico", "gif") + (
    ("avif",) if _avif_available() else ()
) + (("heic", "heif") if _heif_available() else ())
OUTPUT_FORMATS = ("jpg", "png", "webp", "ico", "gif") + (
    ("avif",) if _avif_available() else ()
) + (("heic",) if _heif_available() else ())


# GIF marks transparency with a single fully-transparent palette index and has
# no partial alpha, so an edge has to be cut somewhere. Pixels at or below this
# alpha become that index; anything above is flattened opaque.
_GIF_TRANSPARENCY_THRESHOLD = 128

# A PDF page is rasterised at this scale - roughly 144 DPI, sharp enough to read
# and small enough that an A4 page is ~1190x1684. The pixel ceiling exists
# because a page's size is whatever the file says it is: at a fixed scale a
# poster-sized (or hostile) MediaBox would allocate gigabytes. Whichever is
# smaller wins, so ordinary pages keep the scale and absurd ones are clamped.
_PDF_RENDER_SCALE = 2
_PDF_RENDER_MAX_EDGE = 4000

# Ceilings on how much one PDF may ask this converter to render.
#
# The render scale above bounds a single page, not how many pages there are.
# The count comes straight from the file (len(document)) and every page is its
# own bitmap written to its own output file, so a sub-megabyte PDF of a few
# thousand empty pages makes Flux render and write for hours, with nothing
# stopping it but the user's Cancel. Both the count and the accumulated page
# pixels are bounded, for the same reason _ANIMATED_GIF_MAX_FRAMES/_PIXELS are:
# the count is what a tiny file inflates cheaply, the pixel total is what a
# few poster-sized pages inflate (each is clamped to _PDF_RENDER_MAX_EDGE, but
# clamped is still 16 Mpx).
#
# Over either ceiling this raises rather than truncating the document: a PDF
# quietly missing its last 50 pages is a worse answer than a failed file. The
# pages already written are discarded by convert()'s error path, so a rejected
# document leaves nothing behind.
_PDF_MAX_PAGES = 200
# 200 A4 pages rendered at _PDF_RENDER_SCALE come to ~400 Mpx, so this admits a
# full ordinary document and still caps the output at ~600 Mpx rather than the
# ~3.2 Gpx 200 maximum-size pages would otherwise be.
_PDF_MAX_TOTAL_PIXELS = 600_000_000


def _pdf_render_scale(page_size: tuple[float, float]) -> float:
    """The render scale for a page, capped so the bitmap cannot explode.

    A PDF's page size is arbitrary and comes from the file: a MediaBox measured
    in metres renders, at a fixed scale, to a bitmap of billions of pixels -
    which allocates until the conversion dies, and takes the app with it. The
    scale is bounded by the *longest edge in pixels* rather than fixed, so an
    ordinary A4 page still renders at 2 (about 144 DPI) and a poster-sized one
    is scaled down to the same ceiling.
    """
    width, height = page_size
    longest = max(float(width), float(height))
    if longest <= 0:
        raise RuntimeError("this PDF has a page with no area")
    return min(_PDF_RENDER_SCALE, _PDF_RENDER_MAX_EDGE / longest)


def _discard(paths: list[Path]) -> None:
    """Remove every path claimed for an input that failed or was cancelled."""
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


# Ceiling on the pixels one still may claim before it is decoded.
#
# Image.open() reads a header and nothing else; load() is where the width and
# height the file declares become an allocation. A few-kilobyte PNG can declare
# 60000x60000, and Pillow's Image.MAX_IMAGE_PIXELS (89 Mpx, a warning until
# 179 Mpx) is only a decompression-bomb alarm - high enough that a merely
# enormous image passes it and decodes anyway. So the size is checked from the
# header, before load(), against the same ~6000x6000 ceiling the preview bridge
# applies (window.py's _PREVIEW_MAX_PIXELS): well past any camera photo, and it
# bounds one still's decode at a few hundred MB instead of an unbounded one.
_IMAGE_MAX_PIXELS = 40_000_000

# Frames per second for a video -> GIF encode when the caller does not say.
# The report's palette chain uses fps=15: smooth enough to read as motion,
# slow enough that a clip does not explode into a multi-megabyte file.
_ANIMATED_GIF_FPS = 15

# The alpha -> transparency mask lookup for that threshold, built once at import.
#
# This is deliberately a list rather than a lambda. Pillow's point() is
# overloaded, and a type checker resolves a callable argument against the
# ImagePointTransform protocol overload - so the lambda's parameter is inferred
# as that protocol instead of int, and `value <= threshold` inside it becomes
# "Operator '<=' not supported for types 'ImagePointTransform' and
# 'Literal[128]'". The list selects the sequence overload instead, where the
# element type is plainly int.
_GIF_TRANSPARENT_MASK_LUT = [
    255 if value <= _GIF_TRANSPARENCY_THRESHOLD else 0 for value in range(256)
]

# Ceilings on what one animated source may ask this converter to hold in memory.
#
# _save_animated_gif keeps every frame as its own paletted copy until the single
# save() that writes them all, so the frame count and the frames' pixel count
# are both an allocation the *file* chooses: a few thousand frames at 1000x1000
# is roughly a gigabyte retained, which takes the app with it. Both numbers come
# from the input, so both are bounded - the same reasoning as the PDF page clamp
# (_PDF_RENDER_SCALE), which likewise bounds a size the file gets to claim.
#
# Where they differ is what happens at the ceiling. A render scale is a
# resolution choice, so clamping a poster-sized page still writes the whole
# page; truncating an animation would silently drop the part of the animation
# the user asked to convert. So hitting either ceiling fails that one file with
# an explicit error, which the batch reports by name like any other failure.
_ANIMATED_GIF_MAX_FRAMES = 200
# 200 frames of 1000x1000 is the largest shape this admits: 200 MB of retained
# paletted frames, and generous for anything a screen recorder or a chat app
# produces.
_ANIMATED_GIF_MAX_PIXELS = 200_000_000


class PillowImageConverter(BaseConverter):
    @property
    def kind(self) -> str:
        return "image"

    @property
    def supported_input_formats(self) -> list[str]:
        # Video suffixes are readable here too: ffmpeg decodes their first
        # frame (see _extract_video_frame) and the still then travels the
        # normal Pillow pipeline below, so every image option - quality,
        # dither, ICO sizes, transparency - applies to a frame pulled from a
        # video exactly as it does to a photo. Capability-gated, so a build
        # without ffmpeg never admits a video it could not open; the module
        # INPUT_FORMATS tuple stays image-only because it describes what
        # Pillow itself reads.
        #
        # PDF joins for the same reason and by the same construction: the
        # document converter cannot write `png` (one writer per format), so a
        # PDF's pages are rasterised here and each becomes an ordinary still.
        # Every image target then works on them, which is the whole point of
        # offering the conversion.
        formats = list(INPUT_FORMATS)
        if video_available():
            formats += list(VIDEO_INPUT_FORMATS)
        if pdf_available():
            formats += list(PDF_INPUT_FORMATS)
        return formats

    @property
    def supported_output_formats(self) -> list[str]:
        return list(OUTPUT_FORMATS)

    @property
    def also_video_outputs(self) -> tuple[str, ...]:
        """Outputs that belong in the format donut's video ring as well.

        GIF is written here for stills (Pillow) *and* for full clips via the
        palette chain in _encode_animated_gif - the second is a video
        conversion, so the donut lists GIF under both rings. Gated with the
        rest of the video surface: without a capable ffmpeg build there is
        no video -> GIF to advertise, and the video ring stays empty.
        """
        if video_available():
            return ("gif",)
        return ()

    def convert(
        self,
        input_paths: list[str],
        output_dir: str,
        target_format: str,
        options: dict,
        progress_cb: Callable[[float, float], None],
        cancel_event: Event,
    ) -> ConversionResult:
        target = normalize_format(target_format)
        if target not in self.supported_output_formats:
            raise UnsupportedFormatError(f"Unsupported output format: {target_format}")

        output_directory = Path(output_dir).expanduser()
        if not output_directory.is_dir():
            raise NotADirectoryError(f"Output directory does not exist: {output_directory}")

        conversion_options = options if isinstance(options, dict) else {}
        result = ConversionResult()
        total = len(input_paths)

        used_names: set[str] = set()

        for index, input_path in enumerate(input_paths, start=1):
            if cancel_event.is_set():
                result.errors.append("Conversion cancelled")
                break

            source = Path(input_path).expanduser()
            cancelled_mid_file = False
            # Every path this input has reserved or written. A failure or a
            # cancel has to remove all of them: a page that made it to disk
            # before page four failed would otherwise look like a finished
            # result for a conversion that reported an error.
            written: list[Path] = []
            try:
                if not source.is_file():
                    raise FileNotFoundError(f"Input file does not exist: {source}")

                input_format = normalize_format(source.suffix)
                if input_format not in self.supported_input_formats:
                    raise UnsupportedFormatError(
                        f"Unsupported input format: {input_format or 'unknown'}"
                    )

                if input_format in PDF_INPUT_FORMATS:
                    # The one conversion that writes several files for one
                    # input, so it reserves its own names - one per page.
                    cancelled_mid_file = self._convert_pdf_pages(
                        source,
                        output_directory,
                        target,
                        conversion_options,
                        used_names,
                        written,
                        progress_cb=lambda fraction: progress_cb(
                            index - 1 + fraction, total
                        ),
                        cancel_event=cancel_event,
                    )
                    if cancelled_mid_file:
                        _discard(written)
                        result.errors.append("Conversion cancelled")
                    else:
                        result.outputs.append(
                            (input_path, [str(path) for path in written])
                        )
                else:
                    # Claim the name atomically (see reserve_unique_output):
                    # exists() alone lets two concurrent jobs pick the same name
                    # and then overwrite each other's finished output.
                    output_path = reserve_unique_output(
                        output_directory, source.stem, target, used_names
                    )
                    written.append(output_path)

                    if target == "gif" and input_format in VIDEO_INPUT_FORMATS:
                        # A clip becomes a full animation, not a still frame:
                        # the palette chain writes every frame, so GIF is a
                        # genuine video conversion for video inputs (and stays
                        # Pillow's for every still input, below). Cancel behaves
                        # like the MP4 path - the partial is removed here.
                        was_cancelled = self._encode_animated_gif(
                            source,
                            output_path,
                            conversion_options,
                            progress_cb=lambda current, _: progress_cb(
                                index - 1 + current, total
                            ),
                            cancel_event=cancel_event,
                        )
                        if was_cancelled:
                            cancelled_mid_file = True
                            result.errors.append("Conversion cancelled")
                        else:
                            result.outputs.append(
                                (input_path, [str(output_path)])
                            )
                    else:
                        # Video inputs are decoded to a one-frame PNG first, so
                        # from here on this is an ordinary still conversion. The
                        # temp file is removed either way, including when the
                        # encode fails.
                        temp_frame: Path | None = None
                        decode_path = source
                        if input_format in VIDEO_INPUT_FORMATS:
                            temp_frame = self._extract_video_frame(source)
                        if temp_frame is not None:
                            decode_path = temp_frame

                        try:
                            with Image.open(decode_path) as image:
                                self._reject_oversized_still(image)
                                image.load()
                                if target == "gif" and self._is_animated(image):
                                    self._save_animated_gif(image, output_path, conversion_options)
                                else:
                                    # Non-GIF targets keep only the first frame.
                                    # Image.load() has already collapsed the
                                    # sequence, so an animated source becomes its
                                    # poster frame - the behaviour every still
                                    # target wants, and the one Pillow's save_all
                                    # would otherwise have to be asked for.
                                    self._save(
                                        ImageOps.exif_transpose(image),
                                        output_path,
                                        target,
                                        conversion_options,
                                    )
                        finally:
                            if temp_frame is not None:
                                try:
                                    temp_frame.unlink(missing_ok=True)
                                except OSError:
                                    pass

                        # Reported against the path the caller supplied, not the
                        # expanded one: the frontend matches outputs to rows by
                        # string equality on the path it sent, so echoing back an
                        # expanded "~/..." would match nothing and mark a successful
                        # file as failed.
                        result.outputs.append((input_path, [str(output_path)]))
            except Exception as exc:
                # The reservation is a 0-byte placeholder until _save writes
                # over it; a failure between claim and encode would leave
                # that empty file looking like an output, so it goes away
                # with the failure (the gif path unlinks its own partial).
                _discard(written)
                result.errors.append(f"{source.name}: {exc}")
            finally:
                progress_cb(index, total)

            if cancelled_mid_file:
                break

        return result

    @staticmethod
    def _extract_video_frame(source: Path) -> Path:
        """Decode a video's first frame to a temporary PNG. Caller deletes it.

        ffmpeg is the decoder and Pillow stays the encoder: handing _save a
        decoded frame keeps every option, palette and transparency rule in
        one place instead of writing a second image pipeline for video
        sources. -frames:v 1 stops as soon as one frame is out, so a huge
        input costs the same as a short one.

        The temp file is created up front so the name exists on every
        platform, then ffmpeg -y overwrites it; on any failure it is removed
        here so a failed conversion never leaves an empty file behind.

        The input is a local video as far as the extension check knows, but
        ffmpeg probes content to choose a demuxer, so the protocol whitelist
        goes ahead of -i (INPUT_PROTOCOL_ARGS) to keep a playlist hidden in the
        file from being fetched as URLs.
        """
        ffmpeg = locate_ffmpeg()
        if ffmpeg is None:
            raise UnsupportedFormatError(
                "Reading a frame from a video requires ffmpeg, which is not available."
            )

        handle = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        handle.close()
        frame_path = Path(handle.name)

        try:
            result = subprocess.run(
                [
                    str(ffmpeg),
                    "-hide_banner",
                    "-loglevel", "error",
                    "-y",
                    *INPUT_PROTOCOL_ARGS,
                    "-i", str(source),
                    "-frames:v", "1",
                    str(frame_path),
                ],
                capture_output=True,
                text=True,
                timeout=60,
                creationflags=NO_WINDOW_FLAGS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            frame_path.unlink(missing_ok=True)
            raise RuntimeError(f"ffmpeg could not read the video: {exc}") from exc

        if result.returncode != 0 or not frame_path.is_file() or frame_path.stat().st_size == 0:
            detail = [line.strip() for line in (result.stderr or "").splitlines() if line.strip()]
            frame_path.unlink(missing_ok=True)
            # The last log line is the diagnosis (ffmpeg reports the fatal
            # problem after the setup chatter); the exit code is the fallback.
            raise RuntimeError(detail[-1] if detail else f"ffmpeg exited with code {result.returncode}")

        return frame_path

    @staticmethod
    def _reject_oversized_still(image: Image.Image) -> None:
        """Refuse a still whose header claims more pixels than we will decode.

        Called on an opened-but-unloaded image: Image.open() has parsed only
        the header, so the size here is what the file claims and the load()
        that follows is what allocates it. Checking first means the pixels that
        trip the ceiling are never allocated (see _IMAGE_MAX_PIXELS).
        """
        width, height = image.size
        pixels = width * height
        if pixels > _IMAGE_MAX_PIXELS:
            raise RuntimeError(
                f"this image is {width}x{height} ({pixels} pixels); a "
                f"conversion decodes at most {_IMAGE_MAX_PIXELS} pixels"
            )

    def _convert_pdf_pages(
        self,
        source: Path,
        output_directory: Path,
        target: str,
        options: dict,
        used_names: set[str],
        written: list[Path],
        progress_cb: Callable[[float], None],
        cancel_event: Event,
    ) -> bool:
        """Render every page of a PDF to its own still. True if cancelled.

        PDFium is the rasteriser and Pillow stays the encoder, exactly as with a
        video frame: each page arrives as a bitmap and every image option -
        quality, transparency, ICO sizes - then applies to it unchanged. Pages
        are rendered and encoded one at a time, so a long document never holds
        more than one page's pixels; every path claimed goes into ``written``
        as it is claimed, so a failure on a later page can take the earlier
        pages back.

        A one-page PDF keeps the plain ``name.png`` every other input gets; a
        multi-page one numbers its files ``name-page-N.png``, which is what
        makes the set deterministic and its order readable.

        Both the page count and the accumulated page pixels are bounded (see
        _PDF_MAX_PAGES / _PDF_MAX_TOTAL_PIXELS): the document decides both
        numbers, so an input claiming thousands of pages is an allocation and a
        pile of output files the file itself chose. Over either ceiling this
        raises, as _save_animated_gif does for frames - the caller's error path
        discards the pages already written.
        """
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(str(source))
        try:
            page_count = len(document)
            if page_count == 0:
                raise RuntimeError("this PDF has no pages")
            if page_count > _PDF_MAX_PAGES:
                raise RuntimeError(
                    f"this PDF has {page_count} pages; a conversion renders at "
                    f"most {_PDF_MAX_PAGES}"
                )
            rendered_pixels = 0
            for number in range(1, page_count + 1):
                if cancel_event.is_set():
                    return True
                page = document[number - 1]
                try:
                    width, height = page.get_size()
                    scale = _pdf_render_scale((width, height))
                    # Counted before the page is rendered, so a document that
                    # would trip the budget fails on its over-budget page
                    # rather than after allocating it. The count is the
                    # bitmap's own dimensions - the page scaled exactly as the
                    # render below is about to scale it.
                    rendered_pixels += math.ceil(width * scale) * math.ceil(
                        height * scale
                    )
                    if rendered_pixels > _PDF_MAX_TOTAL_PIXELS:
                        raise RuntimeError(
                            "this PDF's pages add up to more pixels than a "
                            f"conversion renders ({_PDF_MAX_TOTAL_PIXELS})"
                        )
                    bitmap = page.render(scale=scale)
                    try:
                        # A page has no EXIF; transposing keeps the one still
                        # pipeline for both branches of the converter.
                        still = ImageOps.exif_transpose(bitmap.to_pil())
                        stem = (
                            source.stem
                            if page_count == 1
                            else f"{source.stem}-page-{number}"
                        )
                        output_path = reserve_unique_output(
                            output_directory, stem, target, used_names
                        )
                        written.append(output_path)
                        self._save(still, output_path, target, options)
                    finally:
                        bitmap.close()
                finally:
                    page.close()
                progress_cb(number / page_count)
            return False
        finally:
            document.close()

    @staticmethod
    def _encode_animated_gif(
        source: Path,
        output_path: Path,
        options: dict,
        progress_cb: Callable[[float, float], None],
        cancel_event: Event,
    ) -> bool:
        """Encode a video's frames into an animated GIF. True if cancelled.

        The palette chain from the report (research table, GIF row): fps and
        a lanczos scale, then split into palettegen (stats_mode=diff) and
        paletteuse, whose dither honours the UI's dither option just like
        Pillow's still-GIF path does (sierra2_4a on, none off). A plain
        transcode quantises each frame independently and the result flickers
        between frames; the two-pass palette is the difference between "a
        gif" and "the gif". -loop 0 keeps the output looping forever, which
        is what every gif consumer expects and what Pillow writes for
        animated sources too.

        Runs through run_ffmpeg like every other encode, so Cancel behaves
        identically here - "q" finalises, 255 still reads as cancelled, and
        the bar moves from out_time ticks against the Duration on stderr.
        The caller's contract for this path: a cancelled encode has already
        removed its partial output by the time this returns.

        The input is whitelisted to the local filesystem ahead of -i
        (INPUT_PROTOCOL_ARGS) for the same reason as the frame extraction
        above: the demuxer is chosen by content, not by the extension.
        """
        ffmpeg = locate_ffmpeg()
        if ffmpeg is None:
            raise UnsupportedFormatError(
                "Writing a GIF from a video requires ffmpeg, which is not available."
            )

        fps = _ANIMATED_GIF_FPS
        try:
            if options.get("fps") is not None:
                fps = max(1, min(60, int(options["fps"])))
        except (TypeError, ValueError):
            fps = _ANIMATED_GIF_FPS

        # The report writes this as scale=…:-1 - a chosen width, not a
        # literal - and 480 is the conventional GIF ceiling: wide enough to
        # read, narrow enough that a 1080p clip cannot produce a file nobody
        # can send. min() never upscales; the comma is escaped because the
        # filter argument parser would otherwise split it into a second
        # filter. The palette half is the report's two-pass chain: a plain
        # transcode quantises each frame independently and flickers.
        # The dither checkbox means the same thing here as on Pillow's
        # palette path - _dither_option holds the one on/off rule (bool or
        # name) both encoders read - with ffmpeg spelling it sierra2_4a
        # (the report's default) or none.
        dither = (
            "sierra2_4a"
            if PillowImageConverter._dither_option(options) is not Image.Dither.NONE
            else "none"
        )
        filter_chain = (
            f"fps={fps},scale=w=min(iw\\,480):h=-1:flags=lanczos,"
            "split[a][b];[a]palettegen=stats_mode=diff[p];"
            f"[b][p]paletteuse=dither={dither}"
        )
        cmd = [
            str(ffmpeg),
            "-hide_banner",
            "-nostats",
            "-loglevel", "info",
            "-stats_period", "0.25",
            "-progress", "pipe:1",
            "-y",
            *INPUT_PROTOCOL_ARGS,
            "-i", str(source),
            "-vf", filter_chain,
            "-loop", "0",
            str(output_path),
        ]

        ok, error_message = run_ffmpeg(
            cmd,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            expected_output=output_path,
        )

        if cancel_event.is_set():
            try:
                output_path.unlink(missing_ok=True)
            except OSError:
                pass
            return True
        if not ok:
            # ffmpeg leaves a partial file behind on a failed encode; a
            # failed conversion must not ship a broken gif that looks done.
            try:
                output_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError(error_message or "ffmpeg failed")
        return False

    @staticmethod
    def _save(image: Image.Image, output_path: Path, target_format: str, options: dict) -> None:
        save_options: dict = {}

        if target_format == "jpg":
            image = PillowImageConverter._flatten_transparency(image)
            save_options.update(
                {
                    "format": "JPEG",
                    "quality": PillowImageConverter._integer_option(options, "quality", 90, 1, 100),
                    "optimize": bool(options.get("optimize", False)),
                }
            )
            if "subsampling" in options:
                save_options["subsampling"] = PillowImageConverter._integer_option(
                    options, "subsampling", 2, 0, 4
                )
        elif target_format == "png":
            image = PillowImageConverter._rgb_or_rgba(image)
            save_options.update(
                {
                    "format": "PNG",
                    "optimize": bool(options.get("optimize", True)),
                }
            )
        elif target_format == "webp":
            image = PillowImageConverter._rgb_or_rgba(image)
            save_options.update(
                {
                    "format": "WEBP",
                    "quality": PillowImageConverter._integer_option(options, "quality", 90, 0, 100),
                    "method": PillowImageConverter._integer_option(options, "method", 4, 0, 6),
                }
            )
        elif target_format == "ico":
            image = PillowImageConverter._square_icon_canvas(image)
            save_options.update(
                {
                    "format": "ICO",
                    "sizes": PillowImageConverter._ico_sizes(image, options),
                }
            )
        elif target_format == "gif":
            image = PillowImageConverter._gif_palette_image(image, options)
            save_options.update(
                {
                    "format": "GIF",
                    "optimize": bool(options.get("optimize", True)),
                }
            )
        elif target_format == "avif":
            image = PillowImageConverter._rgb_or_rgba(image)
            save_options.update(
                {
                    "format": "AVIF",
                    # AVIF is far denser than JPEG/WebP at the same visual
                    # quality, so it carries its own default rather than
                    # inheriting the 90 the other lossy formats use - at 90 the
                    # files are visibly larger for no perceptible gain.
                    "quality": PillowImageConverter._integer_option(options, "quality", 80, 0, 100),
                    # 6 is Pillow's default; 0 is the slowest and best, which
                    # would stall a batch on large photos.
                    "speed": PillowImageConverter._integer_option(options, "speed", 6, 0, 10),
                }
            )
            # Pillow's AVIF writer reads icc_profile and xmp straight off
            # image.info, which is how a wide-gamut or HDR-tagged source keeps
            # its colour profile instead of being silently reinterpreted as
            # sRGB. There is nothing to pass here - carrying image.info through
            # the conversion is the whole mechanism.
        elif target_format == "heic":
            image = PillowImageConverter._rgb_or_rgba(image)
            save_options.update(
                {
                    # pillow-heif registers the format ID "HEIF"; the target
                    # name is "heic" (the extension iPhone users expect), but
                    # the encoder is selected by format ID, not by extension.
                    "format": "HEIF",
                    # 90 matches the JPEG/WebP default - HEIF's lossy coding is
                    # H.265/HEVC-based and roughly comparable to JPEG at the
                    # same quality level, unlike AVIF which is denser.
                    "quality": PillowImageConverter._integer_option(options, "quality", 90, 1, 100),
                }
            )
            # pillow-heif's save() also honours image.info["icc_profile"] the
            # same way Pillow's native writers do, so colour-profile carry-
            # through needs nothing extra here either.
        else:
            # An explicit reject, so a format added to OUTPUT_FORMATS without an
            # encoder fails loudly instead of silently writing the previous
            # branch's bytes under the new extension (a PNG named .avif).
            raise UnsupportedFormatError(f"No encoder for output format: {target_format}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(output_path, **save_options)

    @staticmethod
    def _flatten_transparency(image: Image.Image) -> Image.Image:
        if image.mode == "RGB":
            return image

        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background

    @staticmethod
    def _rgb_or_rgba(image: Image.Image) -> Image.Image:
        if image.mode in {"RGB", "RGBA"}:
            return image
        if "transparency" in image.info or image.mode in {"LA", "PA"}:
            return image.convert("RGBA")
        return image.convert("RGB")

    # Timing used for frames whose source carries no duration metadata. A 0ms
    # frame never advances, so an animation of these would render as a single
    # still image; 100ms is the 10fps GIF default.
    _DEFAULT_FRAME_DURATION_MS = 100

    # "Do not dispose" - the frame is left on screen and the next one is drawn
    # over it. Every frame written here is fully composited by Pillow's seek(),
    # so nothing needs the canvas cleared between frames and this avoids the
    # flicker that disposing to background would introduce.
    _DEFAULT_FRAME_DISPOSAL = 1

    @staticmethod
    def _is_animated(image: Image.Image) -> bool:
        """Whether the source carries more than one frame."""
        if getattr(image, "is_animated", False):
            return True
        try:
            return int(getattr(image, "n_frames", 1)) > 1
        except (TypeError, ValueError, EOFError):
            return False

    @staticmethod
    def _frame_duration_ms(image: Image.Image) -> int:
        """A frame's display time, from whichever key the source plugin sets."""
        for key in ("duration", "frame_duration"):
            try:
                value = int(image.info.get(key, 0))
            except (TypeError, ValueError):
                continue
            if value > 0:
                return value
        return PillowImageConverter._DEFAULT_FRAME_DURATION_MS

    @staticmethod
    def _frame_disposal(image: Image.Image) -> int:
        """A frame's disposal method, clamped to the four values GIF defines."""
        try:
            value = int(getattr(image, "disposal_method", 0))
        except (TypeError, ValueError):
            return PillowImageConverter._DEFAULT_FRAME_DISPOSAL
        return value if 0 <= value <= 3 else PillowImageConverter._DEFAULT_FRAME_DISPOSAL

    @staticmethod
    def _loop_count(image: Image.Image) -> int:
        """How many times the animation repeats; 0 means forever, the GIF default."""
        try:
            value = int(image.info.get("loop", 0))
        except (TypeError, ValueError):
            return 0
        return value if value >= 0 else 0

    @classmethod
    def _save_animated_gif(
        cls, image: Image.Image, output_path: Path, options: dict
    ) -> None:
        """Write every frame of an animated source as an animated GIF.

        Each frame is seeked to and re-quantized through the same palette path
        as the static encoder, so dithering and transparency behave identically
        however many frames there are. Pillow's seek() composites each frame
        against the ones before it, so what is written here is full frames
        rather than the source's delta rectangles.

        Frame durations and disposal methods are carried across per frame -
        Pillow accepts both as lists - because losing them is what makes a
        converted animation stutter or freeze.

        Both the frame count and the accumulated pixel count are bounded
        (see _ANIMATED_GIF_MAX_FRAMES / _ANIMATED_GIF_MAX_PIXELS): every frame
        is retained until the one save() below, so an input that claims enough
        frames or enough pixels is an allocation the file chose. Over either
        ceiling this raises rather than truncating - a gif quietly missing half
        its frames is a worse answer than a failed file.
        """
        total = int(getattr(image, "n_frames", 1) or 1)
        if total > _ANIMATED_GIF_MAX_FRAMES:
            raise RuntimeError(
                f"this animation has {total} frames; a GIF conversion holds at "
                f"most {_ANIMATED_GIF_MAX_FRAMES}"
            )

        frames: list[Image.Image] = []
        durations: list[int] = []
        disposals: list[int] = []
        pixels = 0

        for index in range(total):
            image.seek(index)
            # Counted before the frame is quantized, so a huge source fails
            # before its pixels are allocated rather than after.
            pixels += image.width * image.height
            if pixels > _ANIMATED_GIF_MAX_PIXELS:
                raise RuntimeError(
                    "this animation's frames add up to more pixels than a GIF "
                    f"conversion holds ({_ANIMATED_GIF_MAX_PIXELS})"
                )
            durations.append(cls._frame_duration_ms(image))
            disposals.append(cls._frame_disposal(image))
            frames.append(cls._gif_palette_image(ImageOps.exif_transpose(image), options))

        output_path.parent.mkdir(parents=True, exist_ok=True)
        frames[0].save(
            output_path,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            disposal=disposals,
            loop=cls._loop_count(image),
            optimize=bool(options.get("optimize", True)),
        )

    # GIF marks transparency with a single fully-transparent palette index and has
    # no partial alpha, so an edge has to be cut somewhere. The threshold itself
    # and the lookup derived from it are module-level constants above.
    # One of the 256 palette entries is reserved for transparency, leaving 255
    # for actual colour.
    _GIF_COLORS = 255

    # Palette entry reserved for the transparent pixels.
    _GIF_TRANSPARENT_INDEX = 255

    @staticmethod
    def _dither_option(options: dict) -> Image.Dither:
        """The dithering method requested for palette reduction.

        Accepts a bool or a name, because it arrives from the bridge as JSON
        and from the UI as a checkbox.
        """
        raw = options.get("dither", True)
        if isinstance(raw, str):
            normalized = raw.strip().lower()
            if normalized in {"none", "off", "false", "0"}:
                return Image.Dither.NONE
            return Image.Dither.FLOYDSTEINBERG
        return Image.Dither.NONE if not raw else Image.Dither.FLOYDSTEINBERG

    @classmethod
    def _gif_palette_image(cls, image: Image.Image, options: dict) -> Image.Image:
        """Reduce an image to a palette image carrying a transparent index.

        Two Pillow details make this less obvious than it looks:

        * Pillow's own GIF writer calls ``convert("P", palette=ADAPTIVE)``
          with no dither argument, so the dithering control this format is
          supposed to expose would be unreachable through the default path.
        * ``Image.quantize(colors=..., dither=...)`` *silently ignores*
          ``dither`` unless a reference ``palette`` is supplied - without one it
          calls ``self.im.quantize(colors, method, kmeans)`` and drops the
          argument. Passing it twice changes nothing; the dither only applies
          on the second pass, against the palette the first pass built.

        So the palette is built first and, when dithering is on, the image is
        requantized against that fixed palette - which is also the only case
        where dithering is meaningful at all.

        The result reserves one palette entry for transparency: the colour pass
        is limited to 255 colours, and the alpha mask is pasted in afterwards as
        a hard index, because GIF cannot represent partial alpha.
        """
        rgba = image.convert("RGBA")
        alpha = rgba.getchannel("A")
        transparent_mask = alpha.point(_GIF_TRANSPARENT_MASK_LUT, mode="1")

        # Composite onto white before quantizing so the transparent regions
        # pick up sensible neighbouring colours instead of black, which would
        # fringe the artwork if a viewer ignored the transparency index.
        flattened = Image.new("RGB", rgba.size, (255, 255, 255))
        flattened.paste(rgba, mask=alpha)

        paletted = flattened.quantize(
            colors=cls._GIF_COLORS, method=Image.Quantize.MEDIANCUT
        )
        dither = cls._dither_option(options)
        if dither is not Image.Dither.NONE:
            paletted = flattened.quantize(palette=paletted, dither=dither)

        paletted.info["transparency"] = cls._GIF_TRANSPARENT_INDEX
        paletted.paste(cls._GIF_TRANSPARENT_INDEX, mask=transparent_mask)
        return paletted

    # Icon sizes generated for ICO output. These are the sizes Windows asks for
    # across the shell, taskbar, Alt-Tab and Explorer thumbnail paths, so a
    # single file satisfies every consumer instead of the user re-exporting per
    # size.
    _ICO_DEFAULT_SIZES = (16, 32, 48, 256)

    @staticmethod
    def _square_icon_canvas(image: Image.Image) -> Image.Image:
        """Centre the image on a transparent square canvas.

        Pillow's ICO writer builds each frame with Image.thumbnail(), which
        preserves aspect ratio - handing it a 300x200 photo yields 256x170
        frames, and Windows renders non-square icon frames stretched or
        letterboxed depending on the shell. Icons are square by convention, so
        the padding is applied here, before Pillow's resize.

        The canvas is always RGBA even for an opaque source, so a non-square
        image is padded with real transparency rather than black.
        """
        rgba = image.convert("RGBA")
        side = max(rgba.size)
        if rgba.size == (side, side):
            return rgba

        canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        canvas.paste(rgba, ((side - rgba.width) // 2, (side - rgba.height) // 2))
        return canvas

    @classmethod
    def _ico_sizes(cls, image: Image.Image, options: dict) -> list[tuple[int, int]]:
        """The square sizes to embed, clamped to what the source can supply.

        Pillow silently skips any requested size larger than the source
        (IcoImagePlugin._save: "if size[0] > width ... continue"). A source
        smaller than every default size - a 10x10 favicon - would therefore
        skip all of them and write an ICO header declaring zero images, i.e. a
        corrupt file that Windows shows as a blank icon. Filtering here, and
        keeping the largest requested size when none fit, keeps the output
        always valid. Upscaling a small source to 256x256 would invent detail
        rather than preserve it, so it is not done.
        """
        # Annotated because the default is a fixed 4-tuple while the parsed
        # override is a variable-length one.
        requested: tuple[int, ...] = cls._ICO_DEFAULT_SIZES

        raw = options.get("icoSizes", options.get("ico_sizes"))
        if isinstance(raw, (list, tuple)) and raw:
            parsed: list[int] = []
            for item in raw:
                try:
                    value = int(item)
                except (TypeError, ValueError):
                    continue
                if 1 <= value <= 256:
                    parsed.append(value)
            if parsed:
                requested = tuple(sorted(set(parsed)))

        side = min(image.size)
        usable = [size for size in requested if size <= side]
        if not usable:
            # Nothing requested fits - a 10x10 favicon is smaller than every
            # standard icon size. Emitting the source's own size keeps the file
            # valid; emitting the smallest *requested* size would be skipped by
            # Pillow above and produce the same zero-image header.
            usable = [side]

        return [(size, size) for size in usable]

    @staticmethod
    def _integer_option(options: dict, key: str, default: int, minimum: int, maximum: int) -> int:
        try:
            value = int(options.get(key, default))
        except (TypeError, ValueError):
            return default
        return max(minimum, min(maximum, value))