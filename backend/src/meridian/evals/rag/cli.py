"""python -m meridian.evals rag: measure retrieval on a throwaway database, then drop it.

The owner's data is never touched: a new database is created next to the app's (same server),
migrated, filled with demo/documents, measured with and without the reranker, and dropped.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from meridian.evals.rag.metrics import evaluate, index_corpus, load_questions, read_corpus

BACKEND = Path(__file__).resolve().parents[4]  # backend/ locally, /app in the image


async def _admin(url: str, statement: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def _measure(
    url: str, files: dict[str, bytes], embedder_kind: str, reranker_kind: str, cache: str
) -> Any:
    from meridian.core.db import Database
    from meridian.knowledge.embeddings import build_embedder, build_reranker

    db = Database(url, pool_size=2)
    try:
        embedder = build_embedder(embedder_kind, cache)
        reranker = build_reranker(reranker_kind, cache)
        sources = await index_corpus(db, embedder, files)
        questions = load_questions()
        setups = {"hybrid (dense + full-text, RRF)": await evaluate(db, embedder, questions, sources)}
        if reranker is not None:
            setups["hybrid + cross-encoder rerank"] = await evaluate(
                db, embedder, questions, sources, reranker=reranker
            )
        return embedder.model, type(reranker).__name__ if reranker else None, setups
    finally:
        await db.engine.dispose()


def run_rag(docs: Path, out_dir: Path) -> int:
    from alembic import command
    from alembic.config import Config

    from meridian.settings import get_settings

    settings = get_settings()
    files = read_corpus(docs)
    if not files:
        print(f"No Markdown documents in {docs}")
        return 1
    admin = settings.database_url.get_secret_value()
    name = f"meridian_rag_eval_{uuid.uuid4().hex[:8]}"
    url = make_url(admin).set(database=name).render_as_string(hide_password=False)
    asyncio.run(_admin(admin, f'CREATE DATABASE "{name}"'))
    try:
        config = Config(str(BACKEND / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
        command.upgrade(config, "head")
        embedder, reranker, setups = asyncio.run(
            _measure(
                url, files, settings.knowledge_embedder, settings.knowledge_reranker, settings.model_cache_dir
            )
        )
    finally:
        asyncio.run(_admin(admin, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finished = datetime.now(UTC)
    data = {
        "finished": finished.isoformat(),
        "documents": sorted(files),
        "embedder": embedder,
        "reranker": reranker,
        "setups": setups,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"rag-{finished:%Y%m%dT%H%M}.json"
    out.write_text(json.dumps(data, indent=1))
    for setup, m in setups.items():
        print(
            f"{setup}: recall@1 {m['recall@1']:.0%}, recall@5 {m['recall@5']:.0%}, MRR {m['mrr@5']:.2f}, "
            f"citations valid {m['citation_validity']:.0%}, {m['median_ms']} ms"
        )
    print(f"Saved {out}")
    return 0
