import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from refsentinel.api import MAX_UPLOAD_BYTES, app
from refsentinel.extract import UnsupportedFile, file_text, references_section

PDF = Path(__file__).parent / "fixtures" / "paper.pdf"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx(*paragraphs: str) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        xml = f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>'
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_docx_paragraphs_become_lines():
    assert file_text(docx("Intro text.", "References", "1. Smith A. Title. Nature. 2020.")) == (
        "Intro text.\nReferences\n1. Smith A. Title. Nature. 2020."
    )


def test_pdf_text_is_read():
    assert "Knowler WC" in file_text(PDF.read_bytes())


def test_unreadable_files_are_refused():
    for data in (b"\xff\xfe\x00binary", b"PK\x03\x04not really a zip", b"%PDF-1.4 broken"):
        with pytest.raises(UnsupportedFile):
            file_text(data)


def test_references_section_takes_the_last_heading_and_stops_at_appendix():
    text = (
        "Contents\nReferences\nIntro\nBody cites [1].\n"
        "REFERENCES\n1. A ref.\n2. B ref.\nAppendix A\nTables"
    )
    assert references_section(text).split() == ["1.", "A", "ref.", "2.", "B", "ref."]
    assert references_section("1. A ref.") == "1. A ref."  # a bare list is kept whole


def test_extract_endpoint_returns_numbered_references():
    with TestClient(app) as c:
        r = c.post("/v1/extract", content=PDF.read_bytes())
        assert r.status_code == 200
        body = r.json()
        assert body["references"] == 2
        assert body["text"].startswith("1. Knowler WC") and "\n2. Tuomilehto J" in body["text"]
        assert c.post("/v1/extract", content=b"\xff\xfe\x00").status_code == 415
        assert c.post("/v1/extract", content=b"no references here at all").status_code in (200, 422)


def test_extract_size_limit_is_separate_from_check():
    with TestClient(app) as c:
        big = b"x" * (300 * 1024)  # over the JSON limit, under the upload limit
        assert c.post("/v1/extract", content=big).status_code != 413
        assert c.post("/v1/check", content=big).status_code == 413
        assert c.post("/v1/extract", content=b"x" * (MAX_UPLOAD_BYTES + 1)).status_code == 413
