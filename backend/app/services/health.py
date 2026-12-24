"""Dependency checks for the readiness endpoint."""

from __future__ import annotations

import logging
import os

from sqlalchemy import text

from app.database import get_engine
from app.services.ingestion import get_storage

logger = logging.getLogger(__name__)


def _database_ok() -> bool:
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        logger.exception("Database health check failed")
        return False


def check_dependencies() -> dict[str, bool]:
    return {
        "database": _database_ok(),
        "storage": os.access(get_storage().root, os.W_OK),
    }
