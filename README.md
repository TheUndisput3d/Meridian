# Meridian

**A self-hosted, multi-agent personal assistant that actually does things.**
Tell it *"email Dana I'm running 10 minutes late"* or *"book 30 minutes with Sam next week"*, and a team of
specialist agents resolves the person, drafts the email or finds a free slot, and sends or books it from
your own Gmail and Google Calendar after you approve it with one click.

It runs at full strength on Claude or OpenAI models, or entirely on open-source models (local via Ollama,
or hosted) when you'd rather not pay, with an accuracy trade-off measured by its own eval harness.

> **Status: early development (milestone M0 of 8).** The foundation is in place: the containerised stack,
> owner authentication and the redesigned app shell. The agent, MCP tool servers and Google integration
> are being built milestone by milestone; see the [roadmap](#roadmap). This README only claims what
> currently runs.

## What works today

- `make up` builds and starts the full stack (Postgres + pgvector, migrations, FastAPI, Caddy-served SPA)
  with healthchecks, on a 6 GB laptop.
- First-run owner account, argon2id password login, httpOnly session cookies, session-bound CSRF tokens,
  login rate limiting and RFC 9457 error responses.
- The new UI foundation: a dark-first design system with a full light theme, an app shell with the
  planned navigation, and the sign-in and setup screens.
- CI: lint, type-check, unit and integration tests (real Postgres via testcontainers), and image builds.

## Quick start

Requirements: Docker with Compose v2, `make`, Python 3 (only to generate secrets).

```bash
make up        # writes .env with generated secrets on first run, then builds and starts everything
open http://localhost:8080
```

The first visit asks you to create the owner account. `make down` stops the stack (data is kept).

## Architecture

```
Browser ──▶ Caddy (SPA + /api proxy, security headers)
               │
               ▼
          FastAPI (auth, chat, approvals, OAuth)  ──▶  Postgres 17 + pgvector
               │                                       (app data, jobs, events, checkpoints)
               ▼
      Agent worker (LangGraph orchestrator + specialist agents)
               │  MCP (Streamable HTTP)
               ▼
      MCP servers: Gmail · Calendar · Contacts · Tasks · Knowledge · Memory · Search
      + official fetch/time servers + bring-your-own MCP servers
```

Every tool the agents use is an MCP server. Outward-facing tools (send email, create events) refuse to run
without a short-lived approval token that the API mints only when you confirm the exact payload. See
[ADR-001](docs/adr/001-architecture.md) for the reasoning behind the main choices.

## Model modes (planned)

| Mode | Orchestrator | Specialists | For |
|---|---|---|---|
| Claude Max / Balanced / Economy | Opus 5.5 / Sonnet 5.5 / Haiku 5.5 | Sonnet / Haiku / Haiku | best quality |
| OpenAI Max / Balanced / Economy | gpt-6.2-astra / gpt-6.2-sol / gpt-6-luna | sol / luna / luna | OpenAI credits |
| Hybrid | paid model | local model reads, paid model drafts | private reading, lower cost |
| Open (hosted) | open-weight models on any OpenAI-compatible host | same | open models, no GPU |
| Open (local) | Qwen3 4B via Ollama | same, with a scaffolded strategy | free and fully private |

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
| M1 | Agent core: LLM gateway with modes (Anthropic, OpenAI, OpenAI-compatible, Ollama), budgets, durable runs with streaming, orchestrator + specialists, chat UI |
| M2 | MCP host + Gmail/Calendar/Contacts/Tasks MCP servers, Google OAuth with an encrypted token vault, FakeGoogle demo backend |
| M3 | Confirm cards, signed approval tokens, idempotent executor and reconciler, audit log and undo |
| M4 | Slot finding, propose-times-by-email workflow, follow-up watcher, daily brief |
| M5 | Memory, document knowledge base with cited answers, web research |
| M6 | Reviewer agent, all model modes, bring-your-own MCP servers |
| M7 | Agent eval harness comparing every mode on a simulated Google account |
| M8 | Polish, end-to-end tests, demo mode, docs |

## License

[MIT](LICENSE)
