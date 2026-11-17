# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2026-11-18

Milestone M2: MCP tool layer and Google.

### Added
- First-party MCP servers for Gmail, Calendar, Contacts and Tasks (official `mcp` SDK 2.x), with tool
  annotations, structured output, actionable tool errors and owner-timezone handling; `resolve_person`
  merges contacts, "other contacts" and recent correspondents and reports ambiguity.
- `mcp-hub` service serving them over Streamable HTTP behind a service token and DNS-rebinding protection,
  with no access to the database, model keys or app secret.
- MCP host in the worker: per-run connections, per-agent allow-lists, `server__tool` namespacing, strict
  schemas, untrusted-content marking, integration-gated servers, and annotation-based approval policy.
- Official `mcp-server-time` and `mcp-server-fetch` over stdio, with an SSRF guard for fetch.
- Google OAuth (PKCE, signed state, minimal scopes), AES-256-GCM encrypted refresh tokens, revoke on
  disconnect, reconnect state on `invalid_grant`, and an internal access-token endpoint for the hub.
- Async REST client for the Gmail, Calendar, People and Tasks APIs.
- FakeGoogle demo backend with a seeded persona and `make up-demo`.
- Inbox, Calendar (week view) and Tasks screens, and Settings → Connections.
- `docs/google-setup.md` and ADR-003.

### Fixed
- Run streams could miss an event that arrived while they were reading, pausing up to 15 s before
  `run.finished`.
- The small-model planner asked needless clarifying questions about relative dates.

## [0.1.0] - 2026-11-13

Milestones M0 (foundation) and M1 (agent core).

### Added
- Multi-agent runtime on LangGraph: orchestrator plus seven specialist agents, with an agentic strategy
  (parallel delegation through strict tools) and a scaffolded strategy for small local models (JSON plan,
  parallel specialists, composer). Turn, step, delegation and deadline limits are enforced in code.
- Model gateway with model modes from YAML, role-based routing and three adapters: Anthropic Messages
  (strict tools, prompt caching, effort, refusal fallbacks, server-side web search), OpenAI Responses
  (stateless with encrypted reasoning, structured outputs, web search) and OpenAI-compatible Chat
  Completions for Ollama and other hosts.
- Spending caps per run, day and month via a reserve/settle usage ledger; paid adapters cannot be
  constructed in tests.
- Durable Postgres job queue with leases and LISTEN/NOTIFY wake-ups; agent worker process.
- Conversations, runs and persisted run events streamed over resumable SSE; cancellation.
- Chat UI: live agent timeline, streaming Markdown answers, mode picker, stop, per-message models,
  tokens, cost and duration, recent conversations.
- Optional Ollama service (`make up MODE=open-local`, `GPU=1` overlay).
- Containerised stack: pgvector Postgres, migration job, FastAPI API, Caddy-served SPA, with healthchecks.
- Owner setup and sign-in with argon2id, httpOnly session cookies, session-bound CSRF tokens and login
  rate limiting.
- Redacting structured logging and RFC 9457 error responses.
- Design system (dark and light), app shell and sign-in/setup screens.
- CI for lint, type-check, tests and image builds; pre-commit hooks with secret scanning.

### Fixed
- `make lint` and `make format` failed because two backend commands were chained after `cd backend`.
