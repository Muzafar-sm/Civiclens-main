"""Authentication errors. Messages are safe to show to an end user."""

from __future__ import annotations


class AuthError(Exception):
    """Base class for authentication failures."""


class InvalidEmailError(AuthError, ValueError):
    """The email address is not structurally valid."""


class PasswordPolicyError(AuthError, ValueError):
    """The proposed password violates the password policy."""


class InvalidCredentialsError(AuthError):
    """Wrong email, wrong password, or inactive account. Deliberately one type."""

    def __init__(self) -> None:
        super().__init__("Invalid email or password")


class LoginThrottledError(AuthError):
    """Too many failed attempts for this email or client address."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__("Too many login attempts. Try again later.")


class UserExistsError(AuthError):
    """An account with that email already exists (admin CLI only)."""


class UserNotFoundError(AuthError, LookupError):
    """No account with that email (admin CLI only)."""
