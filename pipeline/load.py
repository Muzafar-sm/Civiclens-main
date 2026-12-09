import hashlib
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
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
    """Load documents and insights into PostgreSQL."""
    session = get_db_session()
    insights_data = insights_data or []
    created_keys: list[str] = []
    storage = LocalStorage(get_settings().document_storage_dir)

    try:
        for ingest_meta in ingestion_metadata:
            filename = ingest_meta["filename"]
            
            existing_doc = session.query(Document).filter_by(filename=filename).first()
            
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
