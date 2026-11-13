# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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
