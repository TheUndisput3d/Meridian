import os
import time

import pytest

from meridian.core.crypto import DecryptionError, TokenCipher, sign, verify


def test_round_trip_and_fresh_nonces() -> None:
    cipher = TokenCipher(os.urandom(32))
    a = cipher.encrypt("refresh-token", aad="google:refresh:alex@example.com")
    b = cipher.encrypt("refresh-token", aad="google:refresh:alex@example.com")
    assert a != b
    assert cipher.decrypt(a, aad="google:refresh:alex@example.com") == "refresh-token"


def test_wrong_aad_key_or_tampering_fails() -> None:
    key = os.urandom(32)
    blob = TokenCipher(key).encrypt("secret", aad="row:1")
    with pytest.raises(DecryptionError):
        TokenCipher(key).decrypt(blob, aad="row:2")
    with pytest.raises(DecryptionError):
        TokenCipher(os.urandom(32)).decrypt(blob, aad="row:1")
    with pytest.raises(DecryptionError):
        TokenCipher(key).decrypt(blob[:-1] + bytes([blob[-1] ^ 1]), aad="row:1")


def test_key_from_text_and_length_check() -> None:
    assert TokenCipher.from_text("A" * 43)  # 32 bytes of url-safe base64
    with pytest.raises(ValueError, match="32 bytes"):
        TokenCipher(b"short")


def test_signed_payloads() -> None:
    token = sign({"state": "abc"}, "s" * 40, purpose="oauth", ttl_seconds=60)
    assert verify(token, "s" * 40, purpose="oauth")["state"] == "abc"
    assert verify(token, "s" * 40, purpose="other") is None
    assert verify(token, "x" * 40, purpose="oauth") is None
    assert verify(token.replace(".", "x.", 1), "s" * 40, purpose="oauth") is None
    assert verify("garbage", "s" * 40, purpose="oauth") is None


def test_signed_payloads_expire(monkeypatch) -> None:
    token = sign({}, "s" * 40, purpose="oauth", ttl_seconds=10)
    monkeypatch.setattr(time, "time", lambda: 10**12)
    assert verify(token, "s" * 40, purpose="oauth") is None
