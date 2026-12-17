"""Column types shared by the authentication tables.

Pre-existing tables (documents, insights) keep their naive local timestamps.
Authentication tables use timezone-aware UTC so expiry comparisons never mix
local time and UTC.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    """Timezone-aware current time in UTC."""
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """``TIMESTAMP WITH TIME ZONE`` that always round-trips as aware UTC.

    PostgreSQL stores the offset natively. SQLite (tests) drops it, so values
    are normalised to UTC before binding and re-tagged as UTC when loaded.
    Naive datetimes are rejected rather than guessed.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("UTCDateTime requires a timezone-aware datetime")
        value = value.astimezone(timezone.utc)
        if dialect.name == "sqlite":
            return value.replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


# --- Database clock -----------------------------------------------------------
# Lease creation, renewal, expiry checks and recovery all read the database's
# clock, never an application instance's, so correctness does not depend on
# server clocks agreeing. PostgreSQL: statement_timestamp() (fixed for the
# statement, unlike now(), which is frozen at transaction start).
# SQLite is only used by tests; it calls functions registered per connection
# by register_sqlite_clock so tests can move time deterministically.

from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.sql.expression import FunctionElement  # noqa: E402
from sqlalchemy.exc import CompileError  # noqa: E402

_SQLITE_FORMAT = "%Y-%m-%d %H:%M:%S.%f"  # SQLAlchemy's SQLite DateTime storage format


class db_now(FunctionElement):
    """Current database time (UTC-aware when loaded)."""

    type = UTCDateTime()
    inherit_cache = True
    name = "db_now"


class db_now_plus(FunctionElement):
    """Database time plus ``seconds`` (a SQL expression or bound number)."""

    type = UTCDateTime()
    inherit_cache = True
    name = "db_now_plus"


@compiles(db_now, "postgresql")
def _pg_now(element, compiler, **kw):
    return "statement_timestamp()"


@compiles(db_now_plus, "postgresql")
def _pg_now_plus(element, compiler, **kw):
    return "(statement_timestamp() + make_interval(secs => %s))" % compiler.process(
        element.clauses, **kw
    )


@compiles(db_now, "sqlite")
def _sqlite_now(element, compiler, **kw):
    return "civiclens_now()"


@compiles(db_now_plus, "sqlite")
def _sqlite_now_plus(element, compiler, **kw):
    return "civiclens_now_plus(%s)" % compiler.process(element.clauses, **kw)


@compiles(db_now)
@compiles(db_now_plus)
def _unsupported(element, compiler, **kw):
    raise CompileError(f"{element.name} is only implemented for PostgreSQL and SQLite tests")


def register_sqlite_clock(dbapi_connection, clock) -> None:
    """Install the SQLite clock functions. ``clock()`` returns an aware UTC datetime."""
    from datetime import timedelta

    def _fmt(value: datetime) -> str:
        return value.astimezone(timezone.utc).replace(tzinfo=None).strftime(_SQLITE_FORMAT)

    dbapi_connection.create_function("civiclens_now", 0, lambda: _fmt(clock()))
    dbapi_connection.create_function(
        "civiclens_now_plus", 1, lambda secs: _fmt(clock() + timedelta(seconds=float(secs)))
    )
