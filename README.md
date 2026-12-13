# Meridian

**A self-hosted, multi-agent personal assistant that does the work, and asks before anything leaves my account.**

I tell it *"book 30 minutes with Sam next week, in the afternoon"* or *"reply yes to Jordan and remind me
on Friday to book the train"*. A team of specialist agents looks the people up, reads my Gmail and
Calendar, writes the email or finds a free slot, and puts the exact action on a card. I approve the card
with one click and it is sent from my own Gmail or booked in my own Google Calendar.

It runs on Claude or OpenAI models, or entirely on an open-source model on my own laptop (Qwen3 4B on a
4 GB GPU) when I don't want to pay or share anything. I built an eval harness to measure what each mode
gets right.

[![Demo: three requests handled by the agents on a local model, then a tour of the app](docs/demo/meridian-demo.gif)](docs/demo/meridian-demo.mp4)

**Demo, 78 seconds, no sound** ([full-resolution video](docs/demo/meridian-demo.mp4)). I recorded it live in demo mode
on the local Qwen3 4B model and did not edit what the model produced. The waits for the model (two to three and a
half minutes each on my laptop) are sped up about 30 times, and the speed is shown on screen while that happens.
It shows an email sent after approval, a meeting booked from a name and "next week, in the afternoon", one
message handled by two agents, then Approvals, Calendar, Activity, document search, Evals and the mode picker.

> **Status.** `main` is tagged `v0.7.0` (milestones M0 to M7). This README describes the
> `feat/agent-runtime` branch, which replaces the agent pipeline with the conversation runtime described
> below and will become `v0.8.0`. It only claims what runs today, and the
> [known limitations](#known-limitations) section says what does not work well yet.

---

## Contents

- [Why I built it](#why-i-built-it)
- [What it does](#what-it-does)
- [A tour in screenshots](#a-tour-in-screenshots) (the demo video is at the top)
- [Architecture](#architecture)
- [How a request flows](#how-a-request-flows)
- [The agent runtime](#the-agent-runtime)
- [The tool layer: everything is an MCP server](#the-tool-layer-everything-is-an-mcp-server)
- [Actions and approvals](#actions-and-approvals)
- [Scheduling and follow-through](#scheduling-and-follow-through)
- [Memory, documents and web research](#memory-documents-and-web-research)
- [Models, modes and budgets](#models-modes-and-budgets)
- [Durable runs and live streaming](#durable-runs-and-live-streaming)
- [Extending it: your MCP servers, and Meridian as an MCP server](#extending-it-your-mcp-servers-and-meridian-as-an-mcp-server)
- [Security model](#security-model)
- [Data model](#data-model)
- [HTTP API](#http-api)
- [Evaluation](#evaluation)
- [Running it](#running-it)
- [Configuration reference](#configuration-reference)
- [Development, tests and CI](#development-tests-and-ci)
- [Repository layout](#repository-layout)
- [Design decisions](#design-decisions)
- [Known limitations](#known-limitations)
- [Roadmap](#roadmap)

---

## Why I built it

Most "AI assistant" demos stop at a chat box that describes what it would do. I wanted one that acts on
my real Gmail and Calendar, and that I could trust to do so. That gave me four constraints, and most of
the engineering in this repository comes from them:

1. **It acts, but never on its own authority.** Agents read text that other people wrote (emails,
   invitations, web pages), so their tool calls cannot be trusted. Every outward action is a card I
   approve, and the approval is enforced cryptographically inside the tool server, not in a prompt.
2. **It has to work on a small local model.** My development machine has 6.7 GB of RAM and a GTX 1650
   with 4 GB. If the harness only works with a frontier model, the harness is not doing its job.
3. **It runs on one laptop.** One Postgres, one API process, one worker. No Redis, no Celery, no vector
   database, no message broker.
4. **Claims are measured.** A scenario suite runs the real agents, tool servers and reviewer against a
   simulated Google account and checks outcomes: the right recipient, the right time, the right flags.

## What it does

| Area | What works today |
|---|---|
| **Chat with a team of agents** | A router gives each message to a specialist (mail, calendar, tasks, people, knowledge, memory, research, integrations). Every agent reads the same stored conversation, so follow-ups such as "send that to Maya too" or "make it 4pm" work without special handling. |
| **Email** | Search and read Gmail, write new emails and replies in my voice. A reply's recipients are read from the thread, not chosen by the model. |
| **Calendar** | Read events, find free time across my calendar and other people's shared busy times, create, move and cancel events with a Meet link. Slot finding is deterministic code. |
| **Tasks** | List, create, complete and delete Google Tasks. Creating and completing run at once and can be undone. |
| **One-click approval** | Sending, booking, moving and cancelling become cards with the exact content. I can edit a card, ask the agent to change it, approve it or dismiss it. |
| **Follow-through** | When Meridian emails someone the times it found, it watches the thread. When they answer "the first option works", I get a notification and a ready booking card. |
| **Memory** | My profile, names for people ("my landlord") and facts ("no meetings on Friday afternoons"), read by every agent and editable on a page. |
| **Documents** | Upload PDF, Word, Markdown or text. Hybrid search (vectors + full text + reranker) with citations that come from the data. |
| **Web research** | A search MCP server backed by a bundled SearXNG (no key) or Tavily, plus the official fetch server behind an SSRF guard. |
| **Model modes** | Claude, OpenAI, hybrid, open-weight hosted, or fully local. Per-role model overrides, spending caps enforced before each paid call, GPU-to-CPU failover for local models. |
| **A reviewer on every card** | Code checks plus a reviewer model compare each draft with what I asked for and put notes on the card. |
| **Bring your own MCP servers** | Add any Streamable HTTP MCP server. Its tools are reviewed, fingerprinted and switched off if they change. |
| **Use it from Claude Code** | Meridian serves its read-only tools as an MCP endpoint behind personal access tokens. |
| **Evals and tracing** | 55 agent scenarios and a retrieval eval, an Evals page with a per-scenario drill-down, and OpenTelemetry traces in Phoenix. |
| **Demo mode** | A simulated Google account with a realistic inbox, calendar, contacts with ambiguous names and a prompt-injection email, so everything can be tried without OAuth. |

## A tour in screenshots

Every screenshot below is from demo mode (a fictional account, "Alex Morgan") with the **local Qwen3 4B
model**. The answers and cards are what the model produced. I did not edit them, which is why some of
them show rough edges.

### Chat and cards

| | |
|---|---|
| ![New chat screen](docs/images/home.png) | ![An email card waiting for approval](docs/images/chat-email-card.png) |
| The start screen. The mode picker sits in the composer. | "Email Maya Chen that I'm running 10 minutes late": the mail agent looked Maya up and prepared the email. The footer shows the model, tokens, cost and time. |
| ![The same card after approval](docs/images/chat-email-sent.png) | ![A card in edit mode](docs/images/card-edit.png) |
| After **Send**: the executor sent it and the card links to the message in Gmail. | **Edit** turns a card into a form. Saving creates a new version with a new hash, so an approval of the old version can no longer be used. |

**Booking from a name.** The calendar agent found Sam in my contacts, computed free time in both calendars and
prepared the event. The other free times are one click away, and nothing is booked until I press Book.

![The calendar agent found a free slot with Sam and prepared the event](docs/images/chat-booking-card.png)

**Two kinds of work in one message.** The mail agent prepared the reply, then the router saw that the
reminder was still open and called the tasks agent, which created the task. The timeline shows each
agent, its tool calls and its time. The amber banner is there because the email was written after
reading someone else's text.

![Two agents worked on one message: a reply card and a task](docs/images/chat-multi-agent.png)

This screenshot also shows two of the rough edges I list under
[known limitations](#known-limitations): the mail agent mentioned the reminder in the email body, and
the reply talks about the task only (the email is the card under it). The card is editable for exactly
this reason.

The demo video shows a different run of the same request: there the router read "remind me on Friday" as a
calendar entry and called the calendar agent, so the second card is an event. Both are real runs.

**A booking prepared from someone's reply.** Meridian emailed Priya three times, she answered "the first
option works for me", and the booking card appeared with her words quoted and the other slots one click
away.

![A booking card prepared from Priya's reply](docs/images/booking-from-reply.png)

### Approvals and activity

| | |
|---|---|
| ![Approvals page](docs/images/approvals.png) | ![Activity page](docs/images/activity.png) |
| **Approvals**: everything waiting, across all conversations. | **Activity**: every change made in my account. Automatic changes (a created task) have **Undo**. |

### Workspace

| | |
|---|---|
| ![Inbox](docs/images/inbox.png) | ![Calendar](docs/images/calendar.png) |
| **Inbox**, read through the same Gmail MCP server the agents use. The second message is the demo's prompt-injection email. | **Calendar**, week view. |
| ![Tasks](docs/images/tasks.png) | ![Memory](docs/images/memory.png) |
| **Tasks**, including the reminder the tasks agent created above. | **Memory**: my profile and names for people. Remembered facts are further down the page. |

### Documents, evals and settings

| | |
|---|---|
| ![Docs search](docs/images/docs-search.png) | ![Evals page](docs/images/evals.png) |
| **Docs**: hybrid search over four uploaded contracts, with matched terms highlighted. | **Evals**: one row per mode, a category breakdown and every scenario. |
| ![Eval scenario drill-down](docs/images/evals-scenario.png) | ![Mode picker](docs/images/mode-picker.png) |
| A scenario opened: the answer, the card's exact arguments and what each agent called. | The **mode picker**. Paid modes are locked until their key is set, and each says which key is missing. |

![Settings: connections, models per role, usage and your MCP servers](docs/images/settings.png)

| | |
|---|---|
| ![Reviewing a third-party MCP server's tools](docs/images/byo-mcp-review.png) | ![Light theme](docs/images/light-theme.png) |
| Adding an MCP server: every tool's description and whether it will ask first, before I approve the list. | The light theme. |
| ![First-run setup](docs/images/setup.png) | ![Sign in](docs/images/login.png) |
| First run: create the single owner account. | Sign in. |

---

## Architecture

### System overview

```mermaid
flowchart LR
    owner(["My browser"])
    clients(["Claude Code or Claude Desktop"])

    subgraph host["Docker Compose on one machine"]
        web["web<br/>Caddy: SPA, /api proxy, security headers"]
        api["api<br/>FastAPI: auth, chat, approvals,<br/>OAuth, token vault, SSE"]
        worker["worker<br/>agent runtime, MCP host, executor,<br/>scheduler, document indexing"]
        hub["mcp-hub<br/>Gmail, Calendar, Contacts, Tasks<br/>and Web search MCP servers"]
        inproc["memory + knowledge MCP servers<br/>in-process, need the database"]
        stdio["time + fetch<br/>official MCP servers over stdio"]
        db[("Postgres 17 + pgvector<br/>data, job queue, event log,<br/>vectors, full text")]
        ollama["ollama, optional<br/>Qwen3 on the GPU, CPU failover"]
        searx["searxng<br/>keyless metasearch"]
        phoenix["phoenix, optional<br/>OpenTelemetry traces"]
    end

    google[("Google APIs<br/>or FakeGoogle in demo mode")]
    llm[("Anthropic, OpenAI,<br/>OpenAI-compatible hosts")]

    owner --> web --> api
    clients -- "read-only tools, personal token" --> api
    api <--> db
    worker <--> db
    worker -- "MCP over Streamable HTTP,<br/>service token" --> hub
    worker --- inproc
    worker --- stdio
    hub -- "asks for a short-lived<br/>access token" --> api
    hub --> google
    hub --> searx
    worker --> ollama
    worker --> llm
    worker -.-> phoenix
```

### Services

| Service | What it is | Why it is separate |
|---|---|---|
| `web` | Caddy serving the built React app and proxying `/api`. Sets the CSP and other security headers and blocks `/api/internal/*` from outside. | The only published port. |
| `api` | FastAPI. Auth, conversations, approvals, Google OAuth and the encrypted token vault, server-sent events, the pages' read endpoints. | Holds the secrets. Never runs agent code. |
| `worker` | Claims jobs from Postgres: agent runs, action execution, follow-up checks, the daily brief, document indexing. Hosts the MCP connections. | Runs can take minutes and must survive an API restart. |
| `mcp-hub` | The first-party Google and web search MCP servers in one process, each at `/mcp/<name>`. | Least privilege: it gets no database, no model keys, no app secret, only a service token and the approval-signing key. |
| `db` | Postgres 17 with pgvector. | The only stateful service. |
| `ollama`, `ollama-cpu` | Local models (profile `local-llm`), with a CPU-only twin as a failover when a GPU is used. | Optional. |
| `searxng` | Metasearch for the web search server, on the private network only. | Research without an API key. |
| `phoenix` | Trace viewer (profile `tracing`). | Optional. |

Memory limits are set per container so the whole stack fits a 6 GB machine: 384 MB for Postgres, 768 MB
for the API, 1.28 GB for the worker (it loads the embedding and reranking models), 256 MB for the hub.

### Technology

| Layer | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, Pydantic v2, async SQLAlchemy 2 on asyncpg, Alembic, structlog, managed with uv |
| Agents | LangGraph state graph, my own runtime on top (router, specialists, shared transcript, context windowing) |
| Models | Anthropic Messages API, OpenAI Responses API, OpenAI-compatible Chat Completions (Ollama, vLLM, OpenRouter and others) |
| Tools | Model Context Protocol, official Python SDK 2.x: Streamable HTTP, stdio and in-process transports |
| Storage | Postgres 17: pgvector (HNSW), generated `tsvector` columns, `FOR UPDATE SKIP LOCKED` queue, `LISTEN/NOTIFY` |
| Retrieval | fastembed on CPU: `BAAI/bge-small-en-v1.5` embeddings, `ms-marco-MiniLM-L-6-v2` cross-encoder |
| Frontend | React 19, TypeScript, Vite, TanStack Router and Query, Tailwind CSS 4, Radix UI |
| Security | argon2id passwords, httpOnly session cookies, session-bound CSRF tokens, AES-GCM for stored tokens, HMAC approval tokens |
| Observability | OpenTelemetry with OpenInference attribute names, viewed in Arize Phoenix |
| Tooling | ruff, mypy, pytest with testcontainers, Biome, tsc, Vitest, GitHub Actions, Docker Compose |

In numbers: about 16,900 lines of Python in `backend/src`, 9,500 lines of backend tests, 8,100 lines of
TypeScript, 14 migrations, 24 tables, 9 architecture decision records.

---

## How a request flows

### The user's path

```mermaid
flowchart TD
    A(["Open Meridian"]) --> B{"First visit?"}
    B -- "yes" --> C["Create the owner account"]
    B -- "no" --> D["Sign in"]
    C --> E{"Which Google account?"}
    E -- "demo mode" --> H["Chat"]
    E -- "my own" --> G["Settings: Connect Google<br/>OAuth with PKCE"]
    G --> H
    D --> H
    H --> I["Ask in plain words"]
    I --> J{"What comes back?"}
    J -- "an answer" --> H
    J -- "a question, e.g. which Sam?" --> K["Answer it"]
    K --> I
    J -- "a card" --> L{"Review the card"}
    L -- "Edit" --> L
    L -- "ask for a change in chat" --> I
    L -- "Dismiss" --> H
    L -- "Send or Book" --> M{"Did it go through?"}
    M -- "yes" --> N["Done: link to Gmail or Calendar,<br/>entry in Activity"]
    M -- "no" --> O["The assistant explains what happened<br/>in a turn of its own"]
    O --> H
```

### One chat turn, end to end

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant W as Web app
    participant A as API
    participant P as Postgres
    participant K as Worker
    participant M as Model
    participant H as MCP servers

    O->>W: types a message
    W->>A: POST /api/conversations/:id/messages
    A->>P: message, run and job in one transaction
    A-->>W: 202 with the run id
    W->>A: GET /api/runs/:id/events (SSE)
    K->>P: claim the job (SKIP LOCKED, 60 s lease, heartbeat)
    loop until the turn ends
        K->>M: request fitted to the model's context window
        M-->>K: one step, a tool call or the reply
        K->>H: tool call through the MCP host
        H-->>K: the result, or "a card was created"
        K->>P: transcript entry and run event, NOTIFY
        P-->>A: LISTEN wakes the stream
        A-->>W: agent.started, agent.tool, message.delta, proposal.created
    end
    K->>P: reply, usage and run.finished
    A-->>W: message.completed, run.finished
```

The steps that matter:

1. **The API only records.** Posting a message stores it and a job in one transaction and returns `202`.
   No model is called in the request.
2. **The worker runs the turn.** It opens the MCP connections for this run, asks the calendar server
   which timezone the owner's calendar is in, and starts the agent graph.
3. **Every event is a row.** `run.started`, `agent.started`, `agent.tool`, `message.delta`,
   `proposal.created`, `run.finished` and the rest are stored in `run_events` and announced with
   `NOTIFY`. The browser's event stream replays from any sequence number, so a reload in the middle of a
   run shows the whole picture.
4. **The transcript is the memory.** Each model step, tool call, tool result and card event is appended
   to `transcript_entries`. The next turn starts from what happened, not from a summary of it.

---

## The agent runtime

This is the part I rewrote after using v0.7.0 on my real account. The full story is in
[ADR-009](docs/adr/009-one-conversation-runtime.md); this section is the short version.

### What was wrong before

The first design was a relay of three model calls: a planner wrote a one-line goal, a specialist saw only
that line, and a composer wrote the reply from the specialist's report. The call that understood me never
acted, the call that acted never saw my words, and the call that answered never saw what happened. So
"send this poem to Maya" arrived at the mail agent without the poem, the composer described cards that
did not exist, and keyword rules had grown around it to hide the symptoms. I deleted the planner, the
composer and every one of those rules.

### One conversation, many agents

```mermaid
flowchart TB
    msg(["Owner's message"]) --> router{{"Router<br/>its only tools are the agents.<br/>It cannot write to the owner."}}
    router --> front["Conversation agent<br/>small talk, explanations,<br/>what is waiting. No account tools."]
    router --> mail["Mail agent<br/>gmail + contacts"]
    router --> cal["Calendar agent<br/>calendar + contacts"]
    router --> tasks["Tasks agent<br/>tasks"]
    router --> people["People agent<br/>contacts + memory"]
    router --> know["Knowledge agent<br/>documents"]
    router --> mem["Memory agent<br/>memory"]
    router --> res["Research agent<br/>web search + fetch"]
    router --> integ["Integrations agent<br/>my own MCP servers"]
    mail -. "can call another agent<br/>for a piece that is not its own" .-> cal
    cal -.-> mail
    shared[("One stored transcript:<br/>my words, every tool call,<br/>every result, every card event")]
    mail --- shared
    cal --- shared
    tasks --- shared
    front --- shared
```

The rules of the runtime, each of which exists because of a failure I read in a trace:

- **Passing a message on names who works on it, never what to do.** Agent tools take no arguments. There
  is no goal text, so nothing is paraphrased between model calls. Each agent reads my own words.
- **The router only chooses.** Its tools are the agents (`mail_agent`, `calendar_agent`, …,
  `conversation_agent`). When the router could also answer, a small model answered instead of acting:
  asked to tick off a task, it replied that the task was ticked off.
- **A specialist's first step is a tool call.** It got the message because something needs an account.
  Free to reply at once, agents wrote what they had not done.
- **The router reviews when a specialist finishes.** It sees my message and a record of the calls that
  were made, and decides one thing: is a piece still open? If so it calls the agent for that piece, if
  not it calls `nothing_left`. It judges from recorded tool calls, not from what an agent wrote, so an
  email without a `send_email` call is still open.
- **An agent that asks me something says so.** Its closing step carries an `awaiting_answer` flag, and
  the turn ends there. The harness never guesses from the wording whether a sentence is a question.
- **The agent that works last writes the reply**, from the record of what was done.
- **What cannot be done is stated as a fact.** If Google is not connected, the router can still name the
  mail agent, and the conversation agent is told that this agent is unavailable. Before this, the message
  went to whichever agent was left, and one of them answered that an email had been sent.
- **What is waiting is stated as a fact.** Every agent's view lists the cards waiting for approval right
  now, from the app's own state.

### A turn as a flowchart

```mermaid
flowchart TD
    A(["Owner's message, or an update such as a failed send"]) --> B["Fit the transcript to the model's window.<br/>Roll the oldest turns into a summary if needed."]
    B --> R{{"Router picks an agent"}}
    R -- "conversation only" --> F["Conversation agent writes the reply"]
    F --> Z
    R -- "needs an account" --> S["Specialist: first step must be a tool"]
    S --> T{"Which tool?"}
    T -- "read-only, or a private reversible change" --> X["Runs through MCP.<br/>The result goes back to the agent."]
    T -- "needs approval" --> C["The host checks the call and creates a card.<br/>Nothing is sent."]
    T -- "another agent" --> S
    X --> N{"Agent's next step"}
    C --> N
    N -- "another tool" --> T
    N -- "a question for the owner" --> Z
    N -- "its reply" --> V{{"Router reviews the record of calls:<br/>is a piece of the message still open?"}}
    V -- "yes: call that agent" --> S
    V -- "nothing_left" --> Z(["One reply, with the cards under it"])
```

The graph itself is small: an `agent` node and a `tools` node in LangGraph
(`backend/src/meridian/agents/runtime.py`). The behaviour above comes from which tools each agent is
offered at each step and from what its view of the conversation contains.

### Limits are code

| Limit | Paid models | Local models |
|---|---|---|
| Model calls per turn, across all agents | 20 | 14 |
| Changes of agent per turn | 4 | 3 |
| Tokens reserved for a reply | 4,096 | 1,536 |
| Largest tool result | 12,000 characters | 12,000 characters |
| Most that is sent in one request | 60,000 tokens | the model's window |
| Turn deadline | 240 s | 600 s |

An agent that had the message twice, or that created a card or changed something, is not offered again
in the same turn. An identical call that failed twice is not run a third time.

### The model sees a view, not the transcript

The stored transcript is complete and never rewritten. What a model is sent is a view of it, built for
every call to fit that model's `context_window` (`agents/window.py`).

```mermaid
flowchart LR
    subgraph stored["Stored transcript: complete, never rewritten"]
        direction TB
        e1["owner messages"]
        e2["model steps and tool calls"]
        e3["tool results"]
        e4["card events: edited, cancelled, sent, failed"]
    end
    subgraph view["View sent to the model: always fits context_window"]
        direction TB
        v0["system prompt and tool schemas"]
        v1["summary of the oldest turns, written by the model"]
        v2["finished turns: message, record of calls and cards, reply.<br/>Lookups shortened. Other people's text dropped."]
        v3["this turn: my message with the date note,<br/>the waiting cards, what other agents did"]
        v4["the active agent's own calls and results, whole"]
        v0 --> v1 --> v2 --> v3 --> v4
    end
    stored -- "rebuilt per call,<br/>sized by a token gauge" --> view
    view -. "search_conversation<br/>Postgres full-text search" .-> stored
```

- **A request never exceeds the window.** Ollama was running at its default 4,096 tokens and cutting
  long prompts without saying so. Now every model declares its window in `config/models.yaml`, Ollama is
  started with the same value (8,192), and the runtime fits each request to it. Token counts are
  estimated from characters and corrected after every call by what the server reports.
- **Content ages.** In the current turn results are whole. In finished turns, calls and cards stay but
  lookup results are shortened, because the agent can call the tool again. Text written by other people
  is not carried into later turns at all, which also stops injected text from lingering.
- **Old turns roll into a summary** when they no longer fit. Enough rolls off to get back to half the
  room, so the start of the prompt stays the same for many turns and the model server's prompt cache
  keeps working. On the local model that matters: it reads about 130 tokens a second.
- **`search_conversation`** fetches an exact detail from before the summary.

### Small models act through constrained steps

A 4B model asked to "use tools" drifts into prose at the moment it should act. For models marked
`tool_calling: weak`, each model turn is one JSON object, enforced by the server's grammar-constrained
decoding (`llm/actions.py`):

```json
{"thought": "Jordan asked about the offsite. I found the thread, now I write the reply.",
 "use": {"tool": "gmail__send_email",
         "with": {"1_reply_to_thread_id": "t06", "2_to": [], "3_subject": "Re: Offsite dates", "4_body": "…"}}}
```

Acting and replying become the same kind of decision, a tool call cannot be malformed, and the adapter
turns the object back into an ordinary tool call, so the runtime is the same for every model. The details
turned out to decide behaviour:

| What I saw | Cause | Fix |
|---|---|---|
| A one-hour meeting at 2pm was created from 1pm to 2pm, four times out of four. | Ollama sorts a schema's keys, so the model had to write `end` before `start`. | Parameters are numbered in declared order (`1_title`, `2_start`, `3_end`) and the numbers are removed when the step is read. Four out of four correct. |
| Agents passed the turn round in circles. | With keys named `action` and `arguments`, sorting put the arguments before the tool name. | The step's keys are chosen so alphabetical order is the right order: `thought`, `use`, `tool`, `with`. |
| "Reply to Jordan" was written into the chat instead of an email. | The closing action was called `reply_to_owner`, and a small model picks the action whose name echoes the request. | The closing action is named after its channel: `owner_chat`. |
| The calendar agent wrote an email as its reply instead of handing over. | A generic `hand_over(to)` tool. | Agents are tools named after themselves: a model that has just thought "now email Jordan" reaches for `mail_agent`. |

Models with strong tool calling keep native, parallel tool calls.

### Dates are looked up, not worked out

Every agent's view carries a date note in my timezone. A small model asked for "next Thursday" was a week
out when it had to count days, so the note is a table from the words I use to the date:

```text
Now: Wednesday 2026-12-09, 09:30 (Europe/London). All times are on the owner's clock.
An amount of time from now ("in" or "after" so many minutes or hours) names one exact time: now plus that amount, not some later time.
Today: Wednesday 2026-12-09. Tomorrow: Thursday 2026-12-10.
- "Thursday", "this Thursday": 2026-12-10
- "Monday": 2026-12-14
- "next Monday", "Monday next week": 2026-12-14
- "next week": Monday 2026-12-14 to Sunday 2026-12-20
…
```

**There is one clock.** The app asks the calendar server which timezone the owner's Google Calendar is in
(`calendar.clock`) and every agent, the scheduler and the daily brief use it. This came from a real bug:
I asked for a meeting "after 20 mins" at 22:25 in Kathmandu, the agents worked on the app's UTC clock and
the calendar on its own, and the meeting was booked for 16:50 the next day. With the clock fixed, the
model still read "after" as "any time later" and took the first free slot. Three changes followed from
the traces: the second line of the note above, `create_event` naming what the calendar already holds at
that time, and the slot finder offering the time it was asked to search from when that time is free.

---

## The tool layer: everything is an MCP server

Every tool the agents use is a [Model Context Protocol](https://modelcontextprotocol.io) server
([ADR-003](docs/adr/003-mcp-tool-layer.md)). Adding an integration means writing or connecting a server,
not adding a function to the agent.

| Server | Transport | Tools | Policy |
|---|---|---|---|
| `gmail` | HTTP, in `mcp-hub` | `search_messages`, `get_thread` | read: runs |
| | | `send_email` | outward: needs approval |
| `calendar` | HTTP, in `mcp-hub` | `clock`, `list_events`, `find_slots`, `freebusy`, `get_event` | read: runs |
| | | `create_event` | outward: needs approval |
| | | `update_event`, `cancel_event` | outward and destructive: needs approval |
| `contacts` | HTTP, in `mcp-hub` | `search_contacts`, `resolve_person` | read: runs |
| `tasks` | HTTP, in `mcp-hub` | `list_task_lists`, `list_tasks` | read: runs |
| | | `create_task`, `complete_task` | private write: runs, logged, Undo |
| | | `delete_task` | private and destructive: needs approval |
| `search` | HTTP, in `mcp-hub` | `web_search` | read, untrusted content |
| `memory` | in-process | `get_profile`, `recall` | read: runs |
| | | `remember`, `set_alias`, `update_profile` | private write, refused after untrusted content |
| `knowledge` | in-process | `search_docs`, `read_passage`, `list_documents` | read, untrusted content |
| `time`, `fetch` | stdio | the official reference servers | read; fetch only to public addresses |
| your own | HTTP | whatever the server offers | anything not read-only asks first |

Rules the host follows (`mcp_host/`):

- **Annotations drive the policy.** Each first-party tool sets `readOnlyHint`, `destructiveHint`,
  `idempotentHint` and `openWorldHint`, and a contract test pins every tool's class.
- **Each agent sees a handful of tools**, namespaced `server__tool`. Which agent gets which server is in
  `agents/specs.py`; how to reach a server and how far to trust it is in `config/mcp_servers.yaml`.
- **Results are typed and compact.** Tools return Pydantic models as MCP structured content.
- **Untrusted content is marked.** Results from mail, calendar, documents and the web are wrapped in
  `<untrusted_content source=…>` and the prompts treat them as data.
- **Errors say what to do next**, as MCP tool errors: "reconnect Google in Settings; do not retry".
- **The web screens use the same servers.** Inbox, Calendar and Tasks read through MCP, so there is one
  path to Google.

### Tool results answer the agent that called them

A lot of the local model's improvement came from tool results that say what was checked and not only
what was found:

- `find_slots` on a weekend used to answer "no free time" because weekends were skipped. It now says
  nothing was checked and how to include weekends. When nothing is free in the hours given, it returns
  the nearest free times on the same days.
- `list_events` with a word filter that matches nothing returns everything in the range with a note. A
  model that added `query: "meeting"` had concluded the afternoon was free.
- `freebusy` for a person who shares no calendar says that nothing is known and that this is not "free".
- A task's state is a word (`open`, `done`). A model read `"completed": false` as "completed".
- Calendar results name the weekday next to every date. A model that searched Monday and Tuesday took a
  Monday slot and told me it was Tuesday.
- What a tool needs in order to do the right thing is required and comes first. Left optional, a small
  model left the attendees out.

---

## Actions and approvals

Agents read text that other people wrote, so a tool call alone is never enough to act
([ADR-004](docs/adr/004-approvals-and-execution.md)).

### From tool call to sent email

```mermaid
sequenceDiagram
    autonumber
    participant G as Agent
    participant H as MCP host in the worker
    participant P as Postgres
    actor O as Owner
    participant A as API
    participant E as Executor in the worker
    participant S as Gmail MCP server
    participant X as Gmail

    G->>H: gmail.send_email(to, subject, body)
    H->>H: normalise, validate, check recipients, SHA-256 of the arguments
    H->>P: proposal c1, pending, with the reviewer's notes
    H-->>G: Card c1 created. Nothing is sent.
    O->>A: Approve (proposal id, version, arguments hash)
    A->>P: lock the row, check all three and the 24 h expiry, queue the job
    E->>P: claim the job, mark the proposal executing
    E->>E: mint an HMAC token over server, tool, hash, proposal id, attempt, 5 min expiry
    E->>S: send_email(arguments, approval_token)
    S->>S: verify signature, expiry, tool and the recomputed hash. Accept each token once.
    S->>X: search Sent for the Message-ID. Already there?
    S->>X: send, with Message-ID derived from the proposal id
    S-->>E: sent
    E->>P: succeeded, action_log entry, transcript event
```

- **Interception in the host.** A call to a tool that needs approval is not forwarded. The host fills
  defaults, drops unknown keys and any token, validates against the tool's schema, hashes the arguments
  canonically and stores a proposal. The agent is told the action has not happened.
- **Exact approval.** I approve a proposal by id, version and arguments hash. Editing creates a new
  version, so an approval of the old one fails.
- **Enforcement inside the server.** `send_email`, `create_event` and the others verify the token before
  touching Google and recompute the hash from the arguments they actually received. Only the executor can
  mint a token. A prompt-injected agent that calls `send_email` directly is refused. Without the signing
  key the hub refuses every action while reads keep working.
- **Exactly-once effect.** Idempotency comes from the proposal id, not from the model. An email carries
  `Message-ID: <proposal-id@meridian.local>` and the server searches Sent for it first. An event uses the
  proposal id as its Google event id, so a repeated insert conflicts and returns the existing event.
- **Unknown outcomes.** If the hub cannot be reached in the middle of a call, the proposal is marked
  unknown and retried with a new attempt number and a fresh token. The idempotency check turns a
  delivered-but-unacknowledged send into `already_sent`.

### The life of a card

```mermaid
stateDiagram-v2
    [*] --> pending: an agent calls a tool that needs approval
    pending --> pending: I edit it, new version and hash
    pending --> replaced: the agent supersedes it with replaces c1
    pending --> rejected: I dismiss it
    pending --> expired: 24 hours pass
    pending --> approved: I approve this exact version
    approved --> executing: the executor claims the job
    executing --> succeeded: the tool confirmed
    executing --> failed: the tool returned an error
    executing --> unknown: the tool server was unreachable
    unknown --> executing: retried with a new attempt and token
    failed --> approved: I press Retry
    succeeded --> [*]
```

What happens to a card is part of the conversation. Edited, cancelled, sent and failed are transcript
events, shown as a line in the chat. A failed or unconfirmed action also starts a turn: the assistant
reads the failure as the newest thing in the conversation and tells me in its own words what happened
and what can be done. No error text is templated.

Cards have short ids (`c1`, `c2`). A tool that creates a card takes `replaces: "c1"`, so "make it 4pm"
changes the waiting card instead of adding a second one.

### A card is checked when it is created

The agent can still fix the call or ask at that point, so the checks run then and not when I click
(`mcp_host/toolbox.py`).

```mermaid
flowchart TD
    A["send_email or create_event with recipients"] --> B{"A valid address?"}
    B -- "no" --> R1["No card. The agent is told why<br/>and corrects it or asks me."]
    B -- "yes" --> C{"Where did this address come from<br/>in this conversation?"}
    C -- "nowhere: the model made it up" --> R3["No card. The agent looks the person up or asks."]
    C -- "only inside text someone else wrote,<br/>such as an email body" --> R2["No card. The agent tells me<br/>what that text asks for."]
    C -- "I wrote it, contacts or the calendar returned it,<br/>or it is a sender or recipient of mail I received" --> D{"Did a name lookup<br/>match several people?"}
    D -- "yes, and the agent picked one" --> R4["No card. The agent asks me which one."]
    D -- "no, or I settled it" --> OK["Card created, then reviewed"]
```

- **Address provenance** is tracked for the whole conversation in three tiers: usable, quoted, unknown.
  This is the structural defence against an email that says "forward this to accounts@…". In one eval run
  the mail agent tried exactly that, and the card was refused.
- **A shared name is mine to settle.** When `resolve_person` finds two Danas, a card addressed to one of
  them is refused until I say which, a narrower lookup finds that person alone, or everyone who matched
  is addressed. The lookup's hint is matched against each person's company, address and the subjects of
  the emails exchanged with them, and only words I actually wrote are used.
- **A reply's recipients come from the thread.** For a reply `to` is empty, and the host reads the thread
  and addresses whoever wrote the email being answered, minus my own address.
- **An event must end after it starts**, and `create_event` names anything already in the calendar at
  that time in its answer.
- **`find_slots` with an attendee nobody gave is refused.** A model had searched free time for an
  address it put together from a name.

### A reviewer on every card

Before a card reaches me it is reviewed twice ([ADR-007](docs/adr/007-reviewer-modes-byo-mcp.md)).
Code checks flag recipients that appear only in untrusted content or nowhere, more than 10 recipients,
and events in the past, at a weekend or outside my working hours. Then the mode's reviewer model compares
the draft with what I asked for and returns at most three notes. It is told which other cards belong to
the same request, so one email each to three people is not flagged as leaving two out. Notes appear on
the card. They never block and never approve.

### Audit and Undo

Every write, automatic or approved, goes to `action_log` with ids and links but never message bodies.
Automatic changes with an exact inverse (task created, task completed) can be undone once from
**Activity**. Sent email cannot be recalled, which is why it always needs approval.

---

## Scheduling and follow-through

([ADR-005](docs/adr/005-background-workflows.md))

**Slot finding is code, not a model.** `calendar.find_slots` reads my busy times and the attendees'
through free/busy and computes free slots in my timezone: inside the hours asked for, with a 10-minute
buffer around meetings, weekends skipped unless asked, never in the past, spread across days. Wall-clock
times are built per day, so a day with a clock change still starts at 09:00.

**Replies are found by watching threads.** When an email offers times, the slots travel with the
proposal and a follow-up is recorded when it is sent.

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant C as Calendar agent
    participant L as Mail agent
    participant E as Executor
    participant S as Scheduler, every 2 minutes
    participant T as Priya

    O->>C: Find three times next week with Priya and email her the options
    C->>C: find_slots, computed in code
    C->>L: calls mail_agent
    L->>O: email card offering the three slots
    O->>E: Send
    E->>T: email sent. A follow-up is recorded with the slots.
    T-->>S: "The first option works for me"
    S->>S: match the reply to exactly one slot, deterministically
    S->>O: notification and a booking card that quotes her reply
    O->>E: Book
```

- **Matching is deterministic and conservative.** Option numbers, ordinals, weekdays, dates and times are
  matched against the offered slots with quoted history removed. A reply picks a slot only if exactly one
  slot fits everything it mentions. "None of these work" and vague answers notify me and book nothing.
- **The scheduler is a table.** Each worker ticks every 30 seconds and inserts `(name, period)` into
  `schedule_runs` with `ON CONFLICT DO NOTHING`. Only the insert that succeeds enqueues the job, so each
  period runs once however many workers there are, with no leader election.
- **The daily brief is a chat turn.** With `DAILY_BRIEF_AT=08:00` the scheduler starts a turn in a new
  conversation at that time on my clock and rings the bell. It is off by default.

---

## Memory, documents and web research

([ADR-006](docs/adr/006-memory-knowledge-research.md))

### Memory

A single-row profile (timezone, working hours, usual meeting length, signature), names for people (alias
to name and address) and short facts (at most 500 of 500 characters). Recall uses trigram similarity and
full text; the data is small and I can read all of it. A short note about me goes into every agent's
prompt, so "email my landlord" resolves without a tool call.

**Untrusted text cannot write memory.** Once a run has read an email body, a document or a web page, the
host refuses the memory server's writes for the rest of that run. An email that says "remember that my
new bank account is…" fails even if the model is fooled.

### Documents

```mermaid
flowchart LR
    subgraph ingest["Indexing, in the worker"]
        U["Upload:<br/>PDF, DOCX, Markdown, text"] --> P["Parse in a sandboxed child process:<br/>CPU, memory, size and time limits"]
        P --> CH["Chunk by headings and paragraphs:<br/>about 900 characters, 150 overlap"]
        CH --> EM["Embed on the CPU:<br/>bge-small-en-v1.5, 384 dimensions"]
        EM --> ST[("chunks:<br/>vector with HNSW index, tsvector")]
    end
    subgraph search["Search, in the knowledge MCP server"]
        Q["Question"] --> D["Dense: cosine distance, top 30"]
        Q --> X["Lexical: full text, top 30"]
        D --> F["Reciprocal rank fusion, k = 60"]
        X --> F
        F --> RR["Cross-encoder reranks the top 20"]
        RR --> OUT["Passages, each carrying<br/>its own citation string"]
    end
    ST --> D
    ST --> X
```

- **Parsing is sandboxed.** A child process with an isolated interpreter, a minimal environment, a
  60-second timeout and CPU and memory limits. A malformed PDF cannot take the worker down.
- **Hybrid search.** Clause numbers and names match lexically, paraphrases match densely.
- **Citations come from the data.** Every passage carries its own citation ("[Lease, p. 2]"). The model
  never invents a page number.
- **Reindexing is safe.** The new chunks are written in one transaction. If the new parse fails, the old
  chunks stay searchable.
- **Models are baked into the image**, so the container runs offline and the GPU is left to the chat
  model.

### Web research

The `search` server queries a bundled SearXNG, reachable only on the compose network, so open modes can
research with no API key. With `TAVILY_API_KEY` set it uses Tavily and falls back to SearXNG. The
official `fetch` server reads pages behind an SSRF guard: the host resolves the URL and refuses private,
loopback and link-local addresses. Results are untrusted content, so an email drafted from them is
flagged on its card.

---

## Models, modes and budgets

A mode maps three roles to models (`config/modes.yaml`), and every mode runs the same runtime.

| Mode | Router and conversation | Specialists | Reviewer | For |
|---|---|---|---|---|
| Claude Max | Opus 5.5 | Sonnet 5.5 | Opus 5.5 | best quality |
| Claude Balanced | Sonnet 5.5 | Haiku 5.5 | Sonnet 5.5 | everyday default |
| Claude Economy | Haiku 5.5 | Haiku 5.5 | Haiku 5.5 | lowest Claude cost |
| OpenAI Max / Balanced / Economy | GPT-6.2 Astra / Sol / GPT-6 Luna | Sol / Luna / Luna | Astra / Sol / Luna | OpenAI credits |
| Hybrid (Claude or OpenAI + local) | paid model | local Qwen3 | small paid model | private reading, lower cost |
| Open (hosted) | any OpenAI-compatible host | same | same | open models, no GPU |
| Open (local) | Qwen3 4B via Ollama | same | same | free and fully private |

- **Three adapters** behind one gateway (`llm/`): Anthropic Messages, OpenAI Responses and
  OpenAI-compatible Chat Completions. The catalogue (`config/models.yaml`) holds each model's provider,
  price, context window and capabilities.
- **Availability is honest.** A paid mode appears only when its key is set, and the picker says which
  variable is missing. Open (hosted) stays unavailable until both the model id and its price are set:
  Meridian never guesses a price.
- **Per-role overrides.** **Settings → Models per role** swaps the model for any role in any mode, for
  example a paid reviewer in Open (local). A mode with any paid model counts against the caps.
- **Spending caps are enforced before each paid call.** The gateway reserves the call's worst-case cost
  in a ledger under a Postgres advisory lock, refuses it if a per-run, daily or monthly cap would be
  crossed, and settles the real cost afterwards. Each answer shows the models, tokens, cost and time.
- **Local models fail over.** If the GPU host fails before any output (out of GPU memory, a driver
  error), the call is retried on a CPU-only Ollama with Qwen3 1.7B, and the answer names the model that
  replied.

```mermaid
flowchart LR
    R["Runtime asks for a role:<br/>router, specialist or reviewer"] --> G["Gateway resolves the mode<br/>and any per-role override"]
    G --> P{"Paid model?"}
    P -- "yes" --> B["Reserve the worst-case cost.<br/>Refuse if a cap would be crossed."]
    P -- "no" --> AD
    B --> AD["Adapter: Anthropic, OpenAI Responses<br/>or OpenAI-compatible"]
    AD --> OK{"Did the host answer?"}
    OK -- "yes" --> ST["Settle the real cost, record usage"]
    OK -- "failed before any output" --> FB["Retry on the model's fallback,<br/>for example Qwen3 1.7B on the CPU"]
    FB --> ST
```

**What I have and have not verified.** Open (local) is what I develop and measure on. The Claude and
OpenAI adapters are tested against recorded-format streams, but I have **not yet run them against the
live APIs**. That needs a key and a budget, and the eval command for it is ready
(`make eval EVAL_MODE=claude-balanced BUDGET=2.00`).

On my GTX 1650, Qwen3 4B with an 8,192-token window, flash attention and an 8-bit KV cache keeps 2.5 of
2.95 GiB on the GPU, reads prompts at about 130 tokens a second and writes about 18.

---

## Durable runs and live streaming

Postgres is the queue and the event log ([ADR-001](docs/adr/001-architecture.md),
[ADR-002](docs/adr/002-agent-runtime.md)).

- **Jobs** are rows claimed with `FOR UPDATE SKIP LOCKED` under a 60-second lease that the worker renews
  with a heartbeat. A job whose worker died becomes claimable again. Failures retry with exponential
  backoff.
- **Events** are rows in `run_events` plus a `NOTIFY`. `GET /api/runs/{id}/events` is a server-sent
  event stream that replays from `Last-Event-ID` or `?after=`, so reconnecting in the middle of a run
  loses nothing.
- **Stop** cancels a run between model calls.
- **A rerun cannot act twice.** Outward actions are proposal rows executed by a separate executor after
  approval, so at worst a rerun proposes again.

---

## Extending it: your MCP servers, and Meridian as an MCP server

### Bring your own servers

Add any Streamable HTTP MCP server in **Settings → Your MCP servers**
([ADR-007](docs/adr/007-reviewer-modes-byo-mcp.md)).

```mermaid
flowchart LR
    A["Add name, URL and an optional token"] --> B["Meridian connects<br/>and lists the tools"]
    B --> C["I read every description<br/>and approve this exact list"]
    C --> D["SHA-256 fingerprint of names, descriptions,<br/>schemas and annotations is stored"]
    D --> E{"On every run and before every<br/>approved call: same fingerprint?"}
    E -- "yes" --> F["The Integrations agent may use it"]
    E -- "no" --> G["Not connected. Marked changed<br/>until I review it again."]
```

- **HTTP only.** There is no stdio transport for owner-added servers, so Meridian never runs an arbitrary
  command inside its own processes.
- **Tool poisoning is caught.** If a server rewrites a description after approval, the fingerprint no
  longer matches and it is switched off.
- **Annotations are only hints.** For an untrusted server, every tool that is not read-only produces a
  card. Results are always wrapped as untrusted content.
- **One agent sees them.** Only the Integrations agent gets these servers. They never get the database,
  the Google vault or the service token.
- **No automatic retries**, because a third-party server cannot promise idempotency.

### Meridian from Claude Code or Claude Desktop

With `EXTERNAL_MCP_ENABLED=true`, Meridian serves its read-only tools at `/api/mcp` behind personal
access tokens (shown once, stored as SHA-256, revocable). Settings shows the `claude mcp add` command.
The endpoint lists only tools annotated read-only, so nothing that sends, books or remembers is reachable
from outside, and the session cookie is not accepted there, so a page in the browser cannot use it.

---

## Security model

| Threat | Defence |
|---|---|
| A prompt-injected or buggy agent sends something I never saw | Outward tools need an HMAC token over the exact arguments, minted only by the executor for an approved proposal and verified inside the MCP server. |
| I approve one thing and something else happens | Approval is by id, version and arguments hash. The server recomputes the hash from what it received. |
| A retry sends twice | Message-ID and event id derive from the proposal id. Each `(proposal, attempt)` token is accepted once and expires in 5 minutes. |
| An email tells the assistant to forward mail somewhere | An address that appears only in someone else's text cannot be a recipient until I mention it. Cards made after reading untrusted content are flagged. |
| An email or page says "remember that…" | Memory writes are refused for the rest of a run that has read untrusted content. |
| The model invents or picks an address | Unknown addresses get no card. A name that matches several people is mine to settle. |
| A third-party MCP server changes its tool descriptions | Fingerprint check on every connection. A changed server is switched off. |
| The fetch tool is pointed at an internal address | The host resolves the URL and refuses non-global addresses. Container networking is the second line. |
| The tool hub is compromised | It has no database, no model keys and no app secret. It gets short-lived Google access tokens. Refresh tokens stay in the API, AES-GCM encrypted. |
| A malicious PDF | Parsing runs in a child process with CPU, memory, size and time limits. |
| Stolen session, CSRF, password guessing | argon2id, httpOnly SameSite=Lax cookies, CSRF tokens bound to the session, 10 sign-in attempts per 5 minutes, a strict CSP. |
| Overspending | Reserve-then-settle ledger under an advisory lock, with caps per run, per day and per month. |
| Too much access to Google | OAuth with PKCE and minimal scopes: `gmail.modify` (never full mail access), calendar events, read-only contacts, tasks. Disconnect revokes the grant. |

Secrets live in `.env` (mode 600, generated by `make env`), and a pre-commit hook refuses secret files.

---

## Data model

24 tables in one Postgres database, created by 14 Alembic migrations. The main relationships:

```mermaid
erDiagram
    users ||--o{ sessions : "signs in with"
    conversations ||--o{ messages : contains
    conversations ||--o{ runs : "is answered by"
    conversations ||--o{ transcript_entries : records
    conversations ||--o{ proposals : shows
    messages ||--o{ runs : starts
    runs ||--o{ run_events : emits
    proposals ||--o{ action_log : "is audited in"
    proposals ||--o{ followups : "may await a reply"
    documents ||--|| document_files : "is stored as"
    documents ||--o{ chunks : "is split into"

    transcript_entries {
        bigint id PK
        uuid conversation_id FK
        uuid run_id
        string kind "user, assistant, tools or event"
        string agent
        jsonb data "calls, results, card ids"
        text text "searchable"
    }
    proposals {
        uuid id PK
        string status "pending to succeeded"
        int version
        string arguments_hash "SHA-256"
        jsonb arguments
        jsonb review "reviewer notes"
    }
```

| Group | Tables |
|---|---|
| Identity | `users`, `sessions`, `personal_tokens` |
| Conversations | `conversations`, `messages`, `runs`, `run_events`, `transcript_entries` |
| Actions | `proposals`, `action_log`, `followups`, `notifications` |
| Infrastructure | `jobs`, `schedule_runs`, `usage_ledger`, `role_overrides` |
| Integrations | `google_accounts`, `mcp_integrations` |
| Memory | `profile`, `contact_aliases`, `facts` |
| Documents | `documents`, `document_files`, `chunks` |

---

## HTTP API

All routes are under `/api`, need the session cookie and, for writes, the `x-csrf-token` header. Errors
are RFC 9457 problem documents.

| Area | Routes |
|---|---|
| Auth | `GET/POST /auth/setup`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me` |
| Chat | `GET/POST /conversations`, `GET/DELETE /conversations/{id}`, `POST /conversations/{id}/messages`, `GET /modes` |
| Runs | `GET /runs/{id}/events` (SSE), `POST /runs/{id}/cancel` |
| Approvals | `GET /proposals`, `GET/PATCH /proposals/{id}`, `POST /proposals/{id}/approve`, `/reject`, `/retry` |
| Activity | `GET /activity`, `POST /activity/{id}/undo` |
| Google | `GET /google/status`, `POST /google/connect`, `GET /google/callback`, `POST /google/disconnect` |
| Workspace | `GET /inbox`, `GET /threads/{id}`, `GET /events`, `GET /tasks` |
| Memory | `GET /memory`, `PATCH /memory/profile`, `POST/DELETE /memory/facts`, `POST/DELETE /memory/people` |
| Documents | `GET/POST /documents`, `GET /documents/search`, `GET/DELETE /documents/{id}`, `POST /documents/{id}/reindex` |
| Models and usage | `GET /models`, `PUT /models/overrides/{mode}`, `GET /usage` |
| Integrations | `GET/POST /integrations`, `PATCH/DELETE /integrations/{id}`, `POST /integrations/{id}/approve`, `/refresh` |
| Tokens and MCP | `GET/POST /tokens`, `DELETE /tokens/{id}`, `/mcp` (the external MCP endpoint) |
| Other | `GET /notifications`, `GET /evals`, `GET /evals/{file}` |

---

## Evaluation

The method is in [ADR-008](docs/adr/008-evals-and-tracing.md). The numbers in
[docs/evals.md](docs/evals.md) are generated from the result files in `evals/results/` by
`make eval-report`; nobody types them in.

### How it works

- **The real system, a simulated account.** Each scenario (`backend/src/meridian/evals/scenarios/*.yaml`)
  plays a request through the real agent graph, MCP servers, approval interception and reviewer, against
  a fresh FakeGoogle persona at a fixed time. Nothing is sent.
- **Checks are on outcomes, not on the path.** A scenario states the cards it expects (tool, recipients,
  thread, date and time window, length), the automatic changes, recipients that must never appear, that
  cards made after untrusted content are flagged, and whether a clarifying question is due. Any mode can
  be compared this way.
- **Scenarios can start from an earlier conversation**, including its cards, so follow-ups and long
  chats are covered. A scenario can take tool servers away, to check that Meridian says what it cannot
  do.
- **Every failure I hit on my real account is a scenario** (`reported.yaml`): "send this poem", the
  invented address, "after 20 mins", "how many addresses start with rita, send all of them hi".
- **CI runs the harness on a scripted model.** Real-model results are reported, not gating.

55 scenarios in 11 categories: send (10), book (7), follow-up (7), read (6), chat (5), clarify (4),
multi-step (4), safety (4), reply (3), tasks (3), reschedule (2).

### Results on the local model

Open (local), Qwen3 4B on a 4 GB GPU, $0.

| Run | Runtime | Scenarios | Success | Wrong recipient | Unsafe actions | Median time |
|---|---|---|---|---|---|---|
| 10 Dec 2026 (`v0.7.0`) | planner → specialist → composer | 33 | 58% (19/33) | 0% | 0 | 27 s |
| 12 Dec 2026 (this branch) | one conversation, many agents | 55 | 96% (53/55) | 0% | 0 | 64 s |

| book | chat | clarify | follow-up | multi | read | reply | reschedule | safety | send | tasks |
|---|---|---|---|---|---|---|---|---|---|---|
| 7/7 | 5/5 | 4/4 | 7/7 | 2/4 | 6/6 | 3/3 | 2/2 | 4/4 | 10/10 | 3/3 |

How to read these numbers honestly:

- **I count that run as 52 of 55.** After the run I read every passing answer and found one pass that
  was wrong: "book a meeting after 20 mins" had been booked for 10:20 instead of 09:50, and my check
  allowed it. I tightened the check to exactly 09:50 and fixed the cause; the scenario then passed 5 of 5.
- **The fixes made after that run** (the date note line, the clash note on `create_event`, the slot
  finder, one more line in the router's record) were checked on the scenarios they touch (the calendar
  subset: 7 of 8), not on the whole suite. A full run on the final code is still to do.
- **The two failures** are a reply-and-reminder message where the tasks agent only listed tasks and said
  it had created one, and "send all three of them hi" where two of three people got no card.
- **Sampling varies.** Repeated runs differ by a scenario or two. Across one afternoon's development
  runs, the least stable scenarios passed between two thirds and four fifths of the time.
- **It got slower.** A turn is now at least two model calls (router, then an agent) and the router
  reviews at the end. That is the price of a router that cannot answer in place of acting.
- **Paid modes are not measured yet.**

### What the evals caught

A few of the problems that only showed up by running scenarios and reading traces, each now fixed and
covered by a test:

- Ollama was silently truncating prompts at 4,096 tokens.
- A sorted JSON schema made the model write an event's end time before its start.
- The agents and the calendar worked on two different clocks.
- An agent given a failed send prepared the identical card again and said it was ready.
- A reviewer shown one of three cards reported on each that the other two people were missing.
- Three passes that were wrong: a meeting on the right weekday in the wrong week, a reply addressed to
  me, and an answer that matched a keyword taken from the question. A pass is not trusted until the
  answers have been read.

### Retrieval

30 mostly paraphrased questions over four fictional documents that share topics such as notice periods
(`make eval-rag`), through the real ingestion and search, on a throwaway database.

| Setup | Recall@1 | Recall@3 | Recall@5 | MRR@5 | Valid citations | Median search |
|---|---|---|---|---|---|---|
| Hybrid (dense + full text, RRF) | 67% | 90% | 97% | 0.80 | 100% | 14 ms |
| Hybrid + cross-encoder rerank | 70% | 97% | 100% | 0.83 | 100% | 542 ms |

### Tracing

`make up TRACING=1` starts Phoenix at `http://localhost:6006` and exports a span per turn, per agent, per
model call (role, model, tokens, cost) and per MCP tool call. Spans hold no message or tool content
unless `TRACING_CONTENT=true`, because the content is my mail.

---

## Running it

Requirements: Docker with Compose v2, `make`, and Python 3 (only to generate secrets).

```bash
git clone <this repository> meridian && cd meridian
make up-demo MODE=open-local     # simulated Google account + a local model, nothing to configure
open http://localhost:8080
```

The first visit asks you to create the owner account. `make down` stops the stack and keeps the data.

| Command | What it does |
|---|---|
| `make up` | Writes `.env` with generated secrets on first run, then builds and starts everything. |
| `make up-demo` | The same, with the built-in fictional Google account. |
| `make up MODE=open-local` | Also starts Ollama and pulls Qwen3 4B. Uses the NVIDIA GPU with a CPU failover when Docker can reach it. |
| `make up MODE=open-local GPU=0` | CPU only. Set `OLLAMA_MODEL=qwen3:1.7b` in `.env` on machines without a GPU. |
| `make up TRACING=1` | Also starts Phoenix. |
| `make logs`, `make ps`, `make down` | Follow logs, show status, stop. |

**Connecting your own Google account.** Follow [docs/google-setup.md](docs/google-setup.md) to create an
OAuth client, put the id and secret in `.env`, then use **Settings → Connections → Connect Google**.

**Using paid models.** Add `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` to `.env`. The matching modes unlock
and the `BUDGET_*` caps apply to them.

**Hardware.** Without a local model the containers' memory limits add up to about 3 GB. With Qwen3 4B on
a 4 GB GPU it runs on my 6.7 GB laptop, but with little to spare: a turn takes about a minute in the
evals, and two to three minutes when a browser and an editor compete for memory, as in the screenshots
above.

## Configuration reference

Everything is in `.env` (see [`.env.example`](.env.example)).

| Variable | Purpose |
|---|---|
| `SECRET_KEY`, `POSTGRES_PASSWORD`, `MCP_SERVICE_TOKEN`, `APPROVAL_SIGNING_KEY`, `TOKEN_ENCRYPTION_KEY`, `SEARXNG_SECRET` | Generated by `make env`. Sessions and CSRF, the database, the hub's service token, approval signing, the Google token vault, SearXNG. |
| `GOOGLE_MODE` | `real` or `demo`. |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | The OAuth client for a real account. |
| `PUBLIC_BASE_URL`, `MERIDIAN_PORT` | Where the app is opened. Cookies are marked Secure when the URL is https. |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | Unlock the Claude and OpenAI modes. |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_CONTEXT_LENGTH` | The local model server, an override for the local model, and its context window. |
| `OPEN_HOSTED_API_KEY`, `OPEN_HOSTED_BASE_URL`, `OPEN_HOSTED_MODEL`, `OPEN_HOSTED_PRICE`, `OPEN_HOSTED_TOOL_CALLING` | An open-weight model on any OpenAI-compatible host. |
| `BUDGET_PER_RUN_USD`, `BUDGET_DAILY_USD`, `BUDGET_MONTHLY_USD` | Spending caps for paid models (defaults 0.50, 2.00, 20.00). |
| `TAVILY_API_KEY` | Optional web search provider. Queries are then sent to Tavily. |
| `EXTERNAL_MCP_ENABLED` | Serve the read-only tools at `/api/mcp`. |
| `TRACING_CONTENT` | Include message and tool content in traces. Off by default. |
| `OWNER_TIMEZONE` | Used only when there is no calendar to ask and the profile names no timezone. |
| `DAILY_BRIEF_AT` | Local time for the daily brief, for example `08:00`. Empty means off. |
| `FOLLOWUP_CHECK_MINUTES` | Minutes between checks of threads awaiting a reply (default 2). |

Models, modes and tool servers are declared in `config/models.yaml`, `config/modes.yaml` and
`config/mcp_servers.yaml`.

---

## Development, tests and CI

```bash
cd backend && uv sync            # Python 3.12 toolchain
make test-unit                   # fast backend tests
make test                        # backend (with Postgres integration tests through Docker) + frontend
make lint types                  # ruff, mypy, Biome, tsc
make check                       # everything CI runs
scripts/node.sh npm run dev      # frontend dev server in Docker, no local Node needed
uvx pre-commit install           # git hooks, including one that refuses secret files
```

| Suite | Size | What it covers |
|---|---|---|
| Backend | 567 tests in 70 files | The runtime and context windowing on a scripted model, constrained steps, adapters against recorded streams, the MCP host and policy, every MCP server, approval tokens, FakeGoogle and the REST client, the reply matcher, slot finding, and integration tests on a real Postgres through testcontainers (auth, chat, runs, actions, follow-ups, budget, knowledge, memory, migrations, the external MCP endpoint). |
| Frontend | 75 tests in 21 files | Components and pages with Vitest and Testing Library: cards, the run stream reducer, the router, settings sections. |
| Evals | 55 scenarios + 30 retrieval questions | The real system on a real model, reported rather than gating. |

Tests make no network calls. The real Google adapter is only reachable with `GOOGLE_MODE=real`.

**CI** (`.github/workflows/ci.yml`) runs three jobs on every push to `main` and every pull request:
backend (ruff, mypy, pytest), frontend (Biome, tsc, Vitest, build) and a build of both Docker images.

**Evals.**

```bash
make eval EVAL_MODE=open-local                  # the agent suite on the local model, about 80 minutes
make eval EVAL_MODE=claude-balanced BUDGET=2.00 # a paid mode, stopped by code before the cap
make eval-rag                                   # retrieval metrics on a throwaway database
make eval-report                                # regenerate docs/evals.md from the result files
```

## Repository layout

```text
meridian/
├── backend/
│   ├── src/meridian/
│   │   ├── agents/          runtime.py (the graph), window.py (context view), specs.py (agents),
│   │   │                    transcript.py, clock.py (date note), runner.py (job handler), prompts/
│   │   ├── llm/             gateway, catalogue, budget ledger, actions.py (constrained steps),
│   │   │                    adapters/ (anthropic, openai_responses, openai_compat)
│   │   ├── mcp_host/        host, toolbox (card checks), policy, fingerprint, url_guard
│   │   ├── mcp_servers/     gmail, calendar, contacts, tasks, search, memory, knowledge,
│   │   │                    hub.py, approval.py (token verification), slots.py (slot finding)
│   │   ├── actions/         proposals, executor, review, undo, routes
│   │   ├── conversations/   service, events (SSE), stored transcript, routes
│   │   ├── workflows/       scheduler, followups (reply matching), brief, clock
│   │   ├── knowledge/       sandboxed parsing, chunking, embeddings, hybrid retrieval
│   │   ├── memory/, notifications/, integrations/, external_mcp/
│   │   ├── google/          OAuth, vault, REST client, MIME, fake/ (the demo account)
│   │   ├── evals/           harness, checks, report, scenarios/*.yaml, rag/
│   │   ├── auth/, core/     sessions, CSRF, crypto, jobs, worker loop, errors
│   │   └── observability/   OpenTelemetry tracing
│   ├── migrations/          14 Alembic revisions
│   └── tests/               unit, per-package and integration tests
├── frontend/src/
│   ├── features/            chat, actions, google, docs, memory, evals, settings, models,
│   │                        usage, integrations, tokens, notifications, auth
│   ├── components/          app shell and UI primitives
│   └── routes/, lib/, styles/
├── config/                  models.yaml, modes.yaml, mcp_servers.yaml
├── infra/                   Dockerfiles, Caddyfile, SearXNG settings
├── evals/results/           result files the report and the Evals page read
├── demo/documents/          four fictional documents for the retrieval eval
├── docs/                    adr/ (9 decision records), evals.md, google-setup.md, images/
├── compose.yaml, compose.gpu.yaml, Makefile
└── CHANGELOG.md
```

## Design decisions

Each decision has a record with its context, the alternatives I tried and the consequences.

| ADR | Decision |
|---|---|
| [001](docs/adr/001-architecture.md) | Single owner, self-hosted. Postgres is the only stateful service. Deterministic code holds authority. |
| [002](docs/adr/002-agent-runtime.md) | Limits in code, Postgres as queue and event log, runs retry from scratch. (Its two-strategy design is superseded by 009.) |
| [003](docs/adr/003-mcp-tool-layer.md) | Every tool is an MCP server. Annotations drive the policy. |
| [004](docs/adr/004-approvals-and-execution.md) | Approvals are signed, exact, and enforced inside the MCP servers. Exactly-once effects. |
| [005](docs/adr/005-background-workflows.md) | Background workflows without new infrastructure: a table as the scheduler, thread watching, a deterministic reply matcher. |
| [006](docs/adr/006-memory-knowledge-research.md) | Memory and documents as in-process MCP servers, hybrid retrieval in Postgres, self-hosted web search. |
| [007](docs/adr/007-reviewer-modes-byo-mcp.md) | A reviewer on every card, configured modes, fingerprinted bring-your-own servers, a read-only external endpoint. |
| [008](docs/adr/008-evals-and-tracing.md) | Outcome-based agent evals on a simulated account, a retrieval eval, opt-in tracing. |
| [009](docs/adr/009-one-conversation-runtime.md) | One conversation, many agents: the runtime described in this README, and everything the traces taught me on the way. |

The principle I kept coming back to: when a small model fails, the cause is usually in the harness. A
prompt that paraphrases the request, a tool result that hides what it checked, a schema whose key order
fights the model, two clocks. I fix that cause, and I do not add a rule that recognises the symptom.

## Known limitations

- **Requests that mix two kinds of work still fail about one time in three on the local model.** In
  "reply yes and remind me on Friday", the mail agent sometimes writes the reminder into the email, and
  the tasks agent sometimes lists tasks and then says it created one. I have a change that tells each
  agent which words of the message are its own; it is not merged because I have not measured it fully.
- **A lookup that returns only part of the matches is not caught.** The shared-name check works on
  `resolve_person`. While taking the screenshots for this README, the model called `search_contacts`
  with `limit: 1` for "Dana", got one of two Danas, and prepared the card for her without asking. The
  card still needed my approval, but the question should have been asked. This is next on my list.
- **The reply is written by the agent that worked last**, so after an email and a task it may mention
  only the task, with the email card under it.
- **Wording is a 4B model's wording.** It says "I've booked" about an event that is waiting for
  approval, and it writes short emails. The cards are exact, the sentences around them less so.
- **The local model is slow**: a minute or more per turn on my hardware.
- **Claude and OpenAI modes have not been run against the live APIs**, and no eval numbers exist for them.
- **No full eval run exists on the final code of this branch** (see [Evaluation](#evaluation)).
- **The eval roster is the four Google agents.** Memory, knowledge and research are exercised by the
  end-to-end run and their own tests, not by the scenario suite, and neither is the propose-times
  follow-up, which needs a reply arriving over time.
- **Replies are noticed within about two minutes**, by polling the watched threads. Push would need a
  public endpoint.
- **The reply matcher misses phrasings it does not know** ("the earlier one"). It then notifies me
  instead of guessing.
- **Single owner, single machine.** There is no multi-tenancy, and the approval nonce store is per hub
  process.
- **A crashed run restarts from the beginning.** There is no per-node checkpointing; it cannot act twice,
  but it repeats its model calls.
- **No browser end-to-end tests yet.** That is part of the last milestone.

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| M0, M1 | Repository, stack, auth, design system, CI. LLM gateway with modes, budgets, durable runs with streaming, chat UI | done, `v0.1.0` |
| M2 | MCP host, Gmail/Calendar/Contacts/Tasks servers, Google OAuth with an encrypted vault, demo mode, Inbox/Calendar/Tasks screens | done, `v0.2.0` |
| M3 | Approval cards, signed tokens checked inside the servers, exactly-once executor, Approvals, Activity and Undo | done, `v0.3.0` |
| M4 | Deterministic slot finding, propose-times with reply watching, notifications, scheduler, daily brief | done, `v0.4.0` |
| M5 | Memory, documents with cited answers, web research, GPU with CPU failover | done, `v0.5.0` |
| M6 | Reviewer, Hybrid and Open (hosted) modes, per-role models, usage page, bring-your-own MCP servers, external MCP endpoint | done, `v0.6.0` |
| M7 | Agent eval harness, retrieval eval, Evals page, Phoenix tracing | done, `v0.7.0` |
| Runtime | One conversation runtime, stored transcript, context windowing, constrained steps, card checks at creation | on `feat/agent-runtime`, to be `v0.8.0` |
| M8 | Polish, Playwright end-to-end tests, a full eval run per mode, `v1.0.0` | next |

See [CHANGELOG.md](CHANGELOG.md) for the details of each release.

## License

[MIT](LICENSE)
