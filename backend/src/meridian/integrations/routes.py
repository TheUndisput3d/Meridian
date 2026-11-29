"""Settings → Integrations: connect, review, approve and remove bring-your-own MCP servers."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from meridian.api.deps import AppSettings, CurrentUser, DbSession
from meridian.core.errors import AppError
from meridian.integrations import service
from meridian.integrations.models import McpIntegration
from meridian.integrations.service import IntegrationError, IntegrationOut, Trust

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


class IntegrationIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=8, max_length=2000)
    token: str | None = Field(default=None, max_length=4000)
    trust: Trust = "untrusted"


class Approval(BaseModel):
    fingerprint: str = Field(min_length=64, max_length=64)


class IntegrationUpdate(BaseModel):
    trust: Trust | None = None
    enabled: bool | None = None


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except IntegrationError as error:
        raise AppError(error.status, str(error)) from None


def _inspector(request: Request) -> service.Inspector:
    # Tests swap in a fake; production connects to the server.
    return getattr(request.app.state, "mcp_inspector", service.inspect_remote)


@router.get("", response_model=list[IntegrationOut])
async def list_integrations(db: DbSession, _: CurrentUser) -> list[IntegrationOut]:
    rows = await db.scalars(select(McpIntegration).order_by(McpIntegration.created_at))
    return [service.out(r) for r in rows]


@router.post("", response_model=IntegrationOut, status_code=201)
async def add_integration(
    body: IntegrationIn, db: DbSession, _: CurrentUser, settings: AppSettings, request: Request
) -> IntegrationOut:
    """Connects and lists the tools for review; nothing is offered to agents until approved."""
    with _errors():
        row = await service.add(
            db,
            settings.token_cipher(),
            title=body.title,
            url=body.url,
            token=body.token,
            trust=body.trust,
            inspector=_inspector(request),
        )
    return service.out(row)


@router.post("/{integration_id}/refresh", response_model=IntegrationOut)
async def refresh_integration(
    integration_id: uuid.UUID, db: DbSession, _: CurrentUser, settings: AppSettings, request: Request
) -> IntegrationOut:
    with _errors():
        row = await service.refresh(db, settings.token_cipher(), integration_id, _inspector(request))
    return service.out(row)


@router.post("/{integration_id}/approve", response_model=IntegrationOut)
async def approve_integration(
    integration_id: uuid.UUID, body: Approval, db: DbSession, _: CurrentUser
) -> IntegrationOut:
    with _errors():
        row = await service.approve(db, integration_id, body.fingerprint)
    return service.out(row)


@router.patch("/{integration_id}", response_model=IntegrationOut)
async def update_integration(
    integration_id: uuid.UUID, body: IntegrationUpdate, db: DbSession, _: CurrentUser
) -> IntegrationOut:
    with _errors():
        row = await service.update(db, integration_id, trust=body.trust, enabled=body.enabled)
    return service.out(row)


@router.delete("/{integration_id}", status_code=204)
async def delete_integration(integration_id: uuid.UUID, db: DbSession, _: CurrentUser) -> None:
    with _errors():
        await service.remove(db, integration_id)
