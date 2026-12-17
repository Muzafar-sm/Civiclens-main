"""Isolated PostgreSQL verification for Phase 1D.5 migrations and Insight schema.

Creates a disposable Docker Postgres on host port 55435, applies Alembic to head,
validates JSONB/columns/indexes/legacy compatibility, then stops and removes the
container (named volume removed explicitly for this disposable project only).

Does not touch other Compose projects, EDABIP, or shared volumes.
Requires Docker Desktop. Does not call OpenAI.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
CONTAINER = "civiclens_1d5_pg_verify"
VOLUME = "civiclens_1d5_pg_verify_data"
HOST_PORT = "55435"
DB_URL = f"postgresql://civiclens:civiclens@127.0.0.1:{HOST_PORT}/civiclens_1d5"


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    print("+", " ".join(cmd))
    return subprocess.run(cmd, check=True, text=True, capture_output=True, **kwargs)


def wait_ready(timeout: float = 60.0) -> None:
    import psycopg2

    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            conn = psycopg2.connect(DB_URL)
            conn.close()
            return
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1)
    raise RuntimeError(f"Postgres not ready: {last}")


def main() -> int:
    # Ensure previous disposable container is gone.
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    subprocess.run(["docker", "volume", "rm", "-f", VOLUME], capture_output=True)

    run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            CONTAINER,
            "-e",
            "POSTGRES_USER=civiclens",
            "-e",
            "POSTGRES_PASSWORD=civiclens",
            "-e",
            "POSTGRES_DB=civiclens_1d5",
            "-p",
            f"{HOST_PORT}:5432",
            "-v",
            f"{VOLUME}:/var/lib/postgresql/data",
            "postgres:15",
        ]
    )
    try:
        wait_ready()
        env = os.environ.copy()
        env["DATABASE_URL"] = DB_URL
        upgrade = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=str(BACKEND),
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        print(upgrade.stdout)
        print(upgrade.stderr)

        heads = subprocess.run(
            [sys.executable, "-m", "alembic", "heads"],
            cwd=str(BACKEND),
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        print("HEADS:", heads.stdout.strip())
        assert "add_insights_processing_unique" in heads.stdout

        current = subprocess.run(
            [sys.executable, "-m", "alembic", "current"],
            cwd=str(BACKEND),
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        print("CURRENT:", current.stdout.strip())
        assert "add_insights_processing_unique" in current.stdout

        import psycopg2
        from psycopg2.extras import Json

        conn = psycopg2.connect(DB_URL)
        conn.autocommit = True
        cur = conn.cursor()

        cur.execute(
            """
            SELECT column_name, data_type, udt_name
            FROM information_schema.columns
            WHERE table_name = 'insights'
            ORDER BY ordinal_position
            """
        )
        columns = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
        for name in (
            "result_json",
            "analysis_status",
            "provider",
            "prompt_version",
            "input_hash",
            "error_message",
            "completed_at",
        ):
            assert name in columns, name
        assert columns["result_json"][1] == "jsonb", columns["result_json"]

        cur.execute(
            """
            SELECT indexname, indexdef
            FROM pg_indexes
            WHERE tablename = 'insights'
            """
        )
        indexes = {row[0]: row[1] for row in cur.fetchall()}
        assert "idx_insights_document_id_generated_at" in indexes
        assert "uq_insights_one_processing_per_document" in indexes
        assert "WHERE" in indexes["uq_insights_one_processing_per_document"]
        assert "processing" in indexes["uq_insights_one_processing_per_document"]

        now = datetime.now()
        cur.execute(
            """
            INSERT INTO documents (
              filename, source_url, ingested_at, raw_text, word_count, page_count,
              status, storage_key, content_type, byte_size, content_hash,
              error_message, updated_at
            ) VALUES (
              %s, %s, %s, %s, %s, %s,
              %s, %s, %s, %s, %s,
              %s, %s
            ) RETURNING id
            """,
            (
                "verify.txt",
                "upload",
                now,
                "legacy and analysis text",
                4,
                1,
                "ready",
                "verify/key.txt",
                "text/plain",
                20,
                "hash-1d5-verify",
                None,
                now,
            ),
        )
        doc_id = cur.fetchone()[0]

        # Legacy pipeline-style Insight (nullable analysis columns).
        cur.execute(
            """
            INSERT INTO insights (
              document_id, summary, sentiment_label, sentiment_score,
              model_name, generated_at
            ) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id
            """,
            (doc_id, "pipeline summary", "neutral", 0.0, "pipeline", now),
        )
        legacy_id = cur.fetchone()[0]
        cur.execute(
            "SELECT analysis_status, result_json, provider FROM insights WHERE id = %s",
            (legacy_id,),
        )
        legacy = cur.fetchone()
        assert legacy == (None, None, None)

        # Engine Insight with JSONB payload.
        payload = {
            "executive_summary": "Verified summary",
            "key_findings": [],
            "entities": [],
            "important_dates_and_figures": [],
            "topics": ["verify"],
        }
        cur.execute(
            """
            INSERT INTO insights (
              document_id, summary, model_name, generated_at,
              result_json, analysis_status, provider, prompt_version,
              input_hash, completed_at
            ) VALUES (
              %s, %s, %s, %s,
              %s, %s, %s, %s,
              %s, %s
            ) RETURNING id
            """,
            (
                doc_id,
                "Verified summary",
                "gpt-4o-mini",
                now,
                Json(payload),
                "completed",
                "openai",
                "document-analysis-v1",
                "c" * 64,
                now,
            ),
        )
        engine_id = cur.fetchone()[0]
        cur.execute("SELECT result_json FROM insights WHERE id = %s", (engine_id,))
        stored = cur.fetchone()[0]
        assert stored["topics"] == ["verify"]

        # Partial unique: one processing row OK; second fails.
        cur.execute(
            """
            INSERT INTO insights (
              document_id, summary, model_name, generated_at,
              analysis_status, provider, prompt_version, input_hash
            ) VALUES (%s, NULL, %s, %s, 'processing', %s, %s, %s)
            """,
            (doc_id, "m", now, "openai", "document-analysis-v1", "d" * 64),
        )
        try:
            cur.execute(
                """
                INSERT INTO insights (
                  document_id, summary, model_name, generated_at,
                  analysis_status, provider, prompt_version, input_hash
                ) VALUES (%s, NULL, %s, %s, 'processing', %s, %s, %s)
                """,
                (doc_id, "m", now, "openai", "document-analysis-v1", "e" * 64),
            )
            raise AssertionError("expected unique violation")
        except psycopg2.Error as exc:
            assert "uq_insights_one_processing_per_document" in str(exc) or exc.pgcode == "23505"

        print(
            json.dumps(
                {
                    "ok": True,
                    "head": "add_insights_processing_unique",
                    "document_id": doc_id,
                    "legacy_insight_id": legacy_id,
                    "engine_insight_id": engine_id,
                    "result_json_udt": columns["result_json"][1],
                    "indexes": sorted(indexes),
                },
                indent=2,
            )
        )
        cur.close()
        conn.close()
        return 0
    finally:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
        subprocess.run(["docker", "volume", "rm", "-f", VOLUME], capture_output=True)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print("VERIFY FAILED:", exc, file=sys.stderr)
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
        subprocess.run(["docker", "volume", "rm", "-f", VOLUME], capture_output=True)
        raise SystemExit(1)
