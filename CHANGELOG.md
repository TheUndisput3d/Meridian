# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.8.0] - 2026-12-13

One conversation runtime. The agent pipeline was replaced after the first real use showed it losing context between model
calls. See [ADR-009](docs/adr/009-one-conversation-runtime.md).

### Changed
- **One conversation, many agents.** A turn is one tool-using loop over a shared, stored transcript.
  A router chooses which agent gets the message and cannot answer itself; that agent reads the
  owner's own words, acts, and writes the reply. When an agent has done its part the router looks
  at the message again and calls another agent if a piece of it is still open ("reply yes to Jordan
  and remind me on Friday"); the agent that works last writes the one reply. An agent that asks the
  owner something says that it is waiting, and the turn ends there. The planner, the composer, the
  goal text passed between them, the agentic/scaffolded strategies and every keyword rule that
  guessed intent or checked the answer's claims are gone.
- Every turn's tool calls, results and cards are stored (`transcript_entries`, migration 0014, which
  also carries earlier conversations over). Follow-ups such as "send this poem to Maya", "make it
  4pm" or "what did you prepare?" work from what actually happened.
- Models with weak tool calling act through schema-constrained JSON steps (a thought, then one tool
  or a reply), enforced by the model server's grammar, instead of their own tool calling.
- The tasks tools report a task's state as `open` or `done` instead of a `completed` flag.
- The calendar and task tools take times as the owner's clock shows them, without a UTC offset.
- `find_slots` requires the attendees and the length, and `create_event` its attendees (an empty
  list for the owner alone). `send_email` takes the thread id first, and a reply leaves `to`
  empty: it goes to whoever wrote the email being answered.
- Calendar results name the weekday next to each date.
- Agents get a table from the owner's words for a day ("Sunday", "next Sunday", "next week") to
  its date instead of having to count days.
- Ollama is served with an 8,192-token window, flash attention and an 8-bit KV cache (it was running
  at its default 4,096 and cutting long prompts silently). Models declare `context_window`, and
  every request is fitted to it.

### Added
- Context management for long chats: finished turns keep their calls and cards but shed bulky
  results, content written by other people is not carried into later turns, the oldest turns roll
  into a model-written summary, and `search_conversation` recalls exact details from before it.
- What happens to a card is part of the conversation: edited, cancelled, sent or failed. After a
  failed send the assistant explains what happened in its own words, in a turn of its own.
- Cards have short ids (`c1`) and an agent can replace one that is still waiting, so a correction
  changes the card instead of adding a second one.
- Checks at the moment a card is created, so the agent can fix the problem or ask: recipients must
  be valid addresses that the owner wrote or a lookup returned (an invented address gets no card),
  a reply's thread must exist, and an event must end after it starts.
- When a name lookup finds several people, a card to one of them is refused until the owner says
  which, or a narrower lookup finds that person alone. An agent can no longer pick a recipient
  for the owner.
- `resolve_person` tells people with one name apart by what the owner said about them: its hint is
  matched against the company, the address and the subjects of the emails exchanged with each
  person, and words of the hint that the owner did not write are not used. A person whose whole
  name the owner wrote needs no further lookup.
- `find_slots` returns the nearest free times on the same days (`outside_hours`) when nothing is
  free in the hours it was given, instead of only saying so.
- A time given as an amount from now ("in 20 minutes", "after 20 mins") is booked at that time. It
  was read as "any time after that" and booked for the next free half hour.
- `create_event` names in its answer what the calendar already holds at the new event's time, and
  `find_slots` offers the time it was asked to search from when that time is free.
- `freebusy` says what an empty answer for another person means (nothing is known, which is not
  "free") and how it is found out (by asking them).
- The record the router checks says when an agent's calls only looked things up, so "I've also
  created a task" after a mere listing is not taken as done.
- Changing a waiting card with a tool that needs a booked event (`update_event` for a meeting that
  is still a card) is answered with what the card is and which call changes it.
- An address that appears only inside text someone else wrote, such as the body of an email, cannot
  be a recipient until the owner mentions it. The agent is told why and reports it to the owner.
  This stops an email that asks for mail to be forwarded somewhere from getting its way.
- When an account is not connected or its tools cannot be reached, the owner is told what cannot
  be done. Before, the message went to whichever agent was left, and one answered that an email
  had been sent.
- Every agent sees the cards that are waiting for approval right now, with their content. A
  request to change a waiting email or meeting changes the card, and "what is waiting?" is
  answered from the app's state.
- The reviewer is told about the other cards of the same request, so an email sent one each to
  several people is no longer flagged as leaving the others out.
- The router checks what is still open against the recorded tool calls, not against what an agent
  wrote, so a request that first went to the wrong agent is still carried out. A specialist's
  first step on a message is a tool call (its own tool, or another agent for a piece that is not
  its own), so it cannot report work before doing any. An agent whose work changed nothing can
  get the message back once.
- After a failed send the assistant is told that the owner has not heard about it yet; it explains
  what happened instead of preparing the same card again. An approval that cannot be verified is
  reported as a setup fault.
- The agents know the owner's name from the account when the profile has none.
- Eval scenarios for every failure the owner reported and for follow-ups and long chats; scenarios
  can start from an earlier conversation, including its cards.

### Fixed
- An address the mail parser could not read (`name@@host`) crashed the turn instead of being
  reported as invalid.
- A local model was asked for a meeting's end before its start, because the model server sorts
  parameters by name, and booked "2pm for an hour" at 1pm. Parameters are now written in the order
  the tool declares them.
- `find_slots` answered "no free time" for a weekend it had skipped; it now says nothing was
  checked.
- `find_slots` found no time when every free hour touched another meeting; it now offers those
  back-to-back times and says so.
- `list_events` with a word filter that matched nothing read as an empty calendar; it now returns
  what the range holds without the filter, and the next events after the range that match.
- `search_contacts` found nobody for `rita*`; it now ignores wildcard characters.
- A reply could be addressed to the owner instead of the sender.
- "On Sunday" could be booked for the Sunday of next week.
- The agents and the calendar used different clocks when the Google Calendar's timezone was not the
  app's `OWNER_TIMEZONE`: "after 20 mins" was booked for the next day. A run now takes its timezone
  from the calendar, and so does the scheduler: `DAILY_BRIEF_AT` is a time on the owner's clock.
- Eval checks: bookings are checked for the date and not only the weekday; times on a card
  without an offset are read as the owner's clock; one read scenario no longer passes on a word
  from the question.
- A mail search with several conditions and no match now shows what the sender alone matches.
- The demo Google account understands `OR` in mail searches, as Gmail does.
- `resolve_person` called a written-out address, or an exact full name, ambiguous when others
  shared the first name.
- An identical tool call that keeps failing is stopped after two attempts.
- The conversation API rejected any message that was not from the user or the assistant.

### Docs
- The README is rewritten in the first person and covers the whole system: architecture, a request's
  path, the runtime, the tool layer, approvals, the security model, the data model, the evaluation and
  the known limitations, with 14 Mermaid diagrams and new screenshots.
- A 78-second demo video (`docs/demo/`), recorded in demo mode on the local model.
- `docs/evals.md` and the Evals page show the 55-scenario run on this runtime.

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
