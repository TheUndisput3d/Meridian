"""Worker process entrypoint: ``python -m meridian.worker``.

Two job loops share the process: agent runs, and approved actions. Actions get their own loop so that
pressing Send never waits behind a long agent run on a slow local model.
"""

from __future__ import annotations

import asyncio
import os
import signal
import socket
from datetime import time, timedelta

from meridian.actions.executor import ActionExecutor
from meridian.actions.proposals import EXECUTE_JOB
from meridian.actions.sink import DbActionSink
from meridian.agents.runner import AgentRunner
from meridian.agents.tools import RunScope
from meridian.conversations.service import AGENT_RUN_JOB
from meridian.core.db import Database
from meridian.core.logging import configure_logging
from meridian.core.worker import Worker
from meridian.google.vault import google_connected
from meridian.integrations import service as integrations
from meridian.integrations.caller import IntegrationCaller
from meridian.knowledge.embeddings import build_embedder, build_reranker
from meridian.knowledge.service import INGEST_JOB, Ingestor
from meridian.llm.catalog import default_config_dir, get_catalog
from meridian.mcp_host.factory import mcp_toolbox_factory
from meridian.mcp_host.hub_client import HubClient
from meridian.mcp_host.registry import ServerConfig
from meridian.mcp_servers.knowledge import build_knowledge_server
from meridian.mcp_servers.memory import build_memory_server
from meridian.observability.tracing import setup_tracing
from meridian.settings import get_settings
from meridian.workflows.brief import BRIEF_JOB, DailyBrief
from meridian.workflows.clock import OwnerClock
from meridian.workflows.followups import CHECK_JOB, FollowUpWatcher
from meridian.workflows.scheduler import Schedule, Scheduler


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    setup_tracing("meridian-worker", settings.tracing_endpoint, content=settings.tracing_content)
    db = Database(settings.database_url.get_secret_value(), pool_size=settings.database_pool_size)
    env = {**settings.provider_env(), "MCP_HUB_URL": settings.mcp_hub_url}
    token = settings.mcp_service_token.get_secret_value() if settings.mcp_service_token else None
    signing_key = settings.approval_signing_key.get_secret_value() if settings.approval_signing_key else None

    async def google_ready() -> bool:
        return settings.google_mode == "demo" or await google_connected(db)

    def actions(scope: RunScope) -> DbActionSink:
        return DbActionSink(db, scope)

    # First-party servers that need the database run in this process (see mcp_servers.yaml).
    embedder = build_embedder(settings.knowledge_embedder, settings.model_cache_dir)
    reranker = build_reranker(settings.knowledge_reranker, settings.model_cache_dir)
    internal = {
        "memory": build_memory_server(db),
        "knowledge": build_knowledge_server(db, embedder, reranker),
    }
    cipher = settings.token_cipher()

    async def byo_servers() -> list[ServerConfig]:
        async with db.session() as session:
            return await integrations.server_configs(session, cipher)

    async def byo_changed(names: set[str]) -> None:
        async with db.session() as session:
            await integrations.mark_changed(session, names)

    toolbox = mcp_toolbox_factory(
        default_config_dir() / "mcp_servers.yaml",
        env,
        service_token=token,
        checks={"google": google_ready},
        actions=actions if signing_key else None,
        internal=internal,
        extra_servers=byo_servers,
        on_changed=byo_changed,
    )
    runner = AgentRunner(db, settings, get_catalog(), toolbox=toolbox)
    hub = HubClient(settings.mcp_hub_url, token, in_process=internal)
    executor = ActionExecutor(db, hub, signing_key, IntegrationCaller(db, cipher))
    watcher = FollowUpWatcher(db, hub)
    schedules = [
        Schedule("followups", CHECK_JOB, every=timedelta(minutes=settings.followup_check_minutes)),
    ]
    if settings.daily_brief_at:
        schedules.append(Schedule("brief", BRIEF_JOB, daily_at=time.fromisoformat(settings.daily_brief_at)))
    owner_clock = OwnerClock(db, hub, settings.owner_timezone)
    scheduler = Scheduler(db, schedules, owner_clock.zone)
    base = f"{socket.gethostname()}:{os.getpid()}"
    workers = [
        Worker(
            db,
            {AGENT_RUN_JOB: runner},
            listen_dsn=settings.asyncpg_dsn,
            lease_seconds=60,
            name=f"{base}:agents",
        ),
        Worker(
            db,
            {EXECUTE_JOB: executor, CHECK_JOB: watcher, BRIEF_JOB: DailyBrief(db, settings, owner_clock)},
            listen_dsn=settings.asyncpg_dsn,
            lease_seconds=60,
            name=f"{base}:actions",
        ),
        # Indexing is CPU-heavy; its own loop keeps it from delaying approved actions.
        Worker(
            db,
            {INGEST_JOB: Ingestor(db, embedder)},
            listen_dsn=settings.asyncpg_dsn,
            lease_seconds=120,
            name=f"{base}:ingest",
        ),
    ]
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        for stop in [*(w.stop for w in workers), scheduler.stop]:
            loop.add_signal_handler(sig, stop)
    try:
        await asyncio.gather(*(w.run_forever() for w in workers), scheduler.run_forever())
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
