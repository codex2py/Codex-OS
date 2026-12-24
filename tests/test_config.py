from pathlib import Path

from codex_os.config import Settings


def test_settings_derive_local_paths(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)

    assert settings.database_path == tmp_path / "codex-os.sqlite3"
    assert settings.log_dir == tmp_path / "logs"


def test_settings_read_environment(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CODEX_OS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CODEX_OS_LOG_LEVEL", "DEBUG")

    settings = Settings()

    assert settings.data_dir == tmp_path
    assert settings.log_level == "DEBUG"


def test_settings_resolve_windows_default_from_environment(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("CODEX_OS_DATA_DIR", raising=False)

    settings = Settings()

    assert settings.data_dir == tmp_path / "CodexOS"

