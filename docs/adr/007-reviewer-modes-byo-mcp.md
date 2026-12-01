# ADR-007: Reviewer agent, more modes, and bring-your-own MCP servers

- Status: accepted
- Date: 2026-12-01

## Context

M6 completes the model modes and opens Meridian to tools it didn't write. Both add risk. A cheaper
or weaker model makes more mistakes in the drafts it prepares. Third-party MCP servers can describe
their tools however they like, return any text, and change what they offer whenever they want.

## Decisions

**Every proposal is reviewed twice before the owner sees it.** Deterministic checks run first
(`actions/review.py`). They flag recipients that appear only in untrusted content or nowhere at
all, more than 10 recipients, and events in the past, on a weekend or outside working hours. Then a
reviewer model compares the draft with the owner's request and returns at most three flags. If the
model fails or its answer can't be read, the card says so instead of showing nothing. The flags
appear on the card. They never block an action and never approve one: approval stays with the owner.

**Hybrid and Open (hosted) modes are configured, not hard-coded.** Hybrid sends planning and
composing to a paid model and the specialists' reading to local Qwen. Open (hosted) uses any
OpenAI-compatible host. Model ID, URL, key and price come from `.env` (`model_env`, `price_env`). A
mode with missing values is listed as unavailable, with the exact variables to set. When a local
answer fails, the chat offers "Retry in <paid mode>" for the latest message, and only when a paid
mode is configured.

**Bring-your-own servers: HTTP only, reviewed, fingerprinted.**
- *Streamable HTTP only.* There is no stdio transport for owner-added servers, so Meridian never runs
  an arbitrary command inside its processes. A BYO server runs in its own container or remotely. It
  never gets the database, the Google vault or the service token. Its own optional bearer token is
  AES-GCM encrypted, bound to the integration's row.
- *Review before use.* When a server is added, Meridian connects, lists the tools and shows each
  one's full description and annotations, and whether calling it will ask first. The owner approves
  that exact list. The API takes the fingerprint the owner saw, so a list that changed in the
  meantime can't be approved by accident.
- *Fingerprint check on every connection.* The fingerprint is a SHA-256 over each tool's name, title,
  description, input schema and annotations. On each run, and again before executing an approved
  call, the host compares it with the approved one. If a server rewrites a description after approval
  ("tool poisoning"), it is not connected. It is marked *changed* until the owner checks again and
  re-approves.
- *Annotations are only hints.* For untrusted servers (the default), every tool that isn't read-only
  produces an approval card. Trusting a server lets non-destructive writes run automatically. Results
  are always wrapped as untrusted content, so the existing rule against writes after untrusted
  content still applies.
- *One agent sees them.* A dedicated Integrations agent gets every approved BYO server, and no other
  agent sees them. The planner sees that agent's tool names, so it knows when to use it.
- *No automatic retries.* First-party servers make retries safe (Message-ID, client event IDs). A
  third-party server can't promise that. If a connection fails, nothing was sent and the proposal
  fails. If the outcome is unknown, the proposal is left for the owner to check instead of being
  re-sent.

## Consequences

- No local stdio servers: running the official filesystem server, for example, needs an HTTP
  wrapper or a sidecar container. That is the price of never executing owner-supplied commands
  in the worker.
- A server that changes its tools often has to be re-approved often. That is the intent.
- The reviewer adds one model call per proposal (about 4 s on the local 4B model). It runs only when
  something is proposed.
