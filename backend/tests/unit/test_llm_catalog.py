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
    qwen = catalog().models["qwen3:4b-instruct"]
    assert qwen.price.cost(Usage(input_tokens=10**7, output_tokens=10**7)) == 0


def test_unavailable_reason_names_the_key_to_add() -> None:
    catalog = load_catalog(default_config_dir(), {})
    status = catalog.status(catalog.mode("claude-balanced"), {})
    assert not status.available
    assert status.reason == "Add ANTHROPIC_API_KEY to .env to use this mode."


def test_open_hosted_needs_its_model_and_price_from_env() -> None:
    cat = catalog({"OPEN_HOSTED_API_KEY": "k"})
    status = cat.status(cat.mode("open-hosted"), {"OPEN_HOSTED_API_KEY": "k"})
    assert not status.available
    assert status.reason == "Set OPEN_HOSTED_MODEL and OPEN_HOSTED_PRICE in .env to use this mode."

    env = {"OPEN_HOSTED_API_KEY": "k", "OPEN_HOSTED_MODEL": "qwen/qwen3-235b", "OPEN_HOSTED_PRICE": "0.2/0.6"}
    cat = catalog(env)
    mode = cat.mode("open-hosted")
    assert cat.status(mode, env).available
    model = mode.binding("orchestrator").model
    assert model.request_model == "qwen/qwen3-235b"
    assert model.label == "Open model (hosted): qwen/qwen3-235b"
    assert (model.price.input, model.price.output) == (Decimal("0.2"), Decimal("0.6"))
    assert mode.paid
    assert model.provider.resolved_base_url(env) == "https://openrouter.ai/api/v1"


@pytest.mark.parametrize("price", ["", "free", "0.2", "-1/2", "1/2/3"])
def test_malformed_prices_keep_the_mode_unavailable(price) -> None:
    env = {"OPEN_HOSTED_API_KEY": "k", "OPEN_HOSTED_MODEL": "m", "OPEN_HOSTED_PRICE": price}
    cat = catalog(env)
    assert (
        cat.status(cat.mode("open-hosted"), env).reason == "Set OPEN_HOSTED_PRICE in .env to use this mode."
    )


def test_hosted_open_models_can_be_marked_as_weak_at_tool_calling() -> None:
    env = {"OPEN_HOSTED_MODEL": "m", "OPEN_HOSTED_PRICE": "0/0", "OPEN_HOSTED_TOOL_CALLING": "weak"}
    model = catalog(env).mode("open-hosted").binding("specialist").model
    assert model.capabilities.tool_calling == "weak"  # the gateway then asks for constrained steps


def test_every_model_declares_its_context_window() -> None:
    cat = catalog()
    assert cat.mode("open-local").binding("orchestrator").model.context_window == 8192
    assert cat.mode("claude-balanced").binding("orchestrator").model.context_window >= 200_000
    changed = cat.with_overrides({"open-local": {"reviewer": "claude-haiku-5-5"}})
    assert changed.mode("open-local").binding("orchestrator").model.context_window == 8192


def test_hybrid_modes_plan_with_a_paid_model_and_read_locally() -> None:
    cat = catalog({"OLLAMA_MODEL": "qwen3:1.7b"})
    for mode_id, planner in (("hybrid-claude", "claude-sonnet-5-5"), ("hybrid-openai", "gpt-6.2-sol")):
        mode = cat.mode(mode_id)
        assert mode.binding("orchestrator").model.id == planner  # the override leaves paid roles alone
        assert mode.binding("specialist").model.id == "qwen3:1.7b"
        assert mode.binding("reviewer").model.provider.paid
        assert mode.paid
    status = cat.status(cat.mode("hybrid-claude"), {})
    assert status.reason == "Add ANTHROPIC_API_KEY to .env to use this mode."


def test_overrides_swap_role_models_and_recompute_paid() -> None:
    base = catalog()
    changed = base.with_overrides({"open-local": {"reviewer": "claude-haiku-5-5"}})
    mode = changed.mode("open-local")
    assert mode.roles["reviewer"].model.id == "claude-haiku-5-5"
    assert mode.roles["orchestrator"].model.id == "qwen3:4b-instruct"
    assert mode.paid is True  # now spends money, so the budget and paid gating apply
    assert base.mode("open-local").paid is False  # the configured catalogue is untouched


def test_overrides_keep_effort_only_within_a_provider() -> None:
    changed = catalog().with_overrides(
        {"claude-balanced": {"orchestrator": "claude-opus-5-5", "reviewer": "qwen3:4b-instruct"}}
    )
    mode = changed.mode("claude-balanced")
    assert mode.roles["orchestrator"].effort == catalog().mode("claude-balanced").roles["orchestrator"].effort
    assert mode.roles["reviewer"].effort is None


def test_overrides_ignore_unknown_modes_roles_and_models() -> None:
    base = catalog()
    changed = base.with_overrides(
        {
            "nope": {"reviewer": "claude-haiku-5-5"},
            "open-local": {"boss": "claude-haiku-5-5", "reviewer": "gone"},
        }
    )
    assert changed.modes == base.modes
