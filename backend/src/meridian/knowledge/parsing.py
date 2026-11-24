"""Turns an uploaded file into plain text, page by page.

Parsers run on untrusted files, so ingestion calls them in a separate, resource-limited process
(see sandbox.py); this module is what runs inside it.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from pathlib import PurePath

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MARKDOWN = "text/markdown"
TEXT = "text/plain"
BY_SUFFIX = {".pdf": PDF, ".docx": DOCX, ".md": MARKDOWN, ".markdown": MARKDOWN, ".txt": TEXT}
MAX_PAGES = 500
MAX_CHARS = 2_000_000


class ParseError(ValueError):
    pass


@dataclass(frozen=True)
class Page:
    number: int  # 1-based
    text: str


def media_type_for(filename: str) -> str | None:
    return BY_SUFFIX.get(PurePath(filename).suffix.lower())


def clean(text: str) -> str:
    """Normalise whitespace but keep paragraph breaks (chunking splits on them)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub("[ \t\f\v\u00a0]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _pdf(content: bytes) -> list[Page]:
    import pypdfium2 as pdfium

    if not content.startswith(b"%PDF"):
        raise ParseError("not a PDF file")
    try:
        document = pdfium.PdfDocument(content)
    except pdfium.PdfiumError as error:
        raise ParseError(f"could not open the PDF ({error})") from error
    pages = []
    try:
        if len(document) > MAX_PAGES:
            raise ParseError(f"the PDF has {len(document)} pages; the limit is {MAX_PAGES}")
        for index in range(len(document)):
            page = document[index]
            textpage = page.get_textpage()
            pages.append(Page(index + 1, clean(textpage.get_text_bounded())))
            textpage.close()
            page.close()
    finally:
        document.close()
    return pages


def _docx(content: bytes) -> list[Page]:
    import docx

    if not content.startswith(b"PK"):
        raise ParseError("not a .docx file")
    try:
        document = docx.Document(io.BytesIO(content))
    except Exception as error:  # python-docx raises a variety of zip/xml errors
        raise ParseError(f"could not open the document ({type(error).__name__})") from error
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return [Page(1, clean("\n\n".join(parts)))]


def _text(content: bytes) -> list[Page]:
    return [Page(1, clean(content.decode("utf-8", errors="replace")))]


def parse(content: bytes, media_type: str) -> list[Page]:
    parser = {PDF: _pdf, DOCX: _docx, MARKDOWN: _text, TEXT: _text}.get(media_type)
    if parser is None:
        raise ParseError(f"unsupported file type {media_type}")
    pages = parser(content)
    if sum(len(p.text) for p in pages) > MAX_CHARS:
        raise ParseError(f"the document has more than {MAX_CHARS:,} characters of text")
    if not any(p.text for p in pages):
        raise ParseError("no text found (scanned PDFs without a text layer are not supported yet)")
    return pages
