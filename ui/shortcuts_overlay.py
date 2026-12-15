"""Frameless, slightly dimmed quick-launch overlay for File Shortcuts only."""

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPixmap
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.tools import ShortcutsStore
from platform_layer.windows import force_foreground_window, unlock_cursor
from ui.folder_shortcuts import CustomFolderShortcutsWidget
from ui.positioning import get_active_screen
from ui.theme import ACCENT_ORANGE, BG_PANEL, BORDER_SUBTLE, TEXT_MUTED, TEXT_PRIMARY

_TILE_SIZE = 84
_MAX_COLS = 5


class QuickShortcutsOverlay(QWidget):
    """Full-screen dimmed backdrop showing only File Shortcuts (no Add button)."""

    launch_requested = Signal(str)

    def __init__(self, store: ShortcutsStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = store

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._container = QWidget(self)
        self._container.setStyleSheet("background: transparent;")
        self._grid = QGridLayout(self._container)
        self._grid.setContentsMargins(12, 12, 12, 12)
        self._grid.setSpacing(14)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self._container, 0, Qt.AlignmentFlag.AlignCenter)

    def refresh_tiles(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        items = self._store.list_shortcuts()
        if not items:
            empty = QLabel("No shortcuts configured (Esc to close)", self._container)
            empty.setStyleSheet(
                f"color: {TEXT_PRIMARY}; background-color: rgba(20, 22, 26, 210); "
                f"border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; padding: 12px 18px; font-weight: 600;"
            )
            self._grid.addWidget(empty, 0, 0)
            return

        cols = min(_MAX_COLS, max(1, len(items)))
        for idx, entry in enumerate(items):
            tile = self._build_tile(entry["name"], entry["target"], entry.get("icon", ""))
            self._grid.addWidget(tile, idx // cols, idx % cols)

    def _build_tile(self, name: str, target: str, icon_path: str) -> QWidget:
        wrap = QWidget(self._container)
        wrap.setFixedWidth(_TILE_SIZE + 8)
        wrap.setStyleSheet("background: transparent;")
        wlay = QVBoxLayout(wrap)
        wlay.setContentsMargins(0, 0, 0, 0)
        wlay.setSpacing(6)
        wlay.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        btn = QPushButton(wrap)
        btn.setFixedSize(_TILE_SIZE, _TILE_SIZE)
        btn.setToolTip(f"{name}\n{target}")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _checked=False, n=name: self._on_tile_clicked(n))
        btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {BG_PANEL};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 12px;
                padding: 0px;
                color: {TEXT_PRIMARY};
                font-size: 20px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                border: 2px solid {ACCENT_ORANGE};
            }}
            """
        )

        pix = QPixmap(icon_path) if icon_path and Path(icon_path).exists() else QPixmap()
        if not pix.isNull():
            rounded = CustomFolderShortcutsWidget._rounded_square_pixmap(pix, _TILE_SIZE - 4, radius=11)
            btn.setIcon(QIcon(rounded))
            btn.setIconSize(QSize(_TILE_SIZE - 4, _TILE_SIZE - 4))
        else:
            btn.setText(name[:2].upper())

        cap = QLabel(name, wrap)
        cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cap.setWordWrap(False)
        cap.setStyleSheet(
            f"color: {TEXT_PRIMARY}; background-color: rgba(15, 17, 21, 180); "
            "border-radius: 4px; padding: 2px 6px; font-size: 11px; font-weight: 600;"
        )
        metrics = cap.fontMetrics()
        cap.setText(metrics.elidedText(name, Qt.TextElideMode.ElideRight, _TILE_SIZE + 4))

        wlay.addWidget(btn)
        wlay.addWidget(cap)
        return wrap

    def _on_tile_clicked(self, name: str) -> None:
        self.hide()
        self.launch_requested.emit(name)

    def open_launcher(self) -> None:
        self.refresh_tiles()
        screen = get_active_screen()
        self.setGeometry(screen.geometry())
        unlock_cursor()
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        force_foreground_window(int(self.winId()))

    def toggle_launcher(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.open_launcher()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 50))
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self._container.geometry().contains(event.pos()):
            self.hide()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)
