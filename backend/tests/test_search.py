"""Keyword search on a real, throwaway PostgreSQL cluster (Phase 1E).

SQLite has no text search, so these tests need the PostgreSQL server programs.
Set PG_BIN if they are not in a usual place. Without them the tests are skipped
on a developer machine and fail in CI. All documents are synthetic.
"""

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.auth.users import create_user
from app.database import get_db
from app.models import AuditEvent, Document, DocumentChunk, User
from app.services import indexing
from app.services.indexing import detect_search_config, index_pending, split_passages
from app.services.ownership import assign_documents
from main import app as fastapi_app
from tests.auth_helpers import PASSWORD_A, PASSWORD_B, login_test_client, make_document
from tests.test_extraction import make_pdf

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "scripts"))
from pg_cluster import temporary_cluster  # noqa: E402

ROADS = """DEPARTMENT OF RURAL ROADS

Section 1 Sanction
The Department approved Rs. 48,50,000 for resurfacing village roads in Kalwan. Order No. 14/2025.

Section 2 Deadline
All contractors must submit monthly progress reports by 31 October 2025."""
WATER = "NOTICE. The water supply to Ward 6 will be shut off on 12 May 2026 for pipe repairs."
LIBRARY = "The board approved longer library hours. Members were consulted about policies."
HINDI = "समिति ने पुस्तकालयों के लिए राशि मंजूर की है। कुल राशि १,२५,००० रुपये है और यह नीति नई है।"
MARATHI = "समितीने ग्रंथालयांसाठी निधी मंजूर केला आहे आणि काम सुरू करण्यात येईल."


def _pg_bin():
    usual = [r"C:\Program Files\PostgreSQL\17\bin", "/usr/lib/postgresql/16/bin"]
    for folder in filter(None, [os.environ.get("PG_BIN"), *usual]):
        if any(Path(folder).glob("initdb*")):
            return Path(folder)
    if os.environ.get("CI"):
        pytest.fail("PostgreSQL server programs not found; set PG_BIN")
    pytest.skip("PostgreSQL server programs not found; set PG_BIN")


@pytest.fixture(scope="module")
def pg_engine():
    from alembic import command
    from alembic.config import Config

    from app.core.config import get_settings

    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    with temporary_cluster(_pg_bin(), 55439) as url, pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATABASE_URL", url)
        get_settings.cache_clear()
        command.upgrade(config, "head")
        patch.undo()
        get_settings.cache_clear()
        engine = create_engine(url)
        yield engine
        engine.dispose()


@pytest.fixture
def db(pg_engine, storage_dir):
    with pg_engine.begin() as connection:
        connection.execute(text("TRUNCATE documents, users, audit_events, login_throttle CASCADE"))
    with sessionmaker(bind=pg_engine)() as session:
        yield session


@pytest.fixture
def make_client(db, pg_engine):
    Session = sessionmaker(bind=pg_engine, autoflush=False)

    def override():
        with Session() as session:
            yield session

    fastapi_app.dependency_overrides[get_db] = override

    def make(email, password):
        create_user(db, email=email, password=password, actor="test")
        db.commit()
        return login_test_client(TestClient(fastapi_app), email, password)

    yield make
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def alice(make_client):
    return make_client("alice@example.test", PASSWORD_A)


@pytest.fixture
def bob(make_client):
    return make_client("bob@example.test", PASSWORD_B)


def upload(client, content, name="doc.txt", kind="text/plain"):
    data = content if isinstance(content, bytes) else content.encode()
    response = client.post("/api/documents/upload", files={"file": (name, data, kind)})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def search(client, query, **options):
    response = client.post("/api/search", json={"query": query, **options})
    assert response.status_code == 200, response.text
    return response.json()


def found(client, query, **options):
    return [p["document_id"] for p in search(client, query, **options)["passages"]]


def chunk_count(db, document_id):
    db.rollback()
    return db.scalar(
        select(func.count()).select_from(DocumentChunk).filter_by(document_id=document_id)
    )


# --- matching ----------------------------------------------------------------


def test_exact_phrase(alice):
    doc = upload(alice, ROADS)
    assert found(alice, '"monthly progress reports"') == [doc]
    assert found(alice, '"progress monthly reports"') == []


def test_english_word_forms_but_not_word_fragments(alice):
    doc = upload(alice, LIBRARY)
    for query in ("libraries", "approval", "policy", "consulting member"):
        assert found(alice, query) == [doc], query
    assert found(alice, "libr") == []


@pytest.mark.parametrize(
    "query", ["48,50,000", "4850000", "Rs. 48,50,000", "Rs.4850000", "14/2025", "2025",
              "31 October 2025", "October 31"]
)
def test_figures_and_dates(alice, query):
    doc = upload(alice, ROADS)
    upload(alice, WATER)
    result = search(alice, query)
    assert result["match"] == "all"
    assert {p["document_id"] for p in result["passages"]} == {doc}


def test_a_different_figure_does_not_match(alice):
    upload(alice, ROADS)
    assert found(alice, "50,000") == [] and found(alice, "485000") == []


def test_similar_terms_rank_the_better_document_first(alice):
    passing = upload(alice, "Budget speech. Roads are mentioned once. " + "Other matters. " * 40)
    about = upload(alice, "Road repairs. The road works cover road surfaces and road signs.")
    assert found(alice, "roads") == [about, passing]


def test_exclusion_and_either_word(alice):
    roads, water = upload(alice, ROADS), upload(alice, WATER)
    assert set(found(alice, "contractors OR pipe")) == {roads, water}
    assert found(alice, "pipe -water") == []


def test_question_falls_back_to_some_terms_and_says_so(alice):
    doc = upload(alice, ROADS)
    result = search(alice, "When is the deadline for the Kalwan bridge contractors?")
    assert result["match"] == "any"
    assert "contain some of them" in result["notices"][0]
    assert {p["document_id"] for p in result["passages"]} == {doc}


@pytest.mark.parametrize("query", ["", "   ", "the of and", "((((", "\x00", "'; --"])
def test_empty_queries_explain_themselves(alice, query):
    upload(alice, ROADS)
    result = search(alice, query)
    assert result["match"] == "none" and result["passages"] == []
    assert "at least one specific word" in result["notices"][0]


def test_no_match_and_input_limits(alice):
    upload(alice, ROADS)
    result = search(alice, "helicopter")
    assert (result["match"], result["passages"]) == ("none", [])
    assert result["notices"] == ["No matching passage was found."]
    for body in ({"query": "x" * 501}, {"query": "x", "limit": 51}, {"query": "x", "owner_id": 1}):
        assert alice.post("/api/search", json=body).status_code == 422
    # Punctuation is not syntax: only the words are searched, here just "roads".
    assert search(alice, "roads'; DROP TABLE documents; --")["match"] == "any"
    assert len(alice.get("/api/documents").json()) == 1


# --- languages ---------------------------------------------------------------


def test_hindi_word_forms_and_digits(alice):
    doc = upload(alice, HINDI)
    for query in ("पुस्तकालय", "नीतियों", "125000", "१,२५,०००"):
        assert found(alice, query) == [doc], query


def test_english_inside_a_hindi_document(alice):
    doc = upload(alice, HINDI + " The libraries were approved.")
    assert found(alice, "library") == [doc] and found(alice, "पुस्तकालय") == [doc]


def test_marathi_matches_exact_words_only_and_says_so(alice):
    doc = upload(alice, MARATHI)
    assert found(alice, "ग्रंथालयांसाठी") == [doc]
    result = search(alice, "ग्रंथालय")  # the base form: a known gap, not a success
    assert result["match"] == "none"
    assert any("only for English and Hindi" in n for n in result["notices"])


def test_other_scripts_match_exact_words(alice):
    doc = upload(alice, "நூலகம் திறக்கப்பட்டது")
    assert found(alice, "நூலகம்") == [doc]


def test_language_detection():
    assert detect_search_config(HINDI) == "hindi"
    assert detect_search_config(MARATHI) == "english"
    assert detect_search_config(ROADS) == "english"
    assert detect_search_config("समिति") == "english"  # too little to tell


# --- ownership ---------------------------------------------------------------


def test_users_with_the_same_document_only_see_their_own(alice, bob):
    hers, his = upload(alice, ROADS), upload(bob, ROADS)
    assert set(found(alice, "contractors")) == {hers}
    assert set(found(bob, "contractors")) == {his}


def test_another_users_document_looks_missing(alice, bob):
    hers = upload(alice, ROADS)
    assert found(bob, "contractors") == []
    foreign = bob.post("/api/search", json={"query": "contractors", "document_id": hers})
    missing = bob.post("/api/search", json={"query": "contractors", "document_id": 999999})
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()


def test_search_needs_a_session_origin_and_csrf(alice):
    anonymous = TestClient(fastapi_app)
    assert anonymous.post("/api/search", json={"query": "x"}).status_code == 401
    for header in ({"X-CSRF-Token": "bad"}, {"Origin": "https://evil.example"}):
        assert alice.post("/api/search", json={"query": "x"}, headers=header).status_code == 403


def test_database_refuses_a_chunk_with_the_wrong_owner(alice, bob, db):
    hers = upload(alice, ROADS)
    with pytest.raises(IntegrityError, match="fk_document_chunks_document_owner"):
        db.execute(
            text("UPDATE document_chunks SET owner_id = :bob WHERE document_id = :doc"),
            {"bob": bob.user_id, "doc": hers},
        )


def test_ownerless_document_becomes_searchable_when_assigned(alice, db):
    document = make_document(db, content=ROADS.encode())
    index_pending(db)
    assert chunk_count(db, document.id) == 0
    assert found(alice, "contractors") == []
    owner = db.get(User, alice.user_id)
    assign_documents(db, document_ids=[document.id], owner=owner, actor="test")
    db.commit()
    assert set(found(alice, "contractors")) == {document.id}


# --- locations ---------------------------------------------------------------


def test_every_passage_can_be_traced_to_the_stored_text(alice, db):
    long_text = "\n\n".join(f"{ROADS}\nParagraph {i}. " + "Details follow. " * 30 for i in range(20))
    doc = upload(alice, long_text)
    raw = db.get(Document, doc).raw_text
    chunks = db.scalars(select(DocumentChunk).order_by(DocumentChunk.ordinal)).all()
    assert len(chunks) >= 10
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert all(raw[c.char_start : c.char_end] == c.body for c in chunks)
    assert all(len(c.body) <= indexing.CHUNK_CHARS for c in chunks)
    covered = set()
    for c in chunks:
        covered.update(range(c.char_start, c.char_end))
    assert all(raw[i].isspace() for i in set(range(len(raw))) - covered)


def test_pdf_page_and_offsets(alice, db):
    pdf = make_pdf("Cover page", "The council approved longer library hours.", "Annexure")
    doc = upload(alice, pdf, "minutes.pdf", "application/pdf")
    (passage,) = search(alice, "library")["passages"]
    assert (passage["filename"], passage["page"]) == ("minutes.pdf", 2)
    raw = db.get(Document, doc).raw_text
    assert raw[passage["char_start"] : passage["char_end"]] == passage["text"]


def test_heading_of_the_section_and_no_page_for_plain_text(alice):
    filler = "\n\n".join("Unrelated background text about the scheme." for _ in range(60))
    upload(alice, f"Section 1 Purpose\n{filler}\n\nSection 2 Deadline\n{filler}\n\nThe zebra clause.")
    (passage,) = search(alice, "zebra")["passages"]
    assert passage["heading"] == "Section 2 Deadline" and passage["page"] is None


def test_passages_never_cross_a_page():
    text_ = "a " * 900 + "\f" + "b " * 900 + "\f\f" + "c"
    passages = split_passages(text_)
    assert all("\f" not in text_[p.char_start : p.char_end] for p in passages)
    assert [p.page for p in passages][-1] == 4  # the empty page 3 still counts


# --- deletion and re-indexing --------------------------------------------------


def test_deleted_document_is_gone_from_search(alice, db):
    keep, gone = upload(alice, ROADS), upload(alice, ROADS + " Second copy.")
    assert set(found(alice, "contractors")) == {keep, gone}
    assert alice.delete(f"/api/documents/{gone}").status_code == 204
    assert set(found(alice, "contractors")) == {keep}
    assert chunk_count(db, gone) == 0 and chunk_count(db, keep) > 0
    assert db.scalar(select(func.count()).select_from(AuditEvent).filter_by(action="document.delete")) == 1


def test_reindexing_replaces_passages_without_duplicates(alice, db, monkeypatch):
    doc = upload(alice, ROADS)
    before = chunk_count(db, doc)
    assert index_pending(db) == 0  # nothing outdated
    assert index_pending(db, rebuild_all=True) == 1
    assert chunk_count(db, doc) == before

    monkeypatch.setattr(indexing, "INDEX_VERSION", 2)
    monkeypatch.setattr(indexing, "CHUNK_CHARS", 250)
    assert "Some of your documents are not searchable yet." in search(alice, "roads")["notices"]
    assert found(alice, "contractors")  # the old passages still work meanwhile
    assert index_pending(db) == 1
    db.rollback()
    assert db.scalars(select(DocumentChunk.index_version).distinct()).all() == [2]
    assert chunk_count(db, doc) >= before
    assert search(alice, "contractors")["notices"] == []


def test_failed_reindex_keeps_the_old_passages(alice, db, monkeypatch):
    doc = upload(alice, ROADS)
    before = chunk_count(db, doc)
    monkeypatch.setattr(indexing, "split_passages", lambda _t: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        index_pending(db, rebuild_all=True)
    assert chunk_count(db, doc) == before and set(found(alice, "contractors")) == {doc}


def test_reindexing_races_with_itself_and_with_deletion(alice, db, pg_engine):
    from concurrent.futures import ThreadPoolExecutor

    docs = [upload(alice, f"{ROADS} Copy {i}.") for i in range(12)]
    expected = {doc: chunk_count(db, doc) for doc in docs}
    Session = sessionmaker(bind=pg_engine)

    def rebuild(_):
        with Session() as session:
            index_pending(session, rebuild_all=True)

    with ThreadPoolExecutor(5) as pool:
        jobs = [pool.submit(rebuild, i) for i in range(4)]
        codes = [alice.delete(f"/api/documents/{doc}").status_code for doc in docs[:4]]
        for job in jobs:
            job.result()
    assert codes == [204] * 4
    assert {doc: chunk_count(db, doc) for doc in docs} == {
        doc: 0 if doc in docs[:4] else count for doc, count in expected.items()
    }
