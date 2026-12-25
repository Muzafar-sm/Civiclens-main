"""Isolated PostgreSQL verification for the Phase 1F job queue.

Uses a throwaway cluster on 127.0.0.1:55437 (see pg_cluster.py) and a
local stub in place of OpenAI. Real ``python -m app.worker`` processes are
started and killed. Nothing is paid for.

Usage (from backend/): python scripts/stage_1f_pg_verify.py [--pg-bin DIR]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from pg_cluster import pg_bin_argument, temporary_cluster  # noqa: E402

PORT = 55437
TEXT = "The council approved the library hours for evenings."
ANSWER = {
    "executive_summary": "Council approved the library hours.",
    "key_findings": [{"title": "Hours", "description": "Extended.",
                      "supporting_evidence": "approved the library hours",
                      "source_location": None, "confidence": None}],
    "entities": [], "important_dates_and_figures": [], "topics": ["libraries"],
}


class Stub(BaseHTTPRequestHandler):
    """Answers like chat completions; ``delay`` holds a call open."""

    calls = 0
    delay = 0.0
    prompts: list[str] = []

    def do_POST(self):  # noqa: N802
        type(self).calls += 1
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.prompts.append(request["messages"][1]["content"])
        time.sleep(self.delay)
        body = json.dumps({
            "id": "x", "object": "chat.completion", "created": 0, "model": "stub",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps(ANSWER)}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16},
        }).encode()
        try:
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the worker was killed

    def log_message(self, *_):
        pass


def check(ok, label):
    if not ok:
        raise AssertionError(label)
    print(f"  OK  {label}", flush=True)


def alembic(*args):
    subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, check=True,
                   capture_output=True)


def start_worker():
    return subprocess.Popen([sys.executable, "-m", "app.worker"], cwd=BACKEND,
                            stderr=subprocess.DEVNULL)


def verify(url: str) -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from app.models import AuditEvent, Document, Insight, User
    from app.models.types import utcnow
    from app.services.document_analysis import (
        AnalysisInProgressError,
        claim_next_insight,
        request_analysis,
    )

    from app.services.limits import DailyLimitError

    engine = create_engine(url, pool_size=20)
    Session = sessionmaker(bind=engine)

    def sql(statement, **params):
        with engine.begin() as conn:
            result = conn.execute(text(statement), params)
            return result.fetchall() if result.returns_rows else None

    print("== migration with existing rows")
    alembic("upgrade", "add_insight_processing_lease")
    now = datetime.now()
    sql("""INSERT INTO documents (filename, ingested_at, raw_text, status, storage_key,
           byte_size, content_hash, updated_at)
           VALUES ('old', :n, 't', 'ready', 'old', 1, 'h', :n)""", n=now)
    for status in ("completed", "processing", None):
        sql("INSERT INTO insights (document_id, generated_at, analysis_status) VALUES (1, :n, :s)",
            n=now, s=status)
    alembic("upgrade", "head")
    check(sql("SELECT analysis_status, attempts FROM insights ORDER BY id")
          == [("completed", 0), ("processing", 0), (None, 0)], "existing insights unchanged")
    sql("UPDATE insights SET analysis_status='failed' WHERE analysis_status='processing'")
    sql("INSERT INTO insights (document_id, generated_at, analysis_status) VALUES (1,:n,'queued')",
        n=now)
    alembic("downgrade", "add_insight_processing_lease")
    check(sql("SELECT analysis_status FROM insights ORDER BY id DESC LIMIT 1") == [("failed",)],
          "downgrade marks a queued job failed and keeps the row")
    alembic("upgrade", "head")
    alembic("check")
    check(True, "models match the migrated schema")

    with Session() as db:
        user = User(email="u@example.test", password_hash="x", created_at=utcnow(),
                    updated_at=utcnow(), password_changed_at=utcnow())
        db.add(user)
        db.flush()
        docs = [Document(filename=f"{i}", source_url="upload", ingested_at=now, raw_text=TEXT,
                         status="ready", storage_key=f"k{i}", byte_size=1, content_hash=f"c{i}",
                         updated_at=now, owner_id=user.id) for i in range(60)]
        db.add_all(docs)
        db.commit()
        uid, ids = user.id, [d.id for d in docs]

    def request(doc_id):
        with Session() as db:
            try:
                return request_analysis(db, doc_id, owner_id=uid).id
            except (AnalysisInProgressError, DailyLimitError) as exc:
                return type(exc).__name__

    pool = ThreadPoolExecutor(12)
    print("== concurrency")
    same = Counter(type(r).__name__ for r in pool.map(request, [ids[0]] * 12))
    check(same == {"int": 1, "str": 11}, "12 simultaneous requests for one document queue 1 job")
    results = Counter(type(r).__name__ for r in pool.map(request, ids[1:]))
    check(results == {"int": 49, "str": 10}, "daily limit of 50 is exact under concurrency")

    def claim_all(_):
        got = []
        with Session() as db:
            while (row := claim_next_insight(db)) is not None:
                got.append(row.id)
        return got

    claimed = [i for part in pool.map(claim_all, range(12)) for i in part]
    check(len(claimed) == 50 == len(set(claimed)), "12 claimers take 50 jobs once each")
    check(sql("SELECT count(*) FROM insights WHERE attempts=1") == [(50,)], "one attempt each")

    print("== worker processes")
    sql("UPDATE insights SET analysis_status='queued', attempts=0 WHERE attempts=1")
    with Session() as db:
        db.query(AuditEvent).delete()
        db.commit()
    workers = [start_worker() for _ in range(3)]

    def wait_for(statement, expected, seconds=40):
        end = time.time() + seconds
        while time.time() < end:
            if sql(statement) == expected:
                return True
            time.sleep(0.2)
        print("  last value:", sql(statement))
        return False

    try:
        check(wait_for("SELECT count(*) FROM insights WHERE analysis_status='completed' "
                       "AND attempts=1 AND input_tokens=11", [(50,)]), "3 workers finish 50 jobs")
        check(Stub.calls == 50, "exactly 50 provider calls")
    finally:
        for w in workers:
            w.kill()
            w.wait()

    print("== crash recovery")
    Stub.calls, Stub.delay = 0, 60.0
    job = request(ids[-1])
    victim = start_worker()
    try:
        check(wait_for(f"SELECT analysis_status FROM insights WHERE id={job}", [("processing",)]),
              "worker claimed the job")
        end = time.time() + 20
        while not Stub.calls and time.time() < end:
            time.sleep(0.1)
        check(Stub.calls == 1, "provider call in flight")
    finally:
        victim.kill()
        victim.wait()
    Stub.delay = 0.0
    # Expire the lease now instead of waiting five minutes.
    sql(f"UPDATE insights SET lease_expires_at = now() - interval '1 second' WHERE id={job}")
    rescuer = start_worker()
    try:
        check(wait_for(f"SELECT analysis_status, attempts FROM insights WHERE id={job}",
                       [("completed", 2)]), "killed job is finished by a new worker")
    finally:
        rescuer.kill()
        rescuer.wait()
    check(sql("SELECT count(*) FROM audit_events WHERE action='insight.requeue_abandoned'")
          == [(1,)], "requeue is audited once")

    print("== 100-page report, worker killed part-way")
    pages = "\n\n".join(
        "\n".join(f"Item {p}.{i} {TEXT} Ward {p}-{i} was heard." for i in range(34))
        for p in range(100)
    )
    with Session() as db:
        db.query(AuditEvent).delete()
        document = Document(filename="long", source_url="upload", ingested_at=now,
                            raw_text=pages, status="ready", storage_key="long",
                            byte_size=len(pages), content_hash="long", updated_at=now,
                            owner_id=uid)
        db.add(document)
        db.commit()
        long_id = document.id
    Stub.calls, Stub.delay = 0, 0.05
    Stub.prompts.clear()
    job = request(long_id)
    victim = start_worker()
    try:
        check(wait_for(f"SELECT progress_done >= 40 FROM insights WHERE id={job}", [(True,)]),
              "40 parts finished and saved")
    finally:
        victim.kill()
        victim.wait()
    time.sleep(0.2)
    done, total, status = sql("SELECT progress_done, progress_total, analysis_status "
                              f"FROM insights WHERE id={job}")[0]
    before = Stub.calls
    check(status == "processing" and done < total, f"killed after {done} of {total} calls")
    sql(f"UPDATE insights SET lease_expires_at = now() - interval '1 second' WHERE id={job}")
    rescuer = start_worker()
    try:
        check(wait_for(f"SELECT analysis_status, attempts, progress_done FROM insights "
                       f"WHERE id={job}", [("completed", 2, total)]), "a new worker finishes it")
    finally:
        rescuer.kill()
        rescuer.wait()
    check(Stub.calls <= total + 1 and len(set(Stub.prompts)) == total,
          f"{Stub.calls} calls for {total} parts ({before} before the kill): "
          "at most the interrupted call was repeated")
    pool.shutdown()
    engine.dispose()


def main() -> None:
    stub = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    with temporary_cluster(pg_bin_argument(), PORT) as url:
        os.environ.update(
            DATABASE_URL=url, OPENAI_API_KEY="stub",
            # About one part per page, whatever the defaults and prices are.
            ANALYSIS_CHUNK_SIZE="4000", ANALYSIS_MAX_COST_USD="10",
            OPENAI_BASE_URL=f"http://127.0.0.1:{stub.server_port}/v1",
        )
        verify(url)
    print("\nALL PHASE 1F POSTGRES CHECKS PASSED")


if __name__ == "__main__":
    main()
