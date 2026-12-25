"""Isolated PostgreSQL verification of every migration and of document deletion.

1. A fresh database reaches head and matches the models and the expected indexes.
2. Rows created at each earlier revision survive the upgrade to head.
3. Every single step down and up again works with data, and gives the same schema.
4. Deleting a document is atomic, audited, and safe against concurrent work.

Uses a throwaway cluster on 127.0.0.1:55435 (see pg_cluster.py). No OpenAI calls.

Usage (from backend/): python scripts/stage_1d5_pg_verify.py [--pg-bin DIR]
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from pg_cluster import pg_bin_argument, temporary_cluster  # noqa: E402

PREVIOUS = "add_questions"  # head before questions about one document
INDEXES = {
    "documents": {
        "documents_pkey", "idx_documents_content_hash", "idx_documents_ingested_at",
        "ix_documents_owner_ingested", "ix_documents_storage_key",
        "uq_documents_id_owner", "uq_documents_owner_content_hash",
    },
    "document_chunks": {
        "document_chunks_pkey", "ix_document_chunks_owner", "ix_document_chunks_tsv",
        "uq_document_chunks_ordinal",
    },
    "questions": {
        "questions_pkey", "ix_questions_active", "ix_questions_document", "ix_questions_owner",
    },
    "question_sources": {"question_sources_pkey", "ix_question_sources_document"},
    "insights": {
        "insights_pkey", "idx_insights_document_id", "idx_insights_document_id_generated_at",
        "ix_insights_queued", "uq_insights_one_active_per_document",
    },
    "users": {"users_pkey", "ix_users_email"},
    "user_sessions": {
        "user_sessions_pkey", "ix_user_sessions_token_hash", "ix_user_sessions_user_id",
    },
    "login_throttle": {"login_throttle_pkey"},
    "audit_events": {
        "audit_events_pkey", "ix_audit_events_occurred_at", "ix_audit_events_target",
    },
}


def check(ok, label):
    if not ok:
        raise AssertionError(label)
    print(f"  OK  {label}", flush=True)


def verify(pg_bin: Path, server: str) -> None:
    import psycopg2
    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(config)
    chain = [r.revision for r in reversed(list(script.walk_revisions()))]
    head = script.get_current_head()

    admin = psycopg2.connect(server)
    admin.autocommit = True

    def new_database(name):
        admin.cursor().execute(f"CREATE DATABASE {name}")
        url = server.rsplit("/", 1)[0] + f"/{name}"
        conn = psycopg2.connect(url)
        conn.autocommit = True
        return url, conn.cursor()

    def alembic(url, action, *args):
        from app.core.config import get_settings

        os.environ["DATABASE_URL"] = url
        get_settings.cache_clear()
        getattr(command, action)(config, *args)

    def schema(url):
        """The schema as SQL, without pg_dump's random \\restrict token."""
        dump = subprocess.run([str(pg_bin / "pg_dump"), "--schema-only", "--no-owner", url],
                              check=True, capture_output=True, text=True).stdout
        return re.sub(r"(?m)^\\(un)?restrict .*$", "", dump)

    def insert_document(cur, key, **extra):
        """Insert with whatever columns the current revision has."""
        cur.execute("SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='documents'")
        present = {row[0] for row in cur.fetchall()}
        row = {"filename": f"{key}.txt", "ingested_at": "2026-01-02 03:04:05",
               "raw_text": f"text {key}", "status": "ready", "storage_key": key,
               "byte_size": 1, "content_hash": key, "updated_at": "2026-01-02 03:04:05"} | extra
        row = {k: v for k, v in row.items() if k in present}
        cur.execute(f"INSERT INTO documents ({','.join(row)}) "
                    f"VALUES ({','.join(['%s'] * len(row))}) RETURNING id", list(row.values()))
        return cur.fetchone()[0]

    print("== fresh database")
    fresh, cur = new_database("fresh")
    alembic(fresh, "upgrade", "head")
    alembic(fresh, "check")
    check(True, f"{len(chain)} migrations reach {head}; models and schema agree")
    for table, expected in INDEXES.items():
        cur.execute("SELECT indexname, indexdef FROM pg_indexes WHERE tablename=%s", (table,))
        found = dict(cur.fetchall())
        check(set(found) == expected, f"{table}: exactly the {len(expected)} expected indexes")
        if table == "insights":
            active = found["uq_insights_one_active_per_document"]
            check("UNIQUE" in active and "queued" in active and "processing" in active,
                  "active-analysis index is unique and covers queued and processing")
    fresh_schema = schema(fresh)

    doc = insert_document(cur, "unique")
    for first in ("queued", "processing"):
        for second in ("queued", "processing"):
            cur.execute("DELETE FROM insights")
            sql = ("INSERT INTO insights (document_id, generated_at, analysis_status) "
                   "VALUES (%s, now(), %s)")
            cur.execute(sql, (doc, first))
            try:
                cur.execute(sql, (doc, second))
                raise AssertionError(f"{first} + {second} was accepted")
            except psycopg2.errors.UniqueViolation:
                pass
    check(True, "a second active analysis is refused for all four status pairs")

    print("== rows from every earlier revision survive the upgrade")
    old, cur = new_database("old")
    documents = []
    for revision in chain[:-1]:
        alembic(old, "upgrade", revision)
        documents.append(insert_document(cur, f"at_{revision}"))
        cur.execute("INSERT INTO insights (document_id, summary, generated_at) "
                    "VALUES (%s, 'pipeline', now())", (documents[-1],))
    check(chain[-2] == PREVIOUS, f"previous supported schema is {PREVIOUS}")
    payload = {"topics": ["verify"]}
    for status in ("completed", "failed", "processing"):
        cur.execute("INSERT INTO insights (document_id, generated_at, analysis_status, "
                    "result_json) VALUES (%s, now(), %s, %s)",
                    (documents[0], status, json.dumps(payload) if status == "completed" else None))
    data = ("SELECT id, document_id, summary, analysis_status, result_json FROM insights "
            "ORDER BY id", "SELECT id, filename, raw_text FROM documents ORDER BY id")

    def contents():
        rows = []
        for query in data:
            cur.execute(query)
            rows.append(cur.fetchall())
        return rows

    before = contents()
    alembic(old, "upgrade", "head")
    check(contents() == before, f"{len(before[1])} documents and {len(before[0])} insights unchanged")
    check(schema(old) == fresh_schema, "upgraded schema is identical to a fresh one")

    print("== each step down and up again, with data")
    for lower in reversed(chain[:-1]):
        alembic(old, "downgrade", lower)
        cur.execute("SELECT count(*) FROM documents")
        kept_documents = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM insights")
        check((kept_documents, cur.fetchone()[0]) == (len(before[1]), len(before[0])),
              f"down to {lower}: all rows kept")
    alembic(old, "upgrade", "head")
    check(schema(old) == fresh_schema, "down to the first revision and back: identical schema")
    alembic(old, "downgrade", "base")
    cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public' "
                "AND table_name <> 'alembic_version'")
    check(cur.fetchone()[0] == 0, "down to base removes every table")

    with tempfile.TemporaryDirectory(prefix="civiclens_files_") as files:
        verify_deletion(fresh, files)


def verify_deletion(url: str, files: str) -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from app.auth.users import create_user
    from app.models import Insight
    from app.services.document_analysis import (
        DocumentNotFoundError,
        claim_next_insight,
        renew_lease,
        request_analysis,
        AnalysisLeaseLostError,
    )
    from app.services.ingestion import DocumentConflictError, delete_document, ingest_upload
    from app.storage.local import LocalStorage

    print("== document deletion")
    engine = create_engine(url)
    Session = sessionmaker(bind=engine)
    storage = LocalStorage(files)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM insights"))
    with Session() as db:
        owner = create_user(db, email="a@example.test", password="a long test password", actor="t").id
        db.commit()

    def upload(content):
        with Session() as db:
            document = ingest_upload(db, filename="d.txt", content_type="text/plain",
                                     data=content.encode(), owner_id=owner, storage=storage)
            return document.id, document.storage_key

    def scalar(sql, **params):
        with engine.connect() as conn:
            return conn.execute(text(sql), params).scalar_one()

    def rows(doc_id):
        return (scalar("SELECT count(*) FROM documents WHERE id=:d", d=doc_id),
                scalar("SELECT count(*) FROM insights WHERE document_id=:d", d=doc_id),
                scalar("SELECT count(*) FROM audit_events WHERE action='document.delete' "
                       "AND target_id=:d", d=str(doc_id)))

    doc_id, key = upload("first")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO insights (document_id, generated_at, analysis_status) "
                          "VALUES (:d, now(), 'completed'), (:d, now(), 'failed')"), {"d": doc_id})

    class Broken(Exception):
        pass

    # The last statement before the commit fails: nothing at all may be lost.
    with Session() as db:
        original = db.commit
        db.commit = lambda: (_ for _ in ()).throw(Broken())
        try:
            delete_document(db, doc_id, owner, storage)
            raise AssertionError("commit failure was swallowed")
        except Broken:
            db.commit = original
    check(rows(doc_id) == (1, 2, 0) and storage.exists(key),
          "failed commit: document, analyses and file all remain, no audit event")
    with Session() as db:
        delete_document(db, doc_id, owner, storage)
    check(rows(doc_id) == (0, 0, 1) and not storage.exists(key),
          "success: document, analyses and file gone, one audit event")

    doc_id, _ = upload("running")
    with Session() as worker, Session() as db:
        request_analysis(db, doc_id, owner_id=owner)
        job = claim_next_insight(worker)
        try:
            delete_document(db, doc_id, owner, storage)
            raise AssertionError("deleted during a running analysis")
        except DocumentConflictError:
            db.rollback()
        check(rows(doc_id)[:2] == (1, 1), "refused while an analysis is running")
        # As if the worker claimed between the delete's check and its commit.
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM insights WHERE id=:i"), {"i": job.id})
        try:
            renew_lease(worker, job.id, 300, attempt=job.attempts)
            raise AssertionError("worker continued without its job")
        except AnalysisLeaseLostError:
            check(True, "a worker whose job was deleted stops before its next paid call")

    outcomes = {"deleted first": 0, "queued first": 0}
    for i in range(40):
        doc_id, _ = upload(f"race {i}")
        errors, not_found = [], []
        gate = threading.Barrier(2)

        def ask():
            with Session() as db:
                gate.wait()
                time.sleep(0.004 * (i % 4))
                try:
                    request_analysis(db, doc_id, owner_id=owner)
                except DocumentNotFoundError:
                    not_found.append(1)
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

        def remove():
            with Session() as db:
                gate.wait()
                time.sleep(0.004 * ((i // 4) % 4))
                try:
                    delete_document(db, doc_id, owner, storage)
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

        pair = [threading.Thread(target=ask), threading.Thread(target=remove)]
        for t in pair:
            t.start()
        for t in pair:
            t.join()
        if errors or rows(doc_id) != (0, 0, 1):
            raise AssertionError(f"race {i}: {errors!r} {rows(doc_id)}")
        outcomes["deleted first" if not_found else "queued first"] += 1
    check(True, f"delete racing a new analysis x40: no error, no leftover rows {outcomes}")
    with Session() as db:
        check(db.query(Insight).count() == 0, "no orphaned analyses")
    engine.dispose()


def main() -> None:
    pg_bin = pg_bin_argument()
    with temporary_cluster(pg_bin, 55435) as server:
        verify(pg_bin, server)
    print("\nALL MIGRATION AND DELETION CHECKS PASSED")


if __name__ == "__main__":
    main()
