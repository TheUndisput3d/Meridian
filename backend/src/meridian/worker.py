"""Worker process entrypoint: ``python -m meridian.worker``."""

from __future__ import annotations

import asyncio
import signal

from meridian.agents.runner import AgentRunner
from meridian.conversations.routes import AGENT_RUN_JOB
from meridian.core.db import Database
from meridian.core.logging import configure_logging
from meridian.core.worker import Worker
from meridian.llm.catalog import get_catalog
from meridian.settings import get_settings


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    db = Database(settings.database_url.get_secret_value(), pool_size=settings.database_pool_size)
    runner = AgentRunner(db, settings, get_catalog())
    worker = Worker(db, {AGENT_RUN_JOB: runner}, listen_dsn=settings.asyncpg_dsn, lease_seconds=60)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, worker.stop)
    try:
        await worker.run_forever()
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
