"""Retrieval eval: recall@k, MRR and citation validity over demo/documents, per retrieval setup.

Documents go through the real ingestion path (sandboxed parsing, chunking, embedding) and questions
through the real search (dense + full-text, fused with RRF, optionally reranked). A retrieved chunk
is relevant when it comes from the expected document and contains the expected passage.
"""

from __future__ import annotations

import re
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from meridian.core.db import Database
from meridian.core.jobs import ClaimedJob
from meridian.knowledge import service
from meridian.knowledge.embeddings import Embedder, Reranker
from meridian.knowledge.retrieval import Hit, search

QUESTIONS = Path(__file__).with_name("questions.yaml")
KS = (1, 3, 5)


class Question(BaseModel):
    q: str
    document: str  # file stem, which is also the document title
    needle: str


def load_questions(path: Path = QUESTIONS) -> list[Question]:
    return [Question.model_validate(item) for item in yaml.safe_load(path.read_text())]


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def read_corpus(folder: Path) -> dict[str, bytes]:
    """file name -> bytes for every Markdown document in the folder."""
    return {path.name: path.read_bytes() for path in sorted(folder.glob("*.md"))}


async def index_corpus(db: Database, embedder: Embedder, files: dict[str, bytes]) -> dict[str, str]:
    """Upload and index the documents through the real ingestion path; returns title -> source text."""
    sources: dict[str, str] = {}
    for name, content in files.items():
        async with db.session() as session:
            added = await service.add_document(session, name, content)
        await service.Ingestor(db, embedder)(
            ClaimedJob(uuid.uuid4(), service.INGEST_JOB, {"document_id": str(added.document.id)}, 1, 2)
        )
        sources[added.document.title] = content.decode()
    return sources


def rank_of(hits: list[Hit], question: Question) -> int | None:
    """1-based rank of the first relevant chunk, if any."""
    needle = _squash(question.needle)
    for i, hit in enumerate(hits, 1):
        if hit.title == question.document and needle in _squash(hit.text):
            return i
    return None


def is_valid_citation(hit: Hit, sources: dict[str, str]) -> bool:
    """The chunk text is a verbatim span of the document it claims to come from."""
    source = sources.get(hit.title)
    return source is not None and _squash(hit.text) in _squash(source)


async def evaluate(
    db: Database,
    embedder: Embedder,
    questions: list[Question],
    sources: dict[str, str],
    *,
    reranker: Reranker | None = None,
    k: int = max(KS),
) -> dict[str, Any]:
    ranks: list[int | None] = []
    valid = total = 0
    seconds: list[float] = []
    misses: list[dict[str, Any]] = []
    for question in questions:
        started = time.perf_counter()
        async with db.session() as session:
            hits = await search(session, embedder, question.q, limit=k, reranker=reranker)
        seconds.append(time.perf_counter() - started)
        rank = rank_of(hits, question)
        ranks.append(rank)
        valid += sum(is_valid_citation(h, sources) for h in hits)
        total += len(hits)
        if rank != 1:
            misses.append(
                {
                    "q": question.q,
                    "rank": rank,
                    "top": f"{hits[0].title}: {hits[0].text[:120]}" if hits else None,
                }
            )
    n = len(questions) or 1
    return {
        "questions": len(questions),
        **{
            f"recall@{x}": round(sum(1 for r in ranks if r is not None and r <= x) / n, 3)
            for x in KS
            if x <= k
        },
        f"mrr@{k}": round(sum(1 / r for r in ranks if r is not None) / n, 3),
        "citation_validity": round(valid / total, 3) if total else None,
        "median_ms": round(statistics.median(seconds) * 1000) if seconds else 0,
        "misses": misses,
    }
