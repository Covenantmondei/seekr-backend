import io
import zipfile

import pytest
from docx import Document

from applicants.service import DOCX_CONTENT_TYPE, PDF_CONTENT_TYPE
from screening.extractor import CVExtractionError, extract_cv_text


def _make_text_pdf(text: str) -> bytes:
    """Build a minimal valid single-page PDF containing selectable text."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content_stream = f"BT /F1 12 Tf 50 750 Td ({escaped}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        (
            f"5 0 obj << /Length {len(content_stream)} >> stream\n".encode("ascii")
            + content_stream
            + b"\nendstream endobj\n"
        ),
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(out.tell())
        out.write(obj)
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.write(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.write(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.write(
        (f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n").encode(
            "ascii"
        )
    )
    return out.getvalue()


def _make_docx_with_table() -> bytes:
    doc = Document()
    doc.add_paragraph("Ada Lovelace — Senior Python Backend Engineer")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Skills"
    table.cell(0, 1).text = "FastAPI, SQLAlchemy, PostgreSQL, Docker"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_extract_pdf_text_success_and_truncation() -> None:
    pdf_bytes = _make_text_pdf("Ada Lovelace has five years of Python and FastAPI experience.")
    text = extract_cv_text(pdf_bytes, PDF_CONTENT_TYPE)
    assert "Ada Lovelace" in text
    assert "FastAPI" in text

    truncated = extract_cv_text(pdf_bytes, PDF_CONTENT_TYPE, max_chars=40)
    assert truncated.endswith("...[truncated]")


def test_extract_docx_text_includes_paragraphs_and_tables() -> None:
    docx_bytes = _make_docx_with_table()
    text = extract_cv_text(docx_bytes, DOCX_CONTENT_TYPE)
    assert "Ada Lovelace" in text
    assert "FastAPI, SQLAlchemy, PostgreSQL, Docker" in text


def test_extract_rejects_empty_scanned_or_corrupt_files() -> None:
    scanned_pdf = _make_text_pdf("Hi")
    with pytest.raises(CVExtractionError, match="scanned"):
        extract_cv_text(scanned_pdf, PDF_CONTENT_TYPE)

    with pytest.raises(CVExtractionError, match="Failed to parse PDF"):
        extract_cv_text(b"%PDF-1.4 corrupt bytes", PDF_CONTENT_TYPE)

    bad_docx = io.BytesIO()
    with zipfile.ZipFile(bad_docx, "w") as zf:
        zf.writestr("not-a-docx.txt", "hello")
    with pytest.raises(CVExtractionError, match="Failed to parse DOCX"):
        extract_cv_text(bad_docx.getvalue(), DOCX_CONTENT_TYPE)

    with pytest.raises(CVExtractionError, match="Unsupported"):
        extract_cv_text(b"hello", "text/plain")
