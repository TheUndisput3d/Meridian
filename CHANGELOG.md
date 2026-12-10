# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.7.0] - 2026-12-10

Milestone M7: evals and tracing.

### Added
- Agent eval harness (`make eval EVAL_MODE=...`): 33 scenarios in nine categories run through the
  real agents, MCP servers and reviewer against a fresh FakeGoogle account at a fixed time; checks on
  outcomes (cards, recipients, thread, time window, flags, automatic changes, clarifying questions);
  success, wrong-recipient rate, unsafe actions, clarification precision/recall, time, tokens and cost.
  Paid modes need `BUDGET=`, enforced before each call.
- Retrieval eval (`make eval-rag`): recall@1/3/5, MRR and citation validity for 30 questions over four
  fictional demo documents, with and without the reranker, on a throwaway database.
- `make eval-report` writes `docs/evals.md` from the result files.
- Evals page: modes compared side by side, per category, and every scenario with its failures, answer,
  cards, reviewer notes and agent trace.
- OpenTelemetry tracing to Phoenix (`make up TRACING=1`): spans per turn, agent, model call (tokens,
  cost) and MCP tool call; no content unless `TRACING_CONTENT=true`.
- ADR-008 on the eval method and tracing.

### Fixed
- Prompts name today, tomorrow and the coming weekdays in the owner's timezone instead of a UTC
  timestamp; small models turned "tomorrow" into today.
- Calendar and tasks agents that report a change without making it get one reminder to call the tool.
- The Connect Google button explains why it failed instead of doing nothing.
- A CSRF cookie left over from a previous `SECRET_KEY` is replaced on the next page load instead of
  failing every save with 403.

## [0.6.0] - 2026-12-05

Milestone M6: reviewer, more modes, bring-your-own MCP servers.

### Added
- Reviewer: every proposal gets code checks (recipients seen only in others' content or nowhere,
  mass email, past, weekend or out-of-hours events) and a review by the mode's reviewer model;
  notes show on the approval card.
- Tavily as a web search backend when `TAVILY_API_KEY` is set, with SearXNG as the fallback.
- Hybrid modes (Claude or OpenAI for planning and writing, local Qwen for reading) and Open
  (hosted) for any OpenAI-compatible host, configured from `.env`. Unavailable modes say which
  variables to set.
- "Retry in <paid mode>" on the latest answer after a local model fails.
- Bring-your-own MCP servers (Settings → Your MCP servers): Streamable HTTP only; the owner reviews
  every tool's description and annotations before approving; the approved tool list is fingerprinted
  and a server whose tools change is switched off until re-approved; non-read-only tools ask first
  unless the server is trusted; a new Integrations agent is the only one that sees them.
- Per-role model overrides (Settings → Models per role), applied wherever a mode is resolved; a mode
  with any paid model becomes paid.
- Usage page: spend against the daily and monthly caps, 30 days of calls, per-model totals.
- Optional external MCP endpoint (`EXTERNAL_MCP_ENABLED`) serving the read-only first-party tools to
  other MCP clients with personal access tokens (hashed, revocable).

## [0.5.0] - 2026-11-28

Milestone M5: memory, documents and web research.

### Added
- Memory: a profile (name, timezone, working hours, meeting length, signature), names for people and
  remembered facts, as the `memory` MCP server, with a Memory page. The profile timezone and an owner
  note reach every agent.
- Documents: upload PDF, DOCX, Markdown or text; sandboxed parsing (rlimits, isolated interpreter,
  timeout); heading-aware chunking; local embeddings (`BAAI/bge-small-en-v1.5`) and reranking
  (`ms-marco-MiniLM-L-6-v2`), shipped in the image; hybrid search (pgvector HNSW + full text, RRF);
  the `knowledge` MCP server (`search_docs`, `read_passage`, `list_documents`) with page citations;
  a Docs page with upload, search, passages and the original file.
- Web search: the `search` MCP server backed by a bundled SearXNG (private network only).
- An `internal` MCP transport: DB-backed servers run in-process in the worker, through the same host,
  annotations and approval rules.
- `no_writes_after_untrusted` per server: memory refuses writes once a run has read untrusted text.
- Model failover: a model can name a fallback; local models fall back from the GPU Ollama to a
  CPU-only one, and the answer footer shows which model replied. `make up MODE=open-local` detects
  the GPU. `qwen3:4b-instruct` is the local default.
- ADR-006.

### Fixed
- The app rendered a blank page (duplicate placeholder routes).
- Small models: the email step is never dropped or given to the wrong agent, the mail agent is asked
  once to draft the email it was given, a specialist out of steps reports what it found, and an
  answer that claims an email was prepared or sent when nothing was gets a plain correction.
- An empty assistant turn is no longer sent back to Ollama (HTTP 400).
- Search highlighting skips stopwords and fragments inside words.

## [0.4.0] - 2026-11-23

Milestone M4: scheduling and background workflows.

### Added
- `calendar.find_slots`: deterministic free-slot search across the owner's and attendees' busy
  times, with working hours, buffers, weekends, spreading across days and DST-safe wall-clock times.
- Booking cards list the other free slots found in the run; picking one edits the proposal.
- Follow-ups: emails that offer times are watched; a reply that clearly picks one becomes a
  ready, flagged booking card, and any reply notifies the owner. Demo mode includes a contact who
  answers straight away.
- Notifications with a header bell, unread count, and mark-as-read.
- A database-backed scheduler (once per period across workers) and an optional daily brief.
- `clock()` on Google clients for a consistent "now" in demo mode and tests; ADR-005.

### Changed
- Scaffolded (local-model) plans run their steps in order, each seeing the earlier results.

### Fixed
- An empty reply from a small model (a tool call the server could not parse) gets one retry.

## [0.3.0] - 2026-11-20

Milestone M3: actions with one-click approval.

### Added
- MCP write tools: `gmail.send_email` (new emails and threaded replies), `calendar.create_event` (with a
  Meet link), `update_event`, `cancel_event` and `get_event`, `tasks.create_task`, `complete_task` and
  `delete_task`. A contract test pins each tool's approval class.
- Signed approval tokens verified inside the MCP servers: HMAC over server, tool, the arguments hash, the
  proposal and the attempt; 5-minute lifetime; single use. Without `APPROVAL_SIGNING_KEY`, actions are
  refused and reads keep working.
- Proposals: the MCP host turns approval-needing calls into stored, hashed, versioned proposals, flags
  ones made after reading third-party content, attaches the current event to moves and cancellations,
  and sends invalid arguments back to the agent.
- Approve, edit (new version), reject, retry and 24-hour expiry over the API; execution in its own job
  loop with exactly-once effect (proposal-derived Message-ID and event id, `already_sent` /
  `already_created` on retry).
- Activity log for every write, and Undo for automatic task changes.
- Confirm cards in chat (email, new event, before/after reschedule, cancellation), the Approvals page with a
  sidebar badge, and the Activity page.
- `make env` generates `APPROVAL_SIGNING_KEY`; ADR-004.

### Fixed
- A null for an optional parameter that does not accept null no longer breaks an approved call.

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
