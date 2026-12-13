"""Loads the model catalogue and modes from config/ and resolves which modes are usable."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, cast

import yaml

from meridian.llm.types import Effort, Role, Usage

ProviderKind = Literal["anthropic", "openai_responses", "openai_compat", "fake"]
ROLES: tuple[Role, ...] = ("orchestrator", "specialist", "reviewer")
MILLION = Decimal(1_000_000)
DEFAULT_CONTEXT_WINDOW = 8192


@dataclass(frozen=True)
class Provider:
    name: str
    kind: ProviderKind
    paid: bool
    credential_env: tuple[str, ...] = ()
    base_url: str | None = None
    base_url_env: str | None = None
    default_base_url: str | None = None

    def credential(self, env: Mapping[str, str]) -> str | None:
        return next((env[name] for name in self.credential_env if env.get(name)), None)

    def resolved_base_url(self, env: Mapping[str, str]) -> str | None:
        if self.base_url_env and env.get(self.base_url_env):
            return env[self.base_url_env]
        return self.base_url or self.default_base_url

    def is_configured(self, env: Mapping[str, str]) -> bool:
        """Paid providers need a credential; local ones only need a URL."""
        if self.credential_env:
            return self.credential(env) is not None
        return self.resolved_base_url(env) is not None


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: Decimal
    output: Decimal
    cache_read: Decimal | None = None
    cache_write: Decimal | None = None

    def cost(self, usage: Usage) -> Decimal:
        cache_read = self.cache_read if self.cache_read is not None else self.input
        cache_write = self.cache_write if self.cache_write is not None else self.input
        total = (
            self.input * usage.input_tokens
            + self.output * usage.output_tokens
            + cache_read * usage.cache_read_tokens
            + cache_write * usage.cache_write_tokens
        )
        return total / MILLION


@dataclass(frozen=True)
class Capabilities:
    tool_calling: Literal["strong", "weak"]
    json_schema: bool
    parallel_tools: bool
    web_search: bool


@dataclass(frozen=True)
class ModelSpec:
    id: str
    provider: Provider
    label: str
    price: Price
    capabilities: Capabilities
    refusal_fallbacks: str | None = None
    extra_body: dict[str, Any] | None = None
    # The name the provider knows the model by, when it differs from the catalogue id
    # (e.g. "qwen3:1.7b-cpu" is qwen3:1.7b served by the CPU-only Ollama).
    api_model: str = ""
    # Catalogue id of a model to retry on when this one's host fails before answering
    # (GPU out of memory, driver error, host down). Used only if that model's provider is configured.
    fallback: str | None = None
    # .env variables this model still needs before it can be used (model_env / price_env).
    missing_env: tuple[str, ...] = ()
    # Tokens the model can hold (prompt plus reply). Every request is fitted to it; for local models
    # the server must be started with the same window (OLLAMA_CONTEXT_LENGTH in compose.yaml).
    context_window: int = DEFAULT_CONTEXT_WINDOW

    @property
    def request_model(self) -> str:
        return self.api_model or self.id


@dataclass(frozen=True)
class RoleBinding:
    model: ModelSpec
    effort: Effort | None


@dataclass(frozen=True)
class Mode:
    id: str
    label: str
    group: str
    description: str
    roles: dict[Role, RoleBinding]
    paid: bool

    def binding(self, role: Role) -> RoleBinding:
        return self.roles[role]

    def providers(self) -> set[Provider]:
        return {b.model.provider for b in self.roles.values()}


@dataclass(frozen=True)
class ModeStatus:
    mode: Mode
    available: bool
    reason: str | None = None


@dataclass
class Catalog:
    providers: dict[str, Provider]
    models: dict[str, ModelSpec]
    modes: dict[str, Mode]
    default_order: list[str] = field(default_factory=list)

    def mode(self, mode_id: str) -> Mode:
        try:
            return self.modes[mode_id]
        except KeyError:
            raise KeyError(f"Unknown mode {mode_id!r}") from None

    def status(self, mode: Mode, env: Mapping[str, str]) -> ModeStatus:
        unset = sorted({name for b in mode.roles.values() for name in b.model.missing_env})
        missing = sorted(p.name for p in mode.providers() if not p.is_configured(env))
        if unset and not missing:
            return ModeStatus(mode, False, f"Set {' and '.join(unset)} in .env to use this mode.")
        if missing:
            # Name the primary variable per provider; alternatives (e.g. auth tokens) are in .env.example.
            keys = [p.credential_env[0] for p in mode.providers() if p.name in missing and p.credential_env]
            if keys:
                return ModeStatus(mode, False, f"Add {' and '.join(keys)} to .env to use this mode.")
            return ModeStatus(
                mode, False, f"Configure {', '.join(missing)} in config/models.yaml to use this mode."
            )
        return ModeStatus(mode, True)

    def statuses(self, env: Mapping[str, str]) -> list[ModeStatus]:
        return [self.status(m, env) for m in self.modes.values()]

    def with_overrides(self, overrides: Mapping[str, Mapping[str, str]]) -> Catalog:
        """The catalogue with the owner's per-role model choices applied ({mode: {role: model}}).

        Unknown modes, roles or models (e.g. removed from models.yaml since) are ignored. Effort settings
        only carry over when the new model has the same provider, since effort means different things
        to different APIs. Strategy and paid are recomputed exactly as for configured modes.
        """
        modes = dict(self.modes)
        for mode_id, choices in overrides.items():
            mode = modes.get(mode_id)
            if mode is None:
                continue
            roles = dict(mode.roles)
            for name, model_id in choices.items():
                if name not in ROLES or model_id not in self.models:
                    continue
                role = cast(Role, name)
                model = self.models[model_id]
                old = roles[role]
                effort = old.effort if old.model.provider.name == model.provider.name else None
                roles[role] = RoleBinding(model, effort)
            if roles != mode.roles:
                modes[mode_id] = _mode(mode.id, mode.label, mode.group, mode.description, roles)
        return Catalog(self.providers, self.models, modes, self.default_order)

    def default_mode(self, env: Mapping[str, str]) -> Mode:
        for mode_id in self.default_order:
            if mode_id in self.modes and self.status(self.modes[mode_id], env).available:
                return self.modes[mode_id]
        raise LookupError("No model mode is available; configure a provider in .env")


def _mode(mode_id: str, label: str, group: str, description: str, roles: dict[Role, RoleBinding]) -> Mode:
    return Mode(
        id=mode_id,
        label=label,
        group=group,
        description=description,
        roles=roles,
        paid=any(b.model.provider.paid for b in roles.values()),
    )


def _price(raw: dict[str, Any]) -> Price:
    def dec(key: str) -> Decimal | None:
        return Decimal(str(raw[key])) if key in raw else None

    return Price(
        input=Decimal(str(raw["input"])),
        output=Decimal(str(raw["output"])),
        cache_read=dec("cache_read"),
        cache_write=dec("cache_write"),
    )


def _env_price(value: str) -> Price | None:
    """'0.20/0.60' -> USD per million input/output tokens; None if unset or malformed."""
    try:
        given, out = (Decimal(part.strip()) for part in value.split("/"))
    except (ValueError, ArithmeticError):
        return None
    if given < 0 or out < 0:
        return None
    return Price(input=given, output=out)


def load_catalog(config_dir: Path, env: Mapping[str, str] | None = None) -> Catalog:
    env = os.environ if env is None else env
    models_raw = yaml.safe_load((config_dir / "models.yaml").read_text())
    modes_raw = yaml.safe_load((config_dir / "modes.yaml").read_text())

    providers = {
        name: Provider(
            name=name,
            kind=raw["kind"],
            paid=bool(raw.get("paid", True)),
            credential_env=tuple(raw.get("credential_env", ())),
            base_url=raw.get("base_url"),
            base_url_env=raw.get("base_url_env"),
            default_base_url=raw.get("default_base_url"),
        )
        for name, raw in (models_raw.get("providers") or {}).items()
    }
    models: dict[str, ModelSpec] = {}
    for model_id, raw in (models_raw.get("models") or {}).items():
        if raw["provider"] not in providers:
            raise ValueError(f"Model {model_id} references unknown provider {raw['provider']}")
        label, price, api_model = raw.get("label", model_id), _price(raw["price"]), raw.get("model", "")
        capabilities = dict(raw["capabilities"])
        missing: list[str] = []
        if raw.get("model_env"):
            api_model = env.get(raw["model_env"], "").strip()
            if api_model:
                label = f"{label}: {api_model}"
            else:
                missing.append(raw["model_env"])
        if raw.get("price_env"):
            env_price = _env_price(env.get(raw["price_env"], ""))
            if env_price is None:
                missing.append(raw["price_env"])
            else:
                price = env_price
        if raw.get("tool_calling_env") and env.get(raw["tool_calling_env"]) in ("strong", "weak"):
            capabilities["tool_calling"] = env[raw["tool_calling_env"]]
        models[model_id] = ModelSpec(
            id=model_id,
            provider=providers[raw["provider"]],
            label=label,
            price=price,
            capabilities=Capabilities(**capabilities),
            refusal_fallbacks=raw.get("refusal_fallbacks"),
            extra_body=raw.get("extra_body"),
            api_model=api_model,
            fallback=raw.get("fallback"),
            missing_env=tuple(missing),
            context_window=int(raw.get("context_window", DEFAULT_CONTEXT_WINDOW)),
        )
    for spec in models.values():
        if spec.fallback and spec.fallback not in models:
            raise ValueError(f"Model {spec.id} falls back to unknown model {spec.fallback}")

    modes: dict[str, Mode] = {}
    for mode_id, raw in (modes_raw.get("modes") or {}).items():
        override = env.get(raw["role_override_env"]) if raw.get("role_override_env") else None
        efforts = raw.get("effort") or {}
        roles: dict[Role, RoleBinding] = {}
        for role in ROLES:
            model_id = raw["roles"][role]
            # The override swaps local models only (in hybrid modes the paid roles stay).
            if override and model_id in models and not models[model_id].provider.paid:
                if override not in models:
                    base = models[model_id]
                    models[override] = ModelSpec(
                        override,
                        base.provider,
                        override,
                        base.price,
                        base.capabilities,
                        context_window=base.context_window,
                    )
                model_id = override
            if model_id not in models:
                raise ValueError(f"Mode {mode_id} uses unknown model {model_id}")
            roles[role] = RoleBinding(models[model_id], efforts.get(role))
        modes[mode_id] = _mode(mode_id, raw["label"], raw["group"], raw.get("description", ""), roles)
    return Catalog(providers, models, modes, list(modes_raw.get("default_order") or []))


def default_config_dir() -> Path:
    if env_dir := os.environ.get("MERIDIAN_CONFIG_DIR"):
        return Path(env_dir)
    # backend/src/meridian/llm/catalog.py -> repo root /config
    return Path(__file__).resolve().parents[4] / "config"


@lru_cache
def get_catalog() -> Catalog:
    return load_catalog(default_config_dir())
