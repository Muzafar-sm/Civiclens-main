"""Argon2id hashing and password/email policy (Phase 1D.6)."""

import pytest
from argon2 import PasswordHasher, Type

import app.auth.passwords as passwords
from app.auth.exceptions import InvalidEmailError, PasswordPolicyError
from app.auth.passwords import (
    constant_time_equals,
    hash_password,
    needs_rehash,
    normalize_email,
    validate_password_policy,
    verify_dummy_password,
    verify_password,
)


def test_production_parameters_are_pinned_argon2id():
    assert passwords.ARGON2_TIME_COST >= 3
    assert passwords.ARGON2_MEMORY_COST_KIB >= 64 * 1024
    assert passwords.ARGON2_PARALLELISM >= 1
    assert passwords.ARGON2_SALT_LEN >= 16
    production = PasswordHasher(
        time_cost=passwords.ARGON2_TIME_COST,
        memory_cost=passwords.ARGON2_MEMORY_COST_KIB,
        parallelism=passwords.ARGON2_PARALLELISM,
        hash_len=passwords.ARGON2_HASH_LEN,
        salt_len=passwords.ARGON2_SALT_LEN,
        type=Type.ID,
    )
    encoded = production.hash("a long enough password")
    assert encoded.startswith("$argon2id$")
    assert "m=65536,t=3,p=4" in encoded


def test_hash_and_verify_round_trip():
    encoded = hash_password("a long enough password")
    assert encoded.startswith("$argon2id$")
    assert "a long enough password" not in encoded
    assert verify_password(encoded, "a long enough password") is True
    assert verify_password(encoded, "a long enough passworD") is False


def test_hashes_are_salted():
    assert hash_password("same password here") != hash_password("same password here")


@pytest.mark.parametrize("corrupt", ["", "not-a-hash", "$argon2id$v=19$garbage"])
def test_verify_never_raises_on_corrupt_hash(corrupt):
    assert verify_password(corrupt, "a long enough password") is False


def test_verify_rejects_oversized_password_without_raising():
    encoded = hash_password("a long enough password")
    assert verify_password(encoded, "x" * 10_000) is False


def test_needs_rehash_detects_weaker_parameters():
    weak = PasswordHasher(time_cost=1, memory_cost=512, parallelism=1).hash("pw-long-enough")
    current = hash_password("pw-long-enough")
    assert needs_rehash(current) is False
    assert needs_rehash(weak) is True
    assert needs_rehash("garbage") is True


def test_dummy_verification_runs_without_error():
    verify_dummy_password()
    verify_dummy_password()


def test_constant_time_equals():
    assert constant_time_equals("abc", "abc") is True
    assert constant_time_equals("abc", "abd") is False
    assert constant_time_equals("abc", "abcd") is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Alice@Example.TEST", "alice@example.test"),
        ("  bob@example.test  ", "bob@example.test"),
    ],
)
def test_normalize_email(raw, expected):
    assert normalize_email(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "no-at-sign", "@example.test", "a@nodot", "a b@example.test",
     "a@@example.test", "a@.example.test", "a@example.test.", "a\x00@example.test",
     ("x" * 250) + "@example.test"],
)
def test_normalize_email_rejects_malformed(raw):
    with pytest.raises(InvalidEmailError):
        normalize_email(raw)


@pytest.mark.parametrize(
    ("password", "message"),
    [
        ("short", "at least 12"),
        ("x" * 129, "at most 128"),
        (" " * 20, "whitespace"),
        ("Person@Example.test", "email"),
    ],
)
def test_password_policy_rejects(password, message):
    with pytest.raises(PasswordPolicyError, match=message):
        validate_password_policy(password, "person@example.test")


def test_password_policy_has_no_composition_rules():
    validate_password_policy("all lowercase words only", "person@example.test")
    validate_password_policy("x" * 128, None)
