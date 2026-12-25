import pytest
from pydantic import ValidationError

from backend.app.core.config import DEVELOPMENT_SIGNING_SECRET, Settings


def test_production_requires_strong_secret_postgres_and_secure_cookies():
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings(
            _env_file=None,
            environment="production",
            jwt_secret="short",
            database_url="postgresql://user:pass@localhost/codex",
            cookie_secure=True,
        )
    with pytest.raises(ValidationError, match="PostgreSQL"):
        Settings(
            _env_file=None,
            environment="production",
            jwt_secret="a" * 32,
            database_url="sqlite:///./codex.db",
            cookie_secure=True,
        )
    with pytest.raises(ValidationError, match="COOKIE_SECURE=true"):
        Settings(
            _env_file=None,
            environment="production",
            jwt_secret="a" * 32,
            database_url="postgresql://user:pass@localhost/codex",
            cookie_secure=False,
        )
    with pytest.raises(ValidationError, match="HTTPS frontend CORS origins"):
        Settings(
            _env_file=None,
            environment="production",
            jwt_secret="a" * 32,
            database_url="postgresql://user:pass@localhost/codex",
            cookie_secure=True,
        )


def test_valid_production_config_uses_psycopg3_url():
    settings = Settings(
        _env_file=None,
        environment="production",
        jwt_secret="s" * 32,
        database_url="postgresql://user:pass@localhost/codex",
        cookie_secure=True,
        cors_origins="https://app.codex.example",
    )
    assert settings.database_url == "postgresql+psycopg://user:pass@localhost/codex"
    assert settings.signing_secret == "s" * 32
    assert settings.secure_cookies


def test_development_uses_non_deployment_secret_and_insecure_local_cookie():
    settings = Settings(_env_file=None, environment="development", jwt_secret=None)
    assert settings.signing_secret == DEVELOPMENT_SIGNING_SECRET
    assert len(settings.signing_secret) >= 43
    assert settings.secure_cookies is False


def test_rate_limit_and_expiration_values_must_be_positive():
    with pytest.raises(ValidationError, match="must be positive"):
        Settings(_env_file=None, jwt_expire_minutes=0)
    with pytest.raises(ValidationError, match="must be positive"):
        Settings(_env_file=None, login_max_attempts=0)

    with pytest.raises(ValidationError, match="safe maximums"):
        Settings(_env_file=None, agent_max_turns=13)


def test_settings_read_environment_variables(monkeypatch):
    monkeypatch.setenv("CODEX_OS_ENVIRONMENT", "development")
    monkeypatch.setenv("CODEX_OS_JWT_EXPIRE_MINUTES", "25")
    monkeypatch.setenv("CODEX_OS_CORS_ORIGINS", "https://app.example, https://admin.example")
    settings = Settings(_env_file=None, jwt_secret=None)
    assert settings.jwt_expire_minutes == 25
    assert settings.cors_origin_list == ["https://app.example", "https://admin.example"]
