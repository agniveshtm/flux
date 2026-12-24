"""FFmpegVideoConverter: video conversion to MP4, WebM, MKV, MOV and AVI.

Implements BaseConverter against the bundled ffmpeg sidecar binary. The
ffmpeg process is invoked over argv + pipes (subprocess), never linked -
which is what keeps the LGPL/GPL from reaching Flux's own code (see
research/phase2-video-mobile/REPORT.md 1.2.1: pipes and argv are
communication between two separate programs, not linking).

The researched process behaviours - progress parsing, continuous stdout
drain, the three-rung cancel chain, duration from stderr instead of
ffprobe - live once in flux.services.ffmpeg.run_ffmpeg, shared with the
image converter's video-to-GIF encode and the audio converter. This module
owns what is container- and codec-specific: the CRF windows, the per-encoder
command lines, the audio pairing and the muxer flags.

Codecs are a property of the stream, not of the file: a container survives
the codec inside it, so AV1 and HEVC (Phase 2.3/2.4) are a choice *within*
MP4/MKV/MOV/WebM rather than new targets. available_video_codecs answers
which of them this build can write, and the options bar offers exactly that
list - the same capability gate as the format matrix, one level down.

Inputs cover the video containers plus GIF, which the video converter reads
as an animation source (GIF -> MP4) - GIF is written as an image format by
the image converter, and read as a video by this one. Outputs are
capability-gated per container (see flux.services.ffmpeg).
"""

from __future__ import annotations

from threading import Event
from typing import Callable

from flux.converter import (
    BaseConverter,
    ConversionResult,
    UnsupportedFormatError,
    clamp_quality,
    convert_files,
    normalize_format,
)
from flux.services.ffmpeg import (
    INPUT_PROTOCOL_ARGS,
    VIDEO_INPUT_FORMATS,
    VIDEO_OUTPUT_FORMATS,
    available_video_codecs,
    locate_ffmpeg,
    run_ffmpeg,
    video_available,
    video_codec_for,
    video_encoder_for,
    video_output_available,
)

# Every video output, in the researched matrix's order. The frontend never
# keeps this list: the registry derives the matrix and rings from the
# converter that writes each format.
OUTPUT_FORMATS = VIDEO_OUTPUT_FORMATS


def x264_crf(quality: int | None) -> int:
    """Slider value -> libx264 CRF on the sane 18-28 window (default 23).

    Lower CRF is better quality: 100 -> 18 (near lossless), 0 -> 28, and
    the untouched default lands on x264's own default of 23.
    """
    if quality is None:
        return 23
    return 28 - (clamp_quality(quality) * 10) // 100


def vp9_crf(quality: int | None) -> int:
    """Slider value -> libvpx-vp9 CRF (0-63 scale, sane window 10-40).

    Not x264's scale - the two are not interchangeable - and the default
    (None) is libvpx's own recommended 32 with -b:v 0 for quality mode.
    """
    if quality is None:
        return 32
    return 40 - (clamp_quality(quality) * 30) // 100


def av1_crf(quality: int | None) -> int:
    """Slider value -> AV1 CRF, on the researched 30-50 window of 0-63.

    AV1 shares VP9's 0-63 CRF scale but not its window: the report's
    recommended AV1 range is 30-50, so the whole slider maps inside it. The
    untouched default sits at the slider's own neutral point (40), which keeps
    "Default" and "user parked the slider in the middle" the same file.
    """
    if quality is None:
        return 40
    return 50 - (clamp_quality(quality) * 20) // 100


def hevc_crf(quality: int | None) -> int:
    """Slider value -> x265 CRF, on the researched 18-30 window of 0-51.

    Same neutral-point rule as av1_crf: unset means 24, the slider's middle,
    rather than x265's own default of 28 - one number per position, so the
    label and the file always agree.
    """
    if quality is None:
        return 24
    return 30 - (clamp_quality(quality) * 12) // 100


def video_encode_args(encoder: str, quality: int | None) -> list[str]:
    """The video-side command line for one encoder.

    One table keyed on encoder name is the whole per-codec divergence: CRF
    ranges and windows differ (x264/x265 0-51, VP9/AV1 0-63), VP9 and libaom
    need -b:v 0 to mean "CRF mode", the two AV1 encoders spell their speed
    tier differently ("preset" upwards vs "cpu-used" downwards), and only
    x265 writes a stderr banner that has to be silenced. Everything else about
    the output - pixel format, faststart, the HEVC tag - is container-level
    and lives in container_args / _encode_one.
    """
    if encoder == "libx264":
        return [
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", str(x264_crf(quality)),
            "-pix_fmt", "yuv420p",
        ]
    if encoder == "libvpx-vp9":
        return [
            "-c:v", "libvpx-vp9",
            "-crf", str(vp9_crf(quality)),
            "-b:v", "0",
            "-row-mt", "1",
            "-deadline", "good",
            # Speed tier, fixed rather than slider-driven: the slider means
            # quality, and letting it also change encode speed would make the
            # same number mean two things. 4 is the mid-fast point of 0-5.
            "-cpu-used", "4",
            "-pix_fmt", "yuv420p",
        ]
    if encoder == "libsvtav1":
        return [
            "-c:v", "libsvtav1",
            "-crf", str(av1_crf(quality)),
            # SVT-AV1's speed tier runs the other way (0 slowest, ~13
            # fastest) and needs no -b:v 0 - its CRF is constant-quality
            # already. 8 is the fast end of still-useful.
            "-preset", "8",
            "-pix_fmt", "yuv420p",
        ]
    if encoder == "libaom-av1":
        return [
            "-c:v", "libaom-av1",
            "-crf", str(av1_crf(quality)),
            "-b:v", "0",
            "-row-mt", "1",
            # libaom clamps good-quality speeds at 6 (7 and 8 belong to its
            # realtime usage), and speed 0 is unusable here - minutes for a
            # few seconds of 360p, measured. 6 is the fastest honest setting.
            "-cpu-used", "6",
            "-pix_fmt", "yuv420p",
        ]
    if encoder == "libx265":
        return [
            "-c:v", "libx265",
            "-preset", "medium",
            "-crf", str(hevc_crf(quality)),
            # x265 prints a multi-line banner and per-frame stats to stderr.
            # The shared engine parses the Duration from that stream and
            # picks an error line out of it, so keeping the log at the same
            # size x264's is keeps both jobs working.
            "-x265-params", "log-level=error",
            "-pix_fmt", "yuv420p",
        ]
    raise UnsupportedFormatError(f"No video encode arguments for encoder: {encoder}")


def video_audio_args(target_format: str) -> list[str]:
    """The audio half of one container's command line.

    WebM and MKV pair with Opus (the royalty-free pairing the research
    report recommends); every other container keeps AAC, which is the
    universally decodable pairing MP4 already used. This is the same table
    capability gating reads (VIDEO_AUDIO_ENCODERS), so the codec that is
    checked for is the codec that is written.
    """
    if target_format in ("webm", "mkv"):
        return ["-c:a", "libopus", "-b:a", "128k"]
    return ["-c:a", "aac", "-b:a", "128k"]


# Bytes reserved at the head of each AVI stream for its OpenDML superindex.
# The research table said "16M", but that is a per-stream JUNK chunk before
# the stream headers: on ffmpeg 9.0.2 a 16 MiB reserve pushes the second
# stream's `strl` past the demuxer's header window, so the audio stream
# silently vanishes and `-v error` reports "tag JUNK has size ...". The
# superindex itself is ~16 bytes per GiB of file, so 64 KiB covers a 4 TiB
# AVI with room to spare and stays well inside the parser's limit.
AVI_INDEX_RESERVE_BYTES = 65536


def container_args(target_format: str, codec: str | None = None) -> list[str]:
    """Muxer flags for one container (and the codec riding in it), or [].

    MP4 gets +faststart so playback can begin before the whole file
    downloads. MOV is otherwise the same command but deliberately without
    it; AVI gets a modest reserve_index_space so a long file can still seek
    reliably (see AVI_INDEX_RESERVE_BYTES for why it is not the research
    table's 16M); MKV and WebM need nothing beyond the codec choice.

    HEVC in MP4/MOV is the one codec-specific flag: ffmpeg's default sample
    entry for it is ``hev1``, which QuickTime and Apple's players refuse to
    recognise as playable, while ``hvc1`` is the tag they require. Matroska
    and WebM have no such notion, so the tag stays with the two ISO-BMFF
    containers.
    """
    args: list[str] = []
    if target_format == "mp4":
        args += ["-movflags", "+faststart"]
    elif target_format == "avi":
        args += ["-reserve_index_space", str(AVI_INDEX_RESERVE_BYTES)]
    if codec == "hevc" and target_format in ("mp4", "mov"):
        args += ["-tag:v", "hvc1"]
    return args


class FFmpegVideoConverter(BaseConverter):
    @property
    def kind(self) -> str:
        return "video"

    @property
    def supported_input_formats(self) -> list[str]:
        # Capability-gated: with no capable ffmpeg build this returns an
        # empty list, the registry maps no formats to this converter, and
        # the UI never offers video conversion - the same pattern as the
        # AVIF/HEIF gates in image_converter, so a source checkout without
        # vendor/ffmpeg.exe runs exactly as it did before video.
        #
        # GIF joins the containers because ffmpeg reads it as an animation
        # and this converter writes a real video from it - while the image
        # converter keeps reading GIF through Pillow for every still target.
        if not self.supported_output_formats:
            return []
        return [*VIDEO_INPUT_FORMATS, "gif"]

    @property
    def supported_output_formats(self) -> list[str]:
        """The containers this build can actually write.

        Gating is per output rather than all-or-nothing: a build with VP9
        but no libx264 still writes WebM, and a build missing libopus simply
        does not offer WebM/MKV. With no video encoder at all the list is
        empty and the converter registers nothing.
        """
        if not video_available():
            return []
        return [fmt for fmt in OUTPUT_FORMATS if video_output_available(fmt)]

    @property
    def supported_output_codecs(self) -> dict[str, list[str]]:
        """Which codecs this build can write into each container it offers.

        A container is offered when *any* of its codecs is available, so this
        answers the narrower question inside it: MP4 is offered on a build
        with only libx264, and lists only h264. The keys are a subset of
        supported_output_formats for exactly that reason - a target that is
        not offered can never show a codec picker.
        """
        codecs: dict[str, list[str]] = {}
        for target in self.supported_output_formats:
            available = available_video_codecs(target)
            if available:
                codecs[target] = available
        return codecs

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

        conversion_options = options if isinstance(options, dict) else {}
        # Anything that is not a non-empty string means "the container's
        # default codec", which is what an untouched codec picker and every
        # caller that predates codecs send.
        requested = conversion_options.get("codec")
        requested = requested.strip().lower() if isinstance(requested, str) else None
        requested = requested or None

        # Resolve the codec *before* the encoder: it is what selects the
        # encoder and what the container's sample-entry tag depends on, so a
        # build whose only MP4 encoder is libx265 has to know it is writing
        # HEVC even though nobody asked for a codec by name.
        codec = video_codec_for(target, requested)
        encoder = video_encoder_for(target, codec) if codec is not None else None
        ffmpeg = locate_ffmpeg()
        if codec is None or encoder is None or ffmpeg is None:
            # Two different failures with two different fixes: no usable
            # binary (or no encoder at all), versus a codec this build or this
            # container does not carry. Falling back to the default codec on
            # the second would hand back an H.264 file to someone who asked
            # for HEVC.
            if requested is not None and codec is None:
                return ConversionResult(
                    errors=[
                        f"{requested.upper()} is not available for {target} in this build."
                    ]
                )
            return ConversionResult(
                errors=["Video conversion is unavailable: no capable ffmpeg build was found."]
            )

        def encode_one(
            source: Path,
            output_path: Path,
            completed_before: int,
            total: float,
        ) -> tuple[bool, str | None]:
            return self._encode_one(
                ffmpeg=ffmpeg,
                encoder=encoder,
                codec=codec,
                target_format=target,
                source=source,
                output_path=output_path,
                options=conversion_options,
                progress_cb=progress_cb,
                completed_before=completed_before,
                total=total,
                cancel_event=cancel_event,
            )

        return convert_files(
            input_paths=input_paths,
            output_dir=output_dir,
            target_format=target,
            allowed_input_formats=self.supported_input_formats,
            encode_one=encode_one,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

    def _encode_one(
        self,
        ffmpeg: Path,
        encoder: str,
        codec: str | None,
        target_format: str,
        source: Path,
        output_path: Path,
        options: dict,
        progress_cb: Callable[[float, float], None],
        completed_before: int,
        total: float,
        cancel_event: Event,
    ) -> tuple[bool, str | None]:
        """Run one ffmpeg encode. Returns (success, error_message).

        Command shape (verified against the report's per-phase table):
        -progress pipe:1 puts machine-readable key=value lines on stdout;
        -nostats silences the human-readable stats line so stderr stays a
        small parseable log (where -loglevel info yields the Duration);
        -stats_period 0.25 doubles the tick rate for a smoother bar; -y
        overwrites the 0-byte placeholder reserve_unique_output claimed (the
        claim, not -y, is the race guard).

        Progress, the stdout drain and the three-rung cancel chain are the
        shared engine's job (flux.services.ffmpeg.run_ffmpeg). Everything
        container- and codec-specific is one of the three tables: the
        encoder's own CRF scale, the container's audio pairing, and its muxer
        flags (plus the HEVC sample-entry tag).

        The input carries the protocol whitelist ahead of -i
        (INPUT_PROTOCOL_ARGS): the extension check admits the file, but ffmpeg
        chooses the demuxer by probing content, so an HLS playlist named
        clip.mp4 would otherwise make the encode fetch its segment URLs.
        """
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
            *video_encode_args(encoder, options.get("quality")),
            *video_audio_args(target_format),
            *container_args(target_format, codec),
            str(output_path),
        ]

        return run_ffmpeg(
            cmd,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            completed_before=completed_before,
            total=total,
            expected_output=output_path,
        )
