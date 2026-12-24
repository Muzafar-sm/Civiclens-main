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


def make_pdf(*pages: str) -> bytes:
    """A minimal valid PDF with one line of Helvetica text per page."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [
        "<</Type/Catalog/Pages 2 0 R>>",
        f"<</Type/Pages/Count {len(pages)}/Kids[{kids}]>>",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 700 Td ({text}) Tj ET"
        objects.append(
            f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents {5 + 2 * i} 0 R"
            "/Resources<</Font<</F1 3 0 R>>>>>>"
        )
        objects.append(f"<</Length {len(stream)}>>stream\n{stream}\nendstream")
    out, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj{body}\nendobj\n"
    xref = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    size = len(objects) + 1
    out += (
        f"xref\n0 {size}\n0000000000 65535 f \n{xref}"
        f"trailer<</Size {size}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF"
    )
    return out.encode("latin-1")


def test_extract_real_pdf_and_locate_quotes_by_page():
    from app.ai.schemas.analysis import AnalysisResult
    from app.ai.services.evidence import add_source_locations

    result = extract_pdf(make_pdf("Cover page", "The council approved longer library hours."))
    assert result.outcome == "ready"
    assert result.page_count == 2
    assert result.word_count == 8
    finding = {"title": "t", "description": "d", "supporting_evidence": "longer library hours"}
    analysis = AnalysisResult.model_validate({"executive_summary": "s", "key_findings": [finding]})
    located = add_source_locations(result.text, analysis)
    assert located.key_findings[0].source_location == "Page 2"


def test_extract_document_dispatches_by_content_type():
    txt = extract_document(b"one two", "text/plain; charset=utf-8")
    assert txt.outcome == "ready"
    assert txt.word_count == 2

    unsupported = extract_document(b"abc", "application/msword")
    assert unsupported.outcome == "failed"
    assert "Unsupported content type" in (unsupported.error_message or "")


def test_pdf_that_hangs_the_parser_is_killed(monkeypatch):
    import subprocess

    from app.services import extraction

    def hang(*args, timeout, **kwargs):
        raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(extraction.subprocess, "run", hang)
    result = extraction.extract_pdf(b"%PDF")
    assert result.outcome == "failed" and "too long" in result.error_message


def test_pdf_process_gets_no_secrets(monkeypatch):
    from app.services import extraction

    seen = {}
    real = extraction.subprocess.run
    monkeypatch.setattr(
        extraction.subprocess, "run", lambda *a, **kw: seen.update(kw["env"]) or real(*a, **kw)
    )
    extraction.extract_pdf(b"not a pdf")
    assert not {"DATABASE_URL", "OPENAI_API_KEY"} & set(seen)
