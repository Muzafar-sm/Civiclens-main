import hashlib
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from sqlalchemy import or_
from sqlalchemy.orm import sessionmaker

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv()

_BACKEND_ROOT = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.core.config import get_settings  # noqa: E402
from app.database import get_engine  # noqa: E402
from app.models import Document, Insight  # noqa: E402
from app.storage.local import LocalStorage, build_pipeline_storage_key  # noqa: E402


# Phase 1D.6 ownership guard. API uploads use source_url "upload" and storage
# keys shaped "{uuid}/{file}". Pipeline rows use "pipeline/..." keys, and
# rows that pre-date the ingestion migration were backfilled to "legacy/...".
_UPLOAD_SOURCE = "upload"
_PIPELINE_KEY_PREFIXES = ("pipeline/", "legacy/")


def _find_updatable_pipeline_document(session, filename: str):
    """Return the ownerless pipeline document this run may update, or None.

    A row qualifies only if ALL hold:
    * same filename;
    * ``owner_id IS NULL`` -- a user-owned document (uploaded, or a legacy row
      an operator assigned) is never touched;
    * not an API upload -- ``source_url IS NULL OR source_url <> 'upload'``.
      The explicit IS NULL arm matters: in SQL ``NULL <> 'upload'`` is NULL,
      not true, so legacy rows with no source would otherwise be skipped and
      duplicated;
    * a pipeline/legacy storage key namespace (never an upload key).

    ``FOR UPDATE`` (PostgreSQL) locks the row; a concurrent CLI assignment
    blocks until this run commits, and PostgreSQL re-checks ``owner_id IS
    NULL`` for a row assigned while we waited. Oldest id wins if several
    ownerless pipeline rows share a filename.
    """
    candidates = (
        session.query(Document)
        .filter(
            Document.filename == filename,
            Document.owner_id.is_(None),
            or_(Document.source_url.is_(None), Document.source_url != _UPLOAD_SOURCE),
            or_(
                *[
                    Document.storage_key.startswith(prefix, autoescape=True)
                    for prefix in _PIPELINE_KEY_PREFIXES
                ]
            ),
        )
        .order_by(Document.id.asc())
        .with_for_update()
        .limit(2)
        .all()
    )
    if len(candidates) > 1:
        logger.warning(
            "Several ownerless pipeline documents share filename %r; updating id=%s",
            filename,
            candidates[0].id,
        )
    return candidates[0] if candidates else None


def _validate_ingestion_metadata(ingestion_metadata: list[dict]) -> None:
    """Fail before any write if a row would masquerade as an API upload."""
    for meta in ingestion_metadata:
        if meta.get("source_url") == _UPLOAD_SOURCE:
            raise ValueError(
                f"Pipeline source_url {_UPLOAD_SOURCE!r} is reserved for API uploads "
                f"(filename={meta.get('filename')!r})"
            )


def get_db_session():
    """Return a session for the centralized DATABASE_URL.

    Creating the session does not open a connection. The first query does.
    POSTGRES_* values are not used to choose the database.
    """
    return sessionmaker(bind=get_engine())()


def _store_extracted_text_artifact(filename: str, raw_text: Optional[str]) -> tuple[str, str, int, str]:
    """Persist extracted text as a real filesystem object.

    This stores UTF-8 extracted text under the ``pipeline/`` key namespace.
    It is not the original source PDF/file. SHA-256 and byte_size describe
    these exact artifact bytes. API uploads use a different key shape and hash
    the original uploaded bytes instead.
    """
    data = (raw_text or "").encode("utf-8")
    storage_key = build_pipeline_storage_key(filename)
    storage = LocalStorage(get_settings().document_storage_dir)
    storage.put(storage_key, data)
    return (
        storage_key,
        hashlib.sha256(data).hexdigest(),
        len(data),
        "text/plain",
    )


def load_documents_and_insights(
    ingestion_metadata: list[dict],
    extraction_results: list[dict],
    insights_data: Optional[list[dict]] = None
):
    """Load documents and insights into PostgreSQL.

    ETL documents are always ownerless (owner_id NULL) and therefore invisible
    to every user until an operator explicitly assigns them. The loader only
    ever updates ownerless pipeline rows; see _find_updatable_pipeline_document.
    """
    _validate_ingestion_metadata(ingestion_metadata)
    session = get_db_session()
    insights_data = insights_data or []
    created_keys: list[str] = []
    storage = LocalStorage(get_settings().document_storage_dir)

    try:
        for ingest_meta in ingestion_metadata:
            filename = ingest_meta["filename"]
            
            existing_doc = _find_updatable_pipeline_document(session, filename)
            
            extraction_data = next(
                (er for er in extraction_results if er["filename"] == filename),
                None
            )
            
            if existing_doc:
                logger.info(f"Updating existing document: {filename}")
                existing_doc.source_url = ingest_meta["source_url"]
                existing_doc.ingested_at = ingest_meta["ingested_at"]
                existing_doc.updated_at = datetime.now()
                if extraction_data:
                    existing_doc.raw_text = extraction_data["raw_text"]
                    existing_doc.word_count = extraction_data["word_count"]
                    existing_doc.page_count = extraction_data["page_count"]
            else:
                logger.info(f"Inserting new document: {filename}")
                raw_text = extraction_data["raw_text"] if extraction_data else None
                storage_key, content_hash, byte_size, content_type = (
                    _store_extracted_text_artifact(filename, raw_text)
                )
                created_keys.append(storage_key)
                now = datetime.now()
                doc = Document(
                    filename=filename,
                    source_url=ingest_meta["source_url"],
                    ingested_at=ingest_meta["ingested_at"],
                    raw_text=raw_text,
                    word_count=extraction_data["word_count"] if extraction_data else None,
                    page_count=extraction_data["page_count"] if extraction_data else None,
                    status="ready",
                    storage_key=storage_key,
                    content_type=content_type,
                    byte_size=byte_size,
                    content_hash=content_hash,
                    error_message=None,
                    updated_at=now,
                    owner_id=None,  # ETL documents stay ownerless
                )
                session.add(doc)
                session.flush()
                
                doc_id = doc.id
                for insight in insights_data:
                    if insight.get("filename") == filename:
                        insight_entry = Insight(
                            document_id=doc_id,
                            summary=insight.get("summary"),
                            sentiment_label=insight.get("sentiment_label"),
                            sentiment_score=insight.get("sentiment_score"),
                            model_name=insight.get("model_name"),
                            generated_at=datetime.now()
                        )
                        session.add(insight_entry)
        
        session.commit()
        logger.info("Data loaded successfully into PostgreSQL")
    except Exception as e:
        session.rollback()
        for key in created_keys:
            try:
                storage.delete(key)
            except Exception:
                logger.exception("Failed to clean up pipeline artifact %s after DB error", key)
        logger.error(f"Failed to load data: {e}")
        raise
    finally:
        session.close()


if __name__ == "__main__":
    sample_ingest_meta = [
        {"filename": "test.pdf", "source_url": "local", "ingested_at": datetime.now()}
    ]
    sample_extraction = [
        {"filename": "test.pdf", "raw_text": "Test text", "word_count": 2, "page_count": 1}
    ]
    load_documents_and_insights(sample_ingest_meta, sample_extraction)
