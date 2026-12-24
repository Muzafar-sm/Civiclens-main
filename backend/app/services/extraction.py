"""Synchronous text extraction for supported upload formats.

This module does not call AI models and does not truncate extracted text.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


from app.core.config import get_settings

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 5_000_000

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


def _failed(message: str) -> ExtractionResult:
    return ExtractionResult(
        text=None, word_count=None, page_count=None, outcome="failed", error_message=message
    )


def extract_pdf(data: bytes) -> ExtractionResult:
    """Extract text from PDF bytes. Empty text is classified as needs_ocr.

    A hostile PDF can loop or expand to gigabytes, so it is parsed in a child
    process with a time limit and, on Linux, a memory limit.
    """
    try:
        child = subprocess.run(
            [sys.executable, "-m", "app.pdf_text"],
            input=data,
            capture_output=True,
            timeout=get_settings().extraction_timeout_seconds,
            # No DATABASE_URL or API key in the process that reads the file.
            env={k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ},
            cwd=Path(__file__).resolve().parents[2],
        )
    except subprocess.TimeoutExpired:
        logger.warning("PDF extraction timed out")
        return _failed("This PDF took too long to read.")
    if child.returncode != 0:
        # The last stderr line can quote the document; log the exit code only.
        logger.warning("PDF extraction failed, exit code %s", child.returncode)
        return _failed("Failed to parse PDF. The file may be damaged or password-protected.")

    parsed = json.loads(child.stdout)
    text, page_count = parsed["text"], parsed["pages"]
    if len(text) > MAX_TEXT_CHARS:
        return _failed("This document contains too much text to process.")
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
        text = data.decode("utf-8-sig").replace("\x00", "")
    except UnicodeDecodeError as exc:
        logger.info("TXT decoding failed at byte %s", exc.start)
        return ExtractionResult(
            text=None,
            word_count=None,
            page_count=None,
            outcome="failed",
            error_message="Invalid TXT encoding; UTF-8 required.",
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
