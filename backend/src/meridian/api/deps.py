"""FastAPI dependencies: database sessions, the current user and CSRF protection."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.auth.models import User
from meridian.auth.service import resolve_session
from meridian.core.db import Database
from meridian.core.errors import AppError
from meridian.core.security import constant_time_equals, csrf_token_for
from meridian.settings import Settings

SESSION_COOKIE = "meridian_session"
CSRF_COOKIE = "meridian_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.database


async def get_db(database: Annotated[Database, Depends(get_database)]) -> AsyncIterator[AsyncSession]:
    async with database.session() as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings_dep)]


async def current_user(request: Request, db: DbSession, settings: AppSettings) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise AppError(401, "Not signed in")
    user = await resolve_session(db, token)
    if user is None:
        raise AppError(401, "Session expired", "Please sign in again.")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        expected = csrf_token_for(token, settings.secret_key.get_secret_value())
        if not sent or not constant_time_equals(sent, expected):
            raise AppError(403, "CSRF check failed")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
