"""Settings → Use Meridian from other apps: personal access tokens for the external MCP endpoint."""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field

from meridian.api.deps import AppSettings, CurrentUser, DbSession
from meridian.core.errors import AppError
from meridian.external_mcp import tokens
from meridian.external_mcp.server import PATH
from meridian.external_mcp.tokens import NewToken, TokenOut

router = APIRouter(prefix="/api/tokens", tags=["tokens"])


class TokensOut(BaseModel):
    enabled: bool
    url: str
    tokens: list[TokenOut]


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.get("", response_model=TokensOut)
async def list_tokens(db: DbSession, _: CurrentUser, settings: AppSettings) -> TokensOut:
    return TokensOut(
        enabled=settings.external_mcp_enabled,
        url=settings.public_base_url.rstrip("/") + PATH,
        tokens=await tokens.active(db),
    )


@router.post("", response_model=NewToken, status_code=201)
async def create_token(body: TokenIn, db: DbSession, _: CurrentUser) -> NewToken:
    try:
        return await tokens.create(db, body.name)
    except tokens.TokenError as error:
        raise AppError(422, str(error)) from None


@router.delete("/{token_id}", status_code=204)
async def revoke_token(token_id: uuid.UUID, db: DbSession, _: CurrentUser) -> None:
    if not await tokens.revoke(db, token_id):
        raise AppError(404, "Token not found")
