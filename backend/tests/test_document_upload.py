import hashlib

from unittest.mock import patch


def test_upload_without_file_returns_validation_error(client, mock_analysis):
    response = client.post("/api/documents/upload")

    assert response.status_code == 422
    body = response.json()
    assert isinstance(body["detail"], list)
    assert body["detail"]
    assert any("file" in item.get("loc", []) for item in body["detail"])
    assert mock_analysis == []


def test_unsupported_file_type_returns_400(client, mock_analysis):
    response = client.post(
        "/api/documents/upload",
        files={
            "file": (
                "note.docx",
                b"not a word document",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert isinstance(detail, str)
    assert "Unsupported file type" in detail
    assert mock_analysis == []


def test_empty_text_file_returns_400(client, mock_analysis):
    response = client.post(
        "/api/documents/upload",
        files={"file": ("empty.txt", b"", "text/plain")},
    )

    assert response.status_code == 400
    assert "Empty" in response.json()["detail"]
    assert mock_analysis == []


def test_text_upload_persists_metadata_without_ai(client, mock_analysis, storage_dir):
    source = "The council approved longer library hours on Tuesday."
    payload = source.encode("utf-8")

    response = client.post(
        "/api/documents/upload",
        files={"file": ("note.txt", payload, "text/plain")},
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) >= {
        "id",
        "filename",
        "status",
        "content_type",
        "byte_size",
        "word_count",
        "page_count",
        "ingested_at",
        "updated_at",
        "error_message",
    }
    assert "summary" not in body
    assert "sentiment" not in body
    assert "translations" not in body
    assert isinstance(body["id"], int)
    assert body["filename"] == "note.txt"
    assert body["status"] == "ready"
    assert body["content_type"] == "text/plain"
    assert body["byte_size"] == len(payload)
    assert body["word_count"] == 8
    assert body["page_count"] is None
    assert mock_analysis == []

    stored = list(storage_dir.rglob("note.txt"))
    assert len(stored) == 1
    assert stored[0].read_bytes() == payload
    assert hashlib.sha256(payload).hexdigest()
