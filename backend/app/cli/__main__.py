"""CivicLens admin CLI.

Run from ``backend/``:  ``python -m app.cli <group> <command> [options]``

Uses ``DATABASE_URL`` (no default). Passwords are read with ``getpass`` or,
for automation, one line from stdin via ``--password-stdin``; they are never
accepted as command-line arguments. Mutating commands require ``--yes`` or an
interactive "yes" confirmation. Every mutation writes an audit event in the
same transaction.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from datetime import datetime, timedelta
from typing import Callable, Sequence, TextIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.audit import record_event
from app.auth.exceptions import (
    AuthError,
    InvalidEmailError,
    PasswordPolicyError,
    UserExistsError,
    UserNotFoundError,
)
from app.auth.passwords import validate_password_policy
from app.auth.sessions import count_active_sessions, purge_sessions
from app.auth.users import (
    activate_user,
    admin_revoke_sessions,
    create_user,
    deactivate_user,
    require_user,
    reset_password,
)
from app.models import Insight, Question, User
from app.models.types import utcnow
from app.services.document_analysis import list_stale_insights, recover_expired_insight
from app.services.indexing import index_pending
from app.services.ownership import (
    ALREADY_OWNED,
    ASSIGNED,
    DUPLICATE_CONFLICT,
    MISSING,
    assign_documents,
    list_unowned_documents,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_ABORTED = 3


class CliContext:
    """Injectable I/O and session factory so tests never touch a real database."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
        prompt_password: Callable[[str], str] | None = None,
        actor: str | None = None,
        interactive: bool | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self.stderr = stderr or sys.stderr
        self.prompt_password = prompt_password or getpass.getpass
        self.actor = actor or f"cli:{_os_user()}"
        self.interactive = (
            interactive if interactive is not None else bool(self.stdin.isatty())
        )

    def out(self, message: str) -> None:
        print(message, file=self.stdout)

    def err(self, message: str) -> None:
        print(message, file=self.stderr)


def _os_user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # pragma: no cover - platform dependent
        return "unknown"


def _default_session_factory() -> Session:
    from app.database import SessionLocal, get_engine

    return SessionLocal(bind=get_engine())


def _confirm(ctx: CliContext, args: argparse.Namespace, summary: str) -> bool:
    ctx.out(summary)
    if getattr(args, "yes", False):
        return True
    if not ctx.interactive:
        ctx.err("Refusing to continue without --yes in a non-interactive shell.")
        return False
    ctx.out("Type 'yes' to continue: ")
    answer = ctx.stdin.readline().strip().lower()
    return answer == "yes"


def _read_new_password(ctx: CliContext, args: argparse.Namespace, email: str) -> str:
    if args.password_stdin:
        line = ctx.stdin.readline()
        password = line[:-1] if line.endswith("\n") else line
        if password.endswith("\r"):
            password = password[:-1]
    else:
        password = ctx.prompt_password("New password: ")
        again = ctx.prompt_password("Repeat password: ")
        if password != again:
            raise PasswordPolicyError("Passwords do not match")
    validate_password_policy(password, email)
    return password


# --- users -----------------------------------------------------------------


def cmd_users_create(ctx: CliContext, args: argparse.Namespace) -> int:
    if args.password_stdin and not args.yes:
        ctx.err("--password-stdin consumes stdin; pass --yes to confirm.")
        return EXIT_USAGE
    password = _read_new_password(ctx, args, args.email)
    if not _confirm(ctx, args, f"Create user {args.email.strip().lower()}."):
        return EXIT_ABORTED
    with ctx.session_factory() as db:
        user = create_user(db, email=args.email, password=password, actor=ctx.actor)
        db.commit()
        ctx.out(f"Created user id={user.id} email={user.email}")
    return EXIT_OK


def cmd_users_list(ctx: CliContext, args: argparse.Namespace) -> int:
    now = utcnow()
    with ctx.session_factory() as db:
        users = db.query(User).order_by(User.id.asc()).all()
        ctx.out("id\temail\tactive\tcreated_at\tactive_sessions")
        for user in users:
            ctx.out(
                f"{user.id}\t{user.email}\t{'yes' if user.is_active else 'no'}\t"
                f"{user.created_at.isoformat()}\t"
                f"{count_active_sessions(db, user.id, now=now)}"
            )
    return EXIT_OK


def cmd_users_deactivate(ctx: CliContext, args: argparse.Namespace) -> int:
    with ctx.session_factory() as db:
        user = require_user(db, args.email)
        if not _confirm(
            ctx, args, f"Deactivate user id={user.id} and revoke all sessions."
        ):
            return EXIT_ABORTED
        revoked = deactivate_user(db, user, actor=ctx.actor)
        db.commit()
        ctx.out(f"Deactivated user id={user.id}; revoked {revoked} session(s).")
    return EXIT_OK


def cmd_users_activate(ctx: CliContext, args: argparse.Namespace) -> int:
    with ctx.session_factory() as db:
        user = require_user(db, args.email)
        if not _confirm(ctx, args, f"Activate user id={user.id}."):
            return EXIT_ABORTED
        activate_user(db, user, actor=ctx.actor)
        db.commit()
        ctx.out(f"Activated user id={user.id}.")
    return EXIT_OK


def cmd_users_reset_password(ctx: CliContext, args: argparse.Namespace) -> int:
    if args.password_stdin and not args.yes:
        ctx.err("--password-stdin consumes stdin; pass --yes to confirm.")
        return EXIT_USAGE
    with ctx.session_factory() as db:
        user = require_user(db, args.email)
        password = _read_new_password(ctx, args, user.email)
        if not _confirm(
            ctx, args, f"Reset password for user id={user.id} and revoke all sessions."
        ):
            return EXIT_ABORTED
        revoked = reset_password(db, user, new_password=password, actor=ctx.actor)
        db.commit()
        ctx.out(f"Password reset for user id={user.id}; revoked {revoked} session(s).")
    return EXIT_OK


def cmd_users_revoke_sessions(ctx: CliContext, args: argparse.Namespace) -> int:
    with ctx.session_factory() as db:
        user = require_user(db, args.email)
        if not _confirm(ctx, args, f"Revoke all sessions for user id={user.id}."):
            return EXIT_ABORTED
        revoked = admin_revoke_sessions(db, user, actor=ctx.actor)
        db.commit()
        ctx.out(f"Revoked {revoked} session(s) for user id={user.id}.")
    return EXIT_OK


# --- sessions --------------------------------------------------------------


def cmd_sessions_purge(ctx: CliContext, args: argparse.Namespace) -> int:
    if args.older_than_days < 1:
        ctx.err("--older-than-days must be at least 1")
        return EXIT_USAGE
    cutoff = utcnow() - timedelta(days=args.older_than_days)
    if not _confirm(
        ctx,
        args,
        f"Delete sessions that expired or were revoked before {cutoff.isoformat()}.",
    ):
        return EXIT_ABORTED
    with ctx.session_factory() as db:
        removed = purge_sessions(db, older_than=cutoff)
        record_event(
            db,
            actor=ctx.actor,
            action="sessions.purge",
            details={"removed": removed, "cutoff": cutoff.isoformat()},
        )
        db.commit()
        ctx.out(f"Purged {removed} session row(s).")
    return EXIT_OK


# --- documents -------------------------------------------------------------


def cmd_documents_list_unowned(ctx: CliContext, args: argparse.Namespace) -> int:
    with ctx.session_factory() as db:
        documents = list_unowned_documents(db, args.source)
        ctx.out("id\tfilename\tsource_url\tingested_at\tstatus")
        for doc in documents:
            ctx.out(
                f"{doc.id}\t{doc.filename}\t{doc.source_url or ''}\t"
                f"{doc.ingested_at.isoformat()}\t{doc.status}"
            )
        ctx.out(f"{len(documents)} unowned document(s).")
    return EXIT_OK


def _parse_ids(raw: str) -> list[int]:
    ids: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        value = int(part)
        if value <= 0:
            raise ValueError("document ids must be positive integers")
        ids.append(value)
    if not ids:
        raise ValueError("at least one document id is required")
    return ids


def cmd_documents_assign(ctx: CliContext, args: argparse.Namespace) -> int:
    try:
        ids = _parse_ids(args.ids)
    except ValueError as exc:
        ctx.err(f"Invalid --ids: {exc}")
        return EXIT_USAGE

    with ctx.session_factory() as db:
        owner = require_user(db, args.owner_email)
        if not owner.is_active:
            ctx.err("Owner account is deactivated; refusing to assign documents.")
            return EXIT_ERROR
        mode = "DRY RUN: " if args.dry_run else ""
        if not args.dry_run and not _confirm(
            ctx,
            args,
            f"Assign {len(ids)} document(s) to user id={owner.id} "
            f"(only currently ownerless documents are changed).",
        ):
            return EXIT_ABORTED

        report = assign_documents(db, document_ids=ids, owner=owner, actor=ctx.actor)
        if args.dry_run:
            db.rollback()
        else:
            db.commit()

        labels = {
            ASSIGNED: "would assign" if args.dry_run else "assigned",
            MISSING: "missing",
            ALREADY_OWNED: "skipped: already owned",
            DUPLICATE_CONFLICT: "skipped: owner already has identical content",
        }
        for outcome in report.outcomes:
            line = f"{mode}document {outcome.document_id}: {labels[outcome.status]}"
            if outcome.conflicting_document_id is not None:
                line += f" (owner's document {outcome.conflicting_document_id})"
            ctx.out(line)
        ctx.out(
            f"{mode}{len(report.assigned)} of {len(report.outcomes)} document(s) "
            f"{'would be ' if args.dry_run else ''}assigned to user id={owner.id}."
        )
    return EXIT_OK if report.all_assigned else EXIT_ERROR


def cmd_documents_index(ctx: CliContext, args: argparse.Namespace) -> int:
    with ctx.session_factory() as db:
        count = index_pending(db, rebuild_all=args.all)
    ctx.out(f"Indexed {count} document(s) for search.")
    return EXIT_OK


# --- analyses (stale processing recovery) ---------------------------------


def _print_stale(ctx: CliContext, rows) -> None:
    ctx.out("insight_id\tdocument_id\tgenerated_at\tlease_expires_at")
    for row in rows:
        lease = row.lease_expires_at.isoformat() if row.lease_expires_at else "(none: pre-lease row)"
        ctx.out(f"{row.id}\t{row.document_id}\t{row.generated_at.isoformat()}\t{lease}")


def cmd_analyses_stats(ctx: CliContext, args: argparse.Namespace) -> int:
    """Queues now, and outcomes and token use over the last 24 hours. deploy/check.sh reads it."""
    since = datetime.now() - timedelta(hours=24)
    with ctx.session_factory() as db:
        queued, oldest = db.execute(
            select(func.count(), func.min(Insight.generated_at)).where(
                Insight.analysis_status == "queued"
            )
        ).one()
        waiting = int((datetime.now() - oldest).total_seconds()) if oldest else 0
        ctx.out(f"queued\t{queued}")
        ctx.out(f"oldest_queued_seconds\t{waiting}")
        ctx.out(f"stale\t{len(list_stale_insights(db))}")
        done = dict(
            db.execute(
                select(Insight.analysis_status, func.count())
                .where(Insight.completed_at >= since)
                .group_by(Insight.analysis_status)
            ).all()
        )
        ctx.out(f"succeeded_24h\t{done.get('completed', 0)}")
        ctx.out(f"failed_24h\t{done.get('failed', 0)}")
        tokens = db.execute(
            select(
                func.coalesce(func.sum(Insight.input_tokens), 0),
                func.coalesce(func.sum(Insight.output_tokens), 0),
            ).where(Insight.completed_at >= since)
        ).one()
        ctx.out(f"input_tokens_24h\t{tokens[0]}")
        ctx.out(f"output_tokens_24h\t{tokens[1]}")

        queued, oldest = db.execute(
            select(func.count(), func.min(Question.created_at)).where(Question.status == "queued")
        ).one()
        waiting = int((utcnow() - oldest).total_seconds()) if oldest else 0
        ctx.out(f"questions_queued\t{queued}")
        ctx.out(f"questions_oldest_queued_seconds\t{waiting}")
        done = dict(
            db.execute(
                select(Question.status, func.count())
                .where(Question.completed_at >= utcnow() - timedelta(hours=24))
                .group_by(Question.status)
            ).all()
        )
        # "Not enough information" is a valid answer, not a failure.
        succeeded = done.get("answered", 0) + done.get("insufficient", 0)
        ctx.out(f"questions_succeeded_24h\t{succeeded}")
        ctx.out(f"questions_failed_24h\t{done.get('failed', 0)}")
    return EXIT_OK


def cmd_analyses_list_stale(ctx: CliContext, args: argparse.Namespace) -> int:
    with ctx.session_factory() as db:
        rows = list_stale_insights(db, include_unleased=args.include_unleased)
        _print_stale(ctx, rows)
        ctx.out(f"{len(rows)} stale processing analysis/analyses (database clock).")
    return EXIT_OK


def cmd_analyses_recover_stale(ctx: CliContext, args: argparse.Namespace) -> int:
    with ctx.session_factory() as db:
        rows = list_stale_insights(db, include_unleased=args.include_unleased)
        ids = [row.id for row in rows]
        _print_stale(ctx, rows)
        db.rollback()
    if not ids:
        ctx.out("Nothing to recover.")
        return EXIT_OK
    if args.dry_run:
        ctx.out(f"DRY RUN: would mark {len(ids)} analysis/analyses failed (abandoned).")
        return EXIT_OK
    summary = f"Mark {len(ids)} stale analysis/analyses failed (abandoned). No provider calls are made."
    if args.include_unleased:
        summary += (
            " Includes pre-lease rows: only do this after every pre-Stage-4 backend "
            "instance has stopped."
        )
    if not _confirm(ctx, args, summary):
        return EXIT_ABORTED
    recovered = 0
    with ctx.session_factory() as db:
        for insight_id in ids:
            # Re-checked atomically: a row renewed or finished since listing is skipped.
            if recover_expired_insight(
                db, insight_id, actor=ctx.actor, include_unleased=args.include_unleased
            ):
                recovered += 1
                ctx.out(f"insight {insight_id}: recovered")
            else:
                ctx.out(f"insight {insight_id}: skipped (no longer stale)")
    ctx.out(f"Recovered {recovered} of {len(ids)}.")
    return EXIT_OK


# --- parser ----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__)
    groups = parser.add_subparsers(dest="group", required=True)

    users = groups.add_parser("users", help="Manage user accounts")
    users_cmds = users.add_subparsers(dest="command", required=True)

    def add_yes(p: argparse.ArgumentParser) -> None:
        p.add_argument("--yes", action="store_true", help="Skip confirmation")

    p = users_cmds.add_parser("create", help="Create a user")
    p.add_argument("--email", required=True)
    p.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the password as one line from stdin",
    )
    add_yes(p)
    p.set_defaults(func=cmd_users_create)

    p = users_cmds.add_parser("list", help="List users")
    p.set_defaults(func=cmd_users_list)

    for name, func, help_text in (
        ("deactivate", cmd_users_deactivate, "Deactivate a user and revoke sessions"),
        ("activate", cmd_users_activate, "Re-activate a user"),
        ("revoke-sessions", cmd_users_revoke_sessions, "Revoke all of a user's sessions"),
    ):
        p = users_cmds.add_parser(name, help=help_text)
        p.add_argument("--email", required=True)
        add_yes(p)
        p.set_defaults(func=func)

    p = users_cmds.add_parser("reset-password", help="Set a new password")
    p.add_argument("--email", required=True)
    p.add_argument("--password-stdin", action="store_true")
    add_yes(p)
    p.set_defaults(func=cmd_users_reset_password)

    sessions = groups.add_parser("sessions", help="Session maintenance")
    sessions_cmds = sessions.add_subparsers(dest="command", required=True)
    p = sessions_cmds.add_parser("purge", help="Delete old expired/revoked sessions")
    p.add_argument("--older-than-days", type=int, required=True)
    add_yes(p)
    p.set_defaults(func=cmd_sessions_purge)

    documents = groups.add_parser("documents", help="Legacy document ownership")
    documents_cmds = documents.add_subparsers(dest="command", required=True)
    p = documents_cmds.add_parser("list-unowned", help="List ownerless documents")
    p.add_argument("--source", choices=("upload", "pipeline"))
    p.set_defaults(func=cmd_documents_list_unowned)

    p = documents_cmds.add_parser("assign", help="Assign ownerless documents to a user")
    p.add_argument("--ids", required=True, help="Comma-separated document ids")
    p.add_argument("--owner-email", required=True)
    p.add_argument("--dry-run", action="store_true")
    add_yes(p)
    p.set_defaults(func=cmd_documents_assign)

    p = documents_cmds.add_parser(
        "index", help="Make documents searchable that are missing from the index"
    )
    p.add_argument("--all", action="store_true", help="Rebuild every document")
    p.set_defaults(func=cmd_documents_index)

    analyses = groups.add_parser("analyses", help="Stale processing analyses")
    analyses_cmds = analyses.add_subparsers(dest="command", required=True)
    p = analyses_cmds.add_parser("stats", help="Queue depth, outcomes and token use")
    p.set_defaults(func=cmd_analyses_stats)
    for name, func, help_text in (
        ("list-stale", cmd_analyses_list_stale, "List processing analyses with expired leases"),
        ("recover-stale", cmd_analyses_recover_stale, "Mark expired-lease analyses failed"),
    ):
        p = analyses_cmds.add_parser(name, help=help_text)
        p.add_argument(
            "--include-unleased",
            action="store_true",
            help="Also include rows created before the lease migration",
        )
        if name == "recover-stale":
            p.add_argument("--dry-run", action="store_true")
            add_yes(p)
        p.set_defaults(func=func)
    return parser


def main(argv: Sequence[str] | None = None, ctx: CliContext | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    ctx = ctx or CliContext(_default_session_factory)
    try:
        return args.func(ctx, args)
    except (InvalidEmailError, PasswordPolicyError) as exc:
        ctx.err(f"Error: {exc}")
        return EXIT_USAGE
    except (UserExistsError, UserNotFoundError, AuthError) as exc:
        ctx.err(f"Error: {exc}")
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
