import os
import subprocess
import sys
from pathlib import Path


def test_application_starts_creates_storage_and_logs_exit(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[1]
    script = """
import sys
from PySide6.QtCore import QTimer
import codex_os.app as app

windows = []

class ClosingWindow(app.MainWindow):
    def __init__(self, database_path, log_path):
        super().__init__(database_path, log_path)
        self.was_visible = False

        def close_after_check():
            self.was_visible = self.isVisible()
            self.close()

        windows.append(self)
        QTimer.singleShot(100, close_after_check)

app.MainWindow = ClosingWindow
sys.argv = ["codex-os"]
exit_code = app.main()
assert exit_code == 0
assert windows[0].was_visible
raise SystemExit(exit_code)
"""
    environment = os.environ.copy()
    environment["CODEX_OS_DATA_DIR"] = str(tmp_path)
    environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["PYTHONPATH"] = os.pathsep.join(
        [str(project_root / "src"), environment.get("PYTHONPATH", "")]
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project_root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    log_path = tmp_path / "logs" / "codex-os.log"
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "codex-os.sqlite3").is_file()
    assert log_path.is_file()
    log_contents = log_path.read_text(encoding="utf-8")
    assert "Starting Codex OS" in log_contents
    assert "Codex OS exited with code 0" in log_contents
