"""Cross-user isolation, legacy-document handling and route protection (Phase 1D.6).

User A ("alice", the default authenticated ``client``) and user B ("bob", a
second independent client) must never read, list, analyse or delete each
other's documents or insights. Ownerless legacy/ETL documents are invisible
to everyone until explicitly assigned.
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest

from app.models import Document, Insight
from app.services.access import get_owned_document, require_owner_id
from tests.auth_helpers import (
    PASSWORD_B,
    TEST_ORIGIN,
    login_test_client,
    make_document,
    make_user,
)
from tests.test_analysis_api import (
    FakeProvider,
    _clear_provider_override,
    _override_provider,
    post_analyze,
)

TEXT = b"The council approved the library hours for evenings."


@pytest.fixture
def alice(client):
    return client


@pytest.fixture
def bob(client_factory, db_session):
    make_user(db_session, "bob@example.test", PASSWORD_B)
    return login_test_client(client_factory(), "bob@example.test", PASSWORD_B)


@pytest.fixture
def provider():
    fake = FakeProvider()
    _override_provider(fake)
    yield fake
    _clear_provider_override()


def _upload(c, content=TEXT, name="minutes.txt"):
    response = c.post(
        "/api/documents/upload", files={"file": (name, content, "text/plain")}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture
def alice_doc(alice):
    return _upload(alice)


@pytest.fixture
def alice_insight(alice, alice_doc, provider):
    response = post_analyze(alice, alice_doc)
    assert response.status_code == 200, response.text
    return response.json()["id"]


# --- documents ---------------------------------------------------------------


def test_listing_is_scoped_to_owner(alice, bob, alice_doc):
    bob_doc = _upload(bob, b"bob's own minutes")
    assert [d["id"] for d in alice.get("/api/documents").json()] == [alice_doc]
    assert [d["id"] for d in bob.get("/api/documents").json()] == [bob_doc]


@pytest.mark.parametrize(
    "suffix", ["", "?include_text=true", "/status"]
)
def test_foreign_document_reads_look_like_missing(alice, bob, alice_doc, suffix):
    foreign = bob.get(f"/api/documents/{alice_doc}{suffix}")
    missing = bob.get(f"/api/documents/987654{suffix}")
    assert foreign.status_code == 404
    assert foreign.json() == missing.json()
    assert "library hours" not in foreign.text
    assert alice.get(f"/api/documents/{alice_doc}{suffix}").status_code == 200


def test_cannot_delete_foreign_document(alice, bob, alice_doc, storage_dir):
    files_before = sorted(p for p in storage_dir.rglob("*") if p.is_file())
    assert bob.delete(f"/api/documents/{alice_doc}").status_code == 404
    assert alice.get(f"/api/documents/{alice_doc}").status_code == 200
    assert sorted(p for p in storage_dir.rglob("*") if p.is_file()) == files_before


def test_cannot_analyse_foreign_document(alice, bob, alice_doc, provider, db_session):
    response = bob.post(f"/api/documents/{alice_doc}/analyze")
    assert response.status_code == 404
    assert provider.calls == 0
    db_session.expire_all()
    assert db_session.query(Insight).filter_by(document_id=alice_doc).count() == 0


def test_same_content_is_independent_per_owner(alice, bob, db_session):
    alice_id = _upload(alice, b"shared public notice")
    bob_id = _upload(bob, b"shared public notice")  # not a 409 for bob
    assert bob_id != alice_id

    again = bob.post(
        "/api/documents/upload",
        files={"file": ("again.txt", b"shared public notice", "text/plain")},
    )
    assert again.status_code == 409
    assert again.json()["detail"]["existing_id"] == bob_id  # never alice's id

    db_session.expire_all()
    owners = {d.id: d.owner_id for d in db_session.query(Document).all()}
    assert owners[alice_id] == alice.user_id
    assert owners[bob_id] == bob.user_id


def test_upload_assigns_uploader_as_owner(alice, db_session):
    doc_id = _upload(alice)
    db_session.expire_all()
    assert db_session.get(Document, doc_id).owner_id == alice.user_id


# --- insights ----------------------------------------------------------------


@pytest.mark.parametrize("path", ["insights", "insights/latest", "insights/{insight}"])
def test_foreign_insight_endpoints_return_404(alice, bob, alice_doc, alice_insight, path):
    url = f"/api/documents/{alice_doc}/" + path.format(insight=alice_insight)
    assert bob.get(url).status_code == 404
    assert alice.get(url).status_code == 200


def test_insight_not_reachable_through_own_document(alice, bob, alice_insight):
    bob_doc = _upload(bob, b"bob's own minutes")
    response = bob.get(f"/api/documents/{bob_doc}/insights/{alice_insight}")
    assert response.status_code == 404
    assert "Council approved" not in response.text


def test_only_the_owner_can_delete_a_document_with_insights(alice, bob, alice_doc, alice_insight):
    assert bob.delete(f"/api/documents/{alice_doc}").status_code == 404
    assert alice.get(f"/api/documents/{alice_doc}/insights/{alice_insight}").status_code == 200
    assert alice.delete(f"/api/documents/{alice_doc}").status_code == 204


# --- legacy / ETL documents -------------------------------------------------------


@pytest.fixture
def legacy_docs(db_session):
    upload_legacy = make_document(db_session, owner_id=None, source_url="upload")
    etl_null = make_document(db_session, owner_id=None, source_url=None)
    db_session.add(
        Insight(
            document_id=upload_legacy.id,
            summary="legacy summary",
            generated_at=datetime.now(),
            analysis_status="completed",
            completed_at=datetime.now(),
            result_json={"executive_summary": "legacy"},
        )
    )
    db_session.commit()
    return [upload_legacy.id, etl_null.id]


def test_legacy_documents_invisible_on_every_route(alice, legacy_docs, provider, db_session):
    assert alice.get("/api/documents").json() == []
    for doc_id in legacy_docs:
        for url in (
            f"/api/documents/{doc_id}",
            f"/api/documents/{doc_id}?include_text=true",
            f"/api/documents/{doc_id}/status",
            f"/api/documents/{doc_id}/insights",
            f"/api/documents/{doc_id}/insights/latest",
        ):
            assert alice.get(url).status_code == 404, url
        assert alice.delete(f"/api/documents/{doc_id}").status_code == 404
        assert alice.post(f"/api/documents/{doc_id}/analyze").status_code == 404
    assert provider.calls == 0
    db_session.expire_all()
    assert db_session.query(Document).filter(Document.id.in_(legacy_docs)).count() == 2
    assert all(
        d.owner_id is None
        for d in db_session.query(Document).filter(Document.id.in_(legacy_docs))
    )


def test_legacy_duplicate_hash_does_not_block_or_leak(alice, db_session):
    legacy = make_document(db_session, owner_id=None, content=b"old council text")
    response = alice.post(
        "/api/documents/upload",
        files={"file": ("new.txt", b"old council text", "text/plain")},
    )
    assert response.status_code == 201
    assert response.json()["id"] != legacy.id


def test_explicit_assignment_makes_legacy_visible_to_that_owner_only(
    alice, bob, legacy_docs, db_session
):
    from app.models import User
    from app.services.ownership import assign_documents

    owner = db_session.get(User, alice.user_id)
    report = assign_documents(
        db_session, document_ids=[legacy_docs[0]], owner=owner, actor="cli:test"
    )
    db_session.commit()
    assert report.assigned == [legacy_docs[0]]

    assert alice.get(f"/api/documents/{legacy_docs[0]}").status_code == 200
    latest = alice.get(f"/api/documents/{legacy_docs[0]}/insights/latest")
    assert latest.status_code == 200
    assert bob.get(f"/api/documents/{legacy_docs[0]}").status_code == 404
    assert alice.get(f"/api/documents/{legacy_docs[1]}").status_code == 404


# --- authentication / CSRF enforcement on the real routes -----------------------


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


PUBLIC_ROUTES = {
    ("GET", "/"),
    ("GET", "/health"),
    ("GET", "/health/ready"),  # not reachable through the reverse proxy
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),  # always 204; revokes only the caller's own session
}


def test_every_route_requires_a_session(anon_client):
    """Walks the OpenAPI schema so a new unprotected route fails this test."""
    checked = 0
    for path, operations in anon_client.app.openapi()["paths"].items():
        for method in operations:
            method = method.upper()
            if (method, path) in PUBLIC_ROUTES:
                continue
            kwargs = {}
            if method == "POST" and path.endswith("/upload"):
                kwargs["files"] = {"file": ("x.txt", b"x", "text/plain")}
            response = anon_client.request(
                method, _concrete(path), headers={"Origin": TEST_ORIGIN}, **kwargs
            )
            assert response.status_code == 401, (method, path, response.status_code)
            assert response.json()["detail"]["code"] == "session_required"
            checked += 1
    assert checked >= 9


@pytest.mark.parametrize(
    "drop_header", ["X-CSRF-Token", "Origin"]
)
def test_state_changes_require_csrf_and_origin(
    alice, alice_doc, provider, db_session, storage_dir, drop_header
):
    headers = {drop_header: ""}
    upload = alice.post(
        "/api/documents/upload",
        files={"file": ("csrf.txt", b"cross-site upload", "text/plain")},
        headers=headers,
    )
    assert upload.status_code == 403
    analyze = alice.post(f"/api/documents/{alice_doc}/analyze", headers=headers)
    assert analyze.status_code == 403
    delete = alice.delete(f"/api/documents/{alice_doc}", headers=headers)
    assert delete.status_code == 403

    assert provider.calls == 0
    db_session.expire_all()
    assert db_session.query(Document).count() == 1
    assert db_session.query(Insight).count() == 0


def test_foreign_origin_rejected_on_upload(alice, db_session):
    response = alice.post(
        "/api/documents/upload",
        files={"file": ("x.txt", b"evil", "text/plain")},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "origin_not_allowed"


def test_deactivated_user_loses_access_immediately(alice, alice_doc, db_session):
    from app.auth.users import deactivate_user
    from app.models import User

    deactivate_user(db_session, db_session.get(User, alice.user_id), actor="test")
    db_session.commit()
    assert alice.get("/api/documents").status_code == 401
    assert alice.get(f"/api/documents/{alice_doc}").status_code == 401


def test_logout_then_routes_reject(alice, alice_doc):
    assert alice.post("/api/auth/logout").status_code == 204
    assert alice.get("/api/documents").status_code == 401


# --- NULL safety -------------------------------------------------------------------


@pytest.mark.parametrize("bad", [None, 0, -1, True, "1", 1.0])
def test_owner_id_must_be_positive_int(bad):
    with pytest.raises(ValueError):
        require_owner_id(bad)


def test_none_owner_never_matches_legacy_rows(db_session, legacy_docs):
    with pytest.raises(ValueError):
        get_owned_document(db_session, legacy_docs[0], None)
