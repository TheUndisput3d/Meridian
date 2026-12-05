"""Settings → Models: which model plays each role in each mode, and the owner's overrides."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from meridian.api.deps import AppSettings, CurrentUser, DbSession
from meridian.core.errors import AppError
from meridian.llm import overrides
from meridian.llm.catalog import ROLES, get_catalog

router = APIRouter(prefix="/api/models", tags=["models"])

RoleName = Literal["orchestrator", "specialist", "reviewer"]


class ModelOut(BaseModel):
    id: str
    label: str
    provider: str
    paid: bool
    tool_calling: str
    # Provider configured in .env (and no missing model settings): it can be chosen.
    available: bool


class RoleOut(BaseModel):
    role: RoleName
    configured: str  # the model models.yaml/modes.yaml picks
    override: str | None


class ModeRolesOut(BaseModel):
    id: str
    label: str
    roles: list[RoleOut]


class ModelsOut(BaseModel):
    models: list[ModelOut]
    modes: list[ModeRolesOut]


async def _models_out(db: DbSession, settings: AppSettings) -> ModelsOut:
    catalog = get_catalog()
    env = settings.provider_env()
    saved = await overrides.load(db)
    return ModelsOut(
        models=[
            ModelOut(
                id=m.id,
                label=m.label,
                provider=m.provider.name,
                paid=m.provider.paid,
                tool_calling=m.capabilities.tool_calling,
                available=m.provider.is_configured(env) and not m.missing_env,
            )
            for m in catalog.models.values()
        ],
        modes=[
            ModeRolesOut(
                id=mode.id,
                label=mode.label,
                roles=[
                    RoleOut(
                        role=role,
                        configured=mode.roles[role].model.id,
                        override=saved.get(mode.id, {}).get(role),
                    )
                    for role in ROLES
                ],
            )
            for mode in catalog.modes.values()
        ],
    )


@router.get("", response_model=ModelsOut)
async def list_models(db: DbSession, _: CurrentUser, settings: AppSettings) -> ModelsOut:
    return await _models_out(db, settings)


@router.put("/overrides/{mode_id}", response_model=ModelsOut)
async def set_overrides(
    mode_id: str, body: dict[RoleName, str | None], db: DbSession, _: CurrentUser, settings: AppSettings
) -> ModelsOut:
    """Set or clear (null) models per role; omitted roles are left as they are."""
    try:
        choices: dict[str, str | None] = {str(role): model for role, model in body.items()}
        await overrides.save(db, get_catalog(), settings.provider_env(), mode_id, choices)
    except overrides.OverrideError as error:
        raise AppError(422, str(error)) from None
    await db.flush()
    return await _models_out(db, settings)
