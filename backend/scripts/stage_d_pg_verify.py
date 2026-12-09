"""Stage D isolated PostgreSQL integration checks. Not part of the product API."""

from __future__ import annotations

import hashlib
import os
import sys
from datetime import datetime
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_BACKEND = _REPO / "backend"
sys.path.insert(0, str(_BACKEND))
sys.path.insert(0, str(_REPO))

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import importlib.util  # noqa: E402

from app.database import get_engine  # noqa: E402
from app.models import Document, Insight  # noqa: E402
from main import app  # noqa: E402

_load_path = _REPO / "pipeline" / "load.py"
_spec = importlib.util.spec_from_file_location("civiclens_pipeline_load", _load_path)
assert _spec and _spec.loader
_load_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_load_mod)
load_documents_and_insights = _load_mod.load_documents_and_insights


def main() -> None:
    store = Path(os.environ["DOCUMENT_STORAGE_DIR"])
    store.mkdir(parents=True, exist_ok=True)

    engine = get_engine()
    Session = sessionmaker(bind=engine)

    with Session() as session:
        session.query(Insight).delete()
        session.query(Document).delete()
        session.commit()

    client = TestClient(app)

    payload = b"The council approved longer library hours on Tuesday."
    upload = client.post(
        "/api/documents/upload",
        files={"file": ("council.txt", payload, "text/plain")},
    )
    print("UPLOAD", upload.status_code, upload.json())
    assert upload.status_code == 201, upload.text
    body = upload.json()
    api_id = body["id"]
    assert body["byte_size"] == len(payload)
    assert body["status"] == "ready"

    with Session() as session:
        doc = session.get(Document, api_id)
        assert doc is not None
        assert doc.content_hash == hashlib.sha256(payload).hexdigest()
        assert doc.byte_size == len(payload)
        assert not doc.storage_key.startswith("pipeline/")
        key = doc.storage_key
    assert (store / Path(*key.split("/"))).read_bytes() == payload
    print("API_STORE_OK", key)

    duplicate = client.post(
        "/api/documents/upload",
        files={"file": ("other.txt", payload, "text/plain")},
    )
    print("DUP", duplicate.status_code, duplicate.json())
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["existing_id"] == api_id

    listed = client.get("/api/documents")
    print("LIST", listed.status_code, len(listed.json()))
    assert any(item["id"] == api_id for item in listed.json())

    detail = client.get(f"/api/documents/{api_id}?include_text=true")
    assert detail.status_code == 200
    assert "council" in (detail.json().get("raw_text") or "")

    status = client.get(f"/api/documents/{api_id}/status")
    print("STATUS", status.status_code, status.json())
    assert status.json()["status"] == "ready"

    load_documents_and_insights(
        [
            {
                "filename": "etl-minutes.pdf",
                "source_url": "https://example.gov/minutes.pdf",
                "ingested_at": datetime.now(),
            }
        ],
        [
            {
                "filename": "etl-minutes.pdf",
                "raw_text": "Extracted pipeline text about zoning.",
                "word_count": 5,
                "page_count": 1,
            }
        ],
    )

    with Session() as session:
        pipe = session.query(Document).filter_by(filename="etl-minutes.pdf").one()
        print(
            "PIPE",
            pipe.id,
            pipe.storage_key,
            pipe.content_type,
            pipe.byte_size,
            pipe.content_hash[:12],
        )
        assert pipe.storage_key.startswith("pipeline/")
        assert pipe.content_type == "text/plain"
        expected = b"Extracted pipeline text about zoning."
        assert pipe.byte_size == len(expected)
        assert pipe.content_hash == hashlib.sha256(expected).hexdigest()
        assert (store / Path(*pipe.storage_key.split("/"))).read_bytes() == expected
        pipe_id = pipe.id

    with Session() as session:
        rows = session.query(Document).order_by(Document.id).all()
        print(
            "COEXIST",
            [(row.id, row.source_url, row.storage_key.split("/")[0]) for row in rows],
        )
        assert len(rows) == 2

    with Session() as session:
        session.add(
            Insight(
                document_id=api_id,
                summary="x",
                sentiment_label=None,
                sentiment_score=None,
                model_name="test",
                generated_at=datetime.now(),
            )
        )
        session.commit()

    blocked = client.delete(f"/api/documents/{api_id}")
    print("DEL_INSIGHT", blocked.status_code, blocked.json())
    assert blocked.status_code == 409

    deleted = client.delete(f"/api/documents/{pipe_id}")
    print("DEL_PIPE", deleted.status_code)
    assert deleted.status_code == 204
    with Session() as session:
        assert session.get(Document, pipe_id) is None

    print("STAGE_D_API_PIPELINE_OK")


if __name__ == "__main__":
    main()
