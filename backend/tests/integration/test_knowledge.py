"""Documents: upload, sandboxed ingestion, hybrid search, the knowledge MCP server and the Docs API."""

import uuid

import httpx
import pytest
from mcp.client.client import Client
from pydantic import SecretStr
from sqlalchemy import select

from knowledge.pdfs import make_pdf  # tests/ is on sys.path (pytest prepend mode)
from meridian.core.jobs import ClaimedJob
from meridian.knowledge import service
from meridian.knowledge.embeddings import HashEmbedder
from meridian.knowledge.models import Chunk, Document
from meridian.knowledge.retrieval import search
from meridian.mcp_servers.knowledge import build_knowledge_server

LEASE = make_pdf(
    [
        [
            "Assured shorthold tenancy agreement",
            "Landlord: Tom Hale. Tenant: Alex Morgan.",
            "Rent: 1,450 per month.",
        ],
        [
            "Clause 7. Ending the tenancy.",
            "Either party may end this tenancy by giving two months' notice in writing.",
        ],
    ]
)
RECIPES = (
    b"# Recipes\n\nShakshuka: tomatoes, peppers and eggs, simmered.\n\nDal: red lentils, cumin, turmeric."
)


def job(document_id: uuid.UUID) -> ClaimedJob:
    return ClaimedJob(uuid.uuid4(), service.INGEST_JOB, {"document_id": str(document_id)}, 1, 2)


async def add_and_index(db, filename: str, content: bytes) -> uuid.UUID:
    async with db.session() as s:
        added = await service.add_document(s, filename, content)
    await service.Ingestor(db, HashEmbedder())(job(added.document.id))
    return added.document.id


async def test_upload_validation_and_duplicates(clean_database) -> None:
    async with clean_database.session() as s:
        for name, content, message in [
            ("run.exe", b"MZ", "PDF, Word"),
            ("empty.md", b"", "empty"),
            ("huge.txt", b"x" * (service.MAX_UPLOAD_BYTES + 1), "larger than"),
        ]:
            with pytest.raises(service.UploadError, match=message):
                await service.add_document(s, name, content)
        first = await service.add_document(s, "../../etc/Lease.pdf", LEASE)
        again = await service.add_document(s, "copy.pdf", LEASE)
    assert first.document.filename == "Lease.pdf"
    assert first.document.title == "Lease"
    assert again.duplicate
    assert again.document.id == first.document.id


async def test_ingestion_indexes_pages_and_search_finds_the_clause(clean_database) -> None:
    lease = await add_and_index(clean_database, "Lease.pdf", LEASE)
    await add_and_index(clean_database, "recipes.md", RECIPES)
    async with clean_database.session() as s:
        document = await s.get(Document, lease)
        assert document.status == "ready"
        assert document.pages == 2
        assert document.embedding_model == "hash-384"
        hits = await search(s, HashEmbedder(), "how much notice to end the tenancy?", limit=3)
        assert hits[0].title == "Lease"
        assert hits[0].page == 2
        assert "notice in writing" in hits[0].text
        lentils = await search(s, HashEmbedder(), "lentils", limit=1)
        assert lentils[0].title == "recipes"
        scoped = await search(s, HashEmbedder(), "lentils", document_ids=[lease])
        assert all(h.title == "Lease" for h in scoped)


async def test_chunks_from_another_embedding_model_are_not_searched(clean_database) -> None:
    await add_and_index(clean_database, "recipes.md", RECIPES)

    class OtherModel(HashEmbedder):
        model = "other-model"

    async with clean_database.session() as s:
        assert await search(s, OtherModel(), "lentils") == []


async def test_a_bad_file_fails_and_a_failed_reindex_keeps_the_old_chunks(clean_database) -> None:
    async with clean_database.session() as s:
        broken = (await service.add_document(s, "broken.pdf", b"%PDF-1.4 not really")).document.id
    await service.Ingestor(clean_database, HashEmbedder())(job(broken))
    recipes = await add_and_index(clean_database, "recipes.md", RECIPES)
    async with clean_database.session() as s:
        failed = await s.get(Document, broken)
        assert failed.status == "failed"
        assert "could not open" in failed.error
        # Make the stored file unparseable, then re-index: the old chunks must survive.
        await s.execute(
            service.DocumentFile.__table__.update()
            .where(service.DocumentFile.document_id == recipes)
            .values(content=b"   ")
        )
    await service.Ingestor(clean_database, HashEmbedder())(job(recipes))
    async with clean_database.session() as s:
        kept = await s.get(Document, recipes)
        assert kept.status == "ready"
        assert "no text" in kept.error
        assert (await search(s, HashEmbedder(), "lentils"))[0].document_id == recipes


async def test_knowledge_server_searches_and_reads_around_a_passage(clean_database) -> None:
    lease = await add_and_index(clean_database, "Lease.pdf", LEASE)
    async with Client(build_knowledge_server(clean_database, HashEmbedder())) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {"search_docs", "read_passage", "list_documents"}
        assert all(t.annotations.read_only_hint for t in tools.values())
        found = (await client.call_tool("search_docs", {"query": "notice period"})).structured_content
        top = found["passages"][0]
        assert top["cite"] == "[Lease, p. 2]"
        around = (
            await client.call_tool("read_passage", {"passage_id": top["passage_id"]})
        ).structured_content
        assert len(around["passages"]) >= 1
        listed = (await client.call_tool("list_documents", {})).structured_content
        assert listed["documents"][0]["document_id"] == str(lease)
        empty = (
            await client.call_tool("search_docs", {"query": "quantum chromodynamics"})
        ).structured_content
        assert empty["passages"] == [] or empty["passages"][0]["document"]
        bad = await client.call_tool("read_passage", {"passage_id": "nope"})
        assert bad.is_error


async def test_deleting_a_document_removes_its_chunks(clean_database) -> None:
    lease = await add_and_index(clean_database, "Lease.pdf", LEASE)
    async with clean_database.session() as s:
        assert await service.remove_document(s, lease)
    async with clean_database.session() as s:
        assert (await s.scalars(select(Chunk))).all() == []


@pytest.fixture
async def docs_api(clean_database):
    from meridian.auth.routes import login_limiter
    from meridian.main import create_app
    from meridian.settings import Settings

    settings = Settings(
        _env_file=None,
        environment="test",
        secret_key=SecretStr("t" * 48),
        knowledge_embedder="hash",
        knowledge_reranker="none",
    )
    app = create_app(settings, database=clean_database)
    login_limiter._hits.clear()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        await http.post(
            "/api/auth/setup",
            json={"email": "a@b.example", "display_name": "A", "password": "a-long-enough-password"},
        )
        http.headers["x-csrf-token"] = http.cookies["meridian_csrf"]
        yield http


async def test_docs_api(docs_api, clean_database) -> None:
    r = await docs_api.post("/api/documents", files={"file": ("Lease.pdf", LEASE, "application/pdf")})
    assert r.status_code == 201
    document = r.json()
    assert document["status"] == "processing"
    again = await docs_api.post("/api/documents", files={"file": ("x.pdf", LEASE, "application/pdf")})
    assert again.json()["duplicate"] is True
    bad = await docs_api.post("/api/documents", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert bad.status_code == 422

    await service.Ingestor(clean_database, HashEmbedder())(job(uuid.UUID(document["id"])))
    detail = (await docs_api.get(f"/api/documents/{document['id']}")).json()
    assert detail["status"] == "ready"
    assert detail["passages"][0]["page"] == 1
    hits = (await docs_api.get("/api/documents/search", params={"q": "notice to end the tenancy"})).json()
    assert hits[0]["page"] == 2

    file = await docs_api.get(f"/api/documents/{document['id']}/file")
    assert file.content == LEASE
    assert file.headers["content-disposition"].startswith("inline")
    assert file.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in file.headers["content-security-policy"]

    assert (await docs_api.post(f"/api/documents/{document['id']}/reindex")).json()["status"] == "processing"
    assert (await docs_api.post(f"/api/documents/{document['id']}/reindex")).status_code == 409
    assert (await docs_api.delete(f"/api/documents/{document['id']}")).status_code == 204
    assert (await docs_api.get("/api/documents")).json() == []
