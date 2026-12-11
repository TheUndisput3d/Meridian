# ADR-001: Core architecture

- **Status:** accepted
- **Date:** 2026-11-09

## Context

Meridian is a personal assistant that reads and acts on one person's Gmail, Calendar, Contacts and Tasks.
It must run on a laptop with 6 GB of RAM and a 4 GB GPU, work at full quality on frontier paid models, and
remain usable on open-source models with no API credits. Because it can send email on the owner's behalf,
safety of outward actions matters more than autonomy.

## Decisions

1. **Single owner, self-hosted.** One account, password login with httpOnly session cookies and CSRF
   tokens. No multi-tenancy, workspaces or row-level security: they add cost without serving the use case.
2. **Postgres is the only stateful service.** pgvector for embeddings, full-text search for lexical
   retrieval, `SELECT … FOR UPDATE SKIP LOCKED` job queue with leases, `LISTEN/NOTIFY` plus a persisted
   event table for resumable streaming, and the LangGraph checkpointer. No Redis or Celery, which keeps
   the RAM budget and the failure modes small.
3. **Every agent tool is an MCP server.** First-party servers (Gmail, Calendar, Contacts, Tasks, Knowledge,
   Memory, Search) are built with the official MCP Python SDK; official reference servers (fetch, time)
   are reused; owners can add their own MCP servers. Tool annotations drive the approval policy.
4. **Approval is enforced inside the tool servers.** Outward-facing tools require an HMAC approval token
   bound to the proposal id, the canonical payload hash, the tool name and a short expiry. A prompt-injected
   or buggy agent cannot send mail even if it calls the tool directly.
5. **Model modes, not a single model.** A mode maps roles (orchestrator, specialists, reviewer) to models
   across Anthropic, OpenAI, OpenAI-compatible hosts and local Ollama. Every mode runs the same agent
   runtime; models with weak tool calling make each step as schema-constrained JSON
   ([ADR-009](009-one-conversation-runtime.md) replaced the earlier two-strategy design).
6. **Deterministic code holds authority.** Slot finding, MIME building, timezone math, recipient
   validation, idempotency and execution are plain code with tests. Model output is never trusted to grant
   access or trigger an outward action.

## Consequences

- One API process and one worker process; horizontal scaling is out of scope.
- The approval-token key must be shared between the API and the MCP servers, and only with them.
- Adding a new integration means writing (or connecting) an MCP server, not adding a Python function to
  the agent.
