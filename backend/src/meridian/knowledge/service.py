"""Adding, indexing and removing documents."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from pathlib import PurePath

from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from meridian.core.db import Database
from meridian.core.jobs import ClaimedJob, enqueue
from meridian.core.logging import get_logger
from meridian.core.models import utcnow
from meridian.knowledge.chunking import chunk_pages
from meridian.knowledge.embeddings import Embedder
from meridian.knowledge.models import Chunk, Document, DocumentFile
from meridian.knowledge.parsing import ParseError, media_type_for
from meridian.knowledge.sandbox import parse_in_sandbox

log = get_logger(__name__)

INGEST_JOB = "knowledge.ingest"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
EMBED_BATCH = 32


class UploadError(ValueError):
    pass


@dataclass(frozen=True)
class Added:
    document: Document
    duplicate: bool


async def add_document(session: AsyncSession, filename: str, content: bytes, title: str = "") -> Added:
    """Store an upload and queue it for indexing. Uploading the same bytes again returns the original."""
    filename = PurePath(filename.replace("\\", "/")).name[:300] or "document"
    media_type = media_type_for(filename)
    if media_type is None:
        raise UploadError("Upload a PDF, Word (.docx), Markdown or text file.")
    if not content:
        raise UploadError("The file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise UploadError(f"The file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    digest = hashlib.sha256(content).hexdigest()
    existing = await session.scalar(select(Document).where(Document.sha256 == digest))
    if existing is not None:
        return Added(existing, duplicate=True)
    document = Document(
        id=uuid.uuid4(),
        title=(title.strip() or PurePath(filename).stem)[:300],
        filename=filename,
        media_type=media_type,
        size_bytes=len(content),
        sha256=digest,
        status="processing",
    )
    session.add(document)
    await session.flush()
    session.add(DocumentFile(document_id=document.id, content=content))
    await enqueue(session, INGEST_JOB, {"document_id": str(document.id)}, max_attempts=2)
    return Added(document, duplicate=False)


async def reindex(session: AsyncSession, document: Document) -> None:
    document.status, document.error = "processing", None
    await enqueue(session, INGEST_JOB, {"document_id": str(document.id)}, max_attempts=2)


async def remove_document(session: AsyncSession, document_id: uuid.UUID) -> bool:
    deleted = await session.execute(delete(Document).where(Document.id == document_id))
    return bool(deleted.rowcount)  # type: ignore[attr-defined]


class Ingestor:
    """Job handler: parse (sandboxed), chunk, embed, and swap in the new chunks in one transaction.

    If anything fails, the document is marked failed with a readable reason and any previous chunks
    stay searchable until a successful re-index replaces them.
    """

    def __init__(self, db: Database, embedder: Embedder) -> None:
        self.db = db
        self.embedder = embedder

    async def __call__(self, job: ClaimedJob) -> None:
        document_id = uuid.UUID(job.payload["document_id"])
        async with self.db.session() as session:
            document = await session.get(Document, document_id)
            file = await session.get(DocumentFile, document_id)
            if document is None or file is None:
                return  # deleted meanwhile
            content, media_type = file.content, document.media_type
        try:
            pages = await parse_in_sandbox(content, media_type)
        except ParseError as error:
            await self._fail(document_id, str(error))
            return
        passages = chunk_pages(pages)
        vectors: list[list[float]] = []
        for start in range(0, len(passages), EMBED_BATCH):
            batch = passages[start : start + EMBED_BATCH]
            vectors += await self.embedder.embed_documents([p.text for p in batch])
        async with self.db.session() as session:
            if await session.get(Document, document_id) is None:
                return
            await session.execute(delete(Chunk).where(Chunk.document_id == document_id))
            if passages:
                await session.execute(
                    insert(Chunk),
                    [
                        {
                            "id": uuid.uuid4(),
                            "document_id": document_id,
                            "ordinal": i,
                            "page": p.page,
                            "start_char": p.start,
                            "end_char": p.end,
                            "text": p.text,
                            "embedding": v,
                        }
                        for i, (p, v) in enumerate(zip(passages, vectors, strict=True))
                    ],
                )
            await session.execute(
                update(Document)
                .where(Document.id == document_id)
                .values(
                    status="ready",
                    error=None,
                    pages=len(pages),
                    chunk_count=len(passages),
                    embedding_model=self.embedder.model,
                    indexed_at=utcnow(),
                )
            )
        log.info("knowledge.indexed", document_id=str(document_id), pages=len(pages), chunks=len(passages))

    async def _fail(self, document_id: uuid.UUID, reason: str) -> None:
        log.warning("knowledge.ingest_failed", document_id=str(document_id), reason=reason)
        async with self.db.session() as session:
            document = await session.get(Document, document_id)
            if document is not None:
                # A failed re-index keeps the previous chunks searchable; a first index just fails.
                document.status = "ready" if document.chunk_count else "failed"
                document.error = reason[:1000]
