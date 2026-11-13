from decimal import Decimal

import pytest

from meridian.llm.catalog import default_config_dir, load_catalog
from meridian.llm.types import Usage

CONFIG = default_config_dir()


def catalog(env: dict[str, str] | None = None):
    return load_catalog(CONFIG, env or {})


def test_every_mode_binds_all_roles_to_known_models() -> None:
    cat = catalog()
    assert {"claude-balanced", "openai-balanced", "open-local"} <= set(cat.modes)
    for mode in cat.modes.values():
        assert set(mode.roles) == {"orchestrator", "specialist", "reviewer"}


def test_strategy_follows_tool_calling_strength() -> None:
    cat = catalog()
    assert cat.mode("claude-max").strategy == "agentic"
    assert cat.mode("openai-economy").strategy == "agentic"
    assert cat.mode("open-local").strategy == "scaffolded"


def test_paid_flag() -> None:
    cat = catalog()
    assert cat.mode("claude-balanced").paid
    assert not cat.mode("open-local").paid


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"ANTHROPIC_API_KEY": "k", "OPENAI_API_KEY": "k"}, "claude-balanced"),
        ({"OPENAI_API_KEY": "k"}, "openai-balanced"),
        ({}, "open-local"),
    ],
)
def test_default_mode_prefers_configured_paid_providers(env: dict[str, str], expected: str) -> None:
    assert catalog(env).default_mode(env).id == expected


def test_unavailable_mode_explains_missing_credential() -> None:
    cat = catalog()
    status = cat.status(cat.mode("claude-max"), {})
    assert not status.available
    assert "ANTHROPIC_API_KEY" in (status.reason or "")
    assert cat.status(cat.mode("open-local"), {}).available


def test_ollama_model_override_applies_to_every_role() -> None:
    env = {"OLLAMA_MODEL": "qwen3:1.7b"}
    mode = catalog(env).mode("open-local")
    assert {b.model.id for b in mode.roles.values()} == {"qwen3:1.7b"}


def test_ollama_base_url_from_env() -> None:
    cat = catalog()
    ollama = cat.providers["ollama"]
    assert ollama.resolved_base_url({}) == "http://localhost:11434/v1"
    assert ollama.resolved_base_url({"OLLAMA_BASE_URL": "http://gpu:11434/v1"}) == "http://gpu:11434/v1"


def test_cost_uses_cache_prices_when_known() -> None:
    sonnet = catalog().models["claude-sonnet-5-5"]
    usage = Usage(input_tokens=1_000_000, output_tokens=100_000, cache_read_tokens=2_000_000)
    # 2.00 + 1.00 + 0.20
    assert sonnet.price.cost(usage) == Decimal("3.2")


def test_cached_input_without_a_listed_price_is_billed_at_full_input_price() -> None:
    sol = catalog().models["gpt-6.2-sol"]
    assert sol.price.cost(Usage(cache_read_tokens=1_000_000)) == Decimal("2")


def test_local_models_are_free() -> None:
    qwen = catalog().models["qwen3:4b-instruct-2507"]
    assert qwen.price.cost(Usage(input_tokens=10**7, output_tokens=10**7)) == 0


def test_unavailable_reason_names_the_key_to_add() -> None:
    catalog = load_catalog(default_config_dir(), {})
    status = catalog.status(catalog.mode("claude-balanced"), {})
    assert not status.available
    assert status.reason == "Add ANTHROPIC_API_KEY to .env to use this mode."
