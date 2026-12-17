"""Session authentication endpoints: login, logout, current session.

The session token travels only in an HttpOnly cookie. The CSRF token is
returned in JSON so the frontend can keep it in memory and echo it in
``X-CSRF-Token``. Responses are marked ``Cache-Control: no-store``.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth.authentication import login, logout
from app.auth.dependencies import (
    CODE_CSRF_INVALID,
    CODE_INVALID_CREDENTIALS,
    CODE_LOGIN_THROTTLED,
    CODE_SESSION_REQUIRED,
    CSRF_HEADER,
    SAFE_METHODS,
    auth_error,
    client_ip,
    get_auth_settings,
    require_json_body,
    require_trusted_origin,
    session_token_from,
)
from app.auth.exceptions import InvalidCredentialsError, LoginThrottledError
from app.auth.passwords import constant_time_equals
from app.auth.sessions import resolve_session
from app.core.config import Settings
from app.database import get_db
from app.models.types import utcnow

router = APIRouter()

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Generous bounds: the service applies the real policy uniformly so that
    # length alone never produces a distinguishable response.
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


class SessionUser(BaseModel):
    id: int
    email: str


class SessionResponse(BaseModel):
    user: SessionUser
    csrf_token: str


def _set_session_cookie(response: Response, settings: Settings, token: str, max_age: int):
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=max(0, max_age),
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite=settings.session_cookie_samesite,
    )


def _clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite=settings.session_cookie_samesite,
    )


def _apply_no_store(response: Response) -> None:
    for key, value in _NO_STORE.items():
        response.headers[key] = value


@router.post(
    "/login",
    response_model=SessionResponse,
    dependencies=[Depends(require_trusted_origin), Depends(require_json_body)],
)
def login_endpoint(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_auth_settings),
):
    try:
        result = login(
            db,
            email=body.email,
            password=body.password,
            settings=settings,
            client_ip=client_ip(request, settings),
            user_agent=request.headers.get("user-agent"),
            presented_token=session_token_from(request, settings),
        )
    except LoginThrottledError as exc:
        raise auth_error(
            429,
            CODE_LOGIN_THROTTLED,
            str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds), **_NO_STORE},
        ) from None
    except InvalidCredentialsError as exc:
        raise auth_error(
            401, CODE_INVALID_CREDENTIALS, str(exc), headers=_NO_STORE
        ) from None

    new = result.new_session
    max_age = int((new.session.expires_at - utcnow()).total_seconds())
    _set_session_cookie(response, settings, new.token, max_age)
    _apply_no_store(response)
    return SessionResponse(
        user=SessionUser(id=result.user.id, email=result.user.email),
        csrf_token=new.session.csrf_token,
    )


@router.get("/session", response_model=SessionResponse)
def session_endpoint(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_auth_settings),
):
    token = session_token_from(request, settings)
    resolved = resolve_session(db, token, settings)
    if resolved is None:
        db.rollback()
        headers = dict(_NO_STORE)
        if token:
            # Ask the browser to drop a dead cookie.
            clear = Response()
            _clear_session_cookie(clear, settings)
            headers["set-cookie"] = clear.headers["set-cookie"]
        raise auth_error(401, CODE_SESSION_REQUIRED, "Authentication required", headers)
    if resolved.touched:
        db.commit()
    _apply_no_store(response)
    return SessionResponse(
        user=SessionUser(id=resolved.user.id, email=resolved.user.email),
        csrf_token=resolved.session.csrf_token,
    )


@router.post(
    "/logout",
    status_code=204,
    dependencies=[Depends(require_trusted_origin)],
)
def logout_endpoint(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_auth_settings),
):
    """Revoke the current session. Requires CSRF while the session is valid.

    An already-invalid session needs no CSRF (there is nothing to revoke);
    the cookie is cleared either way and the response is always 204, so the
    endpoint cannot be used to probe session validity.
    """
    token = session_token_from(request, settings)
    resolved = resolve_session(db, token, settings)
    if resolved is not None and request.method not in SAFE_METHODS:
        presented = request.headers.get(CSRF_HEADER, "")
        if not presented or not constant_time_equals(
            presented, resolved.session.csrf_token
        ):
            db.rollback()
            raise auth_error(403, CODE_CSRF_INVALID, "Missing or invalid CSRF token")
    db.rollback()  # discard any last_seen touch; logout commits its own change
    if resolved is not None:
        logout(db, token=token)
    response = Response(status_code=204)
    _clear_session_cookie(response, settings)
    _apply_no_store(response)
    return response

