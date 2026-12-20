"""A tiny PDF builder for tests, so PDF input needs no PDF-writing dependency.

Flux reads PDFs but never writes one itself, so the suite needs real PDFs to
read. This builds them directly: one page, four standard fonts (body, bold,
italic, mono), one text run per call, with the xref offsets computed rather than
hardcoded.

Each run is positioned with ``Tm`` (absolute). ``Td`` would be relative to the
previous line, and the runs would crawl down the page instead of landing where
the caller asked.

``page_size`` exists because a PDF's MediaBox is whatever the file says it is,
and rendering it at a fixed scale is how a conversion ends up allocating
gigabytes.
"""

from __future__ import annotations

import pathlib

# Font key -> (resource name, BaseFont). The names matter: PDF -> Markdown reads
# them to decide what is bold, italic and code.
FONTS = {
    "body": ("F1", "Helvetica"),
    "bold": ("F2", "Helvetica-Bold"),
    "italic": ("F3", "Helvetica-Oblique"),
    "mono": ("F4", "Courier"),
}


def _escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def minimal_pdf(
    runs: list[tuple],
    page_size: tuple[int, int] = (595, 842),
) -> bytes:
    """Build a one-page PDF; each run is ``(text, size, x, y[, font_key])``."""
    if runs:
        parts = []
        for run in runs:
            text, size, x, y = run[:4]
            font_key = run[4] if len(run) > 4 else "body"
            resource = FONTS.get(font_key, FONTS["body"])[0]
            parts.append(
                f"BT /{resource} {size} Tf 1 0 0 1 {x} {y} Tm ({_escape(text)}) Tj ET"
            )
        content = "\n".join(parts).encode("latin-1")
    else:
        content = b""  # a page with no text layer at all, like a scan

    width, height = page_size
    font_dict = " ".join(
        f"/{resource} {index} 0 R"
        for index, (resource, _base) in enumerate(FONTS.values(), start=4)
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 "
            + f"{width} {height}".encode()
            + b"] /Resources << /Font << "
            + font_dict.encode()
            + b" >> >> /Contents 8 0 R >>"
        ),
    ]
    for resource, base in FONTS.values():
        objects.append(
            f"<< /Type /Font /Subtype /Type1 /BaseFont /{base} >>".encode()
        )
    objects.append(
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n"
        + content
        + b"\nendstream"
    )

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"

    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_at}\n%%EOF\n"
    ).encode()
    return bytes(out)


def write_pdf(
    path: pathlib.Path,
    runs: list[tuple],
    page_size: tuple[int, int] = (595, 842),
) -> pathlib.Path:
    path.write_bytes(minimal_pdf(runs, page_size))
    return path
