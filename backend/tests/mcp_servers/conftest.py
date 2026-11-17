from datetime import UTC, datetime

import pytest

from meridian.google.fake import FakeGoogle
from meridian.google.models import GoogleError

# A Wednesday morning in London.
NOW = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle(now=NOW)


@pytest.fixture
def source(google):
    async def get():
        return google

    return get


@pytest.fixture
def expired_source():
    async def get():
        raise GoogleError("invalid_grant", status=400, reconnect=True)

    return get
