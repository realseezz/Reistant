"""Frameless custom title bar with SVG icon navigation tabs and window controls."""

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from ui.theme import ACCENT_ORANGE, BG_PANEL, BORDER_SUBTLE, BTN_HOVER, TEXT_MUTED, TEXT_PRIMARY

NAV_ICONS_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"
NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("Quick Tools", "nav_tools", "QT"),
    ("Performance", "nav_perf", "PF"),
    ("System Settings", "nav_system", "SY"),
    ("App Settings", "nav_settings", "AS"),
    ("Activity Log", "nav_logs", "LG"),
    ("About", "nav_about", "AB"),
)


def load_themed_svg_icon(filename: str, color: str) -> QIcon:
    """Load an SVG icon from assets/icons, substituting currentColor."""
    path = NAV_ICONS_DIR / filename
    if not path.exists():
        return QIcon()
    svg_data = path.read_text(encoding="utf-8").replace("currentColor", color).encode("utf-8")
    pm = QPixmap()
    pm.loadFromData(svg_data, "SVG")
    return QIcon(pm)


def load_nav_icon(stem: str, code: str, color: str = TEXT_MUTED) -> QIcon:
    """Load custom PNG/WEBP or themed SVG nav icon, falling back to monogram."""
    for ext in (".png", ".webp"):
        candidate = NAV_ICONS_DIR / f"{stem}{ext}"
        if candidate.exists():
            icon = QIcon(str(candidate))
            if not icon.isNull():
                return icon
    if (NAV_ICONS_DIR / f"{stem}.svg").exists():
        ic = load_themed_svg_icon(f"{stem}.svg", color)
        if not ic.isNull():
            return ic
    pm = QPixmap(24, 24)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(BG_PANEL))
    painter.setPen(QPen(QColor(BORDER_SUBTLE), 1))
    painter.drawRoundedRect(1, 1, 22, 22, 6, 6)
    painter.setPen(QColor(color))
    painter.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, code)
    painter.end()
    return QIcon(pm)


class TitleBar(QFrame):
    """Frameless custom title bar with centered icon tabs and window controls."""

    tab_clicked = Signal(int)
    update_clicked = Signal()
    minimize_clicked = Signal()
    maximize_clicked = Signal()
    close_clicked = Signal()

    def __init__(
        self,
        title: str,
        nav_items: tuple[tuple[str, str, str], ...] = NAV_ITEMS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TitleBar")
        self.setFixedHeight(36)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 0, 0)
        lay.setSpacing(6)

        badge = QLabel("R0", self)
        badge.setFixedSize(20, 20)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(
            f"background-color: {BG_PANEL}; color: {ACCENT_ORANGE}; "
            f"border: 1px solid {ACCENT_ORANGE}; border-radius: 5px; font-size: 10px; font-weight: 700;"
        )

        title_lbl = QLabel(title, self)
        title_lbl.setStyleSheet(
            f"color: {TEXT_PRIMARY}; background: transparent; border: none; font-size: 12px; font-weight: 700;"
        )

        lay.addWidget(badge)
        lay.addWidget(title_lbl)

        self._update_btn = QPushButton("", self)
        self._update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {BG_PANEL};
                color: {ACCENT_ORANGE};
                border: 1px solid {ACCENT_ORANGE};
                border-radius: 9px;
                padding: 1px 8px;
                font-size: 10px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                background-color: {ACCENT_ORANGE};
                color: {BG_PANEL};
            }}
            """
        )
        self._update_btn.hide()
        self._update_btn.clicked.connect(self.update_clicked.emit)
        lay.addWidget(self._update_btn)

        lay.addStretch(1)

        self._nav_items = nav_items
        self._tab_btns: list[QPushButton] = []
        for idx, (label, _stem, _code) in enumerate(nav_items):
            tbtn = QPushButton(self)
            tbtn.setFixedSize(32, 28)
            tbtn.setIconSize(QSize(16, 16))
            tbtn.setToolTip(label)
            tbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            tbtn.clicked.connect(lambda _c=False, i=idx: self.tab_clicked.emit(i))
            self._tab_btns.append(tbtn)
            lay.addWidget(tbtn)

        self.set_active_tab(0)
        lay.addStretch(1)

        btn_base = (
            f"QPushButton {{ background: transparent; border: none; }}"
            f"QPushButton:hover {{ background-color: {BTN_HOVER}; }}"
        )
        close_qss = (
            f"QPushButton {{ background: transparent; border: none; }}"
            f"QPushButton:hover {{ background-color: #E81123; }}"
        )

        self._icon_min = load_themed_svg_icon("win_min.svg", TEXT_PRIMARY)
        self._icon_max = load_themed_svg_icon("win_max.svg", TEXT_PRIMARY)
        self._icon_restore = load_themed_svg_icon("win_restore.svg", TEXT_PRIMARY)
        self._icon_close = load_themed_svg_icon("win_close.svg", TEXT_PRIMARY)

        min_btn = QPushButton(self)
        min_btn.setFixedSize(38, 36)
        min_btn.setIcon(self._icon_min)
        min_btn.setIconSize(QSize(13, 13))
        min_btn.setToolTip("Minimize")
        min_btn.setStyleSheet(btn_base)
        min_btn.clicked.connect(self.minimize_clicked.emit)

        self._max_btn = QPushButton(self)
        self._max_btn.setFixedSize(38, 36)
        self._max_btn.setIcon(self._icon_max)
        self._max_btn.setIconSize(QSize(13, 13))
        self._max_btn.setToolTip("Maximize / Restore")
        self._max_btn.setStyleSheet(btn_base)
        self._max_btn.clicked.connect(self.maximize_clicked.emit)

        close_btn = QPushButton(self)
        close_btn.setFixedSize(38, 36)
        close_btn.setIcon(self._icon_close)
        close_btn.setIconSize(QSize(13, 13))
        close_btn.setToolTip("Close")
        close_btn.setStyleSheet(close_qss)
        close_btn.clicked.connect(self.close_clicked.emit)

        lay.addWidget(min_btn)
        lay.addWidget(self._max_btn)
        lay.addWidget(close_btn)

    def set_active_tab(self, active_idx: int) -> None:
        for idx, tbtn in enumerate(self._tab_btns):
            active = idx == active_idx
            _label, stem, code = self._nav_items[idx]
            tbtn.setIcon(load_nav_icon(stem, code, ACCENT_ORANGE if active else TEXT_MUTED))
            if active:
                tbtn.setStyleSheet(
                    f"""
                    QPushButton {{
                        background-color: {BG_PANEL};
                        border: 1px solid {BORDER_SUBTLE};
                        border-bottom: 2px solid {ACCENT_ORANGE};
                        border-radius: 6px;
                    }}
                    """
                )
            else:
                tbtn.setStyleSheet(
                    f"""
                    QPushButton {{
                        background: transparent;
                        border: 1px solid transparent;
                        border-radius: 6px;
                    }}
                    QPushButton:hover {{
                        background-color: {BTN_HOVER};
                    }}
                    """
                )

    def set_maximized_state(self, maximized: bool) -> None:
        self._max_btn.setIcon(self._icon_restore if maximized else self._icon_max)

    def set_update_available(self, version: str | None) -> None:
        clean = str(version or "").strip()
        if clean:
            self._update_btn.setText(f"New v{clean}")
            self._update_btn.setToolTip(f"Reistant v{clean} is available. Click to update.")
            self._update_btn.show()
        else:
            self._update_btn.hide()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window().windowHandle()
            if win is not None:
                win.startSystemMove()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.maximize_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
