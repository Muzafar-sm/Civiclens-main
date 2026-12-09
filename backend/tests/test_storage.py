"""LocalStorage unit tests. No database connection."""

from pathlib import Path

import pytest

from app.storage.local import LocalStorage, build_storage_key, sanitize_filename


def test_sanitize_filename_strips_paths_and_traversal():
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("a/b\\c.txt") == "c.txt"
    assert sanitize_filename("") == "document"
    assert sanitize_filename("..") == "document"
    assert sanitize_filename("report.pdf") == "report.pdf"


def test_build_storage_key_uses_uuid_prefix():
    key = build_storage_key("My Report.pdf")
    prefix, name = key.split("/", 1)
    assert len(prefix) == 36
    assert name == "My_Report.pdf"


def test_put_get_exists_delete_round_trip(tmp_path: Path):
    storage = LocalStorage(tmp_path)
    key = build_storage_key("note.txt")
    payload = b"hello civiclens"

    assert storage.exists(key) is False
    storage.put(key, payload)
    assert storage.exists(key) is True
    assert storage.get(key) == payload
    storage.delete(key)
    assert storage.exists(key) is False


def test_put_refuses_overwrite(tmp_path: Path):
    storage = LocalStorage(tmp_path)
    key = "11111111-1111-1111-1111-111111111111/note.txt"
    storage.put(key, b"one")
    with pytest.raises(FileExistsError):
        storage.put(key, b"two")
    assert storage.get(key) == b"one"


def test_get_missing_raises(tmp_path: Path):
    storage = LocalStorage(tmp_path)
    with pytest.raises(FileNotFoundError):
        storage.get("11111111-1111-1111-1111-111111111111/missing.txt")


def test_delete_missing_is_safe(tmp_path: Path):
    storage = LocalStorage(tmp_path)
    storage.delete("11111111-1111-1111-1111-111111111111/missing.txt")


def test_key_cannot_escape_root(tmp_path: Path):
    storage = LocalStorage(tmp_path)
    with pytest.raises(ValueError):
        storage.put("../outside.txt", b"x")
    with pytest.raises(ValueError):
        storage.put("a/../../outside.txt", b"x")
    with pytest.raises(ValueError):
        storage.put("/absolute.txt", b"x")


def test_binary_pdf_bytes_are_preserved(tmp_path: Path):
    storage = LocalStorage(tmp_path)
    key = build_storage_key("scan.pdf")
    payload = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\nbinary"
    storage.put(key, payload)
    assert storage.get(key) == payload
