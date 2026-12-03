"""The owner's per-role model choices (Settings → Models), e.g. "use Claude Sonnet as Hybrid's reviewer"."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from sqlalchemy import String, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from meridian.core.db import Base
from meridian.llm.catalog import ROLES, Catalog, get_catalog
from meridian.llm.types import Role


class RoleOverride(Base):
    __tablename__ = "role_overrides"

    mode_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(32), primary_key=True)
    model_id: Mapped[str] = mapped_column(String(200), nullable=False)


class OverrideError(Exception):
    pass


async def load(session: AsyncSession) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for row in await session.scalars(select(RoleOverride)):
        out.setdefault(row.mode_id, {})[row.role] = row.model_id
    return out


async def effective_catalog(session: AsyncSession) -> Catalog:
    """The configured catalogue with the owner's overrides applied: use this to resolve modes."""
    return get_catalog().with_overrides(await load(session))


async def save(
    session: AsyncSession,
    catalog: Catalog,
    env: Mapping[str, str],
    mode_id: str,
    choices: Mapping[str, str | None],
) -> None:
    """Set (model id) or clear (None) each role's override for one mode.

    Refuses unknown modes, roles and models, and models whose provider isn't configured, so a saved
    choice can't silently make a working mode unavailable.
    """
    if mode_id not in catalog.modes:
        raise OverrideError(f"No mode named {mode_id!r}")
    for role, model_id in choices.items():
        if role not in ROLES:
            raise OverrideError(f"No role named {role!r}")
        configured = catalog.modes[mode_id].roles[cast(Role, role)].model.id
        if model_id is None or model_id == configured:
            await session.execute(
                delete(RoleOverride).where(RoleOverride.mode_id == mode_id, RoleOverride.role == role)
            )
            continue
        model = catalog.models.get(model_id)
        if model is None:
            raise OverrideError(f"No model named {model_id!r}")
        if not model.provider.is_configured(env) or model.missing_env:
            raise OverrideError(f"{model.label} isn't set up: configure {model.provider.name} in .env first")
        await session.execute(
            insert(RoleOverride)
            .values(mode_id=mode_id, role=role, model_id=model_id)
            .on_conflict_do_update(index_elements=["mode_id", "role"], set_={"model_id": model_id})
        )
