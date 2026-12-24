"""Local filesystem storage under a configured root directory."""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path, PureWindowsPath

logger = logging.getLogger(__name__)

_MAX_FILENAME_LENGTH = 180
_UNSAFE_CHARS = re.compile(r"[^\w.\-]+", re.UNICODE)


def sanitize_filename(original: str | None) -> str:
    """Return a single path segment safe for use inside a storage key."""
    # Windows rules split on both "/" and "\\", whatever system this runs on.
    name = PureWindowsPath(original or "").name.strip()
    name = name.replace("\x00", "")
    if name in {"", ".", ".."}:
        return "document"
    name = _UNSAFE_CHARS.sub("_", name).strip("._")
    if not name:
        return "document"
    return name[:_MAX_FILENAME_LENGTH]


def build_storage_key(original_filename: str | None) -> str:
    """Build ``{uuid}/{safe_filename}`` for API-uploaded original files."""
    return f"{uuid.uuid4()}/{sanitize_filename(original_filename)}"


def build_pipeline_storage_key(original_filename: str | None) -> str:
    """Build ``pipeline/{uuid}/{stem}.txt`` for ETL extracted-text artifacts.

    The object is UTF-8 extracted text, not the original source file.
    """
    stem = PureWindowsPath(original_filename or "").stem or "document"
    return f"pipeline/{uuid.uuid4()}/{sanitize_filename(stem)}.txt"


class LocalStorage:
    """Filesystem-backed storage. Keys are relative to ``root`` only."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        if not key or key != key.strip():
            raise ValueError("storage key must be a non-empty relative path")
        if Path(key).is_absolute() or "\\" in key:
            raise ValueError("storage key must be a forward-slash relative path")
        parts = key.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise ValueError("storage key contains an illegal path segment")
        candidate = (self.root / Path(*parts)).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError("storage key escapes the configured storage root")
        return candidate

    def put(self, key: str, data: bytes) -> None:
        path = self._resolve(key)
        if path.exists():
            raise FileExistsError(f"storage object already exists: {key}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError:
            logger.exception("Failed to write storage object %s", key)
            raise

    def get(self, key: str) -> bytes:
        path = self._resolve(key)
        if not path.is_file():
            raise FileNotFoundError(f"storage object not found: {key}")
        try:
            return path.read_bytes()
        except OSError:
            logger.exception("Failed to read storage object %s", key)
            raise

    def delete(self, key: str) -> None:
        try:
            path = self._resolve(key)
        except ValueError:
            logger.warning("Refusing to delete invalid storage key %r", key)
            raise
        try:
            if path.is_file():
                path.unlink()
            elif path.exists():
                logger.warning("Storage key %s exists but is not a file; not deleted", key)
        except OSError:
            logger.exception("Failed to delete storage object %s", key)
            raise

    def exists(self, key: str) -> bool:
        try:
            path = self._resolve(key)
        except ValueError:
            return False
        return path.is_file()
