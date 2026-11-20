# ADR-004: Approvals are signed, exact, and enforced inside the MCP servers

- Status: accepted
- Date: 2026-11-20

## Context

Meridian sends email and books meetings from the owner's own Google account. The agents that decide
what to do read text written by other people (emails, invites, web pages), so their tool calls cannot be
trusted on their own. The owner chose one-click confirmation: the agent prepares the exact action and
the owner approves it, rather than typing "yes" in chat.

Three failure modes matter most:

1. An agent (buggy, or steered by a prompt injection) performs an outward action the owner never saw.
2. The owner approves one thing and something else happens (edited after approval, or a different tool).
3. A retry after a crash or timeout sends the email twice or creates two events.

## Decision

**Classification from tool annotations.** Each first-party tool sets MCP annotations, and a contract
test pins every tool's class:

| Class | Annotations | Examples | Behaviour |
|---|---|---|---|
| read | `readOnlyHint` | search mail, free/busy | runs |
| private | not open-world, not destructive | create or complete a task | runs, logged, Undo |
| private, destructive | not open-world, destructive | delete a task | needs approval |
| outward | open-world | send email, create event | needs approval |
| outward, destructive | open-world, destructive | move or cancel an event | needs approval |

Tools from servers below "trusted" need approval unless they are read-only.

**Interception in the host.** When an agent calls a tool that needs approval, the MCP host does not
forward the call. It normalises the arguments (every declared parameter, defaults filled, unknown keys
and any token dropped), validates them against the tool's input schema (errors go back to the agent),
hashes them canonically (SHA-256 over sorted-key JSON), and stores a **proposal**. Agents are told the
action has not happened. Proposals made after an agent read third-party content say where it came
from, and the card warns the owner. Moves and cancellations carry the current event, so the card shows
before and after.

**Exact approval.** The owner approves a proposal by id, version and arguments hash. The API locks the
row, checks all three and the 24-hour expiry, and queues execution in the same transaction. Editing a
proposal creates a new version with a new hash, so an approval of the old version fails.

**Enforcement inside the servers.** Every tool that needs approval takes an `approval_token` and
verifies it before touching Google. The executor mints the token only for an approved proposal:

```
token = HMAC(APPROVAL_SIGNING_KEY, {server, tool, sha256(arguments), proposal_id, attempt, expires in 5 min})
```

The server checks the signature, expiry, server and tool, and recomputes the hash from the arguments it
actually received. Each `(proposal_id, attempt)` is accepted once. The key is shared only by the worker
(and API, for Undo) and `mcp-hub`. An agent cannot mint a token, so even a direct MCP call to
`send_email` is refused. Without the key, the hub refuses every action while reads keep working.

**Exactly-once effect.** Idempotency keys come from the signed proposal id, not from the model:

- An email carries `Message-ID: <proposal-id@meridian.local>`. Before sending, the server searches Sent
  for `rfc822msgid:`; a match returns `already_sent`.
- An event uses the proposal id (hex, valid base32hex) as its Google event id. A repeated insert
  conflicts (409) and returns the existing event as `already_created`.
- Cancelling an event that is already gone returns `already_cancelled`.

The executor runs in its own job loop. If the hub cannot be reached mid-call, the outcome is
**unknown**: the proposal says so, the job retries with a new attempt number and a fresh token, and
the server's idempotency check turns a delivered-but-unacknowledged send into `already_sent`. A tool
error (a refused token, a bad address, Google rejecting the request) marks the proposal failed, with
the error shown and a retry button.

**Audit and Undo.** Every write, automatic or approved, goes to `action_log` with ids and links but
never message bodies. Automatic changes with an exact inverse (task created → deleted, completed →
reopened) can be undone once; pressing Undo is the owner's approval of the inverse call.

## Consequences

- Prompt injection can at worst produce a flagged card. It cannot send anything.
- Approving is one click, but the owner always sees exactly what will happen and can edit it first.
- Executing needs the worker, the hub and the key to agree; misconfiguration fails closed.
- The 5-minute token lifetime and single-use nonce bound replay. The nonce store is per hub process,
  which is enough for one hub; several hubs would need a shared store (the proposal row lock already
  prevents concurrent execution).
- Undo is limited to changes Google can reverse exactly. Sent email and sent invitations cannot be
  recalled, which is why they always need approval.
