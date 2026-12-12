"""Document conversion: Markdown to HTML and plain text (Phase 3.0).

A third `BaseConverter`, registered exactly like the image and video ones. The
only document-specific logic here is the batch plumbing: rendering itself lives
in `services/documents.py`, so this class stays the same shape as its siblings.

PDF input, PDF output and Markdown -> PDF are later subphases; when they land
they add formats to `supported_output_formats`, not a new converter.
"""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Callable

from flux.converter import (
    BaseConverter,
    ConversionResult,
    UnsupportedFormatError,
    convert_files,
    normalize_format,
)
from flux.services.documents import (
    MARKDOWN_INPUT_FORMATS,
    MARKDOWN_OUTPUT_FORMATS,
    markdown_available,
    render_html,
    render_text,
)


class DocumentConverter(BaseConverter):
    @property
    def kind(self) -> str:
        return "document"

    @property
    def supported_input_formats(self) -> list[str]:
        # Gated on having somewhere to convert *to*, the same rule the video
        # converter uses: a build whose renderer is missing gets an empty input
        # list, so the picker and the matrix never offer a `.md` row that has no
        # targets, and the file dialog entry for documents is never reachable.
        if not self.supported_output_formats:
            return []
        return list(MARKDOWN_INPUT_FORMATS)

    @property
    def supported_output_formats(self) -> list[str]:
        if not markdown_available():
            return []
        return list(MARKDOWN_OUTPUT_FORMATS)

    def convert(
        self,
        input_paths: list[str],
        output_dir: str,
        target_format: str,
        options: dict,
        progress_cb: Callable[[float, float], None],
        cancel_event: Event,
    ) -> ConversionResult:
        del options  # Markdown has no encoder settings; HTML and TXT are lossless
        target = normalize_format(target_format)
        if target not in self.supported_output_formats:
            raise UnsupportedFormatError(
                f"Unsupported output format: {target_format}"
            )

        return convert_files(
            input_paths=input_paths,
            output_dir=output_dir,
            target_format=target,
            allowed_input_formats=self.supported_input_formats,
            encode_one=lambda source, output_path, before, total: _encode(
                source, output_path, target
            ),
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )


def _encode(source: Path, output_path: Path, target: str) -> tuple[bool, str | None]:
    """Render one file into an already-reserved output path.

    Decoded as `utf-8-sig` so a byte-order mark from a Windows editor is
    dropped instead of becoming a stray character at the top of the output, and
    with `errors="replace"` so a file in some other encoding still converts -
    failing the whole row over one mis-encoded byte would be the worse answer
    for a converter whose job is to make files usable.
    """
    try:
        text = source.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        return False, f"could not read {source.name}: {exc}"

    rendered = (
        render_html(text, source.stem) if target == "html" else render_text(text)
    )
    try:
        output_path.write_text(rendered, encoding="utf-8")
    except OSError as exc:
        return False, f"could not write {output_path.name}: {exc}"
    return True, None
