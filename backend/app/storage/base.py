"""Storage backend contract. Implementations may use disk or object storage later."""

from typing import Protocol


class StorageBackend(Protocol):
    def put(self, key: str, data: bytes) -> None:
        """Store bytes at key. Must not overwrite an existing object."""

    def get(self, key: str) -> bytes:
        """Return bytes for key. Raise FileNotFoundError if missing."""

    def delete(self, key: str) -> None:
        """Remove key. Missing keys are ignored."""

    def exists(self, key: str) -> bool:
        """Return True when the object is present."""
