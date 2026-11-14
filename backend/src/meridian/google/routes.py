"""Connecting the owner's Google account, and the hub's internal access-token endpoint."""

from __future__ import annotations

import secrets
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from meridian.api.deps import AppSettings, CurrentUser
from meridian.core.crypto import sign, verify
from meridian.core.errors import AppError
from meridian.core.logging import get_logger
from meridian.core.security import constant_time_equals
from meridian.google.models import GoogleError
from meridian.google.oauth import SCOPES, authorization_url, exchange_code, pkce_pair
from meridian.google.vault import GoogleVault

log = get_logger(__name__)
router = APIRouter(prefix="/api/google", tags=["google"])
internal = APIRouter(prefix="/api/internal", tags=["internal"], include_in_schema=False)

STATE_COOKIE = "meridian_google_oauth"
STATE_PURPOSE = "google-oauth-state"
STATE_TTL = 600
SETTINGS_PAGE = "/settings"


class GoogleStatus(BaseModel):
    mode: Literal["demo", "real"]
    configured: bool
    connected: bool
    needs_reconnect: bool
    email: str | None = None
    scopes: list[str] = []
    missing_scopes: list[str] = []
    connected_at: datetime | None = None
    last_error: str | None = None
    redirect_uri: str


class ConnectResult(BaseModel):
    authorization_url: str


class AccessToken(BaseModel):
    access_token: str
    expires_at: float


def vault_of(request: Request) -> GoogleVault:
    vault: GoogleVault = request.app.state.google_vault
    return vault


@router.get("/status", response_model=GoogleStatus)
async def google_status(request: Request, _: CurrentUser, settings: AppSettings) -> GoogleStatus:
    status = await vault_of(request).status()
    base = GoogleStatus(
        mode=settings.google_mode,
        configured=settings.google_oauth_configured,
        connected=False,
        needs_reconnect=False,
        redirect_uri=settings.google_redirect_uri,
    )
    if settings.google_mode == "demo":
        return base.model_copy(
            update={"connected": True, "email": "alex@example.com (demo)", "scopes": list(SCOPES)}
        )
    if status is None:
        return base
    return base.model_copy(
        update={
            "connected": status.status == "connected",
            "needs_reconnect": status.status == "reconnect_needed" or bool(status.missing_scopes),
            "email": status.email,
            "scopes": status.scopes,
            "missing_scopes": status.missing_scopes,
            "connected_at": status.connected_at,
            "last_error": status.last_error,
        }
    )


@router.post("/connect", response_model=ConnectResult)
async def connect_google(
    request: Request, response: Response, user: CurrentUser, settings: AppSettings
) -> ConnectResult:
    if settings.google_mode == "demo":
        raise AppError(
            409, "Demo mode uses a built-in Google account", "Set GOOGLE_MODE=real to connect your own."
        )
    client = settings.google_oauth_client()
    if client is None:
        raise AppError(
            400,
            "Google sign-in is not configured",
            "Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env; see docs/google-setup.md.",
        )
    state = secrets.token_urlsafe(24)
    verifier, challenge = pkce_pair()
    response.set_cookie(
        STATE_COOKIE,
        sign(
            {"state": state, "verifier": verifier},
            settings.secret_key.get_secret_value(),
            purpose=STATE_PURPOSE,
            ttl_seconds=STATE_TTL,
        ),
        max_age=STATE_TTL,
        httponly=True,
        secure=settings.public_base_url.startswith("https://"),
        samesite="lax",  # sent on Google's top-level redirect back to us
        path="/api/google",
    )
    return ConnectResult(
        authorization_url=authorization_url(
            client, state=state, code_challenge=challenge, login_hint=user.email
        )
    )


def _back(**params: str) -> RedirectResponse:
    redirect = RedirectResponse(f"{SETTINGS_PAGE}?{urlencode(params)}", status_code=303)
    redirect.delete_cookie(STATE_COOKIE, path="/api/google")
    return redirect


@router.get("/callback", include_in_schema=False)
async def google_callback(
    request: Request,
    _: CurrentUser,
    settings: AppSettings,
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    if error:
        return _back(
            google_error="Google sign-in was cancelled"
            if error == "access_denied"
            else f"Google said: {error}"
        )
    cookie = request.cookies.get(STATE_COOKIE, "")
    saved = verify(cookie, settings.secret_key.get_secret_value(), purpose=STATE_PURPOSE) if cookie else None
    if not saved or not state or not code or not constant_time_equals(saved["state"], state):
        log.warning("google.callback_state_mismatch")
        return _back(google_error="The sign-in link expired or was not started here. Try connecting again.")
    client = settings.google_oauth_client()
    if client is None:
        return _back(google_error="Google sign-in is not configured")
    vault = vault_of(request)
    try:
        grant = await exchange_code(vault.http, client, code=code, code_verifier=saved["verifier"])
    except GoogleError as exc:
        return _back(google_error=str(exc))
    await vault.store(grant)
    return _back(google="connected")


@router.post("/disconnect", status_code=204)
async def disconnect_google(request: Request, _: CurrentUser) -> Response:
    await vault_of(request).disconnect()
    return Response(status_code=204)


@internal.post("/google/access-token", response_model=AccessToken)
async def internal_access_token(
    request: Request, settings: AppSettings, authorization: Annotated[str, Header()] = ""
) -> AccessToken:
    """For the MCP hub only (blocked at the public proxy as well): a short-lived Google access token."""
    expected = settings.mcp_service_token.get_secret_value() if settings.mcp_service_token else ""
    if not expected or not constant_time_equals(authorization, f"Bearer {expected}"):
        raise AppError(401, "Unauthorized")
    try:
        token, expires_at = await vault_of(request).access_token()
    except GoogleError as error:
        raise AppError(409 if error.reconnect else 502, "Google unavailable", str(error)) from error
    return AccessToken(access_token=token, expires_at=expires_at)
