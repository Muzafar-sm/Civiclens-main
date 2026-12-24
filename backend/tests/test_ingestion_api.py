"""API ingestion integration tests against SQLite + temp storage."""

import hashlib
from datetime import datetime
from unittest.mock import patch

from app.models import AuditEvent, Document, Insight
from app.services.extraction import ExtractionResult
from app.storage.local import LocalStorage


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


def test_duplicate_upload_returns_409_with_existing_id(client):
    payload = b"identical civic text"
    first = client.post(
        "/api/documents/upload",
        files={"file": ("a.txt", payload, "text/plain")},
    )
    assert first.status_code == 201
    existing_id = first.json()["id"]

    second = client.post(
        "/api/documents/upload",
        files={"file": ("b.txt", payload, "text/plain")},
    )
    assert second.status_code == 409
    detail = second.json()["detail"]
    assert detail["existing_id"] == existing_id


def test_oversized_upload_returns_413(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("MAX_UPLOAD_BYTES", "8")
    get_settings.cache_clear()
    try:
        response = client.post(
            "/api/documents/upload",
            files={"file": ("big.txt", b"0123456789", "text/plain")},
        )
        assert response.status_code == 413
    finally:
        monkeypatch.setenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024))
        get_settings.cache_clear()


def test_pdf_without_text_is_needs_ocr_and_keeps_file(client, storage_dir):
    response = client.post(
        "/api/documents/upload",
        files={"file": ("scan.pdf", _EMPTY_PAGE_PDF, "application/pdf")},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "needs_ocr"
    assert body["error_message"]
    assert list(storage_dir.rglob("scan.pdf"))


def test_extraction_failure_keeps_original_file(client, storage_dir):
    with patch(
        "app.services.ingestion.extract_document",
        return_value=ExtractionResult(
            text=None,
            word_count=None,
            page_count=None,
            outcome="failed",
            error_message="boom",
        ),
    ):
        response = client.post(
            "/api/documents/upload",
            files={"file": ("note.txt", b"hello world", "text/plain")},
        )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "failed"
    assert body["error_message"] == "boom"
    assert list(storage_dir.rglob("note.txt"))[0].read_bytes() == b"hello world"


def test_list_get_status_and_text_opt_in(client):
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("note.txt", b"alpha beta", "text/plain")},
    )
    doc_id = upload.json()["id"]

    listing = client.get("/api/documents")
    assert listing.status_code == 200
    assert any(item["id"] == doc_id for item in listing.json())
    assert all("raw_text" not in item or item["raw_text"] is None for item in listing.json())

    detail = client.get(f"/api/documents/{doc_id}")
    assert detail.status_code == 200
    assert detail.json()["raw_text"] is None

    with_text = client.get(f"/api/documents/{doc_id}?include_text=true")
    assert with_text.status_code == 200
    assert with_text.json()["raw_text"] == "alpha beta"

    status = client.get(f"/api/documents/{doc_id}/status")
    assert status.status_code == 200
    assert status.json()["status"] == "ready"
    assert set(status.json()) == {"id", "status", "error_message", "updated_at"}


def test_delete_removes_file_and_row(client, storage_dir, db_session):
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("note.txt", b"delete me", "text/plain")},
    )
    doc_id = upload.json()["id"]
    assert list(storage_dir.rglob("note.txt"))

    deleted = client.delete(f"/api/documents/{doc_id}")
    assert deleted.status_code == 204
    assert client.get(f"/api/documents/{doc_id}").status_code == 404
    assert list(storage_dir.rglob("note.txt")) == []


def test_delete_removes_insights_file_and_is_audited(client, db_session, storage_dir):
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("note.txt", b"keep me", "text/plain")},
    )
    doc_id = upload.json()["id"]
    db_session.expire_all()
    db_session.add(
        Insight(
            document_id=doc_id,
            summary="s",
            sentiment_label=None,
            sentiment_score=None,
            model_name="test",
            generated_at=datetime.now(),
        )
    )
    db_session.commit()

    response = client.delete(f"/api/documents/{doc_id}")
    assert response.status_code == 204
    assert client.get(f"/api/documents/{doc_id}").status_code == 404
    assert not list(storage_dir.rglob("note.txt"))
    db_session.expire_all()
    assert db_session.query(Insight).filter_by(document_id=doc_id).count() == 0
    event = db_session.query(AuditEvent).filter_by(action="document.delete").one()
    assert event.target_id == str(doc_id) and event.details == {"insights_deleted": 1}


def test_db_insert_failure_removes_stored_file(storage_dir, db_session, test_user):
    from app.services.ingestion import ingest_upload

    storage = LocalStorage(storage_dir)
    with patch.object(db_session, "flush", side_effect=RuntimeError("db down")):
        try:
            ingest_upload(
                db_session,
                filename="note.txt",
                content_type="text/plain",
                data=b"payload",
                owner_id=test_user.id,
                storage=storage,
            )
            assert False, "expected failure"
        except RuntimeError:
            pass
    assert not any(path.is_file() for path in storage_dir.rglob("*"))


def test_db_delete_failure_keeps_storage_object(storage_dir, db_session, test_user):
    from app.services.ingestion import delete_document, ingest_upload

    storage = LocalStorage(storage_dir)
    document = ingest_upload(
        db_session,
        filename="keep.txt",
        content_type="text/plain",
        data=b"keep-bytes",
        owner_id=test_user.id,
        storage=storage,
    )
    assert list(storage_dir.rglob("keep.txt"))

    with patch.object(db_session, "commit", side_effect=RuntimeError("commit failed")):
        try:
            delete_document(db_session, document.id, test_user.id, storage=storage)
            assert False, "expected failure"
        except RuntimeError:
            pass

    db_session.rollback()
    db_session.expire_all()
    assert db_session.get(Document, document.id) is not None
    assert list(storage_dir.rglob("keep.txt"))[0].read_bytes() == b"keep-bytes"


def test_storage_delete_failure_after_db_delete_removes_row(storage_dir, db_session, test_user):
    from app.services.ingestion import delete_document, ingest_upload

    storage = LocalStorage(storage_dir)
    document = ingest_upload(
        db_session,
        filename="gone.txt",
        content_type="text/plain",
        data=b"gone-bytes",
        owner_id=test_user.id,
        storage=storage,
    )
    doc_id = document.id

    with patch.object(storage, "delete", side_effect=OSError("unlink failed")):
        try:
            delete_document(db_session, doc_id, test_user.id, storage=storage)
            assert False, "expected failure"
        except OSError:
            pass

    db_session.expire_all()
    assert db_session.get(Document, doc_id) is None


def test_upload_does_not_start_an_analysis(client, db_session):
    response = client.post(
        "/api/documents/upload",
        files={"file": ("note.txt", b"no ai", "text/plain")},
    )
    assert response.status_code == 201
    assert db_session.query(Insight).count() == 0


def test_hash_matches_original_bytes(client, db_session):
    payload = b"hash-me-exactly"
    response = client.post(
        "/api/documents/upload",
        files={"file": ("note.txt", payload, "text/plain")},
    )
    db_session.expire_all()
    doc = db_session.get(Document, response.json()["id"])
    assert doc is not None
    assert doc.content_hash == hashlib.sha256(payload).hexdigest()
    assert doc.byte_size == len(payload)


def test_storage_quota_blocks_uploads_until_space_is_freed(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("MAX_STORAGE_BYTES_PER_USER", "10")
    get_settings.cache_clear()

    def upload(data):
        return client.post(
            "/api/documents/upload", files={"file": ("n.txt", data, "text/plain")}
        )

    first = upload(b"12345678")
    assert first.status_code == 201
    assert upload(b"abc").status_code == 413
    assert client.delete(f"/api/documents/{first.json()['id']}").status_code == 204
    assert upload(b"abc").status_code == 201
