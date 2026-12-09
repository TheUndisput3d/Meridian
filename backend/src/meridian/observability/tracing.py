"""OpenTelemetry traces for runs, agents, model calls and MCP tool calls (viewable in Phoenix).

Off unless TRACING_ENDPOINT is set (e.g. http://phoenix:6006 with `make up TRACING=1`); then the
API, worker and evals export spans over OTLP/HTTP. Spans use OpenInference attribute names so
Phoenix shows agents, LLM calls (model, tokens, cost) and tools natively.

Privacy: spans carry names, models, counts, timings and outcomes, never message or tool content,
unless TRACING_CONTENT=true, which adds short previews for debugging on your own machine.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

KIND = "openinference.span.kind"
_content = False
tracer = trace.get_tracer("meridian")


def setup_tracing(service: str, endpoint: str, *, content: bool = False) -> bool:
    """Export spans to an OTLP/HTTP collector. Returns False (and stays a no-op) without an endpoint."""
    global _content
    if not endpoint:
        return False
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(
        resource=Resource.create({"service.name": service, "openinference.project.name": "meridian"})
    )
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces"))
    )
    trace.set_tracer_provider(provider)
    _content = content
    return True


def flush() -> None:
    """Export pending spans now (short-lived processes such as the eval CLI)."""
    provider = trace.get_tracer_provider()
    force = getattr(provider, "force_flush", None)
    if force is not None:
        force()


def preview(value: Any, limit: int = 300) -> str | None:
    """Content for a span attribute, only when content tracing is on."""
    if not _content:
        return None
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text[:limit]


def _set(span: Span, attributes: dict[str, Any]) -> None:
    for key, value in attributes.items():
        if value is not None:
            span.set_attribute(key, value)


@contextmanager
def traced(name: str, kind: str, **attributes: Any) -> Iterator[Span]:
    """A span that is current for the block (use in ordinary coroutines, not across generator yields)."""
    with tracer.start_as_current_span(name) as span:
        _set(span, {KIND: kind, **attributes})
        yield span


def start_llm_span(role: str, model: str, provider: str) -> Span:
    """A model call span, child of the current agent span but not made current itself, so it is
    safe to hold across the yields of a streaming generator."""
    span = tracer.start_span(f"llm {role}")
    _set(span, {KIND: "LLM", "llm.model_name": model, "llm.provider": provider, "meridian.role": role})
    return span


def end_llm_span(
    span: Span, *, input_tokens: int, output_tokens: int, cost_usd: float | None, error: str | None
) -> None:
    _set(
        span,
        {
            "llm.token_count.prompt": input_tokens,
            "llm.token_count.completion": output_tokens,
            "llm.token_count.total": input_tokens + output_tokens,
            "llm.cost.total": cost_usd,
        },
    )
    if error:
        span.set_status(Status(StatusCode.ERROR, error[:300]))
    span.end()


def mark_error(span: Span, message: str) -> None:
    span.set_status(Status(StatusCode.ERROR, message[:300]))
