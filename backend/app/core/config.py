import secrets
from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEVELOPMENT_SIGNING_SECRET = secrets.token_urlsafe(32)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CODEX_OS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite:///./codex_os.db"
    jwt_secret: SecretStr | None = None
    jwt_expire_minutes: int = 60
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    cookie_secure: bool | None = None
    login_max_attempts: int = 5
    login_window_minutes: int = 15
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4.1-mini"
    tavily_api_key: SecretStr | None = None
    agent_max_turns: int = 8
    agent_max_tool_calls: int = 12
    agent_max_output_tokens: int = 1200
    agent_timeout_seconds: int = 90

    @field_validator("database_url", mode="before")
    @classmethod
    def use_psycopg3_for_postgres(cls, value: str) -> str:
        if isinstance(value, str) and value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    @model_validator(mode="after")
    def validate_security_configuration(self) -> "Settings":
        if self.jwt_expire_minutes <= 0:
            raise ValueError("JWT expiration must be positive")
        if self.login_max_attempts <= 0 or self.login_window_minutes <= 0:
            raise ValueError("Login rate-limit settings must be positive")
        limits = (
            self.agent_max_turns,
            self.agent_max_tool_calls,
            self.agent_max_output_tokens,
            self.agent_timeout_seconds,
        )
        if min(limits) <= 0:
            raise ValueError("Agent execution limits must be positive")
        if (
            self.agent_max_turns > 12
            or self.agent_max_tool_calls > 24
            or self.agent_max_output_tokens > 4000
            or self.agent_timeout_seconds > 300
        ):
            raise ValueError("Agent execution limits exceed safe maximums")
        if self.environment == "production":
            if self.jwt_secret is None or len(self.jwt_secret.get_secret_value().strip()) < 32:
                raise ValueError("Production requires CODEX_OS_JWT_SECRET with at least 32 characters")
            if not self.database_url.startswith(("postgresql://", "postgresql+psycopg://")):
                raise ValueError("Production requires a PostgreSQL database URL")
            if self.cookie_secure is not True:
                raise ValueError("Production requires CODEX_OS_COOKIE_SECURE=true")
            if not self.cors_origin_list or any(
                not origin.startswith("https://") for origin in self.cors_origin_list
            ):
                raise ValueError("Production requires explicit HTTPS frontend CORS origins")
        return self

    @property
    def signing_secret(self) -> str:
        if self.jwt_secret is not None and self.jwt_secret.get_secret_value():
            return self.jwt_secret.get_secret_value()
        if self.environment == "production":
            raise ValueError("Production JWT secret is not configured")
        return DEVELOPMENT_SIGNING_SECRET

    @property
    def secure_cookies(self) -> bool:
        return self.cookie_secure if self.cookie_secure is not None else self.environment == "production"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
