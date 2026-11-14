"""Encryption at rest for secrets Meridian must keep (Google refresh tokens), and signed payloads."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class DecryptionError(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class TokenCipher:
    """AES-256-GCM with a random 96-bit nonce per message.

    ``aad`` binds a ciphertext to where it is stored (e.g. "google:refresh:alex@example.com"), so a
    value copied into another row or column fails to decrypt.
    """

    def __init__(self, key: bytes) -> None:
        if len(key) != 32:
            raise ValueError("The encryption key must be 32 bytes")
        self._aead = AESGCM(key)

    @classmethod
    def from_text(cls, text: str) -> TokenCipher:
        """A key as url-safe base64 (what `make env` writes)."""
        return cls(_unb64(text))

    @classmethod
    def derived(cls, secret: str, purpose: str) -> TokenCipher:
        """A key derived from another secret; only for development and tests."""
        return cls(hashlib.sha256(f"{purpose}:{secret}".encode()).digest())

    def encrypt(self, plaintext: str, *, aad: str) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aead.encrypt(nonce, plaintext.encode(), aad.encode())

    def decrypt(self, blob: bytes, *, aad: str) -> str:
        try:
            return self._aead.decrypt(blob[:12], blob[12:], aad.encode()).decode()
        except (InvalidTag, ValueError) as error:
            raise DecryptionError(
                "Could not decrypt: wrong key, or the value was moved or altered"
            ) from error


def sign(payload: dict[str, Any], secret: str, *, purpose: str, ttl_seconds: int) -> str:
    """A tamper-proof, expiring token carrying ``payload`` (readable by anyone who has it)."""
    body = _b64(
        json.dumps({**payload, "exp": int(time.time()) + ttl_seconds}, separators=(",", ":")).encode()
    )
    mac = hmac.new(f"{purpose}:{secret}".encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(mac)}"


def verify(token: str, secret: str, *, purpose: str) -> dict[str, Any] | None:
    """The payload if the token is authentic, for this purpose, and not expired; otherwise None."""
    body, _, mac = token.partition(".")
    expected = hmac.new(f"{purpose}:{secret}".encode(), body.encode(), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(_unb64(mac), expected):
            return None
        payload: dict[str, Any] = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if payload.get("exp", 0) < time.time():
        return None
    return payload
