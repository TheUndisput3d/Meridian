"""Local text embeddings and reranking (ONNX on CPU via fastembed), plus an offline fallback.

Models load lazily on first use and run in a thread, so the event loop keeps serving. The GPU is
left to the LLM.
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import math
import re
from collections.abc import Sequence
from typing import Any, Protocol

from meridian.knowledge.models import EMBEDDING_DIM

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"


class Embedder(Protocol):
    model: str

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


class Reranker(Protocol):
    async def rerank(self, query: str, texts: Sequence[str]) -> list[float]: ...


class _Lazy:
    """Loads a fastembed model once, on first use, off the event loop."""

    def __init__(self, cache_dir: str | None, threads: int | None) -> None:
        self.cache_dir = cache_dir or None
        self.threads = threads
        self._model: Any = None
        self._lock = asyncio.Lock()

    def _load(self) -> Any:  # pragma: no cover - needs the model files
        raise NotImplementedError

    async def model_(self) -> Any:
        if self._model is None:
            async with self._lock:
                if self._model is None:
                    self._model = await asyncio.to_thread(self._load)
        return self._model


class FastEmbedder(_Lazy):  # pragma: no cover - exercised in the Docker image, not in unit tests
    model = EMBEDDING_MODEL

    def _load(self) -> Any:
        from fastembed import TextEmbedding

        return TextEmbedding(EMBEDDING_MODEL, cache_dir=self.cache_dir, threads=self.threads)

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        model = await self.model_()
        return await asyncio.to_thread(lambda: [v.tolist() for v in model.passage_embed(list(texts))])

    async def embed_query(self, text: str) -> list[float]:
        model = await self.model_()
        return await asyncio.to_thread(lambda: next(iter(model.query_embed(text))).tolist())


class FastReranker(_Lazy):  # pragma: no cover - exercised in the Docker image, not in unit tests
    def _load(self) -> Any:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        return TextCrossEncoder(RERANK_MODEL, cache_dir=self.cache_dir, threads=self.threads)

    async def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        model = await self.model_()
        return await asyncio.to_thread(lambda: [float(s) for s in model.rerank(query, list(texts))])


WORD = re.compile(r"[a-z0-9]+")


class HashEmbedder:
    """Deterministic feature hashing of words and word pairs. No model, no download.

    Only lexical similarity, so it is a fallback (KNOWLEDGE_EMBEDDER=hash) and what the tests use;
    documents indexed with it are re-indexed when the real model is switched on.
    """

    model = "hash-384"

    def _vector(self, text: str) -> list[float]:
        words = WORD.findall(text.lower())
        features = words + [f"{a} {b}" for a, b in itertools.pairwise(words)]
        vector = [0.0] * EMBEDDING_DIM
        for feature in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % EMBEDDING_DIM
            vector[index] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


def build_embedder(kind: str, cache_dir: str = "", threads: int | None = None) -> Embedder:
    return HashEmbedder() if kind == "hash" else FastEmbedder(cache_dir, threads)


def build_reranker(kind: str, cache_dir: str = "", threads: int | None = None) -> Reranker | None:
    return FastReranker(cache_dir, threads) if kind == "fastembed" else None
