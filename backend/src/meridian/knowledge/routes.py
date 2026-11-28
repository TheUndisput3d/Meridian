"""The Docs page: upload, list, inspect, search and remove documents."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from meridian.api.deps import CurrentUser, DbSession
from meridian.core.errors import AppError
from meridian.knowledge import service
from meridian.knowledge.models import Chunk, Document, DocumentFile
from meridian.knowledge.retrieval import search

router = APIRouter(prefix="/api/documents", tags=["documents"])


class DocumentOut(BaseModel):
    id: uuid.UUID
    title: str
    filename: str
    media_type: str
    size_bytes: int
    status: str
    error: str | None
    pages: int
    chunk_count: int
    created_at: datetime
    indexed_at: datetime | None


class UploadOut(DocumentOut):
    duplicate: bool = False


class PassageOut(BaseModel):
    id: uuid.UUID
    ordinal: int
    page: int
    text: str


class DocumentDetail(DocumentOut):
    passages: list[PassageOut]


class SearchHit(BaseModel):
    passage_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    page: int
    text: str
    score: float


def _out(document: Document) -> DocumentOut:
    return DocumentOut.model_validate(document, from_attributes=True)


async def _get(db: DbSession, document_id: uuid.UUID) -> Document:
    document = await db.get(Document, document_id)
    if document is None:
        raise AppError(404, "Document not found")
    return document


@router.post("", response_model=UploadOut, status_code=201)
async def upload(
    db: DbSession, _: CurrentUser, file: UploadFile, title: Annotated[str, Form(max_length=300)] = ""
) -> UploadOut:
    content = await file.read(service.MAX_UPLOAD_BYTES + 1)
    try:
        added = await service.add_document(db, file.filename or "document", content, title)
    except service.UploadError as error:
        raise AppError(422, "Can't add this file", str(error)) from error
    return UploadOut(**_out(added.document).model_dump(), duplicate=added.duplicate)


@router.get("", response_model=list[DocumentOut])
async def list_documents(db: DbSession, _: CurrentUser) -> list[DocumentOut]:
    rows = await db.scalars(select(Document).order_by(Document.created_at.desc()))
    return [_out(d) for d in rows]


@router.get("/search", response_model=list[SearchHit])
async def search_documents(
    request: Request,
    db: DbSession,
    _: CurrentUser,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    limit: Annotated[int, Query(ge=1, le=20)] = 8,
) -> list[SearchHit]:
    state = request.app.state
    hits = await search(db, state.embedder, q, limit=limit, reranker=state.reranker)
    return [
        SearchHit(
            passage_id=h.chunk_id,
            document_id=h.document_id,
            title=h.title,
            page=h.page,
            text=h.text,
            score=h.score,
        )
        for h in hits
    ]


@router.get("/{document_id}", response_model=DocumentDetail)
async def get_document(db: DbSession, _: CurrentUser, document_id: uuid.UUID) -> DocumentDetail:
    document = await _get(db, document_id)
    rows = await db.scalars(select(Chunk).where(Chunk.document_id == document_id).order_by(Chunk.ordinal))
    passages = [PassageOut(id=c.id, ordinal=c.ordinal, page=c.page, text=c.text) for c in rows]
    return DocumentDetail(**_out(document).model_dump(), passages=passages)


@router.get("/{document_id}/file")
async def download(db: DbSession, _: CurrentUser, document_id: uuid.UUID) -> Response:
    document = await _get(db, document_id)
    file = await db.get(DocumentFile, document_id)
    if file is None:
        raise AppError(404, "Document not found")
    # PDFs open in the browser's viewer (so #page=N links work); other types download. nosniff and a
    # sandboxing CSP stop an uploaded file from running as a page on Meridian's origin.
    inline = document.media_type == "application/pdf"
    safe_name = document.filename.encode("ascii", "replace").decode().replace('"', "")
    return Response(
        content=file.content,
        media_type=document.media_type,
        headers={
            "content-disposition": f'{"inline" if inline else "attachment"}; filename="{safe_name}"',
            "x-content-type-options": "nosniff",
            "content-security-policy": "sandbox; default-src 'none'",
            "cache-control": "private, max-age=300",
        },
    )


@router.post("/{document_id}/reindex", response_model=DocumentOut)
async def reindex(db: DbSession, _: CurrentUser, document_id: uuid.UUID) -> DocumentOut:
    document = await _get(db, document_id)
    if document.status == "processing":
        raise AppError(409, "Already processing")
    await service.reindex(db, document)
    return _out(document)


@router.delete("/{document_id}", status_code=204)
async def delete_document(db: DbSession, _: CurrentUser, document_id: uuid.UUID) -> None:
    if not await service.remove_document(db, document_id):
        raise AppError(404, "Document not found")
