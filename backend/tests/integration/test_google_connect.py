"""Connecting Google: OAuth with PKCE and state, encrypted storage, refresh, reconnect and revoke.

Google's endpoints are simulated with httpx.MockTransport; nothing leaves the machine.
"""

import base64
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from meridian.google.oauth import REVOKE_URL, SCOPES, TOKEN_URL
from meridian.google.vault import GoogleAccount

pytestmark = pytest.mark.integration
SERVICE_TOKEN = "s" * 40


def id_token(email: str, verified: bool = True) -> str:
    claims = base64.urlsafe_b64encode(
        json.dumps({"email": email, "email_verified": verified}).encode()
    ).decode()
    return f"header.{claims.rstrip('=')}.signature"


class FakeGoogleOAuth:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, list[str]]]] = []
        self.refresh_fails = False
        self.verified = True
        self.refresh_count = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        url = str(request.url)
        self.requests.append((url, form))
        if url == TOKEN_URL and form["grant_type"] == ["authorization_code"]:
            assert form["code"] == ["the-code"]
            assert len(form["code_verifier"][0]) > 40
            return httpx.Response(
                200,
                json={
                    "access_token": "access-1",
                    "refresh_token": "refresh-secret",
                    "expires_in": 3599,
                    "scope": " ".join(SCOPES),
                    "id_token": id_token("alex@gmail.example", self.verified),
                },
            )
        if url == TOKEN_URL and form["grant_type"] == ["refresh_token"]:
            if self.refresh_fails:
                return httpx.Response(400, json={"error": "invalid_grant"})
            assert form["refresh_token"] == ["refresh-secret"]
            self.refresh_count += 1
            return httpx.Response(
                200, json={"access_token": f"access-r{self.refresh_count}", "expires_in": 3599}
            )
        if url == REVOKE_URL:
            return httpx.Response(200)
        return httpx.Response(404)


@pytest.fixture
def google() -> FakeGoogleOAuth:
    return FakeGoogleOAuth()


@pytest.fixture
async def api(clean_database, google, monkeypatch):
    from meridian.auth.routes import login_limiter
    from meridian.main import create_app
    from meridian.settings import Settings

    settings = Settings(
        _env_file=None,
        environment="test",
        secret_key=SecretStr("t" * 48),
        google_client_id="client-id.apps.googleusercontent.com",
        google_client_secret=SecretStr("client-secret"),
        mcp_service_token=SecretStr(SERVICE_TOKEN),
        public_base_url="http://localhost:8080",
    )
    app = create_app(
        settings,
        database=clean_database,
        google_http=httpx.AsyncClient(transport=httpx.MockTransport(google.handler)),
    )
    login_limiter._hits.clear()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={
                "email": "alex@gmail.example",
                "display_name": "Alex",
                "password": "a-long-enough-password",
            },
        )
        http.headers["x-csrf-token"] = http.cookies["meridian_csrf"]
        http.app = app  # type: ignore[attr-defined]
        yield http


async def connect(api) -> httpx.Response:
    start = await api.post("/api/google/connect")
    assert start.status_code == 200, start.text
    params = parse_qs(urlparse(start.json()["authorization_url"]).query)
    return await api.get("/api/google/callback", params={"code": "the-code", "state": params["state"][0]})


async def test_status_before_connecting(api) -> None:
    status = (await api.get("/api/google/status")).json()
    assert status["mode"] == "real"
    assert status["configured"] is True
    assert status["connected"] is False
    assert status["redirect_uri"] == "http://localhost:8080/api/google/callback"


async def test_authorization_url_asks_for_offline_access_with_pkce(api) -> None:
    url = (await api.post("/api/google/connect")).json()["authorization_url"]
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert parsed.netloc == "accounts.google.com"
    assert params["access_type"] == ["offline"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["redirect_uri"] == ["http://localhost:8080/api/google/callback"]
    assert params["login_hint"] == ["alex@gmail.example"]
    assert "https://www.googleapis.com/auth/gmail.modify" in params["scope"][0]
    assert "https://mail.google.com/" not in params["scope"][0]  # never the full-access scope


async def test_connecting_stores_the_refresh_token_encrypted(api, clean_database) -> None:
    response = await connect(api)
    assert response.status_code == 303
    assert response.headers["location"] == "/settings?google=connected"

    status = (await api.get("/api/google/status")).json()
    assert status["connected"] is True
    assert status["email"] == "alex@gmail.example"
    assert status["missing_scopes"] == []

    async with clean_database.session() as session:
        account = await session.scalar(select(GoogleAccount))
    assert b"refresh-secret" not in account.refresh_token_enc


async def test_callback_rejects_a_forged_or_missing_state(api, google) -> None:
    await api.post("/api/google/connect")
    forged = await api.get("/api/google/callback", params={"code": "the-code", "state": "attacker"})
    assert "google_error" in forged.headers["location"]
    api.cookies.delete("meridian_google_oauth", path="/api/google")
    missing = await api.get("/api/google/callback", params={"code": "the-code", "state": "x"})
    assert "google_error" in missing.headers["location"]
    assert not [r for r in google.requests if r[0] == TOKEN_URL]  # no code was ever exchanged


async def test_denied_consent_and_unverified_emails(api, google) -> None:
    denied = await api.get("/api/google/callback", params={"error": "access_denied"})
    assert "cancelled" in denied.headers["location"]
    google.verified = False
    response = await connect(api)
    assert "not+verified" in response.headers["location"]


async def test_callback_needs_the_owner_session(api) -> None:
    start = await api.post("/api/google/connect")
    state = parse_qs(urlparse(start.json()["authorization_url"]).query)["state"][0]
    await api.post("/api/auth/logout")
    response = await api.get("/api/google/callback", params={"code": "the-code", "state": state})
    assert response.status_code == 401


async def test_internal_access_token_requires_the_service_token(api, google) -> None:
    await connect(api)
    assert (await api.post("/api/internal/google/access-token")).status_code == 401
    wrong = await api.post("/api/internal/google/access-token", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401
    ok = await api.post(
        "/api/internal/google/access-token", headers={"Authorization": f"Bearer {SERVICE_TOKEN}"}
    )
    assert ok.json()["access_token"] == "access-1"  # cached from the code exchange


async def test_expired_tokens_refresh_and_revoked_grants_need_a_reconnect(api, google) -> None:
    await connect(api)
    vault = api.app.state.google_vault
    vault._cached = None
    token, _ = await vault.access_token()
    assert token == "access-r1"

    vault._cached = None
    google.refresh_fails = True
    response = await api.post(
        "/api/internal/google/access-token", headers={"Authorization": f"Bearer {SERVICE_TOKEN}"}
    )
    assert response.status_code == 409
    status = (await api.get("/api/google/status")).json()
    assert status["connected"] is False
    assert status["needs_reconnect"] is True
    assert "invalid_grant" in status["last_error"]
    assert await vault.is_connected() is False


async def test_disconnect_revokes_and_forgets(api, google) -> None:
    await connect(api)
    assert (await api.post("/api/google/disconnect")).status_code == 204
    assert any(url == REVOKE_URL and form["token"] == ["refresh-secret"] for url, form in google.requests)
    assert (await api.get("/api/google/status")).json()["connected"] is False


async def test_demo_mode_reports_the_demo_account_and_refuses_to_connect(clean_database) -> None:
    from meridian.main import create_app
    from meridian.settings import Settings

    settings = Settings(
        _env_file=None, environment="test", secret_key=SecretStr("t" * 48), google_mode="demo"
    )
    app = create_app(settings, database=clean_database)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        http.headers["x-csrf-token"] = http.cookies["meridian_csrf"]
        assert (await http.get("/api/google/status")).json()["email"] == "alex@example.com (demo)"
        assert (await http.post("/api/google/connect")).status_code == 409


def test_google_http_injection_is_refused_outside_tests() -> None:
    from meridian.main import create_app
    from meridian.settings import Settings

    settings = Settings(_env_file=None, environment="development", secret_key=SecretStr("t" * 48))
    with pytest.raises(ValueError, match="only allowed in tests"):
        create_app(settings, google_http=httpx.AsyncClient())
