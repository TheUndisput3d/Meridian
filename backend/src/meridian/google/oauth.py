"""Google OAuth 2.0 for a web server app: authorisation URL with PKCE, code exchange, refresh, revoke."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from meridian.google.models import GoogleError

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"

# Minimal scopes for everything Meridian does (see docs/google-setup.md). gmail.modify reads, drafts,
# sends and labels mail but cannot permanently delete it.
SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/contacts.other.readonly",
    "https://www.googleapis.com/auth/tasks",
)


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    client_secret: str
    redirect_uri: str


@dataclass(frozen=True)
class Grant:
    email: str
    scopes: tuple[str, ...]
    refresh_token: str
    access_token: str
    expires_in: int


def pkce_pair() -> tuple[str, str]:
    """(code_verifier, S256 code_challenge)."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorization_url(client: OAuthClient, *, state: str, code_challenge: str, login_hint: str = "") -> str:
    params = {
        "client_id": client.client_id,
        "redirect_uri": client.redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",  # we need a refresh token
        "prompt": "consent",  # Google only returns a refresh token on consent
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if login_hint:
        params["login_hint"] = login_hint
    return f"{AUTH_URL}?{urlencode(params)}"


def _id_token_email(id_token: str) -> str:
    # The ID token comes straight from Google's token endpoint over TLS, so its claims can be read
    # without verifying the signature (Google's documented guidance for this case).
    payload = id_token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    if not claims.get("email_verified", False):
        raise GoogleError("The Google account's email address is not verified")
    return str(claims["email"])


def _error(response: httpx.Response) -> GoogleError:
    try:
        body = response.json()
    except ValueError:
        body = {}
    code = body.get("error", f"HTTP {response.status_code}")
    reconnect = code in ("invalid_grant", "unauthorized_client")
    return GoogleError(f"Google OAuth error: {code}", status=response.status_code, reconnect=reconnect)


async def exchange_code(
    http: httpx.AsyncClient, client: OAuthClient, *, code: str, code_verifier: str
) -> Grant:
    response = await http.post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": client.client_id,
            "client_secret": client.client_secret,
            "redirect_uri": client.redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": code_verifier,
        },
    )
    if response.status_code != 200:
        raise _error(response)
    body = response.json()
    if not body.get("refresh_token"):
        raise GoogleError("Google did not return a refresh token; remove Meridian's access and connect again")
    return Grant(
        email=_id_token_email(body["id_token"]),
        scopes=tuple(sorted(body.get("scope", "").split())),
        refresh_token=body["refresh_token"],
        access_token=body["access_token"],
        expires_in=int(body.get("expires_in", 3600)),
    )


async def refresh_access_token(
    http: httpx.AsyncClient, client: OAuthClient, refresh_token: str
) -> tuple[str, int]:
    """(access_token, expires_in). Raises GoogleError(reconnect=True) if the grant is gone."""
    response = await http.post(
        TOKEN_URL,
        data={
            "client_id": client.client_id,
            "client_secret": client.client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
    )
    if response.status_code != 200:
        raise _error(response)
    body = response.json()
    return body["access_token"], int(body.get("expires_in", 3600))


async def revoke(http: httpx.AsyncClient, token: str) -> None:
    """Best effort: a token that is already invalid is fine."""
    await http.post(REVOKE_URL, data={"token": token})
