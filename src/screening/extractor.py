import io
import re

from docx import Document
from pypdf import PdfReader

from applicants.service import DOCX_CONTENT_TYPE, PDF_CONTENT_TYPE

MIN_EXTRACTED_TEXT_CHARS = 30


class CVExtractionError(Exception):
    """Non-retryable error raised when readable text cannot be extracted from a CV."""


def _clean_text(raw: str, max_chars: int) -> str:
    cleaned = raw.replace("\x00", " ")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if len(cleaned) < MIN_EXTRACTED_TEXT_CHARS:
        raise CVExtractionError(
            "Could not extract readable text from CV (it may be empty, scanned, or image-only)."
        )
    if len(cleaned) > max_chars:
        return cleaned[:max_chars] + "\n...[truncated]"
    return cleaned


def extract_pdf_text(data: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        parts = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:
        raise CVExtractionError(f"Failed to parse PDF CV: {type(exc).__name__}") from exc
    return "\n\n".join(parts)


def extract_docx_text(data: bytes) -> str:
    try:
        doc = Document(io.BytesIO(data))
        parts = [paragraph.text for paragraph in doc.paragraphs if paragraph.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
    except Exception as exc:
        raise CVExtractionError(f"Failed to parse DOCX CV: {type(exc).__name__}") from exc
    return "\n".join(parts)


def extract_cv_text(data: bytes, content_type: str, *, max_chars: int = 25000) -> str:
    if content_type == PDF_CONTENT_TYPE:
        raw = extract_pdf_text(data)
    elif content_type == DOCX_CONTENT_TYPE:
        raw = extract_docx_text(data)
    else:
        raise CVExtractionError(f"Unsupported CV content type for text extraction: {content_type}")
    return _clean_text(raw, max_chars)
