import pytest
from pydantic import SecretStr, ValidationError

from meridian.settings import Settings


def test_defaults_are_safe_for_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    settings = Settings(_env_file=None)
    assert settings.environment == "development"
    assert not settings.is_production


@pytest.mark.parametrize("environment", ["production", "demo"])
def test_dev_secret_is_rejected_outside_development(environment: str) -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(_env_file=None, environment=environment)


def test_short_secret_is_rejected_in_production() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(_env_file=None, environment="production", secret_key=SecretStr("too-short"))


def test_long_random_secret_is_accepted_in_production() -> None:
    settings = Settings(
        _env_file=None,
        environment="production",
        secret_key=SecretStr("x" * 48),
        token_encryption_key=SecretStr("A" * 43),
    )
    assert settings.is_production


def test_production_requires_a_token_encryption_key() -> None:
    with pytest.raises(ValidationError, match="TOKEN_ENCRYPTION_KEY"):
        Settings(_env_file=None, environment="production", secret_key=SecretStr("x" * 48))
