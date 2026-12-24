from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QVBoxLayout,
    QWidget,
)


class MainWindow(QMainWindow):
    def __init__(self, database_path: Path, log_path: Path) -> None:
        super().__init__()
        self.setWindowTitle("Codex OS")
        self.setMinimumSize(760, 520)
        self.resize(1040, 680)
        self.setStyleSheet(
            """
            QMainWindow, QWidget#root {
                background-color: #111214;
                color: #f2f3f5;
                font-family: "Segoe UI";
            }
            QLabel#eyebrow {
                color: #999da5;
                font-size: 11px;
                font-weight: 600;
                letter-spacing: 1px;
            }
            QLabel#title {
                color: #f5f6f7;
                font-size: 30px;
                font-weight: 600;
            }
            QLabel#subtitle, QLabel#detail {
                color: #a0a4ac;
                font-size: 13px;
            }
            QFrame#statusCard {
                background-color: #191a1e;
                border: 1px solid #2b2d33;
                border-radius: 10px;
            }
            QLabel#cardTitle {
                color: #e8e9ec;
                font-size: 14px;
                font-weight: 600;
            }
            """
        )

        root = QWidget()
        root.setObjectName("root")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(48, 40, 48, 40)
        layout.setSpacing(22)

        eyebrow = QLabel("PERSONAL DESKTOP ASSISTANT")
        eyebrow.setObjectName("eyebrow")
        title = QLabel("Your workspace, ready.")
        title.setObjectName("title")
        subtitle = QLabel(
            "Codex OS is running locally. Your application data stays on this device."
        )
        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)

        layout.addWidget(eyebrow)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addSpacing(12)

        cards = QHBoxLayout()
        cards.setSpacing(14)
        cards.addWidget(self._status_card("Local database", database_path))
        cards.addWidget(self._status_card("Application log", log_path))
        layout.addLayout(cards)
        layout.addStretch(1)

        footer = QLabel("FOUNDATION BUILD  ·  LOCAL STORAGE ACTIVE")
        footer.setObjectName("eyebrow")
        footer.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(footer)
        self.setCentralWidget(root)

    @staticmethod
    def _status_card(title: str, path: Path) -> QFrame:
        card = QFrame()
        card.setObjectName("statusCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        card_layout.setSpacing(8)

        heading = QLabel(title)
        heading.setObjectName("cardTitle")
        detail = QLabel(str(path))
        detail.setObjectName("detail")
        detail.setWordWrap(True)

        card_layout.addWidget(heading)
        card_layout.addWidget(detail)
        return card

