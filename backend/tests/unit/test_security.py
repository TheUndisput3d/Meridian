from meridian.core.rate_limit import SlidingWindowLimiter
from meridian.core.security import (
    constant_time_equals,
    csrf_token_for,
    hash_password,
    new_token,
    sha256_hex,
    verify_password,
)


def test_password_round_trip() -> None:
    stored = hash_password("correct horse battery staple")
    assert stored.startswith("$argon2")
    assert verify_password(stored, "correct horse battery staple")
    assert not verify_password(stored, "wrong password")


def test_missing_user_never_verifies() -> None:
    assert not verify_password(None, "meridian-timing-equalizer")


def test_garbage_hash_does_not_raise() -> None:
    assert not verify_password("not-a-hash", "anything")


def test_tokens_are_unique_and_hash_deterministically() -> None:
    a, b = new_token(), new_token()
    assert a != b
    assert len(a) >= 43
    assert sha256_hex(a) == sha256_hex(a)
    assert len(sha256_hex(a)) == 64


def test_csrf_token_is_bound_to_session_and_secret() -> None:
    token = csrf_token_for("session-1", "secret")
    assert constant_time_equals(token, csrf_token_for("session-1", "secret"))
    assert token != csrf_token_for("session-2", "secret")
    assert token != csrf_token_for("session-1", "other-secret")


def test_rate_limiter_blocks_then_recovers_after_window() -> None:
    now = [0.0]
    limiter = SlidingWindowLimiter(limit=2, window_seconds=10, clock=lambda: now[0])
    assert limiter.allow("ip")
    assert limiter.allow("ip")
    assert not limiter.allow("ip")
    assert limiter.allow("other-ip")
    now[0] = 10.5
    assert limiter.allow("ip")
