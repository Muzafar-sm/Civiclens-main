"""Argon2id password hashing and the password/email policy.

Uses ``argon2-cffi`` with the RFC 9106 low-memory profile (argon2id,
t=3, m=64 MiB, p=4), pinned below. The encoded hash carries its own parameters, so raising
the cost later only requires ``needs_rehash`` on the next successful login.

Policy follows NIST SP 800-63B: length limits only, no composition rules.
"""

from __future__ import annotations

import hmac

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.auth.exceptions import InvalidEmailError, PasswordPolicyError

MIN_PASSWORD_LENGTH = 12
# Bounds hashing work per request and blocks oversized payload abuse.
MAX_PASSWORD_LENGTH = 128
MAX_EMAIL_LENGTH = 254

# Pinned explicitly (RFC 9106 low-memory profile) so a library default change
# cannot silently weaken hashing.
ARGON2_TIME_COST = 3
ARGON2_MEMORY_COST_KIB = 64 * 1024
ARGON2_PARALLELISM = 4
ARGON2_HASH_LEN = 32
ARGON2_SALT_LEN = 16

_hasher = PasswordHasher(
    time_cost=ARGON2_TIME_COST,
    memory_cost=ARGON2_MEMORY_COST_KIB,
    parallelism=ARGON2_PARALLELISM,
    hash_len=ARGON2_HASH_LEN,
    salt_len=ARGON2_SALT_LEN,
    type=Type.ID,
)
_dummy_hash: str | None = None


def normalize_email(raw: str) -> str:
    """Trim and lowercase. Raises ``InvalidEmailError`` for malformed input.

    Intentionally minimal (no external validator): one '@', non-empty local
    part and a dotted domain, no whitespace or control characters.
    """
    if not isinstance(raw, str):
        raise InvalidEmailError("Email must be text")
    email = raw.strip().lower()
    if not email or len(email) > MAX_EMAIL_LENGTH:
        raise InvalidEmailError("Email is empty or too long")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in email):
        raise InvalidEmailError("Email must not contain whitespace")
    local, sep, domain = email.rpartition("@")
    if not sep or not local or "@" in local or "." not in domain:
        raise InvalidEmailError("Email address is not valid")
    if domain.startswith(".") or domain.endswith("."):
        raise InvalidEmailError("Email address is not valid")
    return email


def validate_password_policy(password: str, email: str | None = None) -> None:
    if not isinstance(password, str):
        raise PasswordPolicyError("Password must be text")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
        )
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            f"Password must be at most {MAX_PASSWORD_LENGTH} characters"
        )
    if not password.strip():
        raise PasswordPolicyError("Password must not be only whitespace")
    if email is not None and password.strip().lower() == email.strip().lower():
        raise PasswordPolicyError("Password must not equal the email address")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Constant-time verification. Never raises for a wrong or corrupt hash."""
    if not isinstance(password, str) or len(password) > MAX_PASSWORD_LENGTH:
        # Still spend comparable time so length is not a timing oracle.
        verify_dummy_password()
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def verify_dummy_password() -> None:
    """Spend one Argon2 verification when no real account exists.

    Equalises response time between "unknown email" and "wrong password".
    """
    global _dummy_hash
    if _dummy_hash is None or needs_rehash(_dummy_hash):
        _dummy_hash = _hasher.hash("civiclens-dummy-password-for-timing")
    try:
        _hasher.verify(_dummy_hash, "not-the-dummy-password")
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        pass


def constant_time_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
