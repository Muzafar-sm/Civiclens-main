"""FastAPI dependencies that enforce authentication, Origin and CSRF.

Error bodies use a stable ``code`` so the frontend can tell situations apart
without parsing messages:

* 401 ``session_required``    no, expired, revoked or inactive-user session
* 401 ``invalid_credentials`` wrong login (raised by the login route only)
* 403 ``origin_not_allowed``  unsafe request without an allow-listed Origin
* 403 ``csrf_invalid``        missing or wrong X-CSRF-Token
* 415 ``json_required``       login body not sent as application/json
* 429 ``login_throttled``     too many failed logins

Origin allow-list: explicit entries of ``CORS_ORIGINS`` only. A ``*`` entry
is never trusted for state-changing requests.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.auth.passwords import constant_time_equals
from app.auth.sessions import resolve_session
from app.core.config import Settings, get_settings
from app.database import get_db
from app.models import User, UserSession

CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

CODE_SESSION_REQUIRED = "session_required"
CODE_INVALID_CREDENTIALS = "invalid_credentials"
CODE_ORIGIN_NOT_ALLOWED = "origin_not_allowed"
CODE_CSRF_INVALID = "csrf_invalid"
CODE_JSON_REQUIRED = "json_required"
CODE_LOGIN_THROTTLED = "login_throttled"


def auth_error(status_code: int, code: str, message: str, headers=None) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message},
        headers=headers,
    )


@dataclass(frozen=True)
class AuthContext:
    user: User
    session: UserSession


def get_auth_settings() -> Settings:
    return get_settings()


def trusted_origins(settings: Settings) -> frozenset[str]:
    return frozenset(
        origin.rstrip("/") for origin in settings.cors_origin_list if origin != "*"
    )


def client_ip(request: Request, settings: Settings) -> str | None:
    """Client address used for IP throttling.

    ``X-Forwarded-For`` is trusted only with TRUST_PROXY_HEADERS=true, and then
    only its last entry (the one appended by the single trusted proxy hop);
    earlier entries are client-controlled.
    """
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            return parts[-1][:64]
    return request.client.host if request.client else None


def session_token_from(request: Request, settings: Settings) -> str | None:
    return request.cookies.get(settings.session_cookie_name)


def require_trusted_origin(
    request: Request, settings: Settings = Depends(get_auth_settings)
) -> None:
    """Reject unsafe requests whose Origin is missing or not allow-listed."""
    if request.method in SAFE_METHODS:
        return
    origin = (request.headers.get("origin") or "").rstrip("/")
    if not origin or origin not in trusted_origins(settings):
        raise auth_error(403, CODE_ORIGIN_NOT_ALLOWED, "Request origin is not allowed")


def require_json_body(request: Request) -> None:
    content_type = request.headers.get("content-type", "")
    if content_type.split(";")[0].strip().lower() != "application/json":
        raise auth_error(415, CODE_JSON_REQUIRED, "Request body must be JSON")


def get_current_auth(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_auth_settings),
) -> AuthContext:
    """Resolve the session cookie or raise 401 ``session_required``."""
    resolved = resolve_session(db, session_token_from(request, settings), settings)
    if resolved is None:
        db.rollback()
        raise auth_error(401, CODE_SESSION_REQUIRED, "Authentication required")
    if resolved.touched:
        db.commit()  # persist the throttled last_seen_at update only
    return AuthContext(user=resolved.user, session=resolved.session)


def get_current_user(auth: AuthContext = Depends(get_current_auth)) -> User:
    return auth.user


def require_csrf(
    request: Request,
    auth: AuthContext = Depends(get_current_auth),
    _origin: None = Depends(require_trusted_origin),
) -> AuthContext:
    """Authenticated + allow-listed Origin + matching CSRF token (unsafe methods)."""
    if request.method not in SAFE_METHODS:
        presented = request.headers.get(CSRF_HEADER, "")
        if not presented or not constant_time_equals(presented, auth.session.csrf_token):
            raise auth_error(403, CODE_CSRF_INVALID, "Missing or invalid CSRF token")
    return auth


def require_csrf_user(auth: AuthContext = Depends(require_csrf)) -> User:
    return auth.user
