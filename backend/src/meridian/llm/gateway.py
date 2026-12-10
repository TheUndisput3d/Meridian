"""The single entry point agents use to call a model.

The gateway resolves a role in the active mode to a model, builds (and caches) the provider
adapter, applies the role's effort, and reports usage and cost for every call to a sink
(the usage ledger in production, a list in tests).
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Protocol

from meridian.core.logging import get_logger
from meridian.llm.adapters.base import Adapter
from meridian.llm.catalog import Catalog, Mode, ModelSpec, Provider
from meridian.llm.types import ChatRequest, ChatResponse, Completed, LLMError, Role, StreamEvent, Usage
from meridian.observability.tracing import end_llm_span, start_llm_span


@dataclass(frozen=True)
class CallRecord:
    role: Role
    model: str
    provider: str
    usage: Usage
    cost_usd: Decimal
    latency_ms: int
    ok: bool
    error: str | None = None


log = get_logger(__name__)


class Meter(Protocol):
    """Spend control and usage accounting around every model call.

    ``reserve`` runs before the call and may raise to refuse it (e.g. a budget cap); it returns
    an opaque ticket. ``settle`` runs after the call (success or failure) with the actual usage.
    """

    async def reserve(self, role: Role, model: ModelSpec, request: ChatRequest) -> Any: ...

    async def settle(self, ticket: Any, record: CallRecord) -> None: ...


class PaidProviderNotAllowedError(RuntimeError):
    pass


def build_adapter(
    catalog: Catalog, provider: Provider, env: Mapping[str, str], *, allow_paid: bool
) -> Adapter:
    """Construct the real adapter for a provider. Paid adapters are refused unless allowed."""
    if provider.paid and not allow_paid:
        raise PaidProviderNotAllowedError(f"Paid provider {provider.name!r} is disabled in this environment")
    if provider.kind == "anthropic":
        from meridian.llm.adapters.anthropic import AnthropicAdapter

        fallback_models = frozenset(m.id for m in catalog.models.values() if m.refusal_fallbacks)
        return AnthropicAdapter(api_key=provider.credential(env), fallback_models=fallback_models)
    if provider.kind == "openai_responses":
        from meridian.llm.adapters.openai_responses import OpenAIResponsesAdapter

        return OpenAIResponsesAdapter(
            api_key=provider.credential(env), base_url=provider.resolved_base_url(env)
        )
    if provider.kind == "openai_compat":
        from meridian.llm.adapters.openai_compat import OpenAICompatAdapter

        return OpenAICompatAdapter(
            base_url=provider.resolved_base_url(env) or "", api_key=provider.credential(env) or "unused"
        )
    raise ValueError(f"No adapter for provider kind {provider.kind!r}")


class Gateway:
    def __init__(
        self,
        catalog: Catalog,
        mode: Mode,
        *,
        env: Mapping[str, str],
        allow_paid: bool,
        adapters: Mapping[str, Adapter] | None = None,
        meter: Meter | None = None,
    ) -> None:
        self.catalog = catalog
        self.mode = mode
        self._env = env
        self._allow_paid = allow_paid
        # Injected adapters (tests, demo) take precedence, keyed by provider name.
        self._adapters: dict[str, Adapter] = dict(adapters or {})
        self.meter = meter

    def derive(self, *, mode: Mode | None = None, meter: Meter | None = None) -> Gateway:
        """A gateway sharing adapters, with a different mode and/or meter (e.g. per run)."""
        return Gateway(
            self.catalog,
            mode or self.mode,
            env=self._env,
            allow_paid=self._allow_paid,
            adapters=self._adapters,
            meter=meter if meter is not None else self.meter,
        )

    def model_for(self, role: Role) -> ModelSpec:
        return self.mode.binding(role).model

    def _adapter(self, provider: Provider) -> Adapter:
        if provider.name not in self._adapters:
            self._adapters[provider.name] = build_adapter(
                self.catalog, provider, self._env, allow_paid=self._allow_paid
            )
        return self._adapters[provider.name]

    async def stream(self, role: Role, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        binding = self.mode.binding(role)
        request = replace(request, effort=request.effort or binding.effort)
        model: ModelSpec | None = binding.model
        while model is not None:
            fallback = self._usable_fallback(model)
            emitted = False
            try:
                async for event in self._stream_one(role, model, request):
                    emitted = True
                    if isinstance(event, Completed) and model is not binding.model:
                        event = Completed(replace(event.response, served_by=model.id))
                    yield event
                return
            except LLMError as error:
                # Fail over only if nothing reached the caller yet, so no text is duplicated.
                if emitted or not error.retryable or fallback is None:
                    raise
                log.warning("llm.failover", role=role, model=model.id, to=fallback.id, error=str(error)[:200])
                model = fallback

    def _usable_fallback(self, model: ModelSpec) -> ModelSpec | None:
        fallback = self.catalog.models.get(model.fallback or "")
        if fallback is None or not fallback.provider.is_configured(self._env):
            return None
        if fallback.provider.paid and not self._allow_paid:
            return None
        return fallback

    def label_for(self, role: Role, response: ChatResponse) -> str:
        """The label of the model that actually answered (a failover or refusal fallback may differ)."""
        served = self.catalog.models.get(response.served_by or "")
        return served.label if served else self.model_for(role).label

    async def _stream_one(
        self, role: Role, model: ModelSpec, request: ChatRequest
    ) -> AsyncIterator[StreamEvent]:
        request = replace(request, model=model.request_model)
        if model.extra_body:
            request = replace(request, extra_body={**model.extra_body, **request.extra_body})
        if model.capabilities.tool_calling == "weak" and model.capabilities.json_schema:
            request = replace(request, constrained_actions=True)
        adapter = self._adapter(model.provider)
        ticket = await self.meter.reserve(role, model, request) if self.meter else None
        started = time.perf_counter()
        settled = False
        span = start_llm_span(role, model.id, model.provider.name)
        try:
            async for event in adapter.stream(request):
                if isinstance(event, Completed):
                    settled = True
                    await self._settle(ticket, role, model, event.response, started, None)
                    usage = event.response.usage
                    served = self.catalog.models.get(event.response.served_by or "", model)
                    end_llm_span(
                        span,
                        input_tokens=usage.input_tokens,
                        output_tokens=usage.output_tokens,
                        cost_usd=float(served.price.cost(usage)),
                        error=None,
                    )
                yield event
        except BaseException as error:
            if not settled:
                message = str(error) or type(error).__name__
                await self._settle(ticket, role, model, None, started, message)
                end_llm_span(span, input_tokens=0, output_tokens=0, cost_usd=None, error=message)
            raise

    async def complete(self, role: Role, request: ChatRequest) -> ChatResponse:
        async for event in self.stream(role, request):
            if isinstance(event, Completed):
                return event.response
        raise LLMError("Stream ended without a final response")

    async def _settle(
        self,
        ticket: Any,
        role: Role,
        model: ModelSpec,
        response: ChatResponse | None,
        started: float,
        error: str | None,
    ) -> None:
        if self.meter is None:
            return
        usage = response.usage if response else Usage()
        # Price by the model that actually served the call (a refusal fallback may differ).
        served = self.catalog.models.get(response.served_by or "", model) if response else model
        await self.meter.settle(
            ticket,
            CallRecord(
                role=role,
                model=served.id,
                provider=model.provider.name,
                usage=usage,
                cost_usd=served.price.cost(usage),
                latency_ms=int((time.perf_counter() - started) * 1000),
                ok=error is None,
                error=error,
            ),
        )
