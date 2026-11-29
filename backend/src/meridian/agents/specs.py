"""The specialist agents and what they are for."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources


@dataclass(frozen=True)
class AgentSpec:
    name: str
    title: str
    description: str
    # MCP servers this agent may use (wired up by the MCP host).
    servers: tuple[str, ...] = ()
    # Uses the model provider's own web search when the mode supports it.
    native_web_search: bool = False


SPECIALISTS: dict[str, AgentSpec] = {
    spec.name: spec
    for spec in (
        AgentSpec(
            "people",
            "People agent",
            'Resolves who the owner means ("Dana", "my landlord") to exact contacts and email addresses, '
            "using contacts, recent correspondents and remembered aliases.",
            servers=("contacts", "memory"),
        ),
        AgentSpec(
            "mail",
            "Mail agent",
            "Searches and reads the owner's Gmail, summarises threads, and drafts emails and replies.",
            servers=("gmail", "contacts"),
        ),
        AgentSpec(
            "calendar",
            "Calendar agent",
            "Reads the owner's calendar, finds free time, and prepares new, moved or cancelled events.",
            servers=("calendar", "time"),
        ),
        AgentSpec(
            "tasks",
            "Tasks agent",
            "Lists, creates and completes the owner's Google Tasks.",
            servers=("tasks",),
        ),
        AgentSpec(
            "knowledge",
            "Knowledge agent",
            "Answers questions from the owner's uploaded documents, citing the passages used.",
            servers=("knowledge",),
        ),
        AgentSpec(
            "memory",
            "Memory agent",
            "Recalls and updates what Meridian knows about the owner: profile, preferences and facts.",
            servers=("memory",),
        ),
        AgentSpec(
            "research",
            "Research agent",
            "Searches the web and reads pages to answer questions that need current public information, "
            "citing sources.",
            servers=("search", "fetch"),
            native_web_search=True,
        ),
        AgentSpec(
            "integrations",
            "Integrations agent",
            "Uses the other apps and services the owner connected in Settings (their own MCP servers, "
            "e.g. Notion, GitHub, a home server).",
            servers=(),  # assigned per run: every approved bring-your-own server
        ),
    )
}


def prompt(name: str) -> str:
    return resources.files("meridian.agents").joinpath("prompts", f"{name}.md").read_text(encoding="utf-8")
