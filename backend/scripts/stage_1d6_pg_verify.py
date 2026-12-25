"""Isolated PostgreSQL verification for the Phase 1D.6 auth/ownership migration.

Starts a throwaway PostgreSQL cluster with the locally installed binaries
(``initdb`` + ``pg_ctl``) in a temporary directory, bound to 127.0.0.1 on a
private port. It never connects to the machine's existing PostgreSQL service,
Docker, EDABIP or any shared volume. The temporary cluster directory is
deleted at the end. No OpenAI calls.

Usage (from backend/):
    python scripts/stage_1d6_pg_verify.py [--pg-bin "C:/Program Files/PostgreSQL/17/bin"]
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

PORT = "55436"
DB = "civiclens_1d6_verify"
USER = "civiclens_verify"
URL = f"postgresql://{USER}@127.0.0.1:{PORT}/{DB}"
PRE = "add_insights_processing_unique"
HEAD = "add_question_document"
OWNERSHIP = "add_users_sessions_ownership"


def sh(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd))
    return subprocess.run(cmd, check=True, text=True, capture_output=True, **kw)


def alembic(*args):
    env = os.environ.copy()
    env["DATABASE_URL"] = URL
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND), env=env, text=True, capture_output=True,
    )
    if result.returncode != 0:
        print(result.stdout, result.stderr)
        raise RuntimeError(f"alembic {' '.join(args)} failed")
    return result.stdout + result.stderr


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    print(f"  OK  {label}")


def seed_legacy(cur):
    now = datetime(2026, 1, 1, 12, 0, 0)
    rows = [
        ("legacy-a.pdf", "upload", "dup-hash"),
        ("legacy-b.pdf", "upload", "dup-hash"),  # pre-existing duplicate hash
        ("etl-minutes.pdf", None, "etl-hash"),  # ETL row with NULL source_url
        ("etl-report.pdf", "https://council.example/r.pdf", "etl-hash-2"),
    ]
    ids = []
    for i, (name, source, h) in enumerate(rows):
        cur.execute(
            """INSERT INTO documents (filename, source_url, ingested_at, raw_text,
               word_count, page_count, status, storage_key, content_type, byte_size,
               content_hash, error_message, updated_at)
               VALUES (%s,%s,%s,'legacy text',2,1,'ready',%s,'text/plain',10,%s,NULL,%s)
               RETURNING id""",
            (name, source, now, f"legacy/{i}", h, now),
        )
        ids.append(cur.fetchone()[0])
    cur.execute(
        """INSERT INTO insights (document_id, summary, generated_at, analysis_status)
           VALUES (%s, 'legacy pipeline insight', %s, NULL)""",
        (ids[0], now),
    )
    # A pre-lease 'processing' row (crashed analysis before Stage 4).
    cur.execute(
        """INSERT INTO insights (document_id, generated_at, analysis_status, provider)
           VALUES (%s, %s, 'processing', 'openai')""",
        (ids[3], now),
    )
    return ids


def verify(pg_bin: Path) -> None:
    import psycopg2
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    conn = psycopg2.connect(f"postgresql://{USER}@127.0.0.1:{PORT}/postgres")
    conn.autocommit = True
    conn.cursor().execute(f"CREATE DATABASE {DB}")
    conn.close()

    print("\n== upgrade to pre-1D.6 revision and seed legacy data")
    alembic("upgrade", PRE)
    conn = psycopg2.connect(URL)
    conn.autocommit = True
    cur = conn.cursor()
    legacy_ids = seed_legacy(cur)

    print("\n== upgrade to head")
    alembic("upgrade", "head")
    check(HEAD in alembic("current"), f"alembic current is {HEAD}")

    cur.execute("SELECT count(*), count(owner_id) FROM documents")
    total, owned = cur.fetchone()
    check(total == 4 and owned == 0, "all 4 legacy documents kept, none assigned")
    cur.execute("SELECT count(*) FROM insights")
    check(cur.fetchone()[0] == 2, "legacy and pre-lease processing insights kept")

    cur.execute(
        """SELECT table_name, column_name, data_type FROM information_schema.columns
           WHERE table_name IN ('users','user_sessions','login_throttle','audit_events')
             AND column_name LIKE '%%_at'"""
    )
    types = {r[2] for r in cur.fetchall()}
    check(types == {"timestamp with time zone"}, "auth timestamps are timestamptz")

    cur.execute(
        """SELECT is_nullable FROM information_schema.columns
           WHERE table_name='documents' AND column_name='owner_id'"""
    )
    check(cur.fetchone()[0] == "YES", "documents.owner_id is nullable")

    cur.execute(
        """SELECT conname, confdeltype FROM pg_constraint
           WHERE contype='f' AND conrelid IN ('documents'::regclass,'user_sessions'::regclass)"""
    )
    fks = dict(cur.fetchall())
    check(fks.get("fk_documents_owner_id_users") == "r", "documents FK is ON DELETE RESTRICT")
    check("c" in fks.values(), "user_sessions FK is ON DELETE CASCADE")

    cur.execute(
        "SELECT indexdef FROM pg_indexes WHERE indexname='uq_documents_owner_content_hash'"
    )
    indexdef = cur.fetchone()[0]
    check("UNIQUE" in indexdef and "owner_id IS NOT NULL" in indexdef,
          "partial unique (owner_id, content_hash) index")

    cur.execute("SELECT jsonb_typeof('{}'::jsonb)")  # sanity
    cur.execute(
        """SELECT data_type FROM information_schema.columns
           WHERE table_name='audit_events' AND column_name='details'"""
    )
    check(cur.fetchone()[0] == "jsonb", "audit_events.details is JSONB")

    print("\n== application services against PostgreSQL")
    engine = create_engine(URL)
    Session = sessionmaker(bind=engine)

    from app.auth import throttle
    from app.auth.authentication import login
    from app.auth.exceptions import InvalidCredentialsError
    from app.auth.sessions import resolve_session
    from app.auth.users import create_user, deactivate_user
    from app.core.config import Settings
    from app.models import AuditEvent, Document, User
    from app.services.ownership import (
        ASSIGNED, DUPLICATE_CONFLICT, assign_documents, list_unowned_documents,
    )

    settings = Settings(_env_file=None, login_max_failures=100, login_ip_max_failures=1000)

    with Session() as db:
        alice = create_user(db, email="alice@example.test",
                            password="alice long password", actor="verify")
        bob = create_user(db, email="bob@example.test",
                          password="bob long password!", actor="verify")
        db.commit()
        alice_id, bob_id = alice.id, bob.id

    with Session() as db:
        result = login(db, email="alice@example.test", password="alice long password",
                       settings=settings, client_ip="127.0.0.1")
        token = result.new_session.token
        check(resolve_session(db, token, settings).user.id == alice_id, "login + resolve on PG")
        try:
            login(db, email="alice@example.test", password="wrong password here",
                  settings=settings, client_ip="127.0.0.1")
        except InvalidCredentialsError:
            pass

    print("\n== concurrent throttle failures (row lock prevents lost updates)")
    key = throttle.email_key("concurrency@example.test", settings)
    workers = 12
    barrier = threading.Barrier(workers)
    errors = []

    def fail_once():
        try:
            with Session() as db:
                barrier.wait()
                throttle.record_failure(db, key, settings)
                db.commit()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=fail_once) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(not errors, f"no errors in {workers} concurrent failures")
    with Session() as db:
        count = db.execute(
            text("SELECT failure_count FROM login_throttle WHERE key_hash=:k"),
            {"k": key.key_hash},
        ).scalar_one()
    check(count == workers, f"failure_count == {workers} (got {count})")

    print("\n== explicit legacy assignment with real savepoints")
    with Session() as db:
        alice = db.get(User, alice_id)
        report = assign_documents(
            db, document_ids=[legacy_ids[0], legacy_ids[1], legacy_ids[3]],
            owner=alice, actor="cli:verify",
        )
        db.commit()
    statuses = [o.status for o in report.outcomes]
    check(statuses == [ASSIGNED, DUPLICATE_CONFLICT, ASSIGNED],
          "duplicate-hash conflict skipped, unrelated assignments committed")
    with Session() as db:
        owners = {d.id: d.owner_id for d in db.query(Document).all()}
        check(owners[legacy_ids[0]] == alice_id and owners[legacy_ids[3]] == alice_id,
              "assigned documents owned by alice")
        check(owners[legacy_ids[1]] is None and owners[legacy_ids[2]] is None,
              "conflicting and untouched documents stay ownerless")
        audited = {e.target_id for e in db.query(AuditEvent)
                   .filter_by(action="document.assign_owner")}
        check(audited == {str(legacy_ids[0]), str(legacy_ids[3])},
              "audit events exactly match committed assignments")
        pipeline = {d.id for d in list_unowned_documents(db, "pipeline")}
        check(legacy_ids[2] in pipeline, "NULL source_url listed as pipeline/legacy")

    with Session() as db:
        bob = db.get(User, bob_id)
        report = assign_documents(db, document_ids=[legacy_ids[0]], owner=bob, actor="v")
        db.commit()
    check(report.outcomes[0].status == "already_owned", "owned document never re-assigned")

    print("\n== FK behaviour")
    with Session() as db:
        try:
            db.execute(text("DELETE FROM users WHERE id=:i"), {"i": alice_id})
            db.commit()
            raise AssertionError("deleting a user with documents must fail")
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            check("foreign key" in str(exc).lower() or "violates" in str(exc).lower(),
                  "RESTRICT blocks deleting a user who owns documents")

    with Session() as db:
        bob = db.get(User, bob_id)
        deactivate_user(db, bob, actor="verify")
        db.commit()
        db.execute(text("DELETE FROM users WHERE id=:i"), {"i": bob_id})
        db.commit()
        left = db.execute(
            text("SELECT count(*) FROM user_sessions WHERE user_id=:i"), {"i": bob_id}
        ).scalar_one()
        check(left == 0, "CASCADE removes sessions of a deleted user")

    print("\n== ETL loader never touches owned documents (PostgreSQL)")
    import importlib.util

    os.environ["DOCUMENT_STORAGE_DIR"] = str(Path(tempfile.mkdtemp(prefix="civiclens_1d6_store_")))
    from app.core.config import get_settings

    get_settings.cache_clear()
    spec = importlib.util.spec_from_file_location(
        "civiclens_pipeline_load_verify", BACKEND.parent / "pipeline" / "load.py"
    )
    load = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(load)
    load.get_db_session = lambda: Session()

    # legacy_ids[0] ("legacy-a.pdf") is now owned by alice; legacy_ids[2]
    # ("etl-minutes.pdf") is ownerless with NULL source_url.
    with Session() as db:
        before_owned = db.get(Document, legacy_ids[0]).raw_text
    load.load_documents_and_insights(
        [
            {"filename": "legacy-a.pdf", "source_url": "https://x.example/a",
             "ingested_at": datetime.now()},
            {"filename": "etl-minutes.pdf", "source_url": "https://x.example/m",
             "ingested_at": datetime.now()},
        ],
        [
            {"filename": "legacy-a.pdf", "raw_text": "PIPELINE OVERWRITE",
             "word_count": 2, "page_count": 1},
            {"filename": "etl-minutes.pdf", "raw_text": "refreshed etl text",
             "word_count": 3, "page_count": 1},
        ],
    )
    with Session() as db:
        owned = db.get(Document, legacy_ids[0])
        check(owned.raw_text == before_owned and owned.owner_id == alice_id,
              "owned document with same filename left untouched")
        etl = db.get(Document, legacy_ids[2])
        check(etl.raw_text == "refreshed etl text" and etl.owner_id is None,
              "ownerless NULL-source legacy row updated in place, still ownerless")
        new_rows = db.query(Document).filter(Document.filename == "legacy-a.pdf",
                                              Document.id != legacy_ids[0]).all()
        check(len(new_rows) == 1 and new_rows[0].owner_id is None,
              "pipeline inserted a separate ownerless row instead")
    shutil.rmtree(os.environ["DOCUMENT_STORAGE_DIR"], ignore_errors=True)

    verify_stage4(cur, Session, alice_id, legacy_ids)
    engine.dispose()

    print("\n== lease downgrade drops only the lease column")
    cur.execute("SELECT id, analysis_status FROM insights ORDER BY id")
    before = cur.fetchall()
    alembic("downgrade", OWNERSHIP)
    cur.execute("SELECT id, analysis_status FROM insights ORDER BY id")
    check(cur.fetchall() == before, f"all {len(before)} insights and statuses unchanged")
    cur.execute(
        """SELECT count(*) FROM information_schema.columns
           WHERE table_name='insights' AND column_name='lease_expires_at'"""
    )
    check(cur.fetchone()[0] == 0, "lease_expires_at removed")
    alembic("upgrade", HEAD)
    cur.execute("SELECT count(lease_expires_at) FROM insights")
    check(cur.fetchone()[0] == 0, "re-upgrade: leases NULL (no backfill)")

    print("\n== downgrade keeps documents and insights")
    cur.execute("SELECT count(*) FROM insights")
    insight_count = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM documents")
    document_count = cur.fetchone()[0]
    alembic("downgrade", PRE)
    cur.execute("SELECT count(*) FROM documents")
    check(cur.fetchone()[0] == document_count,
          f"all {document_count} documents survive downgrade")
    cur.execute("SELECT count(*) FROM insights")
    check(cur.fetchone()[0] == insight_count, f"all {insight_count} insights survive downgrade")
    cur.execute("SELECT to_regclass('users'), to_regclass('user_sessions')")
    check(cur.fetchone() == (None, None), "auth tables removed by downgrade")
    cur.execute(
        """SELECT count(*) FROM information_schema.columns
           WHERE table_name='documents' AND column_name='owner_id'"""
    )
    check(cur.fetchone()[0] == 0, "owner_id removed by downgrade")

    print("\n== re-upgrade is clean")
    alembic("upgrade", "head")
    cur.execute("SELECT count(*), count(owner_id) FROM documents")
    check(cur.fetchone() == (document_count, 0),
          "re-upgrade: documents ownerless again (no backfill)")
    conn.close()


def verify_stage4(cur, Session, alice_id, legacy_ids) -> None:
    """Stage 4: database-clock leases, no resurrection, and concurrency races."""
    import random

    from app.ai.providers.base import AnalysisProvider
    from app.ai.schemas.analysis import AnalysisResult
    from app.ai.services.analysis_service import DocumentAnalysisService
    from app.core.config import Settings
    from app.models import AuditEvent, Document, Insight
    from app.models.types import db_now_plus
    from app.services.document_analysis import (
        AnalysisLeaseLostError,
        list_stale_insights,
        recover_expired_insight,
        renew_lease,
        claim_next_insight,
        execute_insight,
        request_analysis,
    )

    text = "The council approved the library hours for evenings."
    counter = iter(range(1, 10_000))

    def new_doc():
        n = next(counter)
        with Session() as db:
            doc = Document(
                filename=f"lease-{n}.txt", source_url="upload", ingested_at=datetime.now(),
                raw_text=text, word_count=8, page_count=1, status="ready",
                storage_key=f"lease/{n}.txt", content_type="text/plain", byte_size=len(text),
                content_hash=f"lease-hash-{n}", error_message=None,
                updated_at=datetime.now(), owner_id=alice_id,
            )
            db.add(doc)
            db.commit()
            return doc.id

    def new_processing(doc_id, lease_sql):
        cur.execute(
            f"""INSERT INTO insights (document_id, generated_at, analysis_status, provider,
                lease_expires_at) VALUES (%s, now(), 'processing', 'fake', {lease_sql})
                RETURNING id""",
            (doc_id,),
        )
        return cur.fetchone()[0]

    def audits(insight_id):
        cur.execute(
            """SELECT count(*) FROM audit_events WHERE action='insight.recover_abandoned'
               AND target_id=%s""",
            (str(insight_id),),
        )
        return cur.fetchone()[0]

    print("\n== Stage 4: lease column and pre-lease rows")
    cur.execute(
        """SELECT data_type, is_nullable FROM information_schema.columns
           WHERE table_name='insights' AND column_name='lease_expires_at'"""
    )
    check(cur.fetchone() == ("timestamp with time zone", "YES"),
          "insights.lease_expires_at is nullable timestamptz")
    cur.execute(
        """SELECT id, lease_expires_at FROM insights
           WHERE document_id=%s AND analysis_status='processing'""",
        (legacy_ids[3],),
    )
    pre_id, pre_lease = cur.fetchone()
    check(pre_lease is None, "pre-migration processing row kept with NULL lease")
    with Session() as db:
        check(pre_id not in {r.id for r in list_stale_insights(db)},
              "pre-lease row not stale by default")
        check(pre_id in {r.id for r in list_stale_insights(db, include_unleased=True)},
              "pre-lease row listed only with include_unleased")
        try:
            renew_lease(db, pre_id, 300, attempt=0)
            raise AssertionError("NULL lease renewed")
        except AnalysisLeaseLostError:
            check(True, "NULL lease cannot be renewed")

    print("\n== Stage 4: database clock")
    doc_id = new_doc()
    with Session() as db:
        row = Insight(document_id=doc_id, generated_at=datetime.now(),
                      analysis_status="processing", provider="fake",
                      lease_expires_at=db_now_plus(300))
        db.add(row)
        db.commit()
        live_id = row.id
    cur.execute(
        "SELECT extract(epoch FROM lease_expires_at - statement_timestamp()) "
        "FROM insights WHERE id=%s",
        (live_id,),
    )
    remaining = float(cur.fetchone()[0])
    check(298 < remaining <= 300, f"lease set from statement_timestamp() (+{remaining:.1f}s)")
    with Session() as db:
        renew_lease(db, live_id, 300, attempt=0)
    check(True, "live lease renewed on PostgreSQL")

    print("\n== Stage 4: expired lease cannot be renewed (regression)")
    cur.execute(
        "UPDATE insights SET lease_expires_at = statement_timestamp() - interval '1 second' "
        "WHERE id=%s RETURNING lease_expires_at",
        (live_id,),
    )
    expired_at = cur.fetchone()[0]
    with Session() as db:
        try:
            renew_lease(db, live_id, 300, attempt=0)
            raise AssertionError("expired lease was renewed")
        except AnalysisLeaseLostError:
            pass
    cur.execute("SELECT analysis_status, lease_expires_at FROM insights WHERE id=%s", (live_id,))
    check(cur.fetchone() == ("processing", expired_at), "expired lease left unchanged, not resurrected")

    print("\n== Stage 4: 12 concurrent recoveries of one expired row")
    workers = 12
    barrier = threading.Barrier(workers)
    wins, errors = [], []

    def recover(i):
        try:
            with Session() as db:
                barrier.wait()
                if recover_expired_insight(db, live_id, actor=f"race:{i}"):
                    wins.append(i)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=recover, args=(i,)) for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(not errors, "no errors")
    check(len(wins) == 1, f"exactly one winner (got {len(wins)})")
    check(audits(live_id) == 1, "exactly one recovery audit event")

    print("\n== Stage 4: renewal vs recovery race (x30)")
    tally = {"renewed": 0, "recovered": 0, "neither": 0}
    for _ in range(30):
        insight_id = new_processing(new_doc(), "statement_timestamp() + interval '40 milliseconds'")
        outcome = {}
        gate = threading.Barrier(2)

        def renew_side():
            with Session() as db:
                gate.wait()
                time.sleep(random.uniform(0, 0.08))
                try:
                    renew_lease(db, insight_id, 300, attempt=0)
                    outcome["renewed"] = True
                except AnalysisLeaseLostError:
                    outcome["renewed"] = False

        def recover_side():
            with Session() as db:
                gate.wait()
                time.sleep(random.uniform(0, 0.08))
                outcome["recovered"] = recover_expired_insight(db, insight_id, actor="race")

        pair = [threading.Thread(target=renew_side), threading.Thread(target=recover_side)]
        for t in pair:
            t.start()
        for t in pair:
            t.join()
        if outcome["renewed"] and outcome["recovered"]:
            raise AssertionError("renewal and recovery both succeeded")
        cur.execute("SELECT analysis_status FROM insights WHERE id=%s", (insight_id,))
        status = cur.fetchone()[0]
        if outcome["recovered"]:
            assert status == "failed" and audits(insight_id) == 1
            tally["recovered"] += 1
        else:
            assert status == "processing" and audits(insight_id) == 0
            tally["renewed" if outcome["renewed"] else "neither"] += 1
    check(True, f"never both; outcomes {tally}")

    print("\n== Stage 4: completion vs recovery race (x15)")

    class GatedProvider(AnalysisProvider):
        def __init__(self):
            self.in_call = threading.Event()
            self.go = threading.Event()
            self.calls = 0

        @property
        def provider_name(self):
            return "fake"

        @property
        def model_name(self):
            return "fake-model"

        def analyze(self, request):
            self.calls += 1
            self.in_call.set()
            self.go.wait(10)
            return AnalysisResult.model_validate({
                "executive_summary": "Council approved the library hours.",
                "key_findings": [{"title": "Hours", "description": "Extended.",
                                  "supporting_evidence": "approved the library hours"}],
                "entities": [], "important_dates_and_figures": [], "topics": ["libraries"],
            })

    settings = Settings(_env_file=None)
    tally = {"completed": 0, "abandoned": 0}
    for iteration in range(15):
        # 0: recovery strictly before the call returns; 1: release then recover
        # immediately; 2: release, random delay, recover.
        mode = iteration % 3
        doc_id = new_doc()
        provider = GatedProvider()
        result = {}

        def worker():
            with Session() as db:
                insight_id = request_analysis(db, doc_id, owner_id=alice_id).id
                claimed = claim_next_insight(db)
                assert claimed.id == insight_id
                execute_insight(db, claimed, DocumentAnalysisService(provider, settings))
                db.expire_all()
                result["worker"] = (db.get(Insight, insight_id).analysis_status, insight_id)

        def recoverer():
            provider.in_call.wait(10)
            cur.execute(
                "UPDATE insights SET lease_expires_at = statement_timestamp() - interval '1 ms' "
                "WHERE document_id=%s AND analysis_status='processing' RETURNING id",
                (doc_id,),
            )
            insight_id = cur.fetchone()[0]
            if mode == 0:
                with Session() as db:
                    result["recovered"] = recover_expired_insight(db, insight_id, actor="race")
                provider.go.set()
                return
            provider.go.set()
            if mode == 2:
                time.sleep(random.uniform(0, 0.02))
            with Session() as db:
                result["recovered"] = recover_expired_insight(db, insight_id, actor="race")

        pair = [threading.Thread(target=worker), threading.Thread(target=recoverer)]
        for t in pair:
            t.start()
        for t in pair:
            t.join()
        kind, insight_id = result["worker"]
        # The ORM stores Python None in the JSON column as JSON 'null'
        # (existing convention), so test for an actual result object.
        cur.execute(
            "SELECT analysis_status, coalesce(jsonb_typeof(result_json), 'null') = 'object' "
            "FROM insights WHERE id=%s",
            (insight_id,),
        )
        status, has_result = cur.fetchone()
        assert provider.calls == 1
        if kind == "completed":
            assert not result["recovered"] and status == "completed" and has_result
            assert audits(insight_id) == 0
            tally["completed"] += 1
        else:
            assert kind == "failed" and result["recovered"]
            assert status == "failed" and not has_result and audits(insight_id) == 1
            tally["abandoned"] += 1
    check(tally["abandoned"] >= 5, "recovery-wins path exercised (late result discarded)")
    check(True, f"completion and recovery never both apply; outcomes {tally}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pg-bin", default=r"C:\Program Files\PostgreSQL\17\bin")
    args = parser.parse_args()
    pg_bin = Path(args.pg_bin)
    tmp = Path(tempfile.mkdtemp(prefix="civiclens_1d6_pg_"))
    data = tmp / "data"
    log = tmp / "pg.log"
    started = False
    try:
        sh([pg_bin / "initdb", "-D", data, "-U", USER, "--auth=trust", "-E", "UTF8",
            "--no-instructions"])
        # pg_ctl start leaves the server holding inherited handles. On Windows
        # a captured pipe would therefore never reach EOF, so use DEVNULL.
        print("+ pg_ctl start (port", PORT, ")")
        subprocess.run(
            [str(pg_bin / "pg_ctl"), "-D", str(data), "-l", str(log), "-w", "-t", "60",
             "-o", f"-p {PORT} -c listen_addresses=127.0.0.1 -c unix_socket_directories=", "start"],
            check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=120,
        )
        started = True
        verify(pg_bin)
        print("\nALL PHASE 1D.6 POSTGRES CHECKS PASSED")
        return 0
    finally:
        if started:
            subprocess.run([str(pg_bin / "pg_ctl"), "-D", str(data), "-m", "fast", "-w",
                            "stop"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=120)
        time.sleep(1)
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"Removed temporary cluster {tmp}")


if __name__ == "__main__":
    sys.exit(main())
