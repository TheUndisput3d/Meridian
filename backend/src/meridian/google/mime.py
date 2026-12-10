"""Builds the RFC 822 message Gmail's send API takes. Deterministic code, never the model."""

from __future__ import annotations

import base64
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate

from meridian.google.models import OutgoingMessage

MAX_RECIPIENTS = 20


class InvalidMessage(ValueError):
    pass


def check_address(address: str) -> str:
    address = address.strip()
    try:
        parsed = Address(addr_spec=address)
    except (ValueError, IndexError, MessageError) as error:
        # MessageError covers the header parser's own errors ("a@@b" raises HeaderParseError).
        raise InvalidMessage(f"{address!r} is not a valid email address") from error
    if not parsed.domain or "." not in parsed.domain or not parsed.username:
        raise InvalidMessage(f"{address!r} is not a valid email address")
    return parsed.addr_spec


def build_mime(message: OutgoingMessage, *, sender: str, sender_name: str = "") -> EmailMessage:
    to = [check_address(a) for a in message.to]
    cc = [check_address(a) for a in message.cc]
    if not to:
        raise InvalidMessage("An email needs at least one recipient")
    if len(to) + len(cc) > MAX_RECIPIENTS:
        raise InvalidMessage(f"At most {MAX_RECIPIENTS} recipients per email")
    if any(c in "\r\n" for c in message.subject):
        raise InvalidMessage("The subject cannot contain line breaks")
    mime = EmailMessage()
    mime["From"] = str(Address(display_name=sender_name, addr_spec=sender)) if sender_name else sender
    mime["To"] = ", ".join(to)
    if cc:
        mime["Cc"] = ", ".join(cc)
    mime["Subject"] = message.subject
    mime["Date"] = formatdate(localtime=False, usegmt=True)
    mime["Message-ID"] = message.message_id
    if message.in_reply_to:
        mime["In-Reply-To"] = message.in_reply_to
        mime["References"] = (message.references + " " + message.in_reply_to).strip()
    mime.set_content(message.body)
    return mime


def to_raw(mime: EmailMessage) -> str:
    """The base64url form Gmail's messages.send expects."""
    return base64.urlsafe_b64encode(mime.as_bytes()).decode()
