"""The Memory page: view and edit what Meridian remembers."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from meridian.api.deps import CurrentUser, DbSession
from meridian.core.errors import AppError
from meridian.memory import service
from meridian.memory.service import AliasOut, FactOut, MemoryError, ProfileData

router = APIRouter(prefix="/api/memory", tags=["memory"])


class MemoryOut(BaseModel):
    profile: ProfileData
    people: list[AliasOut]
    facts: list[FactOut]


class FactIn(BaseModel):
    text: str = Field(min_length=1, max_length=service.MAX_FACT_CHARS)


class AliasIn(BaseModel):
    alias: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=320)
    name: str = Field("", max_length=200)


@contextmanager
def _invalid() -> Iterator[None]:
    try:
        yield
    except MemoryError as error:
        raise AppError(422, "Invalid memory entry", str(error)) from error


@router.get("", response_model=MemoryOut)
async def get_memory(db: DbSession, _: CurrentUser) -> MemoryOut:
    everything = await service.list_all(db)
    return MemoryOut(profile=await service.get_profile(db), people=everything.aliases, facts=everything.facts)


@router.patch("/profile", response_model=ProfileData)
async def patch_profile(db: DbSession, _: CurrentUser, changes: dict[str, Any]) -> ProfileData:
    with _invalid():
        return await service.update_profile(db, changes)


@router.post("/facts", response_model=FactOut, status_code=201)
async def add_fact(db: DbSession, _: CurrentUser, body: FactIn) -> FactOut:
    with _invalid():
        return await service.remember(db, body.text, source="owner")


@router.delete("/facts/{fact_id}", status_code=204)
async def delete_fact(db: DbSession, _: CurrentUser, fact_id: uuid.UUID) -> None:
    if not await service.forget_fact(db, fact_id):
        raise AppError(404, "Fact not found")


@router.post("/people", response_model=AliasOut, status_code=201)
async def add_alias(db: DbSession, _: CurrentUser, body: AliasIn) -> AliasOut:
    with _invalid():
        return await service.set_alias(db, body.alias, body.email, body.name)


@router.delete("/people/{alias_id}", status_code=204)
async def delete_alias(db: DbSession, _: CurrentUser, alias_id: uuid.UUID) -> None:
    if not await service.delete_alias(db, alias_id):
        raise AppError(404, "Alias not found")
