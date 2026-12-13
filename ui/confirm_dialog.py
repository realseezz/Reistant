"""Frameless Rei-themed confirmation popup for system-impacting actions."""

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.models import ActionResponse, Emotion
from ui.anchors import AnchorConfig
from ui.positioning import compute_anchored_rect, get_active_screen
from ui.theme import EMOTION_COLORS, button_qss, card_qss


class ReiConfirmPopup(QWidget):
    """Asks the user for explicit confirmation before critical actions."""

    confirmed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, anchors: AnchorConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._anchors = anchors
        self._pending_action_id: str = ""

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        container = QWidget(self)
        container.setObjectName("CardContainer")
        container.setStyleSheet(card_qss(border_color=EMOTION_COLORS[Emotion.WARNING]))

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.addWidget(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        self._title = QLabel("Onay Gerekli", container)
        self._title.setStyleSheet(
            f"color: {EMOTION_COLORS[Emotion.WARNING]}; font-size: 12px; font-weight: 700;"
        )
        self._body = QLabel("", container)
        self._body.setWordWrap(True)
        self._body.setStyleSheet("font-size: 11px;")

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Iptal", container)
        cancel_btn.setStyleSheet(button_qss(primary=False))
        cancel_btn.clicked.connect(self._on_cancel)

        confirm_btn = QPushButton("Onayla", container)
        confirm_btn.setStyleSheet(button_qss(primary=True))
        confirm_btn.clicked.connect(self._on_confirm)

        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(confirm_btn)

        layout.addWidget(self._title)
        layout.addWidget(self._body, 1)
        layout.addLayout(btn_row)

        self.resize(self._anchors.confirm_size)

    def ask(self, response: ActionResponse, figure_rect: QRect) -> None:
        self._pending_action_id = response.action_id
        self._title.setText(f"Emin misin? — {response.title}")
        self._body.setText(response.body)

        bounds = get_active_screen(pos=figure_rect.center(), widget=self).availableGeometry()
        rect = compute_anchored_rect(
            figure_rect,
            self._anchors.confirm_size,
            bounds,
            offset=self._anchors.confirm_offset,
            prefer_side="left",
        )
        self.setGeometry(rect)
        self.show()
        self.raise_()

    def _on_confirm(self) -> None:
        action_id = self._pending_action_id
        self.hide()
        if action_id:
            self.confirmed.emit(action_id)

    def _on_cancel(self) -> None:
        action_id = self._pending_action_id
        self.hide()
        if action_id:
            self.cancelled.emit(action_id)
