# ADR-002: Agent runtime

- Status: accepted; decisions 1 and 5 superseded by [ADR-009](009-one-conversation-runtime.md)
- Date: 2026-11-13
- Milestone: M1

## Context

Meridian has to run the same product on very different models: frontier models (Claude, OpenAI) that
reliably plan, call tools in parallel and recover from errors, and small local models (Qwen3 1.7B–4B on
a laptop CPU or 4 GB GPU) that cannot. Runs take seconds to minutes, must stream progress to the browser,
must survive a worker restart, and must never overspend.

## Decisions

### 1. One supervisor graph, two strategies

Both strategies are LangGraph graphs with the same specialists, tools, events and limits
(`backend/src/meridian/agents/graph.py`). A mode picks the strategy from the orchestrator model's
`tool_calling` capability in `config/models.yaml`.

- **Agentic.** The orchestrator sees one strict tool per specialist (`delegate_to_calendar(goal)`, …).
  Its tool calls fan out with `Send`, so independent specialists run concurrently; their reports return
  as tool results and the orchestrator loops until it answers. Specialists are themselves tool-use loops
  over their own MCP tools.
- **Scaffolded.** The orchestrator emits a JSON plan constrained by schema to the available agents (one
  repair retry), specialists run in parallel, and a composer writes the reply. Small models only make
  bounded, schema-constrained decisions.

Delegation-as-tools was chosen over a free-form router node because the delegation arguments (a
self-contained goal) are validated by the provider's strict tool schema, and the same transcript replays
on every provider.

### 2. Limits are code, not prompts

Orchestrator turns, delegations per turn, specialist steps, tool-result size and the run deadline live in
`agents/limits.py` (looser for local models, which are slower). Spending caps are enforced by a
reserve → settle ledger under a Postgres advisory lock before every paid call (`llm/budget.py`).

### 3. Postgres is the event log and the queue

Runs are durable job rows (`FOR UPDATE SKIP LOCKED`, leases, heartbeats). Every event a run emits is a
row in `run_events` and a `NOTIFY`; the SSE endpoint replays from any sequence number, so reloading the
page or reconnecting mid-run shows the full picture. No Redis or Celery: it fits a 6 GB host.

### 4. No LangGraph checkpointing yet; runs retry from scratch

A run that crashes is retried once from the start (the job's `max_attempts=2`), and the UI resets when it
sees the second `run.started`. In M1 every tool is read-only, so a rerun is safe and cheap enough.

From M3, outward actions are durable **proposal rows** with exact-payload hashes, executed only by a
separate executor after the owner confirms. A rerun therefore cannot send anything twice: at worst it
proposes again. That makes per-node checkpointing an optimisation (resume instead of rerun) rather than a
correctness requirement. It will be revisited with the long-running follow-up workflows in M4, where
`AsyncPostgresSaver` is the expected choice.

### 5. History crosses modes as plain text

Provider-native content (Anthropic thinking blocks, OpenAI encrypted reasoning) is replayed verbatim
within a run, but a conversation's earlier turns are sent as plain text. That lets the owner switch a
conversation from Open (local) to Claude Balanced and back without invalid-history errors.

## Consequences

- Adding a specialist is a prompt, an `AgentSpec` and an MCP server assignment; both strategies pick it
  up.
- A crashed run repeats its model calls (and their cost, capped by the ledger) until checkpointing lands.
- The UI shows exactly what the graph did, from persisted events, in every mode.
