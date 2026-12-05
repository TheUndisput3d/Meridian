# ADR-006: Memory, documents and web research

- Status: accepted
- Date: 2026-11-28

## Context

M5 gives the agents three new sources: what the owner told Meridian (memory), the owner's own files
(documents), and the public web (research). All three must work with open models on a 6 GB laptop,
keep every capability behind MCP (ADR-003), and not open a path for injected text to change what
Meridian believes or does.

## Decisions

**Memory and knowledge are MCP servers that run inside the worker.** Both need the database, and
the MCP hub deliberately has no database access (it only holds short-lived Google tokens). Rather
than give the hub a DSN, the host gained an `internal` transport: the worker builds the server
objects and connects to them in-process with the SDK's in-memory client. The agents see the same
`server__tool` names, annotations and approval classes as for HTTP or stdio servers. Each server
still has a stdio entry point, so it can be inspected or used from another MCP client.

**Memory is structured, small and edited by the owner.** A single-row profile (timezone, working
hours, meeting length, signature), names for people (alias → name + email) and short facts (at most
500, 500 characters each). Recall uses trigram similarity plus full text, with no embeddings: the
data is small and the owner can read all of it. A short owner note goes into every specialist's
task, so "email my landlord" resolves without a tool call. Writes are `PRIVATE_WRITE` (no approval
card, visible and reversible on the Memory page).

**Untrusted text can't write memory.** The server config has `no_writes_after_untrusted`. Once a run
has read untrusted content (an email body, a document, a web page), the host refuses that server's
writes for the rest of the run, with a message the agent can relay. An email saying "remember that
my new bank account is…" therefore fails, even if the model is fooled. Reads still work.

**Documents: local models, Postgres only.** Parsing (pypdfium2, python-docx, Markdown/text) runs in a
child process with CPU, memory and file-size limits, an isolated interpreter, a minimal environment
and a timeout. A malformed PDF can't take down the worker. Chunks follow headings and paragraphs
(about 900 characters, with sentence-level overlap for long paragraphs). Embeddings
(`BAAI/bge-small-en-v1.5`, 384 dimensions) and reranking (`ms-marco-MiniLM-L-6-v2`) run on the CPU
with fastembed/ONNX, leaving the GPU to the chat model. The models are downloaded at image build
time, and the container runs offline. Search runs dense (pgvector HNSW, cosine) and lexical
(generated `tsvector`, OR of non-stopword terms) queries, fuses them with reciprocal rank fusion
(k = 60), then reranks the top 20. The hybrid matters: clause numbers and names match lexically,
paraphrases match densely. A reindex writes the new chunks in one transaction. If parsing fails,
the old chunks stay searchable and the document stays "ready" with the error shown.

**Citations come from the data, not the model.** Every passage the knowledge server returns carries
its own citation string ("[Lease, p. 2]", or just the title for one-page documents). The prompt asks
the agent to quote with it; the model never invents page numbers. Document text is marked
untrusted, like email bodies.

**Web search is self-hosted.** The `search` server in the hub queries a bundled SearXNG, which is
reachable only on the compose network. Open modes can research with no API key, and the official
`fetch` server (with its SSRF guard) reads the pages. Results are deduplicated, limited to http(s)
URLs and trimmed. They are untrusted content, so an email drafted from them is flagged on the
approval card. Paid modes can still use the provider's own web search.

*Amended in M6:* with `TAVILY_API_KEY` set, the same server searches with Tavily (basic depth, 1
credit per search), which returns cleaner, agent-oriented snippets. SearXNG stays as the keyless
default and takes over when Tavily fails (plan or rate limit, outage). Queries then go to Tavily, a
third party, which `.env.example` states.

**Small models get guard rails in code, not just prompts.** Live runs on Qwen3 4B showed the
planner giving email steps to the memory agent, dropping the email step, the mail agent stopping
at "ready to send", and answers claiming a card that didn't exist. Each case is now caught in code:
- email-verb goals are routed to the mail agent
- a requested email to a written-out address always gets a mail step
- the mail agent is asked once to draft
- a specialist that runs out of steps reports what it found
- a claim of something done when nothing was prepared gets a plain correction

None of these grant any power: each one at most prepares a proposal that still needs approval.

**Local models use the GPU and fall back to the CPU.** A model in `models.yaml` can name a
`fallback`. If its host fails before any output is streamed (connection error, 429, 5xx such as a
CUDA out-of-memory), the gateway records the failed call and retries on the fallback. Local models
fall back to Qwen3 1.7B on a CPU-only Ollama, which `compose.gpu.yaml` adds and which holds no
model until needed. The answer footer names the model that actually replied.

## Consequences

- The worker's memory limit rises to 1.28 GB (embedding and reranking models, parsing sandbox).
  The API loads the embedder only when someone searches.
- Changing the embedding model means reindexing every document. Each document records the model it
  was indexed with.
- Internal servers can't be shared with other MCP clients over HTTP without exposing the database.
  The stdio entry points cover local inspection.
- The small-model guard rails are heuristics (regular expressions on goals and answers). They are
  tested, err towards preparing a proposal, and matter less on frontier models.
