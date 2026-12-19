"""Turning files and pages into text, and text into the chunks that get embedded."""

from __future__ import annotations

import io
import re
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree

from pypdf import PdfReader

MAX_DOCX_XML = 64 * 1024 * 1024
MAX_PDF_PAGES = 2000
_SKIP = {
    "script",
    "style",
    "noscript",
    "svg",
    "nav",
    "footer",
    "aside",
    "form",
    "template",
    "iframe",
}
_BLOCK = {
    "p", "div", "section", "article", "main", "header", "br", "li", "ul", "ol", "tr", "table",
    "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "hr", "dd", "dt",
}  # fmt: skip
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocumentError(ValueError):
    """The file cannot be read as text. The message says why, in words for the person who sent it."""


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self.skipping = 0
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP:
            self.skipping += 1
        elif tag == "title":
            self.in_title = True
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag == "title":
            self.in_title = False
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data
        elif not self.skipping:
            self.parts.append(data)


def tidy(text: str) -> str:
    """One space between words, one blank line between paragraphs."""
    lines = [re.sub(r"[ \t\f\v\xa0]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def html_to_text(html: str) -> tuple[str, str]:
    """A page's title and its readable text, without scripts, styles or navigation."""
    reader = _Reader()
    reader.feed(html)
    reader.close()
    return tidy(reader.title), tidy("".join(reader.parts))


def _pdf(data: bytes) -> str:
    try:
        pages = PdfReader(io.BytesIO(data)).pages
        if len(pages) > MAX_PDF_PAGES:
            raise DocumentError(f"this PDF has more than {MAX_PDF_PAGES} pages")
        text = "\n\n".join(page.extract_text() or "" for page in pages)
    except DocumentError:
        raise
    except Exception as error:
        raise DocumentError("this PDF could not be read; it may be damaged or encrypted") from error
    if not text.strip():
        raise DocumentError("this PDF has no text to read; it may be scanned images")
    return tidy(text)


def _docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.getinfo("word/document.xml").file_size > MAX_DOCX_XML:
                raise DocumentError("this Word document is too large")
            root = ElementTree.fromstring(archive.read("word/document.xml"))
    except DocumentError:
        raise
    except Exception as error:
        raise DocumentError("this Word document could not be read") from error
    paragraphs = [
        "".join(node.text or "" for node in paragraph.iter(f"{_WORD}t"))
        for paragraph in root.iter(f"{_WORD}p")
    ]
    return tidy("\n\n".join(paragraphs))


def extract(data: bytes, *, filename: str = "", content_type: str = "") -> str:
    """The text of a file: PDF, Word, HTML, or anything that is already text."""
    name, kind = filename.lower(), content_type.lower()
    if data[:5] == b"%PDF-" or name.endswith(".pdf") or "pdf" in kind:
        return _pdf(data)
    if name.endswith(".docx") or "wordprocessingml" in kind:
        return _docx(data)
    if b"\x00" in data[:8192]:
        raise DocumentError("this kind of file isn't supported; send PDF, Word, HTML or plain text")
    text = data.decode("utf-8", "replace")
    if name.endswith((".html", ".htm")) or "html" in kind:
        return html_to_text(text)[1]
    return tidy(text)


def _pieces(text: str, size: int) -> list[str]:
    """Paragraphs, with any longer than a chunk broken at sentences and then at words."""
    pieces: list[str] = []
    for paragraph in re.split(r"\n\s*\n", text):
        if len(paragraph) <= size:
            pieces.append(paragraph)
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
            while len(sentence) > size:
                cut = sentence.rfind(" ", 0, size)
                cut = cut if cut > 0 else size
                pieces.append(sentence[:cut])
                sentence = sentence[cut:].lstrip()
            pieces.append(sentence)
    return [piece for piece in pieces if piece.strip()]


def split_text(text: str, *, size: int = 1200, overlap: int = 150) -> list[str]:
    """Chunks of about *size* characters, each repeating the end of the one before so nothing is cut off from its context."""
    chunks: list[str] = []
    current = ""
    for piece in _pieces(text, size):
        if current and len(current) + len(piece) + 2 > size:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            space = tail.find(" ")
            current = tail[space + 1 :] if space >= 0 else tail
        current = f"{current}\n\n{piece}" if current else piece
    if current.strip():
        chunks.append(current)
    return chunks
