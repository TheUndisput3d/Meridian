"""The Evals page API: lists result files, serves one, and never reads outside the folder."""

import json

import httpx
import pytest
from pydantic import SecretStr

pytestmark = pytest.mark.integration

RUN = {
    "mode": "open-local",
    "mode_label": "Open (local)",
    "strategy": "scaffolded",
    "models": "Qwen3 4B",
    "started": "2026-12-11T10:00:00+00:00",
    "finished": "2026-12-11T10:40:00+00:00",
    "complete": True,
    "summary": {"scenarios": 2, "passed": 1, "success_rate": 0.5},
    "results": [{"scenario": "a", "outcome": {"passed": True}}],
}


@pytest.fixture
async def evals_api(clean_database, tmp_path):
    from meridian.auth.routes import login_limiter
    from meridian.main import create_app
    from meridian.settings import Settings

    (tmp_path / "open-local-20261211T1000.json").write_text(json.dumps(RUN))
    (tmp_path / "broken-20261211T1001.json").write_text("{not json")
    (tmp_path / "notes.txt").write_text("ignored")
    settings = Settings(
        _env_file=None, environment="test", secret_key=SecretStr("t" * 48), evals_results_dir=str(tmp_path)
    )
    app = create_app(settings, database=clean_database)
    login_limiter._hits.clear()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        yield http


async def test_runs_are_listed_and_served(evals_api) -> None:
    listed = (await evals_api.get("/api/evals")).json()
    assert listed["directory_configured"] is True
    assert [r["file"] for r in listed["runs"]] == ["open-local-20261211T1000.json"]
    assert "results" not in listed["runs"][0]
    run = (await evals_api.get("/api/evals/open-local-20261211T1000.json")).json()
    assert run["results"][0]["scenario"] == "a"


@pytest.mark.parametrize("name", ["..%2F..%2Fetc%2Fpasswd", "notes.txt", "missing-20261211T0000.json"])
async def test_other_files_are_not_served(evals_api, name) -> None:
    assert (await evals_api.get(f"/api/evals/{name}")).status_code == 404


async def test_without_a_folder_the_page_says_so(api) -> None:
    assert (await api.get("/api/evals")).json() == {"directory_configured": False, "runs": []}
