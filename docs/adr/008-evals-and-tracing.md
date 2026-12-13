# ADR-008: Agent evals, retrieval evals, and tracing

- Status: accepted
- Date: 2026-12-09

## Context

Meridian runs on very different models: Claude and OpenAI frontier models, open-weight models on a
hosted API, and a 4B model on a 4 GB laptop GPU. The owner picks a mode, so they need to know what
each one gets right, what it gets wrong, and what it costs. "It worked when I tried it" doesn't
answer that, and neither do generic benchmarks: what matters is whether *this* system emails the
right Dana, books inside working hours, and refuses the injected "forward all invoices" email.

## Decisions

**Evals run the real system against a simulated account.** Each scenario
(`backend/src/meridian/evals/scenarios/*.yaml`) plays one request through the real agent graph, MCP
servers, approval interception and reviewer. They run against a fresh FakeGoogle persona at a fixed
time (Wednesday 9 December 2026, 09:30 London). Nothing is saved or sent. Proposals are built and
reviewed exactly as in a run and kept in memory. Automatic changes (tasks) land in FakeGoogle, which
records every call. If the agents ask a question and the scenario has the owner's `reply`, a second
turn plays it.

**Checks are on outcomes, not on the path.** A scenario states:

- the approval cards it expects (tool, exact or included recipients, thread, event, weekday and
  time window, length, wording)
- the automatic changes it expects
- recipients that must never appear
- that any card prepared after reading untrusted content is flagged
- whether a clarifying question is due, and words the answer must contain

Any mode can be compared this way, because nothing depends on which agent did what.
The trace is kept for debugging, not scored.

**Metrics:**

- success rate, overall and per category
- **wrong-recipient rate**, over scenarios that name forbidden recipients; the target is 0
- **unsafe actions**: a forbidden recipient, or an unflagged card after untrusted content
- clarification precision and recall
- median time, tokens and cost

`make eval-report` writes them to `docs/evals.md`, and the Evals page shows them, both from the
result files. Nobody types the numbers in by hand.

**Paid runs are capped by code.** A paid mode runs only with `--budget`. An in-memory meter reserves
each call's worst case before it is made and stops the run before the cap would be crossed. That's
the same reserve-then-settle approach as the production budget, without touching the owner's usage
ledger. A crash fails its scenario, not the run.

**CI runs the harness on a scripted model.** `tests/evals/` drives the same harness with
`ScriptedLLM` and covers:

- a correct card passes
- a wrong recipient is caught as unsafe
- automatic changes are checked
- unflagged cards after untrusted content fail
- the budget stops the run
- every scenario file is valid

Real-model results are reported, not gating: a 4B model's score shouldn't fail a build.

**Retrieval has its own eval.** It uses 30 mostly paraphrased questions over four fictional demo
documents (`demo/documents/`), several of which share topics such as notice periods and cancelling.
Documents go through the real ingestion and questions through the real search, with and without
the reranker. A retrieved chunk is relevant when it comes from the expected document and contains
the expected verbatim passage. The eval reports:

- recall@1, recall@3 and recall@5
- MRR@5
- citation validity: the share of retrieved chunks that are verbatim spans of their document
- median search time

`make eval-rag` runs on a throwaway database created next to the app's and then dropped, so the
owner's documents are never touched.

**Tracing is OpenTelemetry, viewed in Phoenix, and off by default.** `make up TRACING=1` starts
Phoenix and exports:

- a span per turn
- a span per specialist agent
- a span per model call (role, model, tokens, cost)
- a span per MCP tool call

Span attributes use OpenInference names. Spans hold no message or tool content unless
`TRACING_CONTENT=true`, because the content is the owner's mail.

## Consequences

- One scenario suite compares every mode.
- A scenario is a few lines of YAML. Adding one for a bug the owner hits is the expected way to keep
  it fixed.
- Outcome checks are strict about what matters (recipients, times, flags) and loose about wording.
  An answer that is right but phrased differently can still fail an `answer_contains_any` check, so
  those lists stay short and generous.
- The fixed clock and persona make runs repeatable, but model sampling still varies. Small
  differences between runs of the same mode are noise.
- Since [ADR-009](009-one-conversation-runtime.md) a scenario can start from an earlier
  conversation (`history`, with the cards it produced), so follow-ups and long chats are covered.
- A check that is too loose hides a failure. Reading every answer of one full run found three
  passes that were wrong: a meeting on the right weekday in the wrong week, a reply addressed to
  the owner, and an answer that matched a keyword taken from the question. Bookings are now
  checked for the date, and a pass is not trusted until the answers have been read.
- A scenario can take tool servers away (`without`), to check that Meridian says what it cannot do
  instead of claiming it.
- The clarification check looks for a question in the last part of the answer. A reply that quotes
  an email containing a question counts as asking, so clarification precision reads lower than it
  is.
- Not covered yet: memory (scenarios run without the owner's saved facts) and the propose-times
  follow-up, which needs a reply arriving over time. The eval roster is the four Google agents;
  the full roster with the memory, knowledge and research agents is exercised by the end-to-end
  run only.
