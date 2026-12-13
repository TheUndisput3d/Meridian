"""Meridian's agents: what each one is for, and the tools it works with."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources


@dataclass(frozen=True)
class AgentSpec:
    name: str
    title: str
    description: str
    # How this agent goes about its work (part of its system prompt).
    guide: str = ""
    # MCP servers this agent may use (wired up by the MCP host).
    servers: tuple[str, ...] = ()
    # Uses the model provider's own web search when the mode supports it.
    native_web_search: bool = False


# Every turn starts at the router. It writes nothing to the owner: it only chooses which agent gets
# the message (prompts/router.md). A router that could also answer did, in place of acting.
ROUTER = AgentSpec("router", "front desk", "Chooses which agent deals with a message.")

# The conversation agent: talks with the owner when no account is needed (prompts/front.md). It has
# no account tools, only a way to pass the message on if it turns out to need one.
FRONT = AgentSpec(
    "front",
    "conversation agent",
    "Talks with the owner when nothing has to be looked up or done in their accounts: small talk, "
    "general knowledge, something to read right here (a poem, an explanation), what Meridian can do, "
    "and what was said, done or prepared earlier in this conversation (what is waiting for approval).",
)
# Agents without account tools. They don't appear on the timeline and never get a message back.
DESK = (ROUTER.name, FRONT.name)

SPECIALISTS: dict[str, AgentSpec] = {
    spec.name: spec
    for spec in (
        AgentSpec(
            "people",
            "People agent",
            "Answers questions about the owner's contacts: who someone is, their address or number. "
            "Not needed for an email or a meeting: the mail and calendar agents look people up "
            "themselves.",
            guide=(
                "Look people up with your tools. If several people match and the owner did not say "
                "which, list them and ask."
            ),
            servers=("contacts", "memory"),
        ),
        AgentSpec(
            "mail",
            "Mail agent",
            "Searches and reads the owner's Gmail, and writes emails, replies and forwards for them. "
            "Whatever is to be told to, asked of or sent to another person is an email. The mailbox "
            "is also where to find what someone told the owner, who introduced them to whom, and "
            "what was agreed.",
            guide=(
                "An email exists only as a card: whether the owner says draft, write, prepare or send, "
                "you call send_email, and the card is where they read and edit it. An email written out "
                "in your reply has not been prepared.\n"
                "You write the whole email yourself: a subject and a complete body, from whatever the "
                "owner said, however little. If they ask for a poem, a thank-you or an apology, compose "
                "it; if they refer to text from earlier in the conversation, put that text in.\n"
                "For a reply, find the email first by searching the mailbox. Its thread id is all the "
                "reply needs: given that id and an empty `to`, the reply goes to whoever wrote the "
                "email, so nobody has to be looked up.\n"
                "An address you already have is used exactly as it is, with no lookup: one the owner "
                "wrote out, or one already found earlier in this conversation. For a name alone, find "
                "the address with the contacts tools; if several people match and the owner wants one "
                "of them, ask which. If the owner wants all of them, write to all of them."
            ),
            servers=("gmail", "contacts"),
        ),
        AgentSpec(
            "calendar",
            "Calendar agent",
            "Reads the owner's own calendar, finds free time in it, and creates, moves and cancels "
            "its events.",
            guide=(
                "Times are what the owner's clock shows, worked out from the date note in the owner's "
                "message: 2pm on 15 December is 2026-12-15T14:00. If no length is given, use the "
                "owner's usual meeting length, or 30 minutes.\n"
                "Attendees get Google's invitation when the owner approves the event, so no separate "
                "email is needed. An address the owner wrote out is used exactly as written; for a "
                "name, find the address with the contacts tools.\n"
                "To move or cancel an event, find it first and use its id."
            ),
            servers=("calendar", "contacts"),
        ),
        AgentSpec(
            "tasks",
            "Tasks agent",
            "Lists, creates, completes and deletes the owner's Google Tasks and reminders.",
            guide=(
                "Creating and completing tasks happens at once, without a card. To complete or delete a "
                "task, list the tasks first to get its id."
            ),
            servers=("tasks",),
        ),
        AgentSpec(
            "knowledge",
            "Knowledge agent",
            "Answers questions from the documents the owner uploaded (leases, contracts, notes, PDFs).",
            guide=(
                "Quote the passages you rely on, with their citation. Say so if the documents don't cover it."
            ),
            servers=("knowledge",),
        ),
        AgentSpec(
            "memory",
            "Memory agent",
            "Recalls and updates what Meridian remembers about the owner across conversations: their "
            "profile, preferences, names for people, and facts they asked it to keep. Not needed for "
            "something said earlier in this conversation: that is the conversation agent's.",
            guide="Save or change something only when the owner asks you to remember or change it.",
            servers=("memory",),
        ),
        AgentSpec(
            "research",
            "Research agent",
            "Searches the web and reads pages, for questions about the world outside the owner's "
            "accounts (places, products, news, prices).",
            guide="Give the sources you used, with links.",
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
