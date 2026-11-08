import pytest

pytestmark = pytest.mark.integration

OWNER = {"email": "owner@example.com", "display_name": "Owner", "password": "a-long-enough-password"}


async def _setup(client):
    response = await client.post("/api/auth/setup", json=OWNER)
    assert response.status_code == 201, response.text
    return response


def _csrf(client) -> dict[str, str]:
    return {"x-csrf-token": client.cookies["meridian_csrf"]}


async def test_health(client) -> None:
    response = await client.get("/healthz")
    assert response.json()["status"] == "ok"


async def test_first_run_setup_creates_owner_and_signs_in(client) -> None:
    assert (await client.get("/api/auth/setup")).json() == {"needs_setup": True}
    await _setup(client)
    assert (await client.get("/api/auth/setup")).json() == {"needs_setup": False}
    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "owner@example.com"


async def test_setup_is_refused_once_an_owner_exists(client) -> None:
    await _setup(client)
    second = await client.post("/api/auth/setup", json={**OWNER, "email": "intruder@example.com"})
    assert second.status_code == 409
    assert second.headers["content-type"].startswith("application/problem+json")


async def test_setup_rejects_short_password(client) -> None:
    response = await client.post("/api/auth/setup", json={**OWNER, "password": "short"})
    assert response.status_code == 422


async def test_session_cookie_is_http_only(client) -> None:
    response = await _setup(client)
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith("meridian_session="))
    csrf_cookie = next(c for c in cookies if c.startswith("meridian_csrf="))
    assert "HttpOnly" in session_cookie
    assert "SameSite=lax" in session_cookie
    assert "HttpOnly" not in csrf_cookie


async def test_login_with_wrong_password_is_rejected(client) -> None:
    await _setup(client)
    client.cookies.clear()
    response = await client.post("/api/auth/login", json={"email": OWNER["email"], "password": "nope"})
    assert response.status_code == 401
    unknown = await client.post("/api/auth/login", json={"email": "who@example.com", "password": "nope"})
    assert unknown.status_code == 401


async def test_login_is_case_insensitive_on_email(client) -> None:
    await _setup(client)
    client.cookies.clear()
    response = await client.post(
        "/api/auth/login", json={"email": "OWNER@example.com", "password": OWNER["password"]}
    )
    assert response.status_code == 200


async def test_unsafe_request_without_csrf_header_is_rejected(client) -> None:
    await _setup(client)
    assert (await client.post("/api/auth/logout")).status_code == 403
    assert (await client.post("/api/auth/logout", headers={"x-csrf-token": "forged"})).status_code == 403


async def test_logout_revokes_the_session(client) -> None:
    await _setup(client)
    token = client.cookies["meridian_session"]
    assert (await client.post("/api/auth/logout", headers=_csrf(client))).status_code == 204
    client.cookies.set("meridian_session", token)
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_requests_without_session_are_unauthorized(client) -> None:
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_login_is_rate_limited(client) -> None:
    await _setup(client)
    client.cookies.clear()
    statuses = [
        (await client.post("/api/auth/login", json={"email": OWNER["email"], "password": "bad"})).status_code
        for _ in range(11)
    ]
    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429
