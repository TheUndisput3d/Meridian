# ADR-003: Every tool is an MCP server

- Status: accepted
- Date: 2026-11-18

## Context

The agents need Gmail, Calendar, Contacts and Tasks today, and documents, memory, web search and
third-party tools later. Tools could be plain Python functions inside the worker, or separate Model Context
Protocol servers that the worker connects to as an MCP host.

## Decision

All tools are MCP servers, built with the official `mcp` Python SDK (2.x):

- **First-party servers** (`mcp_servers/`: gmail, calendar, contacts, tasks) run together in one
  `mcp-hub` process, each at `/mcp/<name>` over Streamable HTTP (stateless, JSON responses). One process
  instead of four keeps memory low on a 6 GB machine; the servers stay independent and can be split out.
- **Official reference servers** (`mcp-server-time`, `mcp-server-fetch`) run as stdio subprocesses of the
  worker, inheriting only the SDK's minimal environment.
- `config/mcp_servers.yaml` says how to reach each server and how far to trust it;
  `agents/specs.py` says which agent may use which server. Each agent sees a handful of tools at most.
- The worker opens an `MCPHost` per run. Tool names are namespaced `server__tool`. Servers that need an
  integration (Google) are only offered while it is connected. An unreachable server is skipped, not fatal.
- The web screens (Inbox, Calendar, Tasks) read through the same servers, so there is one path to Google.

## Rules the host and servers follow

- **Annotations drive the policy.** Every first-party tool sets `readOnlyHint`, `destructiveHint`,
  `idempotentHint` and `openWorldHint`. Read-only tools run automatically; anything else needs the owner's
  confirmation (M3), whatever a third-party server claims.
- **Structured output.** Tools return Pydantic models (MCP structured content), so results are typed and
  compact; the host prunes nulls before a model sees them.
- **Errors are actionable.** A failure is an MCP tool error (`isError`) that says what to do next
  ("reconnect Google in Settings; do not retry", "use ISO dates like 2026-12-07"), never an empty result.
- **Untrusted content is marked.** Results from servers flagged `untrusted_content` (mail, calendar,
  fetched pages) are wrapped in `<untrusted_content source=...>` and the prompts say to treat them as data.
- **Least privilege.** The hub has no database credentials, model keys or app secret. It is reachable only
  on the private network with a service token checked in constant time, with DNS-rebinding protection.
  Google refresh tokens stay in the API; the hub gets short-lived access tokens.
- **SSRF guard.** For servers marked `public_urls_only` (fetch), the host resolves the `url` argument and
  refuses private, loopback, link-local and other non-global addresses before calling the tool.

## Consequences

- Tools are reusable from any MCP client (Claude Desktop, Claude Code, MCP Inspector) and testable on their
  own with the SDK's in-memory client.
- Approval can be enforced inside the servers, not just in the agent loop (M3: signed approval tokens).
- Cost: an HTTP hop per tool call and a per-run connection setup (a few milliseconds on the compose
  network), and more moving parts than in-process functions.
- The DNS check in the SSRF guard has a time-of-check/time-of-use gap; container network policy is the
  second line of defence.
