"""Approval tokens: proof that the owner approved this exact tool call.

Outward-facing tools (sending mail, writing a calendar shared with other people) refuse to run without
one. The worker's executor mints a token only after it has checked, in the database, that the owner
approved the proposal with exactly these arguments. The token is an HMAC over the server, tool,
arguments hash, proposal id and attempt, valid for a few minutes and accepted once. A prompt-injected
agent, or anything else that can reach the hub, cannot perform these actions without the signing key,
which only the API and worker hold.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from meridian.core.crypto import sign, verify

PURPOSE = "mcp-approval"
TTL_SECONDS = 300
TOKEN_ARGUMENT = "approval_token"  # noqa: S105 - an argument name, not a secret


def arguments_hash(server: str, tool: str, arguments: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON of the call (the token itself excluded)."""
    clean = {k: v for k, v in arguments.items() if k != TOKEN_ARGUMENT}
    canonical = json.dumps(
        {"server": server, "tool": tool, "arguments": clean},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def mint(
    key: str, *, proposal_id: uuid.UUID, attempt: int, server: str, tool: str, arguments: dict[str, Any]
) -> str:
    payload = {
        "pid": str(proposal_id),
        "att": attempt,
        "srv": server,
        "tool": tool,
        "h": arguments_hash(server, tool, arguments),
    }
    return sign(payload, key, purpose=PURPOSE, ttl_seconds=TTL_SECONDS)


@dataclass(frozen=True)
class Approval:
    proposal_id: uuid.UUID
    attempt: int

    @property
    def message_id(self) -> str:
        """The RFC 822 Message-ID for a send: stable across attempts, so a retry is detectable."""
        return f"<{self.proposal_id}@meridian.local>"

    @property
    def event_id(self) -> str:
        """A Calendar event id (base32hex alphabet): stable across attempts, so a retry conflicts."""
        return self.proposal_id.hex


class ApprovalVerifier:
    """Checks tokens inside the MCP servers and remembers the ones already used."""

    def __init__(self, key: str | None) -> None:
        self._key = key
        self._used: dict[str, float] = {}

    def check(self, server: str, tool: str, arguments: dict[str, Any]) -> Approval:
        if not self._key:
            raise ToolError("Actions are disabled: APPROVAL_SIGNING_KEY is not configured on the MCP hub.")
        token = arguments.get(TOKEN_ARGUMENT) or ""
        if not token:
            raise ToolError(
                "This action needs the owner's approval. Propose it and let the owner confirm it; "
                "do not call this tool directly."
            )
        payload = verify(token, self._key, purpose=PURPOSE)
        if payload is None:
            # The owner did approve, and the approval did not verify here. Said as what it is:
            # reported as a missing approval, it led the assistant to prepare the same card again.
            raise ToolError(
                "The owner's approval could not be verified, so nothing was carried out. The approval "
                "has expired, or Meridian's tool server and app do not share the same approval key "
                "(APPROVAL_SIGNING_KEY). This is a fault in Meridian's setup, not in the email or "
                "event; approving the same card again will fail the same way until it is fixed."
            )
        if payload.get("srv") != server or payload.get("tool") != tool:
            raise ToolError("The approval was given for a different action.")
        if payload.get("h") != arguments_hash(server, tool, arguments):
            raise ToolError("The arguments differ from what the owner approved.")
        nonce = f"{payload['pid']}:{payload['att']}"
        now = time.time()
        self._used = {n: exp for n, exp in self._used.items() if exp > now}
        if nonce in self._used:
            raise ToolError("This approval was already used.")
        self._used[nonce] = float(payload["exp"])
        return Approval(proposal_id=uuid.UUID(payload["pid"]), attempt=int(payload["att"]))
