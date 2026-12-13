"""Frameless translucent speech bubble widget anchored to the Rei figure."""

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.models import ActionResponse, Emotion
from ui.anchors import AnchorConfig
from ui.positioning import compute_anchored_rect, get_active_screen
from ui.theme import EMOTION_COLORS, TEXT_MUTED, card_qss


class ReiBubbleWidget(QWidget):
    """Displays Rei's formatted ActionResponse near the corner figure."""

    def __init__(self, anchors: AnchorConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._anchors = anchors
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

        self._container = QWidget(self)
        self._container.setObjectName("CardContainer")

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.addWidget(self._container)

        layout = QVBoxLayout(self._container)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        header = QHBoxLayout()
        self._badge = QLabel("IDLE", self._container)
        self._badge.setStyleSheet("font-size: 10px; font-weight: 700;")
        self._title = QLabel("Adachi Rei", self._container)
        self._title.setStyleSheet("font-size: 12px; font-weight: 700;")
        close_btn = QPushButton("x", self._container)
        close_btn.setFixedSize(20, 20)
        close_btn.setStyleSheet(
            f"color: {TEXT_MUTED}; background: transparent; border: none; font-weight: 700;"
        )
        close_btn.clicked.connect(self.hide)

        header.addWidget(self._badge)
        header.addSpacing(6)
        header.addWidget(self._title, 1)
        header.addWidget(close_btn)

        self._body = QLabel("", self._container)
        self._body.setWordWrap(True)
        self._body.setStyleSheet("font-size: 11px;")

        layout.addLayout(header)
        layout.addWidget(self._body, 1)

        self.resize(self._anchors.bubble_size)
        self._apply_emotion_style(Emotion.IDLE)

    def show_response(self, response: ActionResponse, figure_rect: QRect, *, timeout_ms: int = 6000) -> None:
        self._apply_emotion_style(response.emotion)
        self._badge.setText(response.emotion.value.upper())
        self._title.setText(response.title)
        self._body.setText(response.body)

        bounds = get_active_screen(pos=figure_rect.center(), widget=self).availableGeometry()
        rect = compute_anchored_rect(
            figure_rect,
            self._anchors.bubble_size,
            bounds,
            offset=self._anchors.bubble_offset,
            prefer_side="left",
        )
        self.setGeometry(rect)
        self.show()
        self.raise_()
        if timeout_ms > 0:
            self._hide_timer.start(timeout_ms)

    def _apply_emotion_style(self, emotion: Emotion) -> None:
        accent = EMOTION_COLORS.get(emotion, EMOTION_COLORS[Emotion.IDLE])
        self._container.setStyleSheet(card_qss(border_color=accent))
        self._badge.setStyleSheet(f"color: {accent}; font-size: 10px; font-weight: 700;")
