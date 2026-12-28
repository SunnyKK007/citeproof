"""Pull the reference list out of an uploaded paper: PDF, Word (.docx) or plain text."""

from __future__ import annotations

import io
import re
import zipfile
from xml.etree import ElementTree as ET

MAX_PAGES = 300
MAX_DOCX_XML = 30 * 1024 * 1024  # uncompressed document.xml; guards against zip bombs
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# The last heading wins: a table of contents may name "References" near the start
HEADING_RE = re.compile(
    r"^[ \t]*(?:\d+\.?[ \t]*)?(?:references?|bibliography|literature cited|works cited|"
    r"reference list|cited literature)[ \t]*:?[ \t]*$",
    re.I | re.M,
)
END_RE = re.compile(
    r"^[ \t]*(?:appendix|appendices|supplementary (?:material|information)|"
    r"acknowledge?ments?|figure legends?)\b",
    re.I | re.M,
)


class UnsupportedFile(ValueError):
    """The upload is not a readable PDF, Word .docx or UTF-8 text file."""


def file_text(data: bytes) -> str:
    """The text of a PDF, .docx or UTF-8 text file, told apart by content, not by name."""
    if data.startswith(b"%PDF-"):
        return _pdf_text(data)
    if data.startswith(b"PK\x03\x04"):
        return _docx_text(data)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise UnsupportedFile("Upload a PDF, a Word .docx file or a plain-text file.") from None


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UnsupportedFile("This PDF is password-protected.")
        pages = reader.pages[:MAX_PAGES]
        text = "\n".join(page.extract_text() or "" for page in pages)
    except (PdfReadError, ValueError, KeyError) as e:
        if isinstance(e, UnsupportedFile):
            raise
        raise UnsupportedFile("This PDF could not be read.") from None
    if not text.strip():
        raise UnsupportedFile("This PDF has no text layer (it may be a scan).")
    return re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # rejoin words hyphenated across lines


def _docx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML:
                raise UnsupportedFile("This Word file is too large to read.")
            root = ET.fromstring(z.read(info))
    except (zipfile.BadZipFile, KeyError, ET.ParseError):
        raise UnsupportedFile("Upload a PDF, a Word .docx file or a plain-text file.") from None
    paragraphs = ("".join(t.text or "" for t in p.iter(f"{W}t")) for p in root.iter(f"{W}p"))
    return "\n".join(p for p in paragraphs if p.strip())


def references_section(text: str) -> str:
    """The text after the last References-style heading, up to an appendix or similar.
    Without such a heading the whole text is returned (it may be a bare reference list)."""
    heads = list(HEADING_RE.finditer(text))
    if not heads:
        return text
    rest = text[heads[-1].end() :]
    end = END_RE.search(rest)
    return rest[: end.start()] if end else rest
