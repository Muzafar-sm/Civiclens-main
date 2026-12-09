"""Extraction service unit tests. No database connection and no AI imports."""

from unittest.mock import patch

from app.services.extraction import extract_document, extract_pdf, extract_txt

# Minimal PDF with no extractable text body. pdfminer accepts it; text is empty.
_EMPTY_PAGE_PDF = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj
3 0 obj<</Type/Page/MediaBox[0 0 3 3]/Parent 2 0 R>>endobj
xref
0 4
0000000000 65535 f 
0000000009 00000 n 
0000000052 00000 n 
0000000101 00000 n 
trailer<</Size 4/Root 1 0 R>>
startxref
178
%%EOF
"""


def test_extract_txt_utf8_success():
    result = extract_txt("Council hours expanded on Tuesday.\n".encode("utf-8"))
    assert result.outcome == "ready"
    assert result.text is not None
    assert "Council hours" in result.text
    assert result.word_count == 5
    assert result.page_count is None
    assert result.error_message is None


def test_extract_txt_utf8_bom():
    result = extract_txt("hello world".encode("utf-8-sig"))
    assert result.outcome == "ready"
    assert result.text == "hello world"
    assert result.word_count == 2


def test_extract_txt_invalid_encoding_fails():
    result = extract_txt(b"\xff\xfe\x00\x00 not utf-8")
    assert result.outcome == "failed"
    assert result.text is None
    assert result.error_message is not None
    assert "UTF-8" in result.error_message


def test_extract_txt_empty_fails():
    result = extract_txt(b"   \n\t  ")
    assert result.outcome == "failed"
    assert result.word_count == 0


def test_extract_pdf_without_usable_text_needs_ocr():
    result = extract_pdf(_EMPTY_PAGE_PDF)
    assert result.outcome == "needs_ocr"
    assert result.text is None
    assert result.page_count == 1
    assert result.error_message is not None


def test_extract_pdf_corrupt_fails():
    result = extract_pdf(b"this is not a pdf")
    assert result.outcome == "failed"
    assert result.text is None
    assert result.error_message is not None
    assert "Failed to parse PDF" in result.error_message


def test_extract_pdf_ready_when_text_present():
    with (
        patch("app.services.extraction._pdf_page_count", return_value=2),
        patch(
            "app.services.extraction._extract_pdf_text",
            return_value="The council approved longer library hours.",
        ),
    ):
        result = extract_pdf(b"%PDF mock")
    assert result.outcome == "ready"
    assert result.page_count == 2
    assert result.word_count == 6
    assert result.text is not None
    assert "library hours" in result.text


def test_extract_document_dispatches_by_content_type():
    txt = extract_document(b"one two", "text/plain; charset=utf-8")
    assert txt.outcome == "ready"
    assert txt.word_count == 2

    unsupported = extract_document(b"abc", "application/msword")
    assert unsupported.outcome == "failed"
    assert "Unsupported content type" in (unsupported.error_message or "")


def test_extract_document_does_not_import_analysis_module():
    import sys

    sys.modules.pop("app.ai.analysis", None)
    from app.services import extraction

    assert "app.ai.analysis" not in sys.modules
    assert extraction.extract_txt is not None
