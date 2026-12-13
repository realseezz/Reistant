"""Windowed desktop assistant UI: left sidebar, center pages, right Rei panel."""

from collections.abc import Callable
import hashlib
import html
from pathlib import Path
import sys
from typing import Any
import uuid

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, QTime, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from core.identity import APP_NAME, APP_VERSION, LEGAL_NOTICE_FULL, LEGAL_NOTICE_SHORT, format_rei_response
from core.logger import ActivityLogger
from core.models import ActionResponse, Emotion
from core.tools import AppSettingsStore, NotesStore, ProfilesStore, ShortcutsStore
from platform_layer.base import SystemBackend
from ui.folder_shortcuts import CustomFolderShortcutsWidget
from ui.notes_widget import QuickNotesWidget
from ui.overlay_widget import OverlayPositionEditorDialog
from ui.perf_page import PerformanceMonitorPage
from ui.theme import (
    ACCENT_ORANGE,
    BG_DARK,
    BG_PANEL,
    BG_SIDEBAR,
    BORDER_SUBTLE,
    BTN_HOVER,
    EMOTION_COLORS,
    PRIMARY_FG,
    TEXT_MUTED,
    TEXT_PRIMARY,
    THEME_NAMES,
    button_qss,
    format_feedback_html,
    make_button,
)


_NAV_ICONS_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"
_NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("Quick Tools", "nav_tools", "QT"),
    ("Performance", "nav_perf", "PF"),
    ("System Settings", "nav_system", "SY"),
    ("App Settings", "nav_settings", "AS"),
    ("Activity Log", "nav_logs", "LG"),
    ("About", "nav_about", "AB"),
)


def _load_nav_icon(stem: str, code: str, color: str = TEXT_MUTED) -> QIcon:
    svg_path = _NAV_ICONS_DIR / f"{stem}.svg"
    for ext in (".png", ".webp"):
        candidate = _NAV_ICONS_DIR / f"{stem}{ext}"
        if candidate.exists():
            icon = QIcon(str(candidate))
            if not icon.isNull():
                return icon
    if svg_path.exists():
        ic = _load_themed_svg_icon(f"{stem}.svg", color)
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


class _ClickableImageLabel(QLabel):
    """Frameless image label emitting clicked() on left-click and right_clicked() on right-click."""

    clicked = Signal()
    right_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("background: transparent; border: none; padding: 0px;")

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.right_clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class _ImagePreviewDialog(QDialog):
    """Centered proportional image preview; closes on click or Esc."""

    def __init__(self, img, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)

        screen = QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen is not None else self.geometry()
        max_w = max(320, int(geo.width() * 0.80))
        max_h = max(240, int(geo.height() * 0.80))

        pm = QPixmap.fromImage(img)
        if pm.width() > max_w or pm.height() > max_h:
            pm = pm.scaled(max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel(self)
        lbl.setPixmap(pm)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(
            f"background-color: {BG_PANEL}; border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; padding: 6px;"
        )
        lay.addWidget(lbl)
        self.adjustSize()
        self.move(
            geo.x() + (geo.width() - self.width()) // 2,
            geo.y() + (geo.height() - self.height()) // 2,
        )

    def mousePressEvent(self, _event) -> None:  # type: ignore[override]
        self.accept()


class _SquareCropWidget(QWidget):
    """Interactive 1:1 square cropper inside Rei's right panel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._orig = QImage()
        self._pm = QPixmap()
        self._sel = QRect(0, 0, 64, 64)
        self._mode = ""  # "" | "move" | "resize"
        self._press_pos = QPoint()
        self._start_sel = QRect()
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_image(self, img: QImage) -> None:
        self._orig = img
        self._pm = QPixmap.fromImage(img).scaled(
            280, 155, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        w, h = max(24, self._pm.width()), max(24, self._pm.height())
        self.setFixedSize(w, h)
        side = max(24, int(min(w, h) * 0.8))
        self._sel = QRect((w - side) // 2, (h - side) // 2, side, side)
        self.update()

    def cropped_image(self) -> QImage:
        if self._orig.isNull() or self._pm.isNull():
            return self._orig
        sx = self._orig.width() / max(1, self._pm.width())
        sy = self._orig.height() / max(1, self._pm.height())
        ox = max(0, int(round(self._sel.x() * sx)))
        oy = max(0, int(round(self._sel.y() * sy)))
        oside = max(1, int(round(self._sel.width() * min(sx, sy))))
        oside = min(oside, self._orig.width() - ox, self._orig.height() - oy)
        return self._orig.copy(ox, oy, oside, oside)

    def _br_handle(self) -> QRect:
        return QRect(self._sel.right() - 9, self._sel.bottom() - 9, 12, 12)

    def paintEvent(self, _event) -> None:
        if self._pm.isNull():
            return
        p = QPainter(self)
        p.drawPixmap(0, 0, self._pm)
        dim = QColor(0, 0, 0, 135)
        w, h = self.width(), self.height()
        r = self._sel
        p.fillRect(0, 0, w, r.top(), dim)
        p.fillRect(0, r.bottom() + 1, w, h - r.bottom() - 1, dim)
        p.fillRect(0, r.top(), r.left(), r.height(), dim)
        p.fillRect(r.right() + 1, r.top(), w - r.right() - 1, r.height(), dim)
        p.setPen(QPen(QColor(ACCENT_ORANGE), 2))
        p.drawRect(r)
        p.fillRect(QRect(r.right() - 7, r.bottom() - 7, 8, 8), QColor(ACCENT_ORANGE))

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.pos()
            if self._br_handle().contains(pos):
                self._mode = "resize"
            elif self._sel.contains(pos):
                self._mode = "move"
            else:
                self._mode = ""
            self._press_pos = pos
            self._start_sel = QRect(self._sel)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        pos = event.pos()
        if not self._mode:
            if self._br_handle().contains(pos):
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            elif self._sel.contains(pos):
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        dx = pos.x() - self._press_pos.x()
        dy = pos.y() - self._press_pos.y()
        if self._mode == "move":
            nx = max(0, min(self._start_sel.x() + dx, self.width() - self._start_sel.width()))
            ny = max(0, min(self._start_sel.y() + dy, self.height() - self._start_sel.height()))
            self._sel.moveTo(nx, ny)
        elif self._mode == "resize":
            delta = dx if abs(dx) >= abs(dy) else dy
            max_side = min(self.width() - self._start_sel.x(), self.height() - self._start_sel.y())
            side = max(24, min(max_side, self._start_sel.width() + delta))
            self._sel.setSize(QSize(side, side))
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._mode = ""
            event.accept()
            return
        super().mouseReleaseEvent(event)


def _load_themed_svg_icon(filename: str, color: str) -> QIcon:
    path = _NAV_ICONS_DIR / filename
    if not path.exists():
        return QIcon()
    svg_data = path.read_text(encoding="utf-8").replace("currentColor", color).encode("utf-8")
    pm = QPixmap()
    pm.loadFromData(svg_data, "SVG")
    return QIcon(pm)


class _TitleBar(QFrame):
    """Frameless custom title bar with icon navigation tabs and window controls."""

    tab_clicked = Signal(int)
    minimize_clicked = Signal()
    maximize_clicked = Signal()
    close_clicked = Signal()

    def __init__(
        self,
        title: str,
        nav_items: tuple[tuple[str, str, str], ...],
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
        lay.addStretch(1)

        self._nav_items = nav_items
        self._tab_btns: list[QPushButton] = []
        for idx, (label, stem, code) in enumerate(nav_items):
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

        self._icon_min = _load_themed_svg_icon("win_min.svg", TEXT_PRIMARY)
        self._icon_max = _load_themed_svg_icon("win_max.svg", TEXT_PRIMARY)
        self._icon_restore = _load_themed_svg_icon("win_restore.svg", TEXT_PRIMARY)
        self._icon_close = _load_themed_svg_icon("win_close.svg", TEXT_PRIMARY)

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
            tbtn.setIcon(_load_nav_icon(stem, code, ACCENT_ORANGE if active else TEXT_MUTED))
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


class _AutoHeightStack(QStackedWidget):
    """Stacked widget reporting only the active page's size hints so scrollbars only appear when needed."""

    def sizeHint(self) -> QSize:
        cur = self.currentWidget()
        return cur.sizeHint() if cur is not None else super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        cur = self.currentWidget()
        return cur.minimumSizeHint() if cur is not None else super().minimumSizeHint()


class MainControlPanel(QWidget):
    """Main windowed application with left nav, center pages, and right Rei panel."""

    action_requested = Signal(str, object)
    confirm_accepted = Signal(str)
    confirm_rejected = Signal(str)
    local_feedback = Signal(object)
    restart_requested = Signal()
    overlay_toggled = Signal(bool)
    overlay_pos_saved = Signal()
    overlay_sync_needed = Signal()
    alarm_triggered = Signal(str)

    def __init__(
        self,
        backend: SystemBackend,
        shortcuts: ShortcutsStore,
        logger: ActivityLogger | None = None,
        notes: NotesStore | None = None,
        settings: AppSettingsStore | None = None,
        profiles: ProfilesStore | None = None,
        local_runner: Callable[[str, Callable[[], ActionResponse]], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._shortcuts = shortcuts
        self._notes = notes or NotesStore()
        self._settings = settings or AppSettingsStore()
        self._profiles = profiles or ProfilesStore()
        self._sleep_prevent_active = False
        self._captured_plan = ""
        self._captured_sleep = False
        self._pf_is_edit = False
        self._logger = logger or ActivityLogger()
        self._local_runner = local_runner
        self._pending_confirm_id = ""
        self._is_busy = False
        self._working_action_id = ""
        self._last_nav_index = 0
        self._nav_guard = False
        self._bento_groups: list[tuple[QGridLayout, tuple[QWidget, ...]]] = []
        self._bento_two_col: bool | None = None
        self._power_timer = QTimer(self)
        self._power_timer.setInterval(1000)
        self._power_timer.timeout.connect(self._on_power_timer_tick)
        self._power_timer_remaining = 0
        self._power_timer_mode = ""
        self._pending_shutdown_minutes = 0
        self._note_alarm_timer = QTimer(self)
        self._note_alarm_timer.setInterval(1000)
        self._note_alarm_timer.timeout.connect(self._on_note_alarm_tick)
        self._clipboard_history: list[dict[str, Any]] = []
        QGuiApplication.clipboard().dataChanged.connect(self._on_clipboard_changed)
        self._on_clipboard_changed()

        self.setWindowTitle(APP_NAME)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self._apply_theme()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._title_bar = _TitleBar(APP_NAME, _NAV_ITEMS, self)
        self._title_bar.tab_clicked.connect(self._on_nav_changed)
        self._title_bar.minimize_clicked.connect(self.showMinimized)
        self._title_bar.maximize_clicked.connect(self._toggle_maximize)
        self._title_bar.close_clicked.connect(self._on_title_close)
        outer.addWidget(self._title_bar)

        root = QHBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._rei_panel = self._build_rei_panel()
        self._center_scroll = QScrollArea(self)
        self._center_scroll.setWidgetResizable(True)
        self._center_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._center_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._center_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._center_scroll.setViewportMargins(0, 0, 4, 0)
        self._center_scroll.setWidget(self._build_center_pages())

        root.addWidget(self._center_scroll, 1)
        root.addWidget(self._rei_panel)
        outer.addLayout(root, 1)

        self._two_col_threshold = self._measure_center_min_width(two_col=True)
        self._one_col_min_w = self._measure_center_min_width(two_col=False)
        min_w = max(self._one_col_min_w + self._rei_panel.width(), 720)
        self.setMinimumSize(min_w, 540)
        self._sync_note_alarm_timer()
        default_2col_w = self._two_col_threshold + self._rei_panel.width() + 24
        self.resize(max(self.minimumWidth(), default_2col_w), 740)
        self._reflow_bento_pages()
        self._resize_cursor_active = False
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
            self._title_bar.set_maximized_state(False)
        else:
            self.showMaximized()
            self._title_bar.set_maximized_state(True)

    def _on_title_close(self) -> None:
        self._perf_page.set_monitoring_active(False)
        if self._settings.get_minimize_on_close():
            self.hide()
        else:
            QApplication.quit()

    def _edges_at(self, global_pos: QPoint) -> Qt.Edge:
        local = self.mapFromGlobal(global_pos)
        w, h = self.width(), self.height()
        b = 7
        edges = Qt.Edge(0)
        if local.x() < b:
            edges |= Qt.Edge.LeftEdge
        elif local.x() >= w - b:
            edges |= Qt.Edge.RightEdge
        if local.y() < b:
            edges |= Qt.Edge.TopEdge
        elif local.y() >= h - b:
            edges |= Qt.Edge.BottomEdge
        return edges

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        etype = event.type()
        if etype in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress) and self.isVisible() and not self.isMaximized():
            if isinstance(obj, QWidget) and obj.window() is self:
                edges = self._edges_at(QCursor.pos())
                if etype == QEvent.Type.MouseMove:
                    if edges:
                        if edges in (Qt.Edge.TopEdge | Qt.Edge.LeftEdge, Qt.Edge.BottomEdge | Qt.Edge.RightEdge):
                            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
                        elif edges in (Qt.Edge.TopEdge | Qt.Edge.RightEdge, Qt.Edge.BottomEdge | Qt.Edge.LeftEdge):
                            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
                        elif edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
                            self.setCursor(Qt.CursorShape.SizeHorCursor)
                        else:
                            self.setCursor(Qt.CursorShape.SizeVerCursor)
                        self._resize_cursor_active = True
                    elif self._resize_cursor_active:
                        self.unsetCursor()
                        self._resize_cursor_active = False
                elif etype == QEvent.Type.MouseButtonPress and edges and event.button() == Qt.MouseButton.LeftButton:
                    win = self.windowHandle()
                    if win is not None:
                        win.startSystemResize(edges)
                        return True
        return super().eventFilter(obj, event)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._perf_page.set_monitoring_active(False)
        if event.spontaneous():
            if self._settings.get_minimize_on_close():
                event.ignore()
                self.hide()
            else:
                event.accept()
                QApplication.quit()
        else:
            event.accept()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._sync_perf_timer()
        self._reflow_bento_pages()
        if self._pages.currentWidget() is self._system_page:
            self._refresh_system_live_state()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        self._perf_page.set_monitoring_active(False)
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._reflow_bento_pages()

    def _apply_column_mode(self, two_col: bool) -> None:
        self._perf_page.set_two_columns(two_col)
        if self._bento_two_col is two_col:
            return
        self._bento_two_col = two_col
        for grid, cards in self._bento_groups:
            while grid.count():
                grid.takeAt(0)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1 if two_col else 0)
            if len(cards) == 4:
                top_left, top_right, bottom_left, bottom_right = cards
                if two_col:
                    grid.addWidget(top_left, 0, 0)
                    grid.addWidget(top_right, 0, 1)
                    grid.addWidget(bottom_left, 1, 0)
                    grid.addWidget(bottom_right, 1, 1)
                else:
                    grid.addWidget(top_left, 0, 0)
                    grid.addWidget(top_right, 1, 0)
                    grid.addWidget(bottom_left, 2, 0)
                    grid.addWidget(bottom_right, 3, 0)
            else:
                left_card, top_right, bottom_right = cards
                if two_col:
                    grid.addWidget(left_card, 0, 0, 2, 1)
                    grid.addWidget(top_right, 0, 1)
                    grid.addWidget(bottom_right, 1, 1)
                else:
                    grid.addWidget(left_card, 0, 0)
                    grid.addWidget(top_right, 1, 0)
                    grid.addWidget(bottom_right, 2, 0)
            grid.activate()
        if hasattr(self, "_pages"):
            self._pages.updateGeometry()

    def _measure_center_min_width(self, *, two_col: bool) -> int:
        self._apply_column_mode(two_col)
        widths = [self._perf_page.minimum_content_width()]
        for i in range(self._pages.count()):
            page = self._pages.widget(i)
            if page is not self._perf_page:
                widths.append(page.minimumSizeHint().width())
        sb_w = max(14, self._center_scroll.verticalScrollBar().sizeHint().width())
        return max(widths) + sb_w + 20

    def _reflow_bento_pages(self) -> None:
        center_w = self._center_scroll.viewport().width() if hasattr(self, "_center_scroll") else 500
        self._apply_column_mode(center_w >= self._two_col_threshold)

    # --- Public slots for dispatcher integration ---

    def set_working(self, action_id: str) -> None:
        self._is_busy = True
        self._working_action_id = action_id
        self._rei_image_preview.clear()
        self._rei_image_preview.hide()
        self._cb_list_host.hide()
        self._set_emotion_badge(Emotion.WORKING)
        self._rei_title.setText("Executing Operation")
        self._rei_body.setText(
            format_feedback_html(f"[WORKING] Running '{action_id}' in background...", Emotion.WORKING)
        )
        self._confirm_box.hide()
        self._note_timing_box.hide()
        self._profile_form_box.hide()
        self._port_query_box.hide()
        self._disk_scan_box.hide()
        self._crop_box.hide()

    def show_busy_warning(self, response: ActionResponse) -> None:
        base = format_feedback_html(
            f"[WORKING] Running '{self._working_action_id}' in background...",
            Emotion.WORKING,
        )
        warn_color = EMOTION_COLORS[Emotion.WARNING]
        notice = (
            f'<div style="margin-top:10px; padding:6px 8px; border-left:3px solid {warn_color}; '
            f'color:{warn_color}; font-weight:700;">'
            f'{response.body.replace("[WARNING] ", "")}</div>'
        )
        self._rei_body.setText(f"{base}{notice}")
        self._rei_image_preview.clear()
        self._rei_image_preview.hide()
        self._cb_list_host.hide()

    def show_response(self, response: ActionResponse) -> None:
        self._is_busy = False
        self._confirm_box.hide()
        self._note_timing_box.hide()
        self._profile_form_box.hide()
        self._disk_scan_box.hide()
        self._crop_box.hide()
        if response.action_id != "port_check":
            self._port_query_box.hide()
        if response.action_id not in ("clipboard_show", "ram_consumers", "port_check", "disk_scan", "file_delete"):
            self._cb_list_host.hide()
        self._pending_confirm_id = ""
        self._set_emotion_badge(response.emotion)
        self._rei_title.setText(response.title)
        self._rei_body.setText(format_feedback_html(response.body, response.emotion))
        if response.action_id != "clipboard_show":
            self._rei_image_preview.clear()
            self._rei_image_preview.hide()
        if response.action_id == "shortcut_remove" and response.success:
            self._folder_shortcuts.refresh_tiles()
        elif response.action_id in ("toggle_hidden_files", "toggle_file_extensions") and response.success:
            self._refresh_explorer_badges()
        elif response.action_id == "power_set" and response.success:
            self._refresh_power_plans()
        elif response.action_id == "power_timeouts_set" and response.success:
            self._refresh_power_timeouts()
        elif response.action_id == "toggle_fast_startup" and response.success:
            self._perf_page.refresh_fast_startup_badge()
        elif response.action_id == "sleep_prevent_on" and response.success:
            self._sleep_prevent_active = True
        elif response.action_id == "sleep_prevent_off" and response.success:
            self._sleep_prevent_active = False
        elif response.action_id == "profile_run" and response.success:
            self._sleep_prevent_active = "Sleep lock: ON" in response.body
            self._refresh_power_plans()
        elif response.action_id in ("disk_scan", "file_delete") and response.success:
            files = self._backend.get_last_large_files()
            if files:
                self._populate_large_file_rows(files)
            else:
                self._cb_list_host.hide()
        elif response.action_id == "power_timer_shutdown" and response.success:
            if self._pending_shutdown_minutes > 0:
                self._start_local_countdown("Shutdown", self._pending_shutdown_minutes * 60)
                self._pending_shutdown_minutes = 0
        elif response.action_id == "power_timer_cancel_shutdown" and response.success:
            self._stop_local_countdown()
        self._refresh_logs_view()

    def show_confirm(self, response: ActionResponse) -> None:
        self._is_busy = False
        self._pending_confirm_id = response.action_id
        self._rei_image_preview.clear()
        self._rei_image_preview.hide()
        self._cb_list_host.hide()
        self._set_emotion_badge(Emotion.WARNING)
        self._rei_title.setText(f"Are you sure? — {response.title}")
        self._rei_body.setText(format_feedback_html(response.body, Emotion.WARNING))
        self._confirm_box.show()
        self._note_timing_box.hide()
        self._profile_form_box.hide()
        self._port_query_box.hide()
        self._disk_scan_box.hide()
        self._crop_box.hide()

    # --- Top Bar Navigation ---

    def _on_nav_changed(self, index: int) -> None:
        if self._nav_guard or index == self._last_nav_index:
            return
        if not (0 <= index < self._pages.count()):
            return

        if self._pages.currentWidget() is self._app_settings_page and self._has_unsaved_app_settings():
            decision = self._prompt_unsaved_app_settings()
            if decision == "cancel":
                self._nav_guard = True
                self._title_bar.set_active_tab(self._last_nav_index)
                self._nav_guard = False
                return
            if decision == "discard":
                self._reset_app_settings_inputs()
            elif decision == "save":
                self._save_app_settings(restart=False)
            elif decision == "save_restart":
                self._save_app_settings(restart=True)
                return

        self._last_nav_index = index
        self._title_bar.set_active_tab(index)
        self._pages.setCurrentIndex(index)
        self._pages.updateGeometry()
        self._sync_perf_timer()
        if self._pages.currentWidget() is self._logs_page:
            self._refresh_logs_view()
        elif self._pages.currentWidget() is self._system_page:
            self._refresh_system_live_state()

    def _refresh_system_live_state(self) -> None:
        self._refresh_power_plans()
        self._refresh_power_timeouts()
        self._refresh_explorer_badges()

    def _sync_perf_timer(self) -> None:
        is_perf_active = self.isVisible() and self._pages.currentWidget() is self._perf_page
        self._perf_page.set_monitoring_active(is_perf_active)

    # --- Center Stacked Pages ---

    def _build_center_pages(self) -> QStackedWidget:
        self._pages = _AutoHeightStack(self)
        self._perf_page = PerformanceMonitorPage(backend=self._backend, settings=self._settings, parent=self)
        self._perf_page.unit_feedback.connect(self._on_unit_feedback)
        self._perf_page.action_requested.connect(self.action_requested)
        self._perf_page.ram_inspect_requested.connect(self._on_inspect_ram_processes)
        self._perf_page.port_check_requested.connect(self._open_port_query_form)
        self._perf_page.disk_scan_requested.connect(self._open_disk_scan_form)
        self._system_page = self._build_system_page()
        self._app_settings_page = self._build_app_settings_page()
        self._logs_page = self._build_logs_page()
        self._pages.addWidget(self._build_tools_page())
        self._pages.addWidget(self._perf_page)
        self._pages.addWidget(self._system_page)
        self._pages.addWidget(self._app_settings_page)
        self._pages.addWidget(self._logs_page)
        self._pages.addWidget(self._build_about_page())
        return self._pages

    def _make_btn(self, text: str, handler: Callable[[], None], *, primary: bool = False) -> QPushButton:
        return make_button(self, text, handler, primary=primary)

    def _emit_action(self, action_id: str, payload: dict[str, Any] | None = None) -> None:
        self.action_requested.emit(action_id, payload)

    def _build_tools_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        header = QLabel("Quick Tools", page)
        header.setStyleSheet("font-size: 16px; font-weight: 700;")
        layout.addWidget(header)

        modes_box = QGroupBox("Quick Modes", page)
        modes_lay = QVBoxLayout(modes_box)
        modes_lay.setSpacing(6)
        self._modes_row = QHBoxLayout()
        self._modes_row.setSpacing(6)
        modes_lay.addLayout(self._modes_row)
        self._refresh_profile_buttons()
        layout.addWidget(modes_box)

        bento = QGridLayout()
        bento.setSpacing(12)
        bento.setColumnStretch(0, 1)
        bento.setColumnStretch(1, 1)

        # Left tall card: Unified Notes & Snippets
        left_card = QGroupBox("Notes && Snippets", page)
        left_lay = QVBoxLayout(left_card)
        left_lay.setSpacing(10)

        self._notes_widget = QuickNotesWidget(
            self._notes,
            overlay_enabled=self._settings.get_overlay_enabled(),
            parent=left_card,
        )
        self._notes_widget.local_op_requested.connect(self._dispatch_local)
        self._notes_widget.notes_changed.connect(self._on_notes_changed)
        self._notes_widget.overlay_toggle_requested.connect(self._on_notes_overlay_requested)
        self._notes_widget.edit_overlay_pos_requested.connect(self._on_edit_overlay_pos)
        self._notes_widget.clipboard_inspect_requested.connect(self._on_list_clipboard)
        self._notes_widget.set_timing_requested.connect(self._open_note_timing_form)
        left_lay.addWidget(self._notes_widget, 1)

        # Top-right card: Power Timer (Shutdown / Sleep)
        timer_box = self._build_power_timer_card(page)

        # Bottom-right card: Custom Folder Shortcuts (collapsible, fixed height)
        self._folder_shortcuts = CustomFolderShortcutsWidget(self._shortcuts, page)
        self._folder_shortcuts.launch_requested.connect(
            lambda name: self._emit_action("shortcut_launch", {"name": name})
        )
        self._folder_shortcuts.add_requested.connect(lambda: self._open_shortcut_form(None))
        self._folder_shortcuts.edit_requested.connect(self._open_shortcut_form)
        self._folder_shortcuts.remove_requested.connect(
            lambda name: self._emit_action("shortcut_remove", {"name": name})
        )
        self._bento_groups.append((bento, (left_card, timer_box, self._folder_shortcuts)))

        layout.addLayout(bento)
        layout.addStretch(1)
        return page

    def _build_system_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        header = QLabel("System Settings", page)
        header.setStyleSheet("font-size: 16px; font-weight: 700;")
        layout.addWidget(header)

        bento = QGridLayout()
        bento.setSpacing(12)
        bento.setColumnStretch(0, 1)
        bento.setColumnStretch(1, 1)

        # Left tall card: Deep Windows Controls (live state badges + timeouts)
        sys_box = QGroupBox("Deep Windows Controls", page)
        sys_lay = QVBoxLayout(sys_box)
        sys_lay.setSpacing(10)

        hidden_row = QHBoxLayout()
        hidden_row.addWidget(self._make_btn("Toggle Hidden Files (Confirm)", lambda: self._emit_action("toggle_hidden_files")))
        self._hidden_badge = QLabel("[--]", sys_box)
        hidden_row.addWidget(self._hidden_badge)
        hidden_row.addStretch(1)
        sys_lay.addLayout(hidden_row)

        ext_row = QHBoxLayout()
        ext_row.addWidget(self._make_btn("Toggle File Extensions (Confirm)", lambda: self._emit_action("toggle_file_extensions")))
        self._ext_badge = QLabel("[--]", sys_box)
        ext_row.addWidget(self._ext_badge)
        ext_row.addStretch(1)
        sys_lay.addLayout(ext_row)
        self._refresh_explorer_badges()

        sys_lay.addWidget(self._make_btn("Flush DNS Cache (Confirm)", lambda: self._emit_action("flush_dns")))
        sys_lay.addSpacing(6)

        timeout_grid = QGridLayout()
        timeout_grid.setSpacing(6)
        timeout_grid.addWidget(QLabel("Screen Off (AC):", sys_box), 0, 0)
        self._screen_combo = QComboBox(sys_box)
        timeout_grid.addWidget(self._screen_combo, 0, 1)
        timeout_grid.addWidget(QLabel("Sleep After (AC):", sys_box), 1, 0)
        self._sleep_combo = QComboBox(sys_box)
        timeout_grid.addWidget(self._sleep_combo, 1, 1)
        sys_lay.addLayout(timeout_grid)
        self._refresh_power_timeouts()

        t_btns = QHBoxLayout()
        t_btns.addWidget(self._make_btn("Apply Timeouts (Confirm)", self._on_apply_timeouts, primary=True))
        t_btns.addStretch(1)
        sys_lay.addLayout(t_btns)
        sys_lay.addStretch(1)
        bento.addWidget(sys_box, 0, 0, 2, 1)

        # Top-right card: Power Plan
        power_box = QGroupBox("Power Plan (Confirm)", page)
        power_layout = QVBoxLayout(power_box)
        power_layout.setSpacing(8)
        self._active_plan_lbl = QLabel("Active: --", power_box)
        self._active_plan_lbl.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 700;")
        self._power_combo = QComboBox(power_box)
        self._refresh_power_plans()
        p_btns = QHBoxLayout()
        p_btns.setSpacing(8)
        p_btns.addWidget(self._make_btn("Refresh", self._refresh_power_plans))
        p_btns.addWidget(self._make_btn("Apply", self._on_apply_power_plan, primary=True))
        p_btns.addStretch(1)
        power_layout.addWidget(self._active_plan_lbl)
        power_layout.addWidget(self._power_combo)
        power_layout.addLayout(p_btns)
        power_layout.addStretch(1)
        bento.addWidget(power_box, 0, 1)

        # Bottom-right card: Windows Admin Tools
        tools_box = QGroupBox("Windows Admin Tools", page)
        t_grid = QGridLayout(tools_box)
        t_grid.setSpacing(8)
        t_grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        tool_items = [
            ("Task Manager", "taskmgr"),
            ("Device Manager", "devmgmt"),
            ("Services", "services"),
            ("Registry Editor", "regedit"),
            ("Network Connections", "ncpa"),
            ("Event Viewer", "eventvwr"),
        ]
        for idx, (label, tool_id) in enumerate(tool_items):
            t_grid.addWidget(
                self._make_btn(
                    label,
                    lambda _checked=False, tid=tool_id: self._emit_action("open_tool", {"tool_id": tid}),
                ),
                idx // 2,
                idx % 2,
            )
        self._bento_groups.append((bento, (sys_box, power_box, tools_box)))

        layout.addLayout(bento)
        layout.addStretch(1)
        return page

    def _build_app_settings_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        header = QLabel("App Settings", page)
        header.setStyleSheet("font-size: 16px; font-weight: 700;")
        layout.addWidget(header)

        display_box = QGroupBox("Display && Interface", page)
        d_lay = QVBoxLayout(display_box)
        d_lay.setSpacing(10)

        scale_row = QHBoxLayout()
        scale_row.setSpacing(8)
        scale_row.addWidget(QLabel("GUI Scale:", display_box))
        self._scale_combo = QComboBox(display_box)
        for label, val in (
            ("75%", 0.75),
            ("80%", 0.80),
            ("85%", 0.85),
            ("90%", 0.90),
            ("95%", 0.95),
            ("100% (Default)", 1.0),
            ("110%", 1.1),
            ("125%", 1.25),
            ("150%", 1.5),
        ):
            self._scale_combo.addItem(label, val)

        restart_tag = QLabel("(Restart needed)", display_box)
        restart_tag.setStyleSheet(f"color: {EMOTION_COLORS[Emotion.WARNING]}; font-size: 11px; font-weight: 600;")

        scale_row.addWidget(self._scale_combo)
        scale_row.addWidget(restart_tag)
        scale_row.addStretch(1)
        d_lay.addLayout(scale_row)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(8)
        theme_row.addWidget(QLabel("Theme:", display_box))
        self._theme_combo = QComboBox(display_box)
        for tname in THEME_NAMES:
            self._theme_combo.addItem(tname, tname)
        theme_restart_tag = QLabel("(Restart needed)", display_box)
        theme_restart_tag.setStyleSheet(
            f"color: {EMOTION_COLORS[Emotion.WARNING]}; font-size: 11px; font-weight: 600;"
        )
        theme_row.addWidget(self._theme_combo)
        theme_row.addWidget(theme_restart_tag)
        theme_row.addStretch(1)
        d_lay.addLayout(theme_row)

        self._reset_app_settings_inputs()

        layout.addWidget(display_box)

        behavior_box = QGroupBox("Startup && Overlay Behavior", page)
        b_lay = QVBoxLayout(behavior_box)
        b_lay.setSpacing(8)

        self._startup_chk = QCheckBox("Launch on Windows Startup", behavior_box)
        self._startup_chk.setChecked(self._backend.get_startup_enabled())
        self._startup_chk.toggled.connect(self._on_startup_toggled)

        self._close_to_tray_chk = QCheckBox("Keep running in background (tray) when closed", behavior_box)
        self._close_to_tray_chk.setChecked(self._settings.get_minimize_on_close())
        self._close_to_tray_chk.toggled.connect(self._on_minimize_on_close_toggled)

        b_lay.addWidget(self._startup_chk)
        b_lay.addWidget(self._close_to_tray_chk)
        layout.addWidget(behavior_box)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(self._make_btn("Save", lambda: self._save_app_settings(restart=False)))
        btn_row.addWidget(
            self._make_btn("Save && Restart", lambda: self._save_app_settings(restart=True), primary=True)
        )
        rn_lbl = QLabel("(Restart needed to apply scale/theme)", page)
        rn_lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        btn_row.addWidget(rn_lbl)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)
        layout.addStretch(1)
        return page

    def _has_unsaved_app_settings(self) -> bool:
        selected_scale = float(self._scale_combo.currentData() or 1.0)
        selected_theme = str(self._theme_combo.currentData() or "Rei Dark")
        return (
            abs(selected_scale - self._settings.get_gui_scale()) > 1e-3
            or selected_theme != self._settings.get_theme()
        )

    def _reset_app_settings_inputs(self) -> None:
        saved = self._settings.get_gui_scale()
        idx = self._scale_combo.findData(saved)
        if idx < 0:
            self._scale_combo.addItem(f"{int(saved * 100)}%", saved)
            idx = self._scale_combo.findData(saved)
        if idx >= 0:
            self._scale_combo.setCurrentIndex(idx)

        saved_theme = self._settings.get_theme()
        t_idx = self._theme_combo.findData(saved_theme)
        if t_idx >= 0:
            self._theme_combo.setCurrentIndex(t_idx)

    def _save_app_settings(self, *, restart: bool) -> None:
        scale = float(self._scale_combo.currentData() or 1.0)
        theme = str(self._theme_combo.currentData() or "Rei Dark")
        scale_changed = abs(scale - self._settings.get_gui_scale()) > 1e-3
        theme_changed = theme != self._settings.get_theme()

        if scale_changed:
            self._settings.set_gui_scale(scale)
        if theme_changed:
            self._settings.set_theme(theme)

        if restart:
            self.restart_requested.emit()
            return

        changed_parts: list[str] = []
        if scale_changed:
            changed_parts.append(f"GUI Scale ({int(scale * 100)}%)")
        if theme_changed:
            changed_parts.append(f"Theme ({theme})")

        if not changed_parts:
            self._emit_local(
                "app_settings_save",
                Emotion.IDLE,
                "App Settings",
                "No display settings were changed.",
            )
            return

        joined = " and ".join(changed_parts)
        self._emit_local(
            "app_settings_save",
            Emotion.HAPPY,
            "App Settings",
            f"Saved {joined}. Restart the app to apply.",
        )

    def _on_startup_toggled(self, checked: bool) -> None:
        main_py = Path(__file__).resolve().parent.parent / "main.py"
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe")
        runner = str(pyw if pyw.exists() else exe)
        cmd = f'"{runner}" "{main_py}"'

        def _op() -> ActionResponse:
            res = self._backend.set_startup_enabled(checked, cmd)
            if not res.ok:
                return format_rei_response(
                    "startup_toggle",
                    Emotion.WARNING,
                    "Windows Startup",
                    f"Could not update startup entry: {res.stderr}",
                    success=False,
                )
            return format_rei_response(
                "startup_toggle",
                Emotion.HAPPY,
                "Windows Startup",
                "Enabled launch on Windows startup." if checked else "Disabled launch on Windows startup.",
            )

        self._dispatch_local("startup_toggle", _op)

    def _on_minimize_on_close_toggled(self, checked: bool) -> None:
        self._settings.set_minimize_on_close(checked)
        self._dispatch_local(
            "minimize_on_close_toggle",
            lambda: format_rei_response(
                "minimize_on_close_toggle",
                Emotion.HAPPY,
                "App Settings",
                "Closing the window will keep the app running in system tray."
                if checked
                else "Closing the window will exit the application completely.",
            ),
        )

    def _prompt_unsaved_app_settings(self) -> str:
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved App Settings")
        box.setText("You have unsaved changes in App Settings (restart needed for Scale/Theme).")
        btn_save_restart = box.addButton("Save & Restart", QMessageBox.ButtonRole.AcceptRole)
        btn_save = box.addButton("Save Only", QMessageBox.ButtonRole.ActionRole)
        btn_discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        btn_cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_save_restart:
            return "save_restart"
        if clicked == btn_save:
            return "save"
        if clicked == btn_discard:
            return "discard"
        return "cancel"

    def _build_logs_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        top = QHBoxLayout()
        header = QLabel("Local Activity Log", page)
        header.setStyleSheet("font-size: 16px; font-weight: 700;")
        top.addWidget(header, 1)
        top.addWidget(self._make_btn("Refresh", self._refresh_logs_view))
        layout.addLayout(top)

        self._logs_view = QTextEdit(page)
        self._logs_view.setReadOnly(True)
        layout.addWidget(self._logs_view, 1)
        self._refresh_logs_view()
        return page

    def _build_about_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        title = QLabel(f"{APP_NAME} ({APP_VERSION})", page)
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        legal = QLabel(LEGAL_NOTICE_FULL, page)
        legal.setWordWrap(True)
        legal.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(title)
        layout.addWidget(legal)
        layout.addStretch(1)
        return page

    # --- Right Adachi Rei Panel (widened + larger feedback typography) ---

    def _build_rei_panel(self) -> QWidget:
        panel = QFrame(self)
        panel.setObjectName("ReiPanel")
        panel.setFixedWidth(365)

        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        avatar = QFrame(panel)
        avatar.setObjectName("ReiAvatar")
        avatar.setFixedHeight(130)
        av_layout = QVBoxLayout(avatar)
        av_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        code_lbl = QLabel("HCI3-P0 // ADACHI REI", avatar)
        code_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        code_lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px; font-weight: 700;")

        self._emotion_badge = QLabel("[IDLE]", avatar)
        self._emotion_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._emotion_badge.setStyleSheet(
            f"color: {EMOTION_COLORS[Emotion.IDLE]}; font-size: 20px; font-weight: 700;"
        )
        av_layout.addWidget(code_lbl)
        av_layout.addWidget(self._emotion_badge)
        layout.addWidget(avatar)

        bubble = QFrame(panel)
        bubble.setObjectName("ReiBubble")
        b_layout = QVBoxLayout(bubble)
        b_layout.setContentsMargins(14, 14, 14, 14)
        b_layout.setSpacing(8)

        self._rei_title = QLabel("System Ready", bubble)
        self._rei_title.setWordWrap(True)
        self._rei_title.setStyleSheet(
            f"font-size: 15px; font-weight: 700; padding-bottom: 4px; border-bottom: 1px solid {BORDER_SUBTLE};"
        )

        body_scroll = QScrollArea(bubble)
        body_scroll.setWidgetResizable(True)
        body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        body_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self._rei_body_scroll = body_scroll

        self._rei_body = QLabel(body_scroll)
        self._rei_body.setTextFormat(Qt.TextFormat.RichText)
        self._rei_body.setText(format_feedback_html(LEGAL_NOTICE_SHORT, Emotion.IDLE))
        self._rei_body.setWordWrap(True)
        self._rei_body.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._rei_body.setStyleSheet("font-size: 13px; background: transparent; padding-right: 4px;")

        self._cb_list_host = QWidget(body_scroll)
        self._cb_list_host.setStyleSheet("background: transparent;")
        self._cb_list_layout = QVBoxLayout(self._cb_list_host)
        self._cb_list_layout.setContentsMargins(0, 0, 0, 0)
        self._cb_list_layout.setSpacing(6)
        self._cb_list_host.hide()

        self._rei_image_preview = QLabel(bubble)
        self._rei_image_preview.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._rei_image_preview.setStyleSheet("background: transparent; border: none; padding: 0px;")
        self._rei_image_preview.hide()

        body_host = QWidget(body_scroll)
        body_host.setStyleSheet("background: transparent;")
        bh_lay = QVBoxLayout(body_host)
        bh_lay.setContentsMargins(0, 0, 0, 0)
        bh_lay.setSpacing(8)
        bh_lay.addWidget(self._rei_body)
        bh_lay.addWidget(self._cb_list_host)
        bh_lay.addWidget(self._rei_image_preview)
        bh_lay.addStretch(1)
        body_scroll.setWidget(body_host)

        b_layout.addWidget(self._rei_title)
        b_layout.addWidget(body_scroll, 1)
        layout.addWidget(bubble, 1)

        self._confirm_box = QFrame(panel)
        self._confirm_box.setObjectName("ConfirmBox")
        c_layout = QVBoxLayout(self._confirm_box)
        c_layout.setContentsMargins(12, 12, 12, 12)
        c_layout.setSpacing(8)
        c_lbl = QLabel("Confirm this operation?", self._confirm_box)
        c_lbl.setStyleSheet(f"color: {EMOTION_COLORS[Emotion.WARNING]}; font-size: 13px; font-weight: 700;")
        c_btns = QHBoxLayout()
        c_btns.setSpacing(8)
        c_btns.addStretch(1)
        c_btns.addWidget(self._make_btn("Cancel", self._on_confirm_no))
        c_btns.addWidget(self._make_btn("Confirm", self._on_confirm_yes, primary=True))
        c_layout.addWidget(c_lbl)
        c_layout.addLayout(c_btns)
        self._confirm_box.hide()
        layout.addWidget(self._confirm_box)

        # Inline Folder Shortcut form (right above the chat input)
        self._editing_shortcut_old_name = ""
        self._shortcut_form_box = QFrame(panel)
        self._shortcut_form_box.setObjectName("ShortcutFormBox")
        sf_lay = QVBoxLayout(self._shortcut_form_box)
        sf_lay.setContentsMargins(10, 10, 10, 10)
        sf_lay.setSpacing(6)

        self._sf_title = QLabel("Add Folder Shortcut", self._shortcut_form_box)
        self._sf_title.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 700;")
        sf_lay.addWidget(self._sf_title)

        sf_path_row = QHBoxLayout()
        sf_path_row.setSpacing(6)
        self._sf_path = QLineEdit(self._shortcut_form_box)
        self._sf_path.setPlaceholderText("Folder path...")
        sf_path_row.addWidget(self._sf_path, 1)
        sf_path_row.addWidget(self._make_btn("Folder...", self._browse_shortcut_folder))
        sf_lay.addLayout(sf_path_row)

        self._sf_name = QLineEdit(self._shortcut_form_box)
        self._sf_name.setPlaceholderText("Shortcut name...")
        sf_lay.addWidget(self._sf_name)

        sf_icon_row = QHBoxLayout()
        sf_icon_row.setSpacing(6)
        self._sf_icon = QLineEdit(self._shortcut_form_box)
        self._sf_icon.setPlaceholderText("Icon image (optional)...")
        sf_icon_row.addWidget(self._sf_icon, 1)
        sf_icon_row.addWidget(self._make_btn("Icon...", self._browse_shortcut_icon))
        sf_icon_row.addWidget(self._make_btn("Crop", self._crop_existing_shortcut_icon))
        sf_lay.addLayout(sf_icon_row)

        sf_btns = QHBoxLayout()
        sf_btns.setSpacing(6)
        sf_btns.addStretch(1)
        sf_btns.addWidget(self._make_btn("Cancel", self._shortcut_form_box.hide))
        sf_btns.addWidget(self._make_btn("Save", self._save_shortcut_form, primary=True))
        sf_lay.addLayout(sf_btns)

        self._shortcut_form_box.hide()
        layout.addWidget(self._shortcut_form_box)

        # Inline Note Timing form (in Rei's standard panel spot)
        self._note_timing_box = QFrame(panel)
        self._note_timing_box.setObjectName("ShortcutFormBox")
        nt_lay = QVBoxLayout(self._note_timing_box)
        nt_lay.setContentsMargins(10, 10, 10, 10)
        nt_lay.setSpacing(6)

        nt_title = QLabel("Set Note Timing", self._note_timing_box)
        nt_title.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 700;")
        nt_lay.addWidget(nt_title)

        nt_row = QHBoxLayout()
        nt_row.setSpacing(6)
        self._nt_mode = QComboBox(self._note_timing_box)
        self._nt_mode.addItem("In X min", "minutes")
        self._nt_mode.addItem("At HH:mm", "clock")
        self._nt_mode.currentIndexChanged.connect(self._on_nt_mode_changed)

        self._nt_minutes = QSpinBox(self._note_timing_box)
        self._nt_minutes.setRange(1, 1440)
        self._nt_minutes.setValue(30)
        self._nt_minutes.setSuffix(" min")
        self._nt_minutes.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)

        self._nt_clock = QTimeEdit(self._note_timing_box)
        self._nt_clock.setDisplayFormat("HH:mm")
        self._nt_clock.setTime(QTime.currentTime().addSecs(1800))
        self._nt_clock.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self._nt_clock.hide()

        nt_row.addWidget(self._nt_mode)
        nt_row.addWidget(self._nt_minutes, 1)
        nt_row.addWidget(self._nt_clock, 1)
        nt_lay.addLayout(nt_row)

        nt_btns = QHBoxLayout()
        nt_btns.setSpacing(6)
        nt_btns.addStretch(1)
        nt_btns.addWidget(self._make_btn("Cancel", self._note_timing_box.hide))
        nt_btns.addWidget(self._make_btn("Apply", self._apply_note_timing_form, primary=True))
        nt_lay.addLayout(nt_btns)

        self._note_timing_box.hide()
        layout.addWidget(self._note_timing_box)

        # Inline Custom Profile form (in Rei's standard panel spot)
        self._editing_profile_old_name = ""
        self._profile_form_box = QFrame(panel)
        self._profile_form_box.setObjectName("ShortcutFormBox")
        pf_lay = QVBoxLayout(self._profile_form_box)
        pf_lay.setContentsMargins(10, 10, 10, 10)
        pf_lay.setSpacing(6)

        self._pf_title = QLabel("New Quick Mode", self._profile_form_box)
        self._pf_title.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 700;")
        pf_lay.addWidget(self._pf_title)

        self._pf_name = QLineEdit(self._profile_form_box)
        self._pf_name.setPlaceholderText("Mode name (e.g., Stream, Dev)...")
        pf_lay.addWidget(self._pf_name)

        self._pf_summary = QLabel("", self._profile_form_box)
        self._pf_summary.setWordWrap(True)
        self._pf_summary.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        pf_lay.addWidget(self._pf_summary)

        self._pf_edit_container = QWidget(self._profile_form_box)
        pf_ed_lay = QVBoxLayout(self._pf_edit_container)
        pf_ed_lay.setContentsMargins(0, 0, 0, 0)
        pf_ed_lay.setSpacing(6)

        pf_plan_row = QHBoxLayout()
        pf_plan_row.setSpacing(6)
        self._pf_plan = QComboBox(self._pf_edit_container)
        self._pf_sleep = QCheckBox("Prevent Sleep", self._pf_edit_container)
        pf_plan_row.addWidget(self._pf_plan, 1)
        pf_plan_row.addWidget(self._pf_sleep)
        pf_ed_lay.addLayout(pf_plan_row)

        pf_tgt_row = QHBoxLayout()
        pf_tgt_row.setSpacing(6)
        self._pf_targets = QLineEdit(self._pf_edit_container)
        self._pf_targets.setPlaceholderText("Apps/folders to open (; separated, optional)...")
        pf_tgt_row.addWidget(self._pf_targets, 1)
        pf_tgt_row.addWidget(self._make_btn("Add...", self._browse_profile_target))
        pf_ed_lay.addLayout(pf_tgt_row)
        pf_lay.addWidget(self._pf_edit_container)

        pf_btns = QHBoxLayout()
        pf_btns.setSpacing(6)
        pf_btns.addStretch(1)
        pf_btns.addWidget(self._make_btn("Cancel", self._profile_form_box.hide))
        pf_btns.addWidget(self._make_btn("Save", self._save_profile_form, primary=True))
        pf_lay.addLayout(pf_btns)

        self._profile_form_box.hide()
        layout.addWidget(self._profile_form_box)

        # Inline Port Inspector form (in Rei's standard panel spot)
        self._port_query_box = QFrame(panel)
        self._port_query_box.setObjectName("ShortcutFormBox")
        pq_lay = QVBoxLayout(self._port_query_box)
        pq_lay.setContentsMargins(10, 10, 10, 10)
        pq_lay.setSpacing(6)

        pq_title = QLabel("Port Inspector", self._port_query_box)
        pq_title.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 700;")
        pq_lay.addWidget(pq_title)

        pq_row = QHBoxLayout()
        pq_row.setSpacing(6)
        self._pq_port = QSpinBox(self._port_query_box)
        self._pq_port.setRange(1, 65535)
        self._pq_port.setValue(3000)
        self._pq_port.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        pq_row.addWidget(QLabel("Port:", self._port_query_box))
        pq_row.addWidget(self._pq_port, 1)
        pq_row.addWidget(self._make_btn("Close", self._port_query_box.hide))
        pq_row.addWidget(self._make_btn("Find", self._run_port_check, primary=True))
        pq_lay.addLayout(pq_row)

        self._port_query_box.hide()
        layout.addWidget(self._port_query_box)

        # Inline Disk Scan scope picker (in Rei's standard panel spot)
        self._disk_scan_box = QFrame(panel)
        self._disk_scan_box.setObjectName("ShortcutFormBox")
        ds_lay = QVBoxLayout(self._disk_scan_box)
        ds_lay.setContentsMargins(10, 10, 10, 10)
        ds_lay.setSpacing(6)

        ds_title = QLabel("Large File Finder", self._disk_scan_box)
        ds_title.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 700;")
        ds_lay.addWidget(ds_title)

        self._ds_scope = QComboBox(self._disk_scan_box)
        ds_lay.addWidget(self._ds_scope)

        ds_btns = QHBoxLayout()
        ds_btns.setSpacing(6)
        ds_btns.addWidget(self._make_btn("Folder...", self._scan_custom_folder))
        ds_btns.addStretch(1)
        ds_btns.addWidget(self._make_btn("Close", self._disk_scan_box.hide))
        ds_btns.addWidget(self._make_btn("Scan", self._run_disk_scan, primary=True))
        ds_lay.addLayout(ds_btns)

        self._disk_scan_box.hide()
        layout.addWidget(self._disk_scan_box)

        # Inline 1:1 Icon Cropper (in Rei's standard panel spot)
        self._crop_box = QFrame(panel)
        self._crop_box.setObjectName("ShortcutFormBox")
        self._crop_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        cr_lay = QVBoxLayout(self._crop_box)
        cr_lay.setContentsMargins(10, 10, 10, 10)
        cr_lay.setSpacing(6)

        cr_title = QLabel("Crop Square Icon (Drag / Resize Corner)", self._crop_box)
        cr_title.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 700;")
        cr_lay.addWidget(cr_title)

        self._crop_widget = _SquareCropWidget(self._crop_box)
        cr_lay.addWidget(self._crop_widget, 0, Qt.AlignmentFlag.AlignCenter)

        cr_btns = QHBoxLayout()
        cr_btns.setSpacing(6)
        cr_btns.addStretch(1)
        cr_btns.addWidget(self._make_btn("Cancel", self._cancel_icon_crop))
        cr_btns.addWidget(self._make_btn("Use Crop", self._apply_icon_crop, primary=True))
        cr_lay.addLayout(cr_btns)

        self._crop_box.hide()
        layout.addWidget(self._crop_box)

        # Phase 2 chat placeholder bubble
        chat_box = QFrame(panel)
        chat_box.setObjectName("ChatPlaceholder")
        chat_lay = QVBoxLayout(chat_box)
        chat_lay.setContentsMargins(10, 10, 10, 10)
        chat_lay.setSpacing(6)

        chat_row = QHBoxLayout()
        chat_row.setSpacing(6)
        self._chat_input = QLineEdit(chat_box)
        self._chat_input.setPlaceholderText("Message Adachi Rei...")
        self._chat_input.setEnabled(False)
        self._chat_send_btn = QPushButton("Send", chat_box)
        self._chat_send_btn.setStyleSheet(button_qss())
        self._chat_send_btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._chat_send_btn.setEnabled(False)
        chat_row.addWidget(self._chat_input, 1)
        chat_row.addWidget(self._chat_send_btn)

        chat_notice = QLabel("Chat is not available yet (planned for Phase 2).", chat_box)
        chat_notice.setWordWrap(True)
        chat_notice.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px; background: transparent; border: none;")

        chat_lay.addLayout(chat_row)
        chat_lay.addWidget(chat_notice)
        layout.addWidget(chat_box)

        return panel

    def _set_emotion_badge(self, emotion: Emotion) -> None:
        color = EMOTION_COLORS.get(emotion, EMOTION_COLORS[Emotion.IDLE])
        self._emotion_badge.setText(f"[{emotion.value.upper()}]")
        self._emotion_badge.setStyleSheet(f"color: {color}; font-size: 20px; font-weight: 700;")

    def _open_shortcut_form(self, entry: dict[str, str] | None) -> None:
        self._note_timing_box.hide()
        self._profile_form_box.hide()
        self._port_query_box.hide()
        self._disk_scan_box.hide()
        self._crop_box.hide()
        if entry:
            self._editing_shortcut_old_name = entry.get("name", "")
            self._sf_title.setText("Edit Folder Shortcut")
            self._sf_path.setText(entry.get("target", ""))
            self._sf_name.setText(entry.get("name", ""))
            self._sf_icon.setText(entry.get("icon", ""))
        else:
            self._editing_shortcut_old_name = ""
            self._sf_title.setText("Add Folder Shortcut")
            self._sf_path.clear()
            self._sf_name.clear()
            self._sf_icon.clear()
        self._shortcut_form_box.show()

    def _browse_shortcut_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder")
        if folder:
            self._sf_path.setText(folder)
            if not self._sf_name.text().strip():
                self._sf_name.setText(Path(folder).name or folder)

    def _open_crop_for_image(self, img: QImage) -> None:
        self._crop_widget.set_image(img)
        self._crop_box.setMinimumHeight(self._crop_widget.height() + 74)
        self._shortcut_form_box.hide()
        self._crop_box.show()

    def _browse_shortcut_icon(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Icon Image",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.ico *.svg);;All Files (*)",
        )
        if not path:
            return
        img = QImage(path)
        if img.isNull():
            self._sf_icon.setText(path)
            return
        self._open_crop_for_image(img)

    def _crop_existing_shortcut_icon(self) -> None:
        path = self._sf_icon.text().strip()
        if not path:
            self._browse_shortcut_icon()
            return
        img = QImage(path)
        if img.isNull():
            self._dispatch_local(
                "shortcut_crop",
                lambda: format_rei_response(
                    "shortcut_crop",
                    Emotion.IDLE,
                    "Crop Icon",
                    "Current icon path is not a raster image. Use Icon... to pick an image.",
                    success=False,
                ),
            )
            return
        self._open_crop_for_image(img)

    def _cancel_icon_crop(self) -> None:
        self._crop_box.hide()
        self._shortcut_form_box.show()

    def _apply_icon_crop(self) -> None:
        cropped = self._crop_widget.cropped_image()
        icons_dir = Path(__file__).resolve().parent.parent / "storage" / "shortcut_icons"
        icons_dir.mkdir(parents=True, exist_ok=True)
        out_path = icons_dir / f"{uuid.uuid4().hex[:10]}.png"
        cropped.save(str(out_path), "PNG")
        self._sf_icon.setText(str(out_path))
        self._crop_box.hide()
        self._shortcut_form_box.show()

    def _save_shortcut_form(self) -> None:
        name = self._sf_name.text().strip()
        target = self._sf_path.text().strip()
        icon = self._sf_icon.text().strip()

        def op() -> ActionResponse:
            if not name or not target:
                return format_rei_response(
                    "shortcut_add", Emotion.IDLE, "Folder Shortcut", "Name and folder path are required."
                )
            old = self._editing_shortcut_old_name
            if old and old.lower() != name.lower():
                self._shortcuts.remove_shortcut(old)
            self._shortcuts.add_shortcut(name, target, icon=icon)
            self._shortcut_form_box.hide()
            self._folder_shortcuts.refresh_tiles()
            verb = "Updated" if old else "Saved"
            return format_rei_response(
                "shortcut_save", Emotion.HAPPY, "Folder Shortcut", f"{verb} folder shortcut '{name}'."
            )

        self._dispatch_local("shortcut_save", op)

    def _on_confirm_yes(self) -> None:
        aid = self._pending_confirm_id
        self._confirm_box.hide()
        self._pending_confirm_id = ""
        if aid:
            self.confirm_accepted.emit(aid)

    def _on_confirm_no(self) -> None:
        aid = self._pending_confirm_id
        self._confirm_box.hide()
        self._pending_confirm_id = ""
        if aid:
            self.confirm_rejected.emit(aid)

    # --- Notes Overlay, Clipboard Inspector & Power Timer ---

    def set_overlay_toggle_state(self, enabled: bool) -> None:
        if hasattr(self, "_notes_widget"):
            self._notes_widget.set_overlay_toggle_state(enabled)

    def _on_notes_overlay_requested(self, requested: bool) -> None:
        if requested and not self._notes.list_overlay():
            self.set_overlay_toggle_state(False)
            self.overlay_toggled.emit(False)
            self._dispatch_local(
                "notes_overlay",
                lambda: format_rei_response(
                    "notes_overlay",
                    Emotion.IDLE,
                    "Notes Overlay",
                    "No notes have Overlay enabled. Turn on 'Overlay' on at least one note first.",
                    success=False,
                ),
            )
            return
        self.overlay_toggled.emit(requested)

    def _open_note_timing_form(self, mode: str, minutes: int, hhmm: str) -> None:
        self._shortcut_form_box.hide()
        self._confirm_box.hide()
        self._profile_form_box.hide()
        self._port_query_box.hide()
        self._disk_scan_box.hide()
        idx = self._nt_mode.findData("clock" if mode == "clock" else "minutes")
        if idx >= 0:
            self._nt_mode.setCurrentIndex(idx)
        self._nt_minutes.setValue(max(1, min(1440, minutes)))
        try:
            hh, mm = (int(p) for p in hhmm.split(":", 1))
            self._nt_clock.setTime(QTime(hh, mm))
        except (ValueError, AttributeError):
            self._nt_clock.setTime(QTime.currentTime().addSecs(1800))
        self._on_nt_mode_changed()
        self._note_timing_box.show()
        self._set_emotion_badge(Emotion.IDLE)
        self._rei_title.setText("Note Timer")
        self._rei_body.setText(
            format_feedback_html(
                "Select a countdown duration or target clock time below, then click Apply.",
                Emotion.IDLE,
            )
        )

    def _on_nt_mode_changed(self) -> None:
        is_clock = self._nt_mode.currentData() == "clock"
        self._nt_minutes.setVisible(not is_clock)
        self._nt_clock.setVisible(is_clock)

    def _apply_note_timing_form(self) -> None:
        mode = str(self._nt_mode.currentData() or "minutes")
        minutes = self._nt_minutes.value()
        hhmm = self._nt_clock.time().toString("HH:mm")
        self._notes_widget.set_timing_spec(mode, minutes, hhmm)
        self._note_timing_box.hide()
        desc = f"At {hhmm}" if mode == "clock" else f"In {minutes} min"
        self._dispatch_local(
            "note_timing_set",
            lambda d=desc: format_rei_response(
                "note_timing_set",
                Emotion.HAPPY,
                "Note Timer",
                f"Timing ready ({d}). Press Add or Enter to save the note with this timer.",
            ),
        )

    def _refresh_profile_buttons(self) -> None:
        while self._modes_row.count():
            item = self._modes_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        for prof in self._profiles.list_profiles():
            name = prof["name"]
            btn = make_button(
                self,
                name,
                lambda n=name: self._emit_action("profile_run", {"name": n}),
            )
            plan_txt = prof.get("power_plan") or "keep"
            sleep_txt = "ON" if prof.get("prevent_sleep") else "OFF"
            tgt_count = len(prof.get("launch_targets", []))
            btn.setToolTip(
                f"Power: {plan_txt} | Sleep Lock: {sleep_txt} | Targets: {tgt_count}\n"
                "Left-click: activate | Right-click: edit or delete"
            )
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.customContextMenuRequested.connect(
                lambda pos, b=btn, p=prof: self._show_profile_menu(b.mapToGlobal(pos), p)
            )
            self._modes_row.addWidget(btn)
        add_btn = make_button(self, "+ Custom", lambda: self._open_profile_form(None), primary=True)
        self._modes_row.addWidget(add_btn)
        self._modes_row.addStretch(1)

    def _show_profile_menu(self, global_pos, prof: dict[str, Any]) -> None:
        menu = QMenu(self)
        run_act = menu.addAction("Activate")
        edit_act = menu.addAction("Edit")
        del_act = menu.addAction("Delete")
        chosen = menu.exec(global_pos)
        if chosen == run_act:
            self._emit_action("profile_run", {"name": prof["name"]})
        elif chosen == edit_act:
            self._open_profile_form(prof)
        elif chosen == del_act:
            def _op() -> ActionResponse:
                self._profiles.delete_profile(prof["name"])
                self._refresh_profile_buttons()
                return format_rei_response(
                    "profile_delete", Emotion.IDLE, "Quick Mode", f"Removed mode '{prof['name']}'."
                )

            self._dispatch_local("profile_delete", _op)

    def _open_profile_form(self, prof: dict[str, Any] | None) -> None:
        self._shortcut_form_box.hide()
        self._confirm_box.hide()
        self._note_timing_box.hide()
        self._port_query_box.hide()
        self._disk_scan_box.hide()
        res_list, plans = self._backend.list_power_plans()
        active_plan = next((p for p in plans if p.active), None) if res_list.ok else None

        if prof:
            self._pf_is_edit = True
            self._editing_profile_old_name = prof["name"]
            self._pf_title.setText("Edit Quick Mode")
            self._pf_name.setText(prof["name"])
            self._pf_plan.clear()
            self._pf_plan.addItem("Keep Current Power Plan", "")
            for p in plans:
                self._pf_plan.addItem(p.name, p.name)
            cur_plan = str(prof.get("power_plan", ""))
            idx = self._pf_plan.findData(cur_plan)
            if idx < 0 and cur_plan:
                self._pf_plan.addItem(cur_plan, cur_plan)
                idx = self._pf_plan.findData(cur_plan)
            self._pf_plan.setCurrentIndex(max(0, idx))
            self._pf_sleep.setChecked(bool(prof.get("prevent_sleep", False)))
            self._pf_targets.setText("; ".join(prof.get("launch_targets", [])))
            self._pf_summary.hide()
            self._pf_edit_container.show()
        else:
            self._pf_is_edit = False
            self._editing_profile_old_name = ""
            self._captured_plan = active_plan.name if active_plan else ""
            self._captured_sleep = self._sleep_prevent_active
            self._pf_title.setText("Save Current Settings as Mode")
            self._pf_name.clear()
            plan_lbl = self._captured_plan or "Current"
            sleep_lbl = "ON" if self._captured_sleep else "OFF"
            self._pf_summary.setText(f"Saves current state: Power = {plan_lbl} | Sleep Lock = {sleep_lbl}")
            self._pf_summary.show()
            self._pf_edit_container.hide()
        self._profile_form_box.show()
        self._pf_name.setFocus()

    def _browse_profile_target(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, "Select Application or File")
        if not chosen:
            chosen = QFileDialog.getExistingDirectory(self, "Select Folder")
        if chosen:
            cur = self._pf_targets.text().strip()
            self._pf_targets.setText(f"{cur}; {chosen}" if cur else chosen)

    def _save_profile_form(self) -> None:
        name = self._pf_name.text().strip()
        if self._pf_is_edit:
            plan = str(self._pf_plan.currentData() or "")
            sleep_lock = self._pf_sleep.isChecked()
            targets = [t.strip() for t in self._pf_targets.text().split(";") if t.strip()]
        else:
            plan = self._captured_plan
            sleep_lock = self._captured_sleep
            targets = []

        def _op() -> ActionResponse:
            if not name:
                return format_rei_response(
                    "profile_save", Emotion.IDLE, "Quick Mode", "Mode name is required.", success=False
                )
            self._profiles.save_profile(
                name,
                power_plan=plan,
                prevent_sleep=sleep_lock,
                launch_targets=targets,
                old_name=self._editing_profile_old_name,
            )
            self._profile_form_box.hide()
            self._refresh_profile_buttons()
            verb = "Updated" if self._editing_profile_old_name else "Saved"
            return format_rei_response("profile_save", Emotion.HAPPY, "Quick Mode", f"{verb} mode '{name}'.")

        self._dispatch_local("profile_save", _op)

    def _clear_cb_list(self) -> None:
        while self._cb_list_layout.count():
            item = self._cb_list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _populate_process_rows(self, rows: list[tuple[int, str, str]]) -> None:
        self._clear_cb_list()
        for pid, name, detail in rows:
            row_w = QWidget(self._cb_list_host)
            row_lay = QHBoxLayout(row_w)
            row_lay.setContentsMargins(0, 1, 0, 1)
            row_lay.setSpacing(6)
            lbl = QLabel(f"{name} ({pid}) — {detail}", row_w)
            lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12px; font-weight: 600; background: transparent;")
            lbl.setWordWrap(True)
            end_btn = make_button(
                row_w,
                "End",
                lambda p=pid, n=name: self._emit_action("process_kill", {"pid": p, "name": n}),
            )
            row_lay.addWidget(lbl, 1)
            row_lay.addWidget(end_btn)
            self._cb_list_layout.addWidget(row_w)
        self._cb_list_host.show()

    def _on_inspect_ram_processes(self) -> None:
        self._shortcut_form_box.hide()
        self._confirm_box.hide()
        self._note_timing_box.hide()
        self._profile_form_box.hide()
        self._port_query_box.hide()
        self._disk_scan_box.hide()
        self._crop_box.hide()

        def _op() -> ActionResponse:
            self._rei_image_preview.clear()
            self._rei_image_preview.hide()
            items = self._backend.list_top_ram_processes(limit=8)
            if not items:
                self._cb_list_host.hide()
                return format_rei_response(
                    "ram_consumers", Emotion.IDLE, "Top RAM Consumers", "No process metrics available.", success=False
                )
            self._populate_process_rows([(pid, name, f"{mb:.1f} MB") for pid, name, mb in items])
            return format_rei_response(
                "ram_consumers",
                Emotion.HAPPY,
                "Top RAM Consumers",
                "Click End next to a process to terminate it (asks confirmation):",
            )

        self._dispatch_local("ram_consumers", _op)

    def _open_port_query_form(self) -> None:
        self._shortcut_form_box.hide()
        self._confirm_box.hide()
        self._note_timing_box.hide()
        self._profile_form_box.hide()
        self._disk_scan_box.hide()
        self._cb_list_host.hide()
        self._rei_image_preview.clear()
        self._rei_image_preview.hide()
        self._port_query_box.show()
        self._set_emotion_badge(Emotion.IDLE)
        self._rei_title.setText("Port Inspector")
        self._rei_body.setText(format_feedback_html("Enter a port number below and click Find.", Emotion.IDLE))
        self._pq_port.setFocus()

    def _run_port_check(self) -> None:
        port = self._pq_port.value()

        def _op() -> ActionResponse:
            self._rei_image_preview.clear()
            self._rei_image_preview.hide()
            items = self._backend.find_port_processes(port)
            if not items:
                self._cb_list_host.hide()
                return format_rei_response(
                    "port_check", Emotion.IDLE, f"Port {port}", f"No active process is bound to port {port}."
                )
            self._populate_process_rows([(pid, name, status) for pid, name, status in items])
            return format_rei_response(
                "port_check",
                Emotion.HAPPY,
                f"Port {port}",
                f"Found {len(items)} process(es) on port {port}. Click End to terminate:",
            )

        self._dispatch_local("port_check", _op)

    def _open_disk_scan_form(self) -> None:
        self._shortcut_form_box.hide()
        self._confirm_box.hide()
        self._note_timing_box.hide()
        self._profile_form_box.hide()
        self._port_query_box.hide()
        self._cb_list_host.hide()
        self._rei_image_preview.clear()
        self._rei_image_preview.hide()

        self._ds_scope.clear()
        self._ds_scope.addItem("User Folder (Fast)", [str(Path.home())])
        drives = self._backend.list_fixed_drives()
        for d in drives:
            self._ds_scope.addItem(f"Drive {d}", [d])
        if len(drives) > 1:
            self._ds_scope.addItem("All Drives (Full PC)", drives)

        self._disk_scan_box.show()
        self._set_emotion_badge(Emotion.IDLE)
        self._rei_title.setText("Large File Finder")
        self._rei_body.setText(
            format_feedback_html("Select a scan scope below and click Scan (or pick a custom folder).", Emotion.IDLE)
        )

    def _run_disk_scan(self) -> None:
        roots = list(self._ds_scope.currentData() or [])
        if roots:
            self._emit_action("disk_scan", {"roots": roots})

    def _scan_custom_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder to Scan")
        if folder:
            self._emit_action("disk_scan", {"roots": [folder]})

    def _populate_large_file_rows(self, items: list[tuple[str, int]]) -> None:
        self._clear_cb_list()
        for path, size_bytes in items:
            if size_bytes >= 1024**3:
                sz_txt = f"{size_bytes / (1024**3):.2f} GB"
            else:
                sz_txt = f"{size_bytes / (1024**2):.1f} MB"
            name = Path(path).name or path
            row_w = QWidget(self._cb_list_host)
            row_lay = QHBoxLayout(row_w)
            row_lay.setContentsMargins(0, 1, 0, 1)
            row_lay.setSpacing(6)
            lbl = QLabel(f"{name} — {sz_txt}", row_w)
            lbl.setToolTip(path)
            lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12px; font-weight: 600; background: transparent;")
            lbl.setWordWrap(True)
            open_btn = make_button(row_w, "Open", lambda p=path: self._backend.reveal_in_explorer(p))
            del_btn = make_button(
                row_w,
                "Del",
                lambda p=path, s=sz_txt: self._emit_action("file_delete", {"path": p, "size_txt": s}),
            )
            row_lay.addWidget(lbl, 1)
            row_lay.addWidget(open_btn)
            row_lay.addWidget(del_btn)
            self._cb_list_layout.addWidget(row_w)
        self._cb_list_host.show()

    def _on_notes_changed(self) -> None:
        self._sync_note_alarm_timer()
        self.overlay_sync_needed.emit()

    def _sync_note_alarm_timer(self) -> None:
        has_active = any(
            str(n.get("due_at", "")).strip() and not bool(n.get("done", False))
            for n in self._notes.list_notes(limit=0)
        )
        if has_active and not self._note_alarm_timer.isActive():
            self._note_alarm_timer.start()
        elif not has_active and self._note_alarm_timer.isActive():
            self._note_alarm_timer.stop()

    def _on_note_alarm_tick(self) -> None:
        triggered = self._notes.check_due_notes()
        if triggered:
            QApplication.beep()
            titles = ", ".join(
                (str(n.get("title", "")).strip() or str(n.get("text", ""))[:32])
                for n in triggered
            )
            msg = f"Note timer reached: {titles}"
            self.alarm_triggered.emit(msg)
            self._dispatch_local(
                "note_timer_due",
                lambda m=msg: format_rei_response("note_timer_due", Emotion.HAPPY, "Note Timer", m),
            )
        self._notes_widget.refresh_notes()
        self.overlay_sync_needed.emit()
        self._sync_note_alarm_timer()

    def _on_edit_overlay_pos(self) -> None:
        dlg = OverlayPositionEditorDialog(
            self._notes,
            self._settings,
            self.get_timer_overlay_text(),
            self,
        )
        if dlg.exec() == OverlayPositionEditorDialog.DialogCode.Accepted:
            self.overlay_pos_saved.emit()

    def _on_clipboard_changed(self) -> None:
        cb = QGuiApplication.clipboard()
        mime = cb.mimeData()
        img = cb.image()
        if mime is not None and mime.hasImage() and not img.isNull():
            digest = hashlib.blake2b(memoryview(img.constBits()), digest_size=16).hexdigest()
            key = (img.width(), img.height(), digest)
            self._clipboard_history = [
                h for h in self._clipboard_history if not (h["kind"] == "image" and h.get("key") == key)
            ]
            self._clipboard_history.insert(
                0,
                {
                    "kind": "image",
                    "key": key,
                    "image": img,
                    "label": f"Image ({img.width()}x{img.height()} px)",
                },
            )
            self._clipboard_history = self._clipboard_history[:15]
            return

        text = cb.text()
        if text:
            self._clipboard_history = [
                h for h in self._clipboard_history if not (h["kind"] == "text" and h["text"] == text)
            ]
            self._clipboard_history.insert(0, {"kind": "text", "text": text})
            self._clipboard_history = self._clipboard_history[:15]

    def _open_image_preview(self, img) -> None:
        dlg = _ImagePreviewDialog(img, self)
        dlg.exec()

    def _on_list_clipboard(self) -> None:
        self._shortcut_form_box.hide()
        self._confirm_box.hide()
        self._note_timing_box.hide()
        self._disk_scan_box.hide()
        self._on_clipboard_changed()

        def _inspect() -> ActionResponse:
            self._rei_image_preview.clear()
            self._rei_image_preview.hide()
            while self._cb_list_layout.count():
                item = self._cb_list_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()

            if not self._clipboard_history:
                self._cb_list_host.hide()
                return format_rei_response(
                    "clipboard_show",
                    Emotion.IDLE,
                    "Clipboard History",
                    "Clipboard history is empty.",
                )

            avail_w = max(240, self._rei_body_scroll.viewport().width() - 12)
            for idx, entry in enumerate(self._clipboard_history):
                num = idx + 1
                if entry["kind"] == "image":
                    lbl = QLabel(f"{num}. {entry['label']}", self._cb_list_host)
                    lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px; font-weight: 700; background: transparent;")
                    self._cb_list_layout.addWidget(lbl)

                    pm = QPixmap.fromImage(entry["image"])
                    if pm.width() > avail_w:
                        pm = pm.scaledToWidth(avail_w, Qt.TransformationMode.SmoothTransformation)
                    img_lbl = _ClickableImageLabel(self._cb_list_host)
                    img_lbl.setPixmap(pm)
                    img_lbl.setToolTip("Left-click: copy | Right-click: preview")
                    img_lbl.clicked.connect(lambda i=idx: self._on_pick_clipboard_item(i))
                    img_lbl.right_clicked.connect(lambda im=entry["image"]: self._open_image_preview(im))
                    self._cb_list_layout.addWidget(img_lbl)
                else:
                    flat = " ".join(entry["text"].splitlines()).strip()
                    preview = flat[:46] + ("..." if len(flat) > 46 else "")
                    btn = QPushButton(f"{num}. {preview}", self._cb_list_host)
                    btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn.setToolTip("Click to copy to clipboard")
                    btn.setStyleSheet(
                        f"""
                        QPushButton {{
                            background: transparent;
                            border: none;
                            text-align: left;
                            color: {TEXT_PRIMARY};
                            font-size: 13px;
                            font-weight: 700;
                            padding: 1px 0px;
                        }}
                        QPushButton:hover {{
                            color: {ACCENT_ORANGE};
                        }}
                        """
                    )
                    btn.clicked.connect(lambda _c=False, i=idx: self._on_pick_clipboard_item(i))
                    self._cb_list_layout.addWidget(btn)

            self._cb_list_host.show()
            return format_rei_response(
                "clipboard_show",
                Emotion.HAPPY,
                "Clipboard History (Last 15)",
                "Left-click to copy (right-click images to preview):",
            )

        self._dispatch_local("clipboard_show", _inspect)

    def _on_pick_clipboard_item(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._clipboard_history):
            return
        entry = self._clipboard_history[idx]
        cb = QGuiApplication.clipboard()
        if entry["kind"] == "image":
            cb.setImage(entry["image"])
            desc = entry["label"]
        else:
            cb.setText(entry["text"])
            flat = " ".join(entry["text"].splitlines()).strip()
            desc = flat[:50] + ("..." if len(flat) > 50 else "")
        self._dispatch_local(
            "clipboard_pick",
            lambda n=idx + 1, d=desc: format_rei_response(
                "clipboard_pick",
                Emotion.HAPPY,
                "Clipboard",
                f"Copied #{n}: {d}",
            ),
        )

    def _build_power_timer_card(self, parent: QWidget) -> QGroupBox:
        box = QGroupBox("Power Timer", parent)
        lay = QVBoxLayout(box)
        lay.setSpacing(8)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        for mins in (15, 30, 60, 120):
            label = f"{mins}m" if mins < 60 else f"{mins // 60}h"
            preset_row.addWidget(make_button(box, label, lambda m=mins: self._timer_minutes.setValue(m)))
        preset_row.addStretch(1)
        lay.addLayout(preset_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)
        self._timer_mode = QComboBox(box)
        self._timer_mode.addItems(["Shutdown", "Sleep"])

        self._timer_minutes = QSpinBox(box)
        self._timer_minutes.setRange(1, 1440)
        self._timer_minutes.setValue(30)
        self._timer_minutes.setSuffix(" min")
        self._timer_minutes.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self._timer_minutes.setFixedWidth(74)

        self._timer_start_btn = make_button(box, "Start", self._on_power_timer_start, primary=True)
        self._timer_cancel_btn = make_button(box, "Cancel", self._on_power_timer_cancel)
        self._timer_cancel_btn.setEnabled(False)

        ctrl_row.addWidget(self._timer_mode)
        ctrl_row.addWidget(self._timer_minutes)
        ctrl_row.addWidget(self._timer_start_btn)
        ctrl_row.addWidget(self._timer_cancel_btn)
        ctrl_row.addStretch(1)
        lay.addLayout(ctrl_row)

        self._timer_status = QLabel("Status: Inactive", box)
        self._timer_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        lay.addWidget(self._timer_status)
        lay.addStretch(1)
        return box

    def _on_power_timer_start(self) -> None:
        if self._is_busy:
            self._emit_action("power_timer_shutdown", {"minutes": self._timer_minutes.value()})
            return
        minutes = self._timer_minutes.value()
        mode = self._timer_mode.currentText()
        if mode == "Shutdown":
            if self._power_timer_mode == "Sleep":
                self._stop_local_countdown()
            self._pending_shutdown_minutes = minutes
            self._emit_action("power_timer_shutdown", {"minutes": minutes})
            return

        def _start_sleep() -> ActionResponse:
            if self._power_timer_mode == "Shutdown":
                self._backend.cancel_scheduled_shutdown()
            self._start_local_countdown("Sleep", minutes * 60)
            return format_rei_response(
                "power_timer_sleep_start",
                Emotion.HAPPY,
                "Power Timer",
                f"Sleep timer started for {minutes} minute(s) (active while app stays open).",
            )

        self._dispatch_local("power_timer_sleep_start", _start_sleep)

    def _on_power_timer_cancel(self) -> None:
        if self._power_timer_mode == "Shutdown":
            self._emit_action("power_timer_cancel_shutdown")
            return
        if self._power_timer_mode == "Sleep":
            def _cancel_sleep() -> ActionResponse:
                self._stop_local_countdown()
                return format_rei_response(
                    "power_timer_cancel_sleep",
                    Emotion.IDLE,
                    "Power Timer",
                    "Scheduled sleep timer cancelled.",
                )

            self._dispatch_local("power_timer_cancel_sleep", _cancel_sleep)

    def _start_local_countdown(self, mode: str, seconds: int) -> None:
        self._power_timer_mode = mode
        self._power_timer_remaining = max(1, seconds)
        self._timer_cancel_btn.setEnabled(True)
        self._update_timer_ui()
        self._power_timer.start()
        self.overlay_sync_needed.emit()

    def _stop_local_countdown(self) -> None:
        self._power_timer.stop()
        self._power_timer_mode = ""
        self._power_timer_remaining = 0
        self._timer_cancel_btn.setEnabled(False)
        self._update_timer_ui()
        self.overlay_sync_needed.emit()

    def _on_power_timer_tick(self) -> None:
        if self._power_timer_remaining <= 1:
            mode = self._power_timer_mode
            self._stop_local_countdown()
            if mode == "Sleep":
                self._emit_action("power_timer_sleep")
            return
        self._power_timer_remaining -= 1
        self._update_timer_ui()
        self.overlay_sync_needed.emit()

    def get_timer_overlay_text(self) -> str:
        if not self._power_timer_mode or self._power_timer_remaining <= 0:
            return ""
        hrs, rem = divmod(self._power_timer_remaining, 3600)
        mins, secs = divmod(rem, 60)
        fmt = f"{hrs:02d}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins:02d}:{secs:02d}"
        return f"{self._power_timer_mode}  {fmt}"

    def _update_timer_ui(self) -> None:
        if not self._power_timer_mode or self._power_timer_remaining <= 0:
            self._timer_status.setText("Status: Inactive")
            self._timer_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
            return
        hrs, rem = divmod(self._power_timer_remaining, 3600)
        mins, secs = divmod(rem, 60)
        fmt = f"{hrs:02d}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins:02d}:{secs:02d}"
        note = " (app must stay open)" if self._power_timer_mode == "Sleep" else " (Windows timer)"
        self._timer_status.setText(f"{self._power_timer_mode} in {fmt}{note}")
        self._timer_status.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 600;")

    def _dispatch_local(self, action_id: str, fn: Callable[[], ActionResponse]) -> None:
        if self._local_runner is not None:
            self._local_runner(action_id, fn)
            return
        if self._is_busy:
            self.show_busy_warning(
                format_rei_response(
                    action_id,
                    Emotion.WARNING,
                    "Operation In Progress",
                    "Another operation is currently executing. Wait for completion before starting a new one.",
                    success=False,
                )
            )
            return
        self.show_response(fn())

    def _on_unit_feedback(self, response: ActionResponse) -> None:
        self._dispatch_local(response.action_id, lambda r=response: r)

    def _emit_local(self, action_id: str, emotion: Emotion, title: str, detail: str) -> None:
        self._dispatch_local(
            action_id,
            lambda: format_rei_response(action_id, emotion, title, detail),
        )

    def _refresh_explorer_badges(self) -> None:
        vis = self._backend.get_explorer_visibility()
        for lbl, enabled in ((self._hidden_badge, vis.show_hidden), (self._ext_badge, vis.show_extensions)):
            color = EMOTION_COLORS[Emotion.HAPPY] if enabled else TEXT_MUTED
            lbl.setText("[ON]" if enabled else "[OFF]")
            lbl.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 700;")

    def _populate_timeout_combo(self, combo: QComboBox, current_min: int) -> None:
        presets = [1, 3, 5, 10, 15, 30, 60, 120, 0]
        if current_min not in presets:
            presets.insert(0, current_min)
        combo.clear()
        for mins in presets:
            label = "Never" if mins == 0 else (f"{mins // 60} hr" if mins >= 60 and mins % 60 == 0 else f"{mins} min")
            combo.addItem(label, mins)
        idx = combo.findData(current_min)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _refresh_power_timeouts(self) -> None:
        timeouts = self._backend.get_power_timeouts()
        self._populate_timeout_combo(self._screen_combo, timeouts.screen_ac_min)
        self._populate_timeout_combo(self._sleep_combo, timeouts.sleep_ac_min)

    def _on_apply_timeouts(self) -> None:
        self._emit_action(
            "power_timeouts_set",
            {
                "screen_ac_min": int(self._screen_combo.currentData()),
                "sleep_ac_min": int(self._sleep_combo.currentData()),
            },
        )

    def _refresh_power_plans(self) -> None:
        self._power_combo.clear()
        res, plans = self._backend.list_power_plans()
        if not res.ok:
            self._active_plan_lbl.setText("Active: Unavailable")
            return
        active_idx = 0
        active_name = "--"
        for idx, plan in enumerate(plans):
            label = f"{plan.name} (Active)" if plan.active else plan.name
            self._power_combo.addItem(label, plan.guid)
            if plan.active:
                active_idx = idx
                active_name = plan.name
        self._power_combo.setCurrentIndex(active_idx)
        self._active_plan_lbl.setText(f"Active: {active_name}")

    def _on_apply_power_plan(self) -> None:
        guid = self._power_combo.currentData()
        if guid:
            self._emit_action("power_set", {"guid": str(guid)})

    def _refresh_logs_view(self) -> None:
        entries = self._logger.read_recent(30)
        lines = [
            f"{e.get('ts', '')} | {e.get('action_id', '')} | {e.get('emotion', '')} | {e.get('title', '')}"
            for e in reversed(entries)
        ]
        self._logs_view.setPlainText("\n".join(lines) if lines else "No recorded activity yet.")

    def _apply_theme(self) -> None:
        self.setStyleSheet(
            f"""
            QWidget {{ background-color: {BG_DARK}; color: {TEXT_PRIMARY}; }}
            QFrame#TitleBar {{
                background-color: {BG_SIDEBAR};
                border-bottom: 1px solid {BORDER_SUBTLE};
            }}
            QFrame#Sidebar {{
                background-color: {BG_SIDEBAR};
                border-right: 1px solid {BORDER_SUBTLE};
            }}
            QFrame#Sidebar QLabel {{
                background-color: transparent;
            }}
            QFrame#ReiPanel {{
                background-color: {BG_SIDEBAR};
                border-left: 1px solid {BORDER_SUBTLE};
            }}
            QFrame#ReiPanel QLabel {{
                background-color: transparent;
            }}
            QFrame#ReiAvatar, QFrame#ReiBubble, QFrame#ConfirmBox, QFrame#ShortcutFormBox, QFrame#ChatPlaceholder {{
                background-color: {BG_PANEL};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 10px;
            }}
            QListWidget#NavList {{
                background: transparent;
                border: none;
                outline: none;
            }}
            QListWidget#NavList::item {{
                padding: 9px 10px;
                border-radius: 6px;
                margin-bottom: 2px;
                color: {TEXT_MUTED};
            }}
            QListWidget#NavList::item:selected {{
                background-color: {BG_PANEL};
                color: {TEXT_PRIMARY};
                border-left: 3px solid {ACCENT_ORANGE};
            }}
            QGroupBox {{
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 8px;
                margin-top: 8px;
                padding-top: 12px;
                font-weight: 600;
            }}
            QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}
            QLineEdit, QComboBox, QSpinBox, QTimeEdit, QTextEdit, QPlainTextEdit {{
                background-color: {BG_PANEL};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 6px;
                padding: 5px 8px;
                color: {TEXT_PRIMARY};
            }}
            QComboBox QAbstractItemView {{
                background-color: {BG_PANEL};
                color: {TEXT_PRIMARY};
                border: 1px solid {BORDER_SUBTLE};
                selection-background-color: {ACCENT_ORANGE};
                selection-color: {PRIMARY_FG};
            }}
            QCheckBox {{
                background: transparent;
                color: {TEXT_PRIMARY};
                spacing: 8px;
            }}
            QCheckBox::indicator {{
                width: 15px;
                height: 15px;
                border-radius: 4px;
                border: 1px solid {BORDER_SUBTLE};
                background-color: {BG_PANEL};
            }}
            QCheckBox::indicator:checked {{
                background-color: {ACCENT_ORANGE};
                border-color: {ACCENT_ORANGE};
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 8px;
                margin: 2px 0;
            }}
            QScrollBar::handle:vertical {{
                background: {BORDER_SUBTLE};
                min-height: 28px;
                border-radius: 4px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {ACCENT_ORANGE};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
                height: 0px;
            }}
            """
        )
