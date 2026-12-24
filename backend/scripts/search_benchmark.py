"""Measure keyword search: relevance on a labelled set, and speed at volume.

Uses a throwaway PostgreSQL cluster (see pg_cluster.py) and synthetic text only.
Nothing is sent anywhere.

Usage (from backend/): python scripts/search_benchmark.py [--pg-bin DIR]
"""

from __future__ import annotations

import json
import os
import random
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from pg_cluster import pg_bin_argument, temporary_cluster  # noqa: E402

OWNERS, DOCUMENTS, CHUNKS = 40, 4_000, 96_000


def main(url: str) -> None:
    os.environ["DATABASE_URL"] = url
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from app.models import Document, User
    from app.models.types import utcnow
    from app.services.indexing import index_document
    from app.services.search import search_passages

    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(config, "head")
    engine = create_engine(url, pool_size=10)
    Session = sessionmaker(bind=engine)

    with Session() as db:
        now = utcnow()
        db.add_all(User(id=i, email=f"u{i}@example.test", password_hash="x", created_at=now,
                        updated_at=now, password_changed_at=now) for i in range(1, OWNERS + 2))
        db.commit()

    def add(db, owner, name, body):
        document = Document(filename=name, source_url="upload", ingested_at=datetime.now(),
                            raw_text=body, status="ready", storage_key=f"{owner}/{name}",
                            byte_size=1, content_hash=name, updated_at=datetime.now(),
                            owner_id=owner)
        db.add(document)
        db.flush()
        return document, index_document(db, document)

    data = json.loads((BACKEND / "evaluation/search_cases.json").read_text(encoding="utf-8"))
    judge = OWNERS + 1
    with Session() as db:
        names = {add(db, judge, n, t)[0].id: n for n, t in data["documents"].items()}
        db.commit()
        scores = defaultdict(list)
        for case in data["queries"]:
            result = search_passages(db, case["query"], owner_id=judge, limit=8)
            ranked = list(dict.fromkeys(names[p.document_id] for p in result.passages))
            if case["relevant"]:
                ranks = [ranked.index(r) + 1 for r in case["relevant"] if r in ranked]
                scores[case["kind"]].append(min(ranks, default=0))
            else:
                scores[case["kind"]].append(1 if not ranked else 0)
        print(f"== relevance: {len(names)} documents, {len(data['queries'])} queries")
        print(f"{'kind':24}{'queries':>8}{'first':>8}{'in top 8':>10}")
        for kind, ranks in scores.items():
            print(f"{kind:24}{len(ranks):8}{sum(r == 1 for r in ranks):8}{sum(r > 0 for r in ranks):10}")

    print("\n== indexing one document, without upload")
    with Session() as db:
        page = "Section 5 Works\n" + "The committee approved Rs. 1,25,000 for ward 12 works. " * 54
        for pages in (100, 1500):
            body = "\f".join([page] * pages)
            started = time.perf_counter()
            _, count = add(db, judge, f"{pages} pages", body)
            db.commit()
            print(f"{pages} pages, {len(body):,} characters, {count} passages: "
                  f"{time.perf_counter() - started:.2f}s")

    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO documents (filename, ingested_at, raw_text, status, storage_key,
                                   byte_size, content_hash, updated_at, owner_id)
            SELECT 'bulk', now(), 'x', 'ready', 'bulk/' || g, 1, 'bulk' || g, now(), 1 + g % :owners
            FROM generate_series(1, :documents) g"""), {"owners": OWNERS, "documents": DOCUMENTS})
        conn.execute(text("""
            INSERT INTO document_chunks (document_id, owner_id, index_version, ordinal,
                                         char_start, char_end, body, search_config)
            SELECT d.id, d.owner_id, 1, n, 0, 1, 'Ward ' || (d.id * n % 500) || ' council approved Rs. '
                || (d.id * n % 900000) || ' for ' || (array['library','road','water','school',
                'clinic','drainage','lighting','housing'])[1 + (d.id + n) % 8] || ' works. ' ||
                (SELECT string_agg(md5((d.id * n * i)::text), ' ') FROM generate_series(1, 40) i),
                'english'
            FROM documents d, generate_series(1, :each) n WHERE d.filename = 'bulk'"""),
            {"each": CHUNKS // DOCUMENTS})
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM ANALYZE documents, document_chunks"))
        size = conn.execute(text("SELECT pg_size_pretty(pg_total_relation_size('document_chunks'))")).scalar()

    def timed(seed):
        rng = random.Random(seed)
        query = rng.choice(["library works", "ward 12 water", "school approved", "housing 4500",
                            "When was the clinic in ward 77 approved by the minister?"])
        with Session() as db:
            started = time.perf_counter()
            search_passages(db, query, owner_id=rng.randint(1, OWNERS))
            return (time.perf_counter() - started) * 1000

    print(f"\n== speed: {CHUNKS:,} passages of {OWNERS} owners, {size} with indexes")
    for clients in (1, 8):
        with ThreadPoolExecutor(clients) as pool:
            times = sorted(pool.map(timed, range(300)))
        print(f"{clients} at once: median {times[150]:.0f} ms, 95% under {times[285]:.0f} ms, "
              f"slowest {times[-1]:.0f} ms")
    engine.dispose()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    with temporary_cluster(pg_bin_argument(), 55438) as cluster_url:
        main(cluster_url)
