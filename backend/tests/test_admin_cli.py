"""Admin CLI (Phase 1D.6). Uses an isolated SQLite engine via injected context."""

import io

import pytest

from app.auth.sessions import create_session, resolve_session
from app.cli.__main__ import (
    EXIT_ABORTED,
    EXIT_ERROR,
    EXIT_OK,
    EXIT_USAGE,
    CliContext,
    build_parser,
    main,
)
from app.models import AuditEvent, Document, User
from tests.auth_helpers import make_document, make_settings, make_user

GOOD_PASSWORD = "a sufficiently long password"


class Harness:
    def __init__(self, factory):
        self.factory = factory
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.prompts: list[str] = []

    def run(self, argv, *, stdin="", passwords=(), interactive=False):
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        answers = list(passwords)

        def prompt(text):
            self.prompts.append(text)
            return answers.pop(0)

        ctx = CliContext(
            self.factory,
            stdin=io.StringIO(stdin),
            stdout=self.stdout,
            stderr=self.stderr,
            prompt_password=prompt,
            actor="cli:tester",
            interactive=interactive,
        )
        return main(argv, ctx)

    @property
    def out(self):
        return self.stdout.getvalue()

    @property
    def err(self):
        return self.stderr.getvalue()


@pytest.fixture
def cli(savepoint_session_factory):
    return Harness(savepoint_session_factory)


@pytest.fixture
def db(savepoint_session_factory):
    session = savepoint_session_factory()
    try:
        yield session
    finally:
        session.close()


def test_password_is_never_a_command_line_argument():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["users", "create", "--email", "a@example.test", "--password", "x"])


def test_create_user_with_prompt(cli, db):
    code = cli.run(
        ["users", "create", "--email", "New@Example.TEST", "--yes"],
        passwords=[GOOD_PASSWORD, GOOD_PASSWORD],
    )
    assert code == EXIT_OK, cli.err
    user = db.query(User).one()
    assert user.email == "new@example.test"
    assert user.password_hash.startswith("$argon2id$")
    assert GOOD_PASSWORD not in cli.out + cli.err
    event = db.query(AuditEvent).filter_by(action="user.create").one()
    assert event.actor == "cli:tester"
    assert GOOD_PASSWORD not in str(event.details)


def test_create_user_from_stdin_requires_yes(cli, db):
    assert (
        cli.run(
            ["users", "create", "--email", "s@example.test", "--password-stdin"],
            stdin=GOOD_PASSWORD + "\n",
        )
        == EXIT_USAGE
    )
    assert db.query(User).count() == 0
    assert (
        cli.run(
            ["users", "create", "--email", "s@example.test", "--password-stdin", "--yes"],
            stdin=GOOD_PASSWORD + "\r\n",
        )
        == EXIT_OK
    )
    from app.auth.passwords import verify_password

    db.rollback()
    assert verify_password(db.query(User).one().password_hash, GOOD_PASSWORD)


def test_create_user_rejects_mismatch_weak_and_duplicate(cli, db):
    assert (
        cli.run(
            ["users", "create", "--email", "m@example.test", "--yes"],
            passwords=[GOOD_PASSWORD, GOOD_PASSWORD + "!"],
        )
        == EXIT_USAGE
    )
    assert (
        cli.run(
            ["users", "create", "--email", "m@example.test", "--yes"],
            passwords=["short", "short"],
        )
        == EXIT_USAGE
    )
    assert db.query(User).count() == 0
    db.rollback()
    cli.run(["users", "create", "--email", "m@example.test", "--yes"],
            passwords=[GOOD_PASSWORD, GOOD_PASSWORD])
    assert (
        cli.run(
            ["users", "create", "--email", "M@example.test", "--yes"],
            passwords=[GOOD_PASSWORD, GOOD_PASSWORD],
        )
        == EXIT_ERROR
    )
    db.rollback()
    assert db.query(User).count() == 1


def test_mutation_requires_confirmation_when_non_interactive(cli, db):
    make_user(db, "x@example.test")
    assert cli.run(["users", "deactivate", "--email", "x@example.test"]) == EXIT_ABORTED
    db.rollback()  # end the read snapshot; see CLI writes
    assert db.query(User).one().is_active is True


def test_interactive_confirmation_must_be_yes(cli, db):
    make_user(db, "x@example.test")
    code = cli.run(
        ["users", "deactivate", "--email", "x@example.test"], stdin="no\n", interactive=True
    )
    assert code == EXIT_ABORTED
    code = cli.run(
        ["users", "deactivate", "--email", "x@example.test"], stdin="yes\n", interactive=True
    )
    assert code == EXIT_OK


def test_deactivate_revokes_sessions_atomically(cli, db):
    settings = make_settings()
    user = make_user(db, "x@example.test")
    tokens = [create_session(db, user, settings).token for _ in range(2)]
    db.commit()

    assert cli.run(["users", "deactivate", "--email", "x@example.test", "--yes"]) == EXIT_OK
    assert "revoked 2 session(s)" in cli.out

    db.rollback()  # end the read snapshot; see CLI writes
    assert db.get(User, user.id).is_active is False
    assert db.get(User, user.id).deactivated_at is not None
    for token in tokens:
        assert resolve_session(db, token, settings) is None
    assert db.query(AuditEvent).filter_by(action="user.deactivate").count() == 1

    assert cli.run(["users", "activate", "--email", "x@example.test", "--yes"]) == EXIT_OK
    db.rollback()  # end the read snapshot; see CLI writes
    assert db.get(User, user.id).is_active is True
    # Re-activation does not resurrect revoked sessions.
    for token in tokens:
        assert resolve_session(db, token, settings) is None


def test_reset_password_revokes_sessions(cli, db):
    settings = make_settings()
    user = make_user(db, "x@example.test")
    token = create_session(db, user, settings).token
    db.commit()
    new = "another long password value"
    code = cli.run(
        ["users", "reset-password", "--email", "x@example.test", "--yes"],
        passwords=[new, new],
    )
    assert code == EXIT_OK, cli.err
    db.rollback()  # end the read snapshot; see CLI writes
    assert resolve_session(db, token, settings) is None
    from app.auth.passwords import verify_password

    assert verify_password(db.get(User, user.id).password_hash, new)


def test_revoke_sessions_and_list(cli, db):
    settings = make_settings()
    user = make_user(db, "x@example.test")
    create_session(db, user, settings)
    db.commit()
    cli.run(["users", "list"])
    assert "x@example.test\tyes" in cli.out
    assert "$argon2" not in cli.out
    assert cli.run(["users", "revoke-sessions", "--email", "x@example.test", "--yes"]) == EXIT_OK
    assert "Revoked 1 session(s)" in cli.out


def test_unknown_user_is_an_error(cli):
    assert cli.run(["users", "deactivate", "--email", "nobody@example.test", "--yes"]) == EXIT_ERROR
    assert "No user" in cli.err


def test_sessions_purge_validates_days(cli):
    assert cli.run(["sessions", "purge", "--older-than-days", "0", "--yes"]) == EXIT_USAGE
    assert cli.run(["sessions", "purge", "--older-than-days", "7", "--yes"]) == EXIT_OK


def test_list_unowned_never_prints_document_text(cli, db):
    make_document(db, content=b"secret council minutes body")
    cli.run(["documents", "list-unowned"])
    assert "secret council minutes body" not in cli.out
    assert "1 unowned document(s)." in cli.out


def test_assign_reports_partial_success(cli, db):
    owner = make_user(db, "owner@example.test")
    make_document(db, owner_id=owner.id, content=b"dup")
    good = make_document(db)
    conflicting = make_document(db, content=b"dup")

    code = cli.run(
        ["documents", "assign", "--ids", f"{good.id},{conflicting.id},424242",
         "--owner-email", "owner@example.test", "--yes"]
    )
    assert code == EXIT_ERROR  # not everything was assigned
    assert f"document {good.id}: assigned" in cli.out
    assert f"document {conflicting.id}: skipped: owner already has identical content" in cli.out
    assert "document 424242: missing" in cli.out
    assert "1 of 3 document(s) assigned" in cli.out
    db.rollback()  # end the read snapshot; see CLI writes
    assert db.get(Document, good.id).owner_id == owner.id
    assert db.get(Document, conflicting.id).owner_id is None


def test_assign_dry_run_changes_nothing(cli, db):
    owner = make_user(db, "owner@example.test")
    doc = make_document(db)
    code = cli.run(
        ["documents", "assign", "--ids", str(doc.id), "--owner-email",
         "owner@example.test", "--dry-run"]
    )
    assert code == EXIT_OK
    assert "DRY RUN" in cli.out and "would assign" in cli.out
    db.rollback()  # end the read snapshot; see CLI writes
    assert db.get(Document, doc.id).owner_id is None
    assert db.query(AuditEvent).filter_by(action="document.assign_owner").count() == 0


def test_assign_refuses_inactive_owner_and_bad_ids(cli, db):
    owner = make_user(db, "owner@example.test")
    owner.is_active = False
    db.commit()
    doc = make_document(db)
    assert cli.run(["documents", "assign", "--ids", str(doc.id), "--owner-email",
                    "owner@example.test", "--yes"]) == EXIT_ERROR
    assert cli.run(["documents", "assign", "--ids", "abc", "--owner-email",
                    "owner@example.test", "--yes"]) == EXIT_USAGE
    assert cli.run(["documents", "assign", "--ids", "-1", "--owner-email",
                    "owner@example.test", "--yes"]) == EXIT_USAGE


def test_cli_has_no_assign_all_option():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["documents", "assign", "--all", "--owner-email", "a@example.test"])
