"""A tiny DOCX builder for tests, so DOCX input needs no DOCX-writing dependency.

The dependency decision behind the DOCX reader is that mammoth (0.16 MB, pure
Python) reads a document while python-docx + lxml (10.14 MB) is only needed to
*write* one - so the fixture writes the zip itself, the same way `pdf_fixture`
builds PDFs rather than adding a PDF producer. A `.docx` is an OOXML package:
a content-types manifest, package relationships, the document body, and the
part-relationships that tie the body to its styles and numbering definitions.
Only the parts mammoth reads are written.

Blocks are tuples:

    ("heading", "Quarterly Report")
    ("paragraph", [("Some ", ""), ("bold", "bold"), (" text", "")])
    ("bullet", "first bullet")
    ("table", [["Name", "Value"], ["alpha", "1"]])

Run styles are "" (plain), "bold" or "italic"; every run text is escaped, so a
document can contain `<`, `&` or quotes without breaking the XML.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
  <Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>
</Types>"""

_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>
</Relationships>"""

_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{_W}">
  <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>
  <w:style w:type="paragraph" w:styleId="ListBullet"><w:name w:val="List Bullet"/></w:style>
</w:styles>"""

_NUMBERING = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="{_W}">
  <w:abstractNum w:abstractNumId="0">
    <w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/><w:lvlText w:val="&#8226;"/></w:lvl>
  </w:abstractNum>
  <w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
</w:numbering>"""


def _run(text: str, style: str = "") -> str:
    props = ""
    if style == "bold":
        props = "<w:rPr><w:b/></w:rPr>"
    elif style == "italic":
        props = "<w:rPr><w:i/></w:rPr>"
    return f'<w:r>{props}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _paragraph(text: str, style_id: str = "", numbered: bool = False) -> str:
    props = ""
    if style_id or numbered:
        num = (
            '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
            if numbered
            else ""
        )
        style = f'<w:pStyle w:val="{style_id}"/>' if style_id else ""
        props = f"<w:pPr>{style}{num}</w:pPr>"
    return f"<w:p>{props}{_run(text)}</w:p>"


def _table(rows: list[list[str]]) -> str:
    body = "".join(
        "<w:tr>"
        + "".join(f"<w:tc>{_paragraph(cell)}</w:tc>" for cell in row)
        + "</w:tr>"
        for row in rows
    )
    return f"<w:tbl>{body}</w:tbl>"


def _document(blocks: list[tuple]) -> str:
    parts = []
    for block in blocks:
        kind = block[0]
        if kind == "heading":
            parts.append(_paragraph(block[1], style_id="Heading1"))
        elif kind == "bullet":
            parts.append(_paragraph(block[1], style_id="ListBullet", numbered=True))
        elif kind == "paragraph":
            runs = "".join(_run(text, style) for text, style in block[1])
            parts.append(f"<w:p>{runs}</w:p>")
        elif kind == "table":
            parts.append(_table(block[1]))
        else:
            raise ValueError(f"unknown block: {kind}")
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W}"><w:body>{"".join(parts)}</w:body></w:document>'
    )


def minimal_docx(blocks: list[tuple]) -> bytes:
    """Build a DOCX package from block tuples (see the module docstring)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _RELS)
        archive.writestr("word/document.xml", _document(blocks))
        archive.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        archive.writestr("word/styles.xml", _STYLES)
        archive.writestr("word/numbering.xml", _NUMBERING)
    return buffer.getvalue()


def write_docx(path: Path, blocks: list[tuple]) -> Path:
    path.write_bytes(minimal_docx(blocks))
    return path
