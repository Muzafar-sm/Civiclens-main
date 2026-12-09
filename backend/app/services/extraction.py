"""Synchronous text extraction for supported upload formats.

This module does not call AI models and does not truncate extracted text.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from typing import Literal

from pdfminer.high_level import extract_text_to_fp
from pdfminer.layout import LAParams
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser

logger = logging.getLogger(__name__)

ExtractionOutcome = Literal["ready", "needs_ocr", "failed"]

_PDF_TYPES = {"application/pdf"}
_TEXT_TYPES = {"text/plain"}


@dataclass(frozen=True)
class ExtractionResult:
    text: str | None
    word_count: int | None
    page_count: int | None
    outcome: ExtractionOutcome
    error_message: str | None = None


def _word_count(text: str) -> int:
    return len(text.split())


def _usable_text(text: str) -> bool:
    return bool(text.strip())


def _pdf_page_count(data: bytes) -> int:
    with io.BytesIO(data) as buffer:
        parser = PDFParser(buffer)
        document = PDFDocument(parser)
        return sum(1 for _ in PDFPage.create_pages(document))


def _extract_pdf_text(data: bytes) -> str:
    output = io.StringIO()
    with io.BytesIO(data) as buffer:
        extract_text_to_fp(buffer, output, laparams=LAParams())
    return output.getvalue()


def extract_pdf(data: bytes) -> ExtractionResult:
    """Extract text from PDF bytes. Empty text is classified as needs_ocr."""
    try:
        page_count = _pdf_page_count(data)
        text = _extract_pdf_text(data)
    except Exception as exc:
        logger.exception("PDF extraction failed")
        return ExtractionResult(
            text=None,
            word_count=None,
            page_count=None,
            outcome="failed",
            error_message=f"Failed to parse PDF: {exc}",
        )

    if not _usable_text(text):
        return ExtractionResult(
            text=None,
            word_count=0,
            page_count=page_count,
            outcome="needs_ocr",
            error_message="No usable text extracted from PDF; OCR is required.",
        )

    return ExtractionResult(
        text=text,
        word_count=_word_count(text),
        page_count=page_count,
        outcome="ready",
    )


def extract_txt(data: bytes) -> ExtractionResult:
    """Decode TXT as UTF-8 (BOM allowed). Invalid encoding fails clearly."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        logger.info("TXT decoding failed: %s", exc)
        return ExtractionResult(
            text=None,
            word_count=None,
            page_count=None,
            outcome="failed",
            error_message=f"Invalid TXT encoding; UTF-8 required: {exc}",
        )

    if not _usable_text(text):
        return ExtractionResult(
            text=None,
            word_count=0,
            page_count=None,
            outcome="failed",
            error_message="TXT file contains no usable text.",
        )

    return ExtractionResult(
        text=text,
        word_count=_word_count(text),
        page_count=None,
        outcome="ready",
    )


def extract_document(data: bytes, content_type: str | None) -> ExtractionResult:
    """Dispatch extraction by MIME type. Unsupported types fail without guessing."""
    normalized = (content_type or "").split(";")[0].strip().lower()
    if normalized in _PDF_TYPES:
        return extract_pdf(data)
    if normalized in _TEXT_TYPES:
        return extract_txt(data)
    return ExtractionResult(
        text=None,
        word_count=None,
        page_count=None,
        outcome="failed",
        error_message=f"Unsupported content type for extraction: {content_type!r}",
    )
