"""meridian-knowledge: search the owner's uploaded documents and quote passages with citations.

Runs in-process in the worker (it needs the database and the local embedding model).

    DATABASE_URL=... python -m meridian.mcp_servers.knowledge
"""

from __future__ import annotations

import uuid
from datetime import datetime

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel
from sqlalchemy import select

from meridian.core.db import Database
from meridian.knowledge.embeddings import Embedder, Reranker
from meridian.knowledge.models import Chunk, Document
from meridian.knowledge.retrieval import search
from meridian.mcp_servers.common import READ_ONLY


class Passage(BaseModel):
    passage_id: str
    document: str
    page: int
    text: str
    cite: str  # how to cite it in an answer, e.g. "[Lease agreement, p. 3]"


class SearchResult(BaseModel):
    passages: list[Passage]
    note: str = ""


class DocumentInfo(BaseModel):
    document_id: str
    title: str
    filename: str
    pages: int
    status: str
    added: datetime


class DocumentList(BaseModel):
    documents: list[DocumentInfo]


def _cite(title: str, page: int, pages: int) -> str:
    return f"[{title}, p. {page}]" if pages > 1 else f"[{title}]"


def build_knowledge_server(db: Database, embedder: Embedder, reranker: Reranker | None = None) -> MCPServer:
    server = MCPServer(
        "meridian-knowledge",
        title="Documents",
        instructions=(
            "The owner's uploaded documents (leases, contracts, notes). Search, then answer only from "
            "the passages returned, quoting the relevant words and citing each with its cite field. "
            "If nothing relevant comes back, say so; never fill gaps from general knowledge."
        ),
    )

    @server.tool(annotations=READ_ONLY)
    async def search_docs(query: str, limit: int = 5, document_id: str = "") -> SearchResult:
        """Find passages in the owner's documents that answer a question.

        query: the question or key words, e.g. "notice period to end the tenancy".
        document_id: optional, to search one document (from list_documents).
        """
        scope = None
        if document_id:
            try:
                scope = [uuid.UUID(document_id)]
            except ValueError as error:
                raise ToolError("document_id must be an id from list_documents") from error
        async with db.session() as session:
            hits = await search(
                session, embedder, query, limit=max(1, min(limit, 10)), reranker=reranker, document_ids=scope
            )
        passages = [
            Passage(
                passage_id=str(h.chunk_id),
                document=h.title,
                page=h.page,
                text=h.text,
                cite=_cite(h.title, h.page, h.document_pages),
            )
            for h in hits
        ]
        note = "" if passages else "No matching passages. The owner may not have uploaded this document."
        return SearchResult(passages=passages, note=note)

    @server.tool(annotations=READ_ONLY)
    async def read_passage(passage_id: str, around: int = 1) -> SearchResult:
        """Read a passage with its neighbours, for context that was cut off. around: passages either side."""
        try:
            chunk_id = uuid.UUID(passage_id)
        except ValueError as error:
            raise ToolError("passage_id must come from search_docs") from error
        async with db.session() as session:
            chunk = await session.get(Chunk, chunk_id)
            if chunk is None:
                raise ToolError("No passage with that id; search again.")
            document = await session.get(Document, chunk.document_id)
            assert document is not None
            spread = max(0, min(around, 3))
            rows = await session.scalars(
                select(Chunk)
                .where(
                    Chunk.document_id == chunk.document_id,
                    Chunk.ordinal.between(chunk.ordinal - spread, chunk.ordinal + spread),
                )
                .order_by(Chunk.ordinal)
            )
            return SearchResult(
                passages=[
                    Passage(
                        passage_id=str(c.id),
                        document=document.title,
                        page=c.page,
                        text=c.text,
                        cite=_cite(document.title, c.page, document.pages),
                    )
                    for c in rows
                ]
            )

    @server.tool(annotations=READ_ONLY)
    async def list_documents() -> DocumentList:
        """The owner's uploaded documents, newest first."""
        async with db.session() as session:
            rows = await session.scalars(select(Document).order_by(Document.created_at.desc()).limit(100))
            return DocumentList(
                documents=[
                    DocumentInfo(
                        document_id=str(d.id),
                        title=d.title,
                        filename=d.filename,
                        pages=d.pages,
                        status=d.status,
                        added=d.created_at,
                    )
                    for d in rows
                ]
            )

    return server


def main() -> None:  # pragma: no cover - a thin stdio entry point
    from meridian.knowledge.embeddings import build_embedder, build_reranker
    from meridian.settings import get_settings

    settings = get_settings()
    db = Database(settings.database_url.get_secret_value())
    embedder = build_embedder(settings.knowledge_embedder, settings.model_cache_dir)
    reranker = build_reranker(settings.knowledge_reranker, settings.model_cache_dir)
    build_knowledge_server(db, embedder, reranker).run("stdio")


if __name__ == "__main__":  # pragma: no cover
    main()
