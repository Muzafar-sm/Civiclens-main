"""Owner-scoped document access. The single place that filters by owner.

Every user-facing document or insight lookup goes through these helpers so
that "does not exist", "belongs to someone else" and "ownerless legacy/ETL
row" are indistinguishable (all return None -> 404).

NULL safety: SQLAlchemy renders ``Document.owner_id == None`` as
``owner_id IS NULL``, which would expose every ownerless document. Owner ids
are therefore validated as positive integers before any query is built.
"""

from __future__ import annotations

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.models import Document


def require_owner_id(owner_id: object) -> int:
    if isinstance(owner_id, bool) or not isinstance(owner_id, int) or owner_id <= 0:
        raise ValueError("owner_id must be a positive integer")
    return owner_id


def owned_documents(owner_id: int) -> Select:
    return select(Document).where(Document.owner_id == require_owner_id(owner_id))


def get_owned_document(
    session: Session,
    document_id: int,
    owner_id: int,
    *,
    for_update: bool = False,
) -> Document | None:
    query = owned_documents(owner_id).where(Document.id == document_id)
    if for_update:
        query = query.with_for_update()
    return session.execute(query).scalar_one_or_none()
