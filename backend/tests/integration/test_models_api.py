"""Settings → Models: per-role overrides are validated, saved, and used to resolve modes."""

import pytest

from meridian.conversations.service import resolve_mode
from meridian.llm.overrides import effective_catalog
from meridian.settings import Settings

pytestmark = pytest.mark.integration


async def test_overrides_are_listed_saved_and_cleared(api, clean_database) -> None:
    listed = (await api.get("/api/models")).json()
    local = next(m for m in listed["modes"] if m["id"] == "open-local")
    assert {r["role"]: r["override"] for r in local["roles"]} == {
        "orchestrator": None,
        "specialist": None,
        "reviewer": None,
    }
    models = {m["id"]: m for m in listed["models"]}
    assert models["qwen3:1.7b"]["available"] is True  # local providers only need a URL
    assert models["claude-haiku-5-5"]["available"] is False  # no key in tests

    saved = await api.put("/api/models/overrides/open-local", json={"specialist": "qwen3:1.7b"})
    assert saved.status_code == 200, saved.text
    roles = {r["role"]: r for r in next(m for m in saved.json()["modes"] if m["id"] == "open-local")["roles"]}
    assert roles["specialist"]["override"] == "qwen3:1.7b"

    async with clean_database.session() as session:
        mode = (await effective_catalog(session)).mode("open-local")
    assert mode.roles["specialist"].model.id == "qwen3:1.7b"
    assert mode.roles["orchestrator"].model.id == "qwen3:4b-instruct"

    cleared = await api.put("/api/models/overrides/open-local", json={"specialist": None})
    roles = {
        r["role"]: r for r in next(m for m in cleared.json()["modes"] if m["id"] == "open-local")["roles"]
    }
    assert roles["specialist"]["override"] is None


@pytest.mark.parametrize(
    ("mode", "body", "message"),
    [
        ("open-local", {"reviewer": "claude-haiku-5-5"}, "isn't set up"),
        ("open-local", {"reviewer": "no-such-model"}, "No model named"),
        ("no-such-mode", {"reviewer": "qwen3:1.7b"}, "No mode named"),
    ],
)
async def test_invalid_overrides_are_refused(api, mode, body, message) -> None:
    response = await api.put(f"/api/models/overrides/{mode}", json=body)
    assert response.status_code == 422
    assert message in response.json()["title"]


async def test_mode_availability_reflects_overrides(clean_database) -> None:
    from meridian.llm.overrides import RoleOverride

    async with clean_database.session() as session:
        # Saved while a key was set; the key has since been removed from .env.
        session.add(RoleOverride(mode_id="open-local", role="reviewer", model_id="claude-haiku-5-5"))
    async with clean_database.session() as session:
        catalog = await effective_catalog(session)
    settings = Settings(_env_file=None, environment="test")
    from meridian.conversations.service import ModeUnavailableError

    with pytest.raises(ModeUnavailableError) as error:
        resolve_mode(settings, "open-local", catalog=catalog)
    assert "ANTHROPIC_API_KEY" in (error.value.detail or "")
