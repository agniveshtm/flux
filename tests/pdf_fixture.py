"""A tiny PDF builder for tests, so PDF input needs no PDF-writing dependency.

Flux reads PDFs but never writes one itself, so the suite needs real PDFs to
read. This builds them directly: one page, Helvetica, one text run per call,
with the xref offsets computed rather than hardcoded.

Each run is positioned with ``Tm`` (absolute). ``Td`` would be relative to the
previous line, and the runs would crawl down the page instead of landing where
the caller asked - which is exactly the bug this helper was written to avoid.
"""

from __future__ import annotations

import pathlib


def _escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def minimal_pdf(
    runs: list[tuple[str, int, int, int]],
    page_size: tuple[int, int] = (595, 842),
) -> bytes:
    """Build a one-page PDF; each run is ``(text, font_size, x, y)``.

    ``page_size`` exists so a test can present a page whose size is absurd - a
    PDF's MediaBox is whatever the file says it is, and rendering it at a fixed
    scale is how a conversion ends up allocating gigabytes.
    """
    if runs:
        parts = []
        for text, size, x, y in runs:
            parts.append(
                f"BT /F1 {size} Tf 1 0 0 1 {x} {y} Tm ({_escape(text)}) Tj ET"
            )
        content = "\n".join(parts).encode("latin-1")
    else:
        content = b""  # a page with no text layer at all, like a scan

    width, height = page_size
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 "
            + f"{width} {height}".encode()
            + b"] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n"
        + content
        + b"\nendstream",
    ]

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
    runs: list[tuple[str, int, int, int]],
    page_size: tuple[int, int] = (595, 842),
) -> pathlib.Path:
    path.write_bytes(minimal_pdf(runs, page_size))
    return path
