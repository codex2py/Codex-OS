import logging
import sys

from PySide6.QtWidgets import QApplication

from codex_os.config import Settings
from codex_os.database import initialize_database
from codex_os.logging_config import configure_logging
from codex_os.ui.main_window import MainWindow

logger = logging.getLogger(__name__)


def main() -> int:
    settings = Settings()
    configure_logging(settings.log_dir, settings.log_level)
    logger.info("Starting Codex OS")
    engine = initialize_database(settings.database_path)

    try:
        application = QApplication(sys.argv)
        application.setApplicationName("Codex OS")
        window = MainWindow(settings.database_path, settings.log_dir / "codex-os.log")
        window.show()
        exit_code = application.exec()
        logger.info("Codex OS exited with code %s", exit_code)
        return exit_code
    finally:
        engine.dispose()
        logging.shutdown()

