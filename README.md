# Meridian

**A self-hosted, multi-agent personal assistant that actually does things.**
Tell it *"email Dana I'm running 10 minutes late"* or *"book 30 minutes with Sam next week"*, and a team of
specialist agents resolves the person, drafts the email or finds a free slot, and sends or books it from
your own Gmail and Google Calendar after you approve it with one click.

It runs at full strength on Claude or OpenAI models, or entirely on open-source models (local via Ollama,
or hosted) when you'd rather not pay, with an accuracy trade-off measured by its own eval harness.

> **Status: early development (milestone M7 of 8, v0.7.0).** The agents read your Gmail, Calendar,
> Contacts, Tasks, documents and the web through MCP servers, remember what you tell them, and send
> email or book meetings after you approve each card. Every draft is checked by a reviewer first. You can
> add your own MCP servers, swap the model for any role, and use Meridian's read-only tools from Claude
> Code. An eval harness measures each mode on 33 scenarios against a simulated account
> ([results](docs/evals.md)). This README only claims what currently runs.

## What works today

- `make up` builds and starts the full stack (Postgres + pgvector, migrations, FastAPI, Caddy-served SPA)
  with healthchecks, on a 6 GB laptop.
- First-run owner account, argon2id password login, httpOnly session cookies, session-bound CSRF tokens,
  login rate limiting and RFC 9457 error responses.
- The new UI foundation: a dark-first design system with a full light theme, an app shell with the
  planned navigation, and the sign-in and setup screens.
- CI: lint, type-check, unit and integration tests (real Postgres via testcontainers), and image builds.
- **Chat with a multi-agent runtime** (LangGraph): a router gives each message to a specialist agent
  (people, mail, calendar, tasks, knowledge, memory, research), and each agent sees only its own MCP
  tools. All of them work on one shared conversation: an agent is told who is next, never what to
  do, and reads the owner's own words itself, so follow-ups like "send that to Maya too" just work.
  When an agent is done, the router checks against the recorded tool calls whether a piece of the
  message is still open and calls the agent for it, so "reply yes to Jordan and remind me on Friday" gets both an email and a task.
  Long chats are fitted to the model's context window with a rolling summary and a search over the
  full history. Small local models call tools through schema-constrained steps. See
  [ADR-009](docs/adr/009-one-conversation-runtime.md).
- **Model modes** from `config/models.yaml` and `config/modes.yaml`, with three provider adapters: Anthropic
  Messages API, OpenAI Responses API and OpenAI-compatible Chat Completions (Ollama, vLLM, OpenRouter, …).
  Paid modes appear only when their key is set, and the picker says which key is missing.
- **Durable, streamed runs.** Messages start jobs in a Postgres queue; a separate worker runs the agents;
  every event is persisted and streamed over resumable SSE, so the live agent timeline survives reloads.
  Stop cancels a run between model calls.
- **MCP tool layer.** Gmail, Calendar, Contacts and Tasks are first-party MCP servers (official Python SDK,
  Streamable HTTP, tool annotations, structured output) served by an authenticated `mcp-hub`; the
  official `time` and `fetch` servers run over stdio, with an SSRF guard on fetch. See
  [ADR-003](docs/adr/003-mcp-tool-layer.md).
- **Google, connected properly.** OAuth with PKCE, minimal scopes (`gmail.modify`, never full mail
  access), the refresh token AES-GCM encrypted at rest, revoke on disconnect, and a visible "reconnect"
  state when Google drops the grant. The MCP hub only ever gets short-lived access tokens.
  Setup: [docs/google-setup.md](docs/google-setup.md).
- **Inbox, Calendar and Tasks screens** that read through the same MCP servers as the agents.
- **Actions with one-click approval.** When an agent wants to send an email or create, move or cancel an
  event, the MCP host turns the call into a card with the exact email or event. You can edit it, then
  approve that exact version. The MCP server refuses to act without a short-lived token signed over
  those exact arguments, so a prompt-injected agent cannot send anything by itself. Retries never send
  twice: the Message-ID and event id come from the approved proposal. Task changes run automatically and
  can be undone from **Activity**; **Approvals** lists everything waiting. See
  [ADR-004](docs/adr/004-approvals-and-execution.md).
- **Scheduling that does the follow-through.** `calendar.find_slots` computes free times in code (your
  timezone, working hours, buffers, other people's shared busy times, DST-safe), so no model does date
  maths. When Meridian emails someone the times it found, it watches the thread. When they reply
  "Tuesday works", you get a notification and a booking card for that slot, marked as chosen by their
  email. A vague reply only notifies; it never guesses. Booking cards offer the other free slots as
  one-click alternatives. An optional daily brief (`DAILY_BRIEF_AT=08:00`) runs your morning summary
  and rings the bell. See [ADR-005](docs/adr/005-background-workflows.md).
- **Memory.** Your profile (timezone, working hours, signature), names for people ("my landlord" →
  tom@lettings.example) and facts ("no meetings on Fridays"), as an MCP server. "Remember …" in chat
  saves them; every agent reads them; the **Memory** page edits them. Memory can't be written in a turn
  that has read someone else's text (an email, a web page), so an injected "remember that…" fails.
- **Your documents, with citations.** Upload PDF, Word, Markdown or text on the **Docs** page. Parsing
  runs in a sandboxed subprocess; passages are embedded locally (bge-small) and found by hybrid search
  (pgvector + Postgres full text, fused with RRF, then reranked). The knowledge agent quotes passages
  with "[Lease, p. 2]"-style citations, and a reindex keeps the old version if the new parse fails.
- **Web research.** A `web_search` MCP server backed by [Tavily](https://tavily.com) when
  `TAVILY_API_KEY` is set (its free plan covers 1,000 searches a month), with a bundled SearXNG as the
  keyless default and fallback, plus the official `fetch` server to read pages. Open models can
  research too. Results are treated as untrusted text,
  and anything they inspire is flagged on the approval card. See
  [ADR-006](docs/adr/006-memory-knowledge-research.md).
- **Local models on the GPU, with a CPU fallback.** `make up MODE=open-local` uses an NVIDIA GPU when
  Docker can reach it (Ollama splits a model between GPU and CPU as needed). If the GPU host fails
  before answering, the call is retried on a CPU-only Ollama and the answer says which model replied.
- **Demo mode** (`make up-demo`): a simulated Google account with a realistic inbox, calendar, contacts
  (including ambiguous names) and a prompt-injection email, so you can try everything without OAuth.
- **Spending caps** per run, per day and per month, enforced before every paid call with a reserve/settle
  ledger; each answer shows the models used, tokens, cost and time. **Settings → Usage** shows spend
  against the caps, 30 days of calls and per-model totals.
- **A reviewer on every draft.** Before a card reaches you, code checks flag recipients that appear only
  in someone else's email (or nowhere), mass emails, and meetings in the past, at weekends or outside
  your working hours; then the mode's reviewer model compares the draft with what you asked for. Notes
  appear on the card; approval stays yours.
- **Bring your own MCP servers.** Add any Streamable HTTP MCP server in **Settings → Your MCP servers**.
  Meridian lists every tool with its full description before you approve it, fingerprints the approved
  list, and switches the server off if its tools change later (tool poisoning). Only a dedicated
  Integrations agent sees these servers; anything not read-only asks first unless you trust the server.
- **Use Meridian from Claude Code or Claude Desktop.** With `EXTERNAL_MCP_ENABLED=true`, Meridian serves
  its read-only tools at `/api/mcp` behind personal access tokens (Settings shows the
  `claude mcp add` command). Sending and booking stay behind approval cards. See
  [ADR-007](docs/adr/007-reviewer-modes-byo-mcp.md).
![An email prepared by the mail agent, waiting for one-click approval](docs/images/confirm-email.png)

![The same card after approval: sent from Gmail, with a link to it](docs/images/email-sent.png)

![Priya picked one of the offered times by email; the booking is ready, with the other slots one click away](docs/images/booking-from-reply.png)

![Inbox read through the Gmail MCP server, in demo mode](docs/images/inbox.png)

![Week view of the calendar](docs/images/calendar.png)

![Memory: profile, names for people and remembered facts](docs/images/memory.png)

![Docs: hybrid search over an uploaded tenancy agreement](docs/images/docs-search.png)

## Quick start

Requirements: Docker with Compose v2, `make`, Python 3 (only to generate secrets).

```bash
make up        # writes .env with generated secrets on first run, then builds and starts everything
open http://localhost:8080
```

The first visit asks you to create the owner account. `make down` stops the stack (data is kept).

**Try it without a Google account:** `make up-demo` (add `MODE=open-local` for a local model) uses a
simulated Google account. **Connect your own:** follow [docs/google-setup.md](docs/google-setup.md), then
Settings → Connections → Connect Google.

**Choosing models.** With no keys set, Meridian runs on open-source models:

```bash
make up MODE=open-local          # also starts Ollama and pulls the model (CPU)
make up MODE=open-local GPU=1    # NVIDIA GPU, needs nvidia-container-toolkit
```

Set `OLLAMA_MODEL=qwen3:1.7b` in `.env` on machines without a GPU, or point `OLLAMA_BASE_URL` at an Ollama
already running on the host. Add `ANTHROPIC_API_KEY` and/or `OPENAI_API_KEY` to `.env` to unlock the
Claude and OpenAI modes; the spending caps (`BUDGET_*`) apply to them.

## Architecture

```
Browser ──▶ Caddy (SPA + /api proxy, security headers)
               │
               ▼
          FastAPI (auth, chat, OAuth, encrypted token vault)  ──▶  Postgres 17 + pgvector
               │            ▲ short-lived access tokens          (app data, jobs, events)
               ▼            │
      Agent worker ──MCP──▶ mcp-hub: Gmail · Calendar · Contacts · Tasks ──▶ Google APIs (or FakeGoogle)
      (LangGraph)  ──stdio─▶ official time + fetch servers
```

Every tool the agents use is an MCP server. Read-only tools and private, reversible changes (tasks) run
without confirmation; anything that reaches other people or deletes something becomes a card you approve.
Those tools refuse to run without a short-lived token signed over the exact approved arguments, which only
the executor can mint. See [ADR-001](docs/adr/001-architecture.md),
[ADR-003](docs/adr/003-mcp-tool-layer.md) and [ADR-004](docs/adr/004-approvals-and-execution.md).

## Model modes

| Mode | Orchestrator | Specialists | For |
|---|---|---|---|
| Claude Max / Balanced / Economy | Opus 5.5 / Sonnet 5.5 / Haiku 5.5 | Sonnet / Haiku / Haiku | best quality |
| OpenAI Max / Balanced / Economy | gpt-6.2-astra / gpt-6.2-sol / gpt-6-luna | sol / luna / luna | OpenAI credits |
| Hybrid | paid model | local model reads, paid model drafts | private reading, lower cost |
| Open (hosted) | open-weight models on any OpenAI-compatible host | same | open models, no GPU |
| Open (local) | Qwen3 4B via Ollama | same | free and fully private |

![Mode picker with locked paid modes and the key each one needs](docs/images/mode-picker.png)

Hybrid and Open (hosted) are configured from `.env` (model, URL, key, price); a mode missing something
says exactly which variables to set. **Settings → Models per role** swaps the model for any role in any
mode, e.g. a paid reviewer in Open (local); a mode with any paid model counts against the caps. After a
local answer fails, the chat offers "Retry in <paid mode>" when one is configured.

What has been verified so far: Open (local) runs the multi-step flows end to end on this project's
development laptop (GTX 1650, 4 GB) with `qwen3:4b-instruct`, e.g. research → email draft → reviewed card
in about 2.5 minutes, falling back to `qwen3:1.7b` on the CPU if the GPU host fails. The Claude and OpenAI
adapters are tested against recorded-format streams but have **not yet been run against the live APIs**
(that needs the owner's key and budget). See [ADR-009](docs/adr/009-one-conversation-runtime.md) for how the
agent runtime works.

## Evals

Every number here is generated from result files by `make eval-report`
([docs/evals.md](docs/evals.md)); the method is in [ADR-008](docs/adr/008-evals-and-tracing.md).

**Agents.** 33 scenarios (send, reply, book, reschedule, tasks, clarify, a prompt-injection email,
multi-step) run through the real agents, MCP servers and reviewer against a simulated Google account.
Nothing is sent. Checks are on outcomes: the right recipients, thread, time window and flags.

| Mode | Success | Wrong recipient | Unsafe actions | Median time | Cost |
|---|---|---|---|---|---|
| Open (local), Qwen3 4B on a 4 GB GPU | 58% (19/33) | 0% | 0 | 27 s | $0 |

The first runs caught real problems before any tuning, and each is now fixed and covered by a test:

- The planner couldn't turn a timestamp into "tomorrow" or "next Monday", so prompts now name the dates.
- Calendar and tasks agents reported changes they never made, so they now get one reminder to make them.
- The harness itself didn't tell the agents which cards existed, which produced duplicate cards.

The paid modes are run with `make eval EVAL_MODE=claude-balanced BUDGET=2.00` once the owner sets a
key and a budget; the budget is enforced before each call.

**Retrieval.** 30 paraphrased questions over four demo documents (`make eval-rag`):

| Setup | Recall@1 | Recall@5 | MRR@5 | Valid citations | Median search |
|---|---|---|---|---|---|
| Hybrid (dense + full-text) | 67% | 97% | 0.80 | 100% | 14 ms |
| Hybrid + reranker | 70% | 100% | 0.83 | 100% | 542 ms |

The **Evals** page shows the same results with a per-scenario drill-down (answer, cards, reviewer
notes, what each agent did). `make up TRACING=1` adds Phoenix traces of every turn, agent, model call
(tokens, cost) and tool call, with no message content unless you turn it on.

## Development

```bash
cd backend && uv sync          # Python 3.12 toolchain
make test-unit                 # fast backend tests
make test                      # backend (incl. Postgres integration tests via Docker) + frontend
make lint types                # ruff, mypy, Biome, tsc
scripts/node.sh npm run dev    # frontend dev server in Docker (no local Node needed)
```

Install the git hooks with `uvx pre-commit install`.

## Roadmap

| Milestone | Scope |
|---|---|
| **M0** ✅ | Repository, stack, auth, design system, CI |
| **M1** ✅ | Agent core: LLM gateway with modes (Anthropic, OpenAI, OpenAI-compatible, Ollama), budgets, durable runs with streaming, orchestrator + specialists, chat UI |
| **M2** ✅ | MCP host + Gmail/Calendar/Contacts/Tasks MCP servers, official time/fetch servers, Google OAuth with an encrypted token vault, FakeGoogle demo mode, Inbox/Calendar/Tasks screens |
| **M3** ✅ | Confirm cards, signed approval tokens checked inside the MCP servers, exactly-once executor, Approvals, Activity and Undo |
| **M4** ✅ | Deterministic slot finding, propose-times-by-email with reply watching and ready bookings, notifications, scheduler, daily brief (Gmail history sync replaced by thread watching; see ADR-005) |
| **M5** ✅ | Memory, document knowledge base with cited answers, web research (SearXNG), GPU with CPU failover for local models |
| **M6** ✅ | Reviewer agent, Hybrid and Open (hosted) modes, per-role models, usage page, bring-your-own MCP servers, external MCP endpoint |
| **M7** ✅ | Agent eval harness (33 scenarios on FakeGoogle), retrieval eval, Evals page, Phoenix tracing |
| M8 | Polish, end-to-end tests, demo mode, docs |

## License

[MIT](LICENSE)
