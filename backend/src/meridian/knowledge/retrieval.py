"""Hybrid search over document chunks: dense (pgvector) + full text, fused with RRF, then reranked.

Only chunks indexed with the current embedding model are searched (a vector from another model would
be meaningless), and only documents that finished processing.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.knowledge.embeddings import Embedder, Reranker
from meridian.knowledge.models import Chunk, Document

CANDIDATES = 30  # per retriever
RERANK_POOL = 20
RRF_K = 60
STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "you",
        "your",
    }
)


@dataclass(frozen=True)
class Hit:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    document_pages: int
    page: int
    ordinal: int
    text: str
    score: float


def lexical_query(query: str) -> str:
    """An OR query over the meaningful words, so a question matches passages containing some of them."""
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in STOPWORDS and len(w) > 1]
    return " | ".join(dict.fromkeys(words))


async def search(
    session: AsyncSession,
    embedder: Embedder,
    query: str,
    *,
    limit: int = 5,
    reranker: Reranker | None = None,
    document_ids: list[uuid.UUID] | None = None,
) -> list[Hit]:
    query = query.strip()
    if not query:
        return []
    scope = [Document.status == "ready", Document.embedding_model == embedder.model]
    if document_ids:
        scope.append(Document.id.in_(document_ids))

    vector = await embedder.embed_query(query)
    dense = await session.scalars(
        select(Chunk.id)
        .join(Document, Document.id == Chunk.document_id)
        .where(*scope)
        .order_by(Chunk.embedding.cosine_distance(vector))
        .limit(CANDIDATES)
    )
    rankings = [list(dense)]
    words = lexical_query(query)
    if words:
        tsquery = func.to_tsquery("english", words)
        lexical = await session.scalars(
            select(Chunk.id)
            .join(Document, Document.id == Chunk.document_id)
            .where(*scope, Chunk.tsv.op("@@")(tsquery))
            .order_by(func.ts_rank_cd(Chunk.tsv, tsquery).desc())
            .limit(CANDIDATES)
        )
        rankings.append(list(lexical))

    fused: dict[uuid.UUID, float] = {}
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking):
            fused[chunk_id] = fused.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank + 1)
    pool = sorted(fused, key=lambda c: fused[c], reverse=True)[:RERANK_POOL]
    if not pool:
        return []
    rows = (
        await session.execute(
            select(Chunk, Document.title, Document.pages)
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.id.in_(pool))
        )
    ).all()
    by_id = {chunk.id: (chunk, title, pages) for chunk, title, pages in rows}
    scores = dict(fused)
    if reranker is not None:
        texts = [by_id[c][0].text for c in pool]
        scores = dict(zip(pool, await reranker.rerank(query, texts), strict=True))
    ranked = sorted(pool, key=lambda c: scores[c], reverse=True)[:limit]
    return [
        Hit(
            chunk_id=c,
            document_id=by_id[c][0].document_id,
            title=by_id[c][1],
            document_pages=by_id[c][2],
            page=by_id[c][0].page,
            ordinal=by_id[c][0].ordinal,
            text=by_id[c][0].text,
            score=round(scores[c], 4),
        )
        for c in ranked
    ]
