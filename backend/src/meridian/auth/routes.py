"""Owner setup, login and logout."""

from __future__ import annotations

import hmac
from datetime import datetime

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, EmailStr, Field

from meridian.api.deps import CSRF_COOKIE, SESSION_COOKIE, AppSettings, CurrentUser, DbSession
from meridian.auth import service
from meridian.core.errors import AppError
from meridian.core.rate_limit import SlidingWindowLimiter
from meridian.core.security import csrf_token_for

router = APIRouter(prefix="/api/auth", tags=["auth"])

# 10 failed-or-not attempts per 5 minutes per client address.
login_limiter = SlidingWindowLimiter(limit=10, window_seconds=300)


class SetupRequest(BaseModel):
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=12, max_length=256)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class Me(BaseModel):
    id: str
    email: str
    display_name: str


class SetupStatus(BaseModel):
    needs_setup: bool


def _set_session_cookies(response: Response, token: str, expires: datetime, settings: AppSettings) -> None:
    secure = settings.public_base_url.startswith("https://")
    common = {"expires": expires, "secure": secure, "samesite": "lax", "path": "/"}
    response.set_cookie(SESSION_COOKIE, token, httponly=True, **common)  # type: ignore[arg-type]
    csrf = csrf_token_for(token, settings.secret_key.get_secret_value())
    # Readable by the SPA, which echoes it in the X-CSRF-Token header (double submit, bound to the session).
    response.set_cookie(CSRF_COOKIE, csrf, httponly=False, **common)  # type: ignore[arg-type]


def _me(user) -> Me:  # type: ignore[no-untyped-def]
    return Me(id=str(user.id), email=user.email, display_name=user.display_name)


@router.get("/setup", response_model=SetupStatus)
async def setup_status(db: DbSession) -> SetupStatus:
    return SetupStatus(needs_setup=not await service.owner_exists(db))


@router.post("/setup", response_model=Me, status_code=201)
async def setup_owner(
    body: SetupRequest, request: Request, response: Response, db: DbSession, settings: AppSettings
) -> Me:
    try:
        user = await service.create_owner(
            db, email=body.email, display_name=body.display_name, password=body.password
        )
    except service.OwnerAlreadyExistsError:
        raise AppError(409, "Already set up", "An owner account already exists. Sign in instead.") from None
    issued = await service.issue_session(db, user, user_agent=request.headers.get("user-agent"))
    _set_session_cookies(response, issued.token, issued.expires_at, settings)
    return _me(user)


@router.post("/login", response_model=Me)
async def login(
    body: LoginRequest, request: Request, response: Response, db: DbSession, settings: AppSettings
) -> Me:
    client = request.client.host if request.client else "unknown"
    if not login_limiter.allow(client):
        raise AppError(429, "Too many sign-in attempts", "Wait a few minutes and try again.")
    user = await service.authenticate(db, email=body.email, password=body.password)
    if user is None:
        raise AppError(401, "Wrong email or password")
    issued = await service.issue_session(db, user, user_agent=request.headers.get("user-agent"))
    _set_session_cookies(response, issued.token, issued.expires_at, settings)
    return _me(user)


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: DbSession, _: CurrentUser) -> Response:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await service.revoke_session(db, token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=Me)
async def me(user: CurrentUser, request: Request, response: Response, settings: AppSettings) -> Me:
    # Re-issue a CSRF cookie that no longer matches the session (e.g. SECRET_KEY was rotated, or the
    # browser dropped it), so every change isn't refused with 403 until the owner signs in again.
    token = request.cookies.get(SESSION_COOKIE, "")
    expected = csrf_token_for(token, settings.secret_key.get_secret_value())
    if not hmac.compare_digest(request.cookies.get(CSRF_COOKIE, ""), expected):
        secure = settings.public_base_url.startswith("https://")
        response.set_cookie(CSRF_COOKIE, expected, httponly=False, secure=secure, samesite="lax", path="/")
    return _me(user)
