import os
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_data_dir() -> Path:
    local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return local_app_data / "CodexOS"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CODEX_OS_",
        case_sensitive=False,
        extra="ignore",
    )

    data_dir: Path = Field(default_factory=default_data_dir)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @property
    def database_path(self) -> Path:
        return self.data_dir / "codex-os.sqlite3"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

