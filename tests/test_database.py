from pathlib import Path

from sqlalchemy import select

from codex_os.database import AppSetting, create_session_factory, initialize_database


def test_database_initializes_and_persists_settings(tmp_path: Path) -> None:
    database_path = tmp_path / "nested folder" / "codex os.sqlite3"
    engine = initialize_database(database_path)
    session_factory = create_session_factory(engine)

    with session_factory() as session:
        session.add(AppSetting(key="theme", value="dark"))
        session.commit()

    engine.dispose()
    reopened_engine = initialize_database(database_path)
    reopened_session_factory = create_session_factory(reopened_engine)

    with reopened_session_factory() as session:
        setting = session.scalar(select(AppSetting).where(AppSetting.key == "theme"))

    reopened_engine.dispose()

    assert database_path.is_file()
    assert setting is not None
    assert setting.value == "dark"

