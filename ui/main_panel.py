"""Windowed desktop assistant UI: left sidebar, center pages, right Rei panel."""

from collections.abc import Callable
from ctypes import wintypes
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import sys
from typing import Any
import uuid

from PySide6.QtCore import QEvent, QPoint, QSize, QTime, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from core.identity import APP_NAME, APP_VERSION, LEGAL_NOTICE_FULL, LEGAL_NOTICE_SHORT, rei_response
from core.logger import ActivityLogger
from core.models import ActionResponse, Emotion
from core.tools import AppSettingsStore, NotesStore, ProfilesStore, ShortcutsStore, get_storage_dir
from platform_layer.base import SystemBackend
from platform_layer.windows import adjust_maximized_nccalcsize, enable_native_frameless_snap
from ui.folder_shortcuts import CustomFolderShortcutsWidget
from ui.hotkeys import HotkeyRecorderButton
from ui.notes_widget import QuickNotesWidget
from ui.overlay_widget import OverlayPositionEditorDialog
from ui.perf_page import PerformanceMonitorPage
from ui.rei_widgets import ClickableImageLabel, ImagePreviewDialog, SquareCropWidget
from ui.title_bar import NAV_ITEMS, TitleBar
from ui.theme import (
    ACCENT_ORANGE,
    BG_DARK,
    BG_PANEL,
    BG_SIDEBAR,
    BORDER_SUBTLE,
    DEFAULT_THEME_NAME,
    EMOTION_COLORS,
    PRIMARY_FG,
    REI_DARK_PALETTE,
    TEXT_MUTED,
    TEXT_PRIMARY,
    THEME_COLOR_FIELDS,
    button_qss,
    format_feedback_html,
    make_button,
    normalize_hex_color,
    resolve_active_palette,
    themed_chevron_url,
)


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
    hotkey_updated = Signal(str, str)
    update_requested = Signal()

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

        self._title_bar = TitleBar(APP_NAME, NAV_ITEMS, self)
        self._title_bar.tab_clicked.connect(self._on_nav_changed)
        self._title_bar.update_clicked.connect(self.update_requested.emit)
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
        self._native_snap_ready = False
        if sys.platform != "win32":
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
        if sys.platform == "win32" and not self._native_snap_ready:
            self._native_snap_ready = True
            enable_native_frameless_snap(int(self.winId()))
        self._sync_perf_timer()
        self._reflow_bento_pages()
        if self._pages.currentWidget() is self._system_page:
            self._refresh_system_live_state()

    def changeEvent(self, event) -> None:  # type: ignore[override]
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._title_bar.set_maximized_state(self.isMaximized())

    def nativeEvent(self, eventType, message):  # type: ignore[override]
        if sys.platform == "win32" and eventType == b"windows_generic_MSG" and message is not None:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0083:  # WM_NCCALCSIZE
                if msg.wParam:
                    adjust_maximized_nccalcsize(int(msg.hWnd), int(msg.lParam))
                return True, 0
            if msg.message == 0x0084:  # WM_NCHITTEST
                dpr = self.devicePixelRatioF() or 1.0
                sx = int(msg.lParam & 0xFFFF)
                sy = int((msg.lParam >> 16) & 0xFFFF)
                if sx >= 0x8000:
                    sx -= 0x10000
                if sy >= 0x8000:
                    sy -= 0x10000
                local = self.mapFromGlobal(QPoint(int(round(sx / dpr)), int(round(sy / dpr))))
                w, h = self.width(), self.height()
                b = 7
                if not self.isMaximized():
                    left = local.x() < b
                    right = local.x() >= w - b
                    top = local.y() < b
                    bottom = local.y() >= h - b
                    if top and left:
                        return True, 13  # HTTOPLEFT
                    if top and right:
                        return True, 14  # HTTOPRIGHT
                    if bottom and left:
                        return True, 16  # HTBOTTOMLEFT
                    if bottom and right:
                        return True, 17  # HTBOTTOMRIGHT
                    if left:
                        return True, 10  # HTLEFT
                    if right:
                        return True, 11  # HTRIGHT
                    if top:
                        return True, 12  # HTTOP
                    if bottom:
                        return True, 15  # HTBOTTOM
                tb = self._title_bar
                if tb.geometry().contains(local):
                    tb_pos = tb.mapFrom(self, local)
                    if tb._max_btn.geometry().contains(tb_pos):
                        return True, 9  # HTMAXBUTTON (enables Win11 Snap Layouts)
                    child = tb.childAt(tb_pos)
                    if isinstance(child, QPushButton):
                        return True, 1  # HTCLIENT
                    return True, 2  # HTCAPTION
                return True, 1  # HTCLIENT
            if msg.message == 0x00A1 and msg.wParam == 9:  # WM_NCLBUTTONDOWN on HTMAXBUTTON
                return True, 0
            if msg.message == 0x00A2 and msg.wParam == 9:  # WM_NCLBUTTONUP on HTMAXBUTTON
                self._toggle_maximize()
                return True, 0
        return super().nativeEvent(eventType, message)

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
        self._hide_rei_forms()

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
        self._hide_rei_forms(keep=self._port_query_box if response.action_id == "port_check" else None)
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
        self._hide_rei_forms(keep=self._confirm_box)
        self._confirm_box.show()
        self._confirm_enter_sc.setEnabled(True)
        self._confirm_num_enter_sc.setEnabled(True)
        self._confirm_yes_btn.setFocus()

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
            settings=self._settings,
            overlay_enabled=self._settings.get_overlay_enabled(),
            parent=left_card,
        )
        self._notes_widget.local_op_requested.connect(self._dispatch_local)
        self._notes_widget.notes_changed.connect(self._on_notes_changed)
        self._notes_widget.overlay_toggle_requested.connect(self._on_notes_overlay_requested)
        self._notes_widget.edit_overlay_pos_requested.connect(self._on_edit_overlay_pos)
        self._notes_widget.clipboard_inspect_requested.connect(self._on_list_clipboard)
        self._notes_widget.set_timing_requested.connect(self._open_note_timing_form)
        self._notes_widget.notes_color_pick_requested.connect(self._open_notes_color_picker)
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

        theme_sep = QFrame(display_box)
        theme_sep.setFrameShape(QFrame.Shape.HLine)
        theme_sep.setStyleSheet(f"color: {BORDER_SUBTLE}; background-color: {BORDER_SUBTLE}; max-height: 1px;")
        d_lay.addWidget(theme_sep)

        theme_hdr = QLabel("Theme", display_box)
        theme_hdr.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 700;")
        d_lay.addWidget(theme_hdr)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(8)
        theme_row.addWidget(QLabel("Preset:", display_box))
        self._theme_combo = QComboBox(display_box)
        self._theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        self._theme_delete_btn = self._make_btn("Delete", self._delete_selected_theme)
        theme_restart_tag = QLabel("(Restart needed)", display_box)
        theme_restart_tag.setStyleSheet(
            f"color: {EMOTION_COLORS[Emotion.WARNING]}; font-size: 11px; font-weight: 600;"
        )
        theme_row.addWidget(self._theme_combo)
        theme_row.addWidget(self._make_btn("Save Theme", self._open_save_theme_form, primary=True))
        theme_row.addWidget(self._theme_delete_btn)
        theme_row.addWidget(self._make_btn("Import...", self._import_theme))
        theme_row.addWidget(self._make_btn("Export...", self._export_theme))
        theme_row.addWidget(theme_restart_tag)
        theme_row.addStretch(1)
        d_lay.addLayout(theme_row)

        ct_grid = QGridLayout()
        ct_grid.setHorizontalSpacing(12)
        ct_grid.setVerticalSpacing(6)
        self._theme_color_inputs: dict[str, tuple[QPushButton, QLineEdit]] = {}
        for idx, (key, label) in enumerate(THEME_COLOR_FIELDS):
            row = idx // 2
            col_base = (idx % 2) * 3
            lbl = QLabel(f"{label}:", display_box)
            swatch = QPushButton("", display_box)
            swatch.setFixedSize(24, 24)
            swatch.setCursor(Qt.CursorShape.PointingHandCursor)
            swatch.setToolTip(f"Pick color for {label}")
            edit = QLineEdit(display_box)
            edit.setMaxLength(9)
            edit.setFixedWidth(92)
            swatch.clicked.connect(lambda _c=False, k=key: self._pick_theme_color(k))
            edit.textChanged.connect(lambda _txt, k=key: self._sync_theme_swatch(k))
            self._theme_color_inputs[key] = (swatch, edit)
            ct_grid.addWidget(lbl, row, col_base)
            ct_grid.addWidget(swatch, row, col_base + 1)
            ct_grid.addWidget(edit, row, col_base + 2)
        d_lay.addLayout(ct_grid)

        layout.addWidget(display_box)

        self._reset_app_settings_inputs()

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

        hotkey_box = QGroupBox("Global Hotkeys", page)
        hk_lay = QVBoxLayout(hotkey_box)
        hk_lay.setSpacing(8)
        hk_row = QHBoxLayout()
        hk_row.setSpacing(8)
        hk_row.addWidget(QLabel("Quick Shortcuts Overlay:", hotkey_box))
        self._shortcuts_hotkey_btn = HotkeyRecorderButton(
            self._settings.get_hotkey("shortcuts_overlay"),
            hotkey_box,
        )
        self._shortcuts_hotkey_btn.combo_recorded.connect(
            lambda combo: self.hotkey_updated.emit("shortcuts_overlay", combo)
        )
        self._shortcuts_hotkey_btn.recording_started.connect(
            lambda: self.hotkey_updated.emit("shortcuts_overlay", "")
        )
        hk_clear_btn = self._make_btn("Clear", self._clear_shortcuts_hotkey)
        hk_row.addWidget(self._shortcuts_hotkey_btn)
        hk_row.addWidget(hk_clear_btn)
        hk_row.addStretch(1)
        hk_lay.addLayout(hk_row)
        hk_hint = QLabel("Works even in tray or games (attempts to unlock cursor). Esc or click outside to close.", hotkey_box)
        hk_hint.setWordWrap(True)
        hk_hint.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        hk_lay.addWidget(hk_hint)
        layout.addWidget(hotkey_box)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(self._make_btn("Shutdown App", lambda: self._emit_action("app_shutdown")))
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

    def _clear_shortcuts_hotkey(self) -> None:
        self._shortcuts_hotkey_btn.set_combo("")
        self.hotkey_updated.emit("shortcuts_overlay", "")

    def set_hotkey_display(self, action_key: str, combo: str) -> None:
        if action_key == "shortcuts_overlay":
            self._shortcuts_hotkey_btn.set_combo(combo)

    def set_available_update(self, version: str | None) -> None:
        self._title_bar.set_update_available(version)

    def _reload_theme_combo(self, select_name: str | None = None) -> None:
        customs = self._settings.get_custom_themes()
        target = select_name if select_name is not None else self._settings.get_theme()
        self._theme_combo.blockSignals(True)
        self._theme_combo.clear()
        self._theme_combo.addItem(DEFAULT_THEME_NAME, DEFAULT_THEME_NAME)
        for name in sorted(customs.keys(), key=str.lower):
            self._theme_combo.addItem(name, name)
        idx = self._theme_combo.findData(target)
        if idx < 0:
            idx = 0
        self._theme_combo.setCurrentIndex(idx)
        self._theme_combo.blockSignals(False)
        self._update_theme_delete_state()

    def _update_theme_delete_state(self) -> None:
        current = str(self._theme_combo.currentData() or DEFAULT_THEME_NAME)
        is_custom = current != DEFAULT_THEME_NAME and current in self._settings.get_custom_themes()
        self._theme_delete_btn.setEnabled(is_custom)

    def _sync_theme_swatch(self, key: str) -> None:
        swatch, edit = self._theme_color_inputs[key]
        norm = normalize_hex_color(edit.text()) or REI_DARK_PALETTE[key]
        swatch.setStyleSheet(
            f"background-color: {norm}; border: 1px solid {BORDER_SUBTLE}; border-radius: 4px;"
        )

    def _load_palette_into_inputs(self, palette: dict[str, str]) -> None:
        for key, (_swatch, edit) in self._theme_color_inputs.items():
            val = normalize_hex_color(palette.get(key, "")) or REI_DARK_PALETTE[key]
            edit.blockSignals(True)
            edit.setText(val)
            edit.blockSignals(False)
            self._sync_theme_swatch(key)

    def _collect_theme_inputs(self) -> tuple[dict[str, str], str | None]:
        palette: dict[str, str] = {}
        for key, (_swatch, edit) in self._theme_color_inputs.items():
            norm = normalize_hex_color(edit.text())
            if norm is None:
                return {}, key
            palette[key] = norm
        return palette, None

    def _pick_theme_color(self, key: str) -> None:
        _swatch, edit = self._theme_color_inputs[key]
        cur = normalize_hex_color(edit.text()) or REI_DARK_PALETTE[key]
        label = dict(THEME_COLOR_FIELDS).get(key, key)
        self._cp_target_key = key
        self._cp_title.setText(f"Pick Color: {label}")
        self._hide_rei_forms(keep=self._color_picker_box)
        self._set_color_picker_value(QColor(cur))
        self._color_picker_box.show()

    def _set_color_picker_value(self, color: QColor) -> None:
        if not color.isValid():
            return
        self._cp_guard = True
        for slider, spin, comp in (
            (self._cp_r, self._cp_r_spin, color.red()),
            (self._cp_g, self._cp_g_spin, color.green()),
            (self._cp_b, self._cp_b_spin, color.blue()),
        ):
            slider.setValue(comp)
            spin.setValue(comp)
        hex_str = color.name().upper()
        self._cp_hex.setText(hex_str)
        self._cp_preview.setStyleSheet(
            f"background-color: {hex_str}; border: 1px solid {BORDER_SUBTLE}; border-radius: 6px;"
        )
        self._cp_guard = False

    def _on_cp_slider_changed(self) -> None:
        if self._cp_guard:
            return
        c = QColor(self._cp_r.value(), self._cp_g.value(), self._cp_b.value())
        self._set_color_picker_value(c)

    def _on_cp_spin_changed(self) -> None:
        if self._cp_guard:
            return
        c = QColor(self._cp_r_spin.value(), self._cp_g_spin.value(), self._cp_b_spin.value())
        self._set_color_picker_value(c)

    def _on_cp_hex_edited(self, text: str) -> None:
        if self._cp_guard:
            return
        norm = normalize_hex_color(text)
        if norm:
            self._set_color_picker_value(QColor(norm))

    def _open_notes_color_picker(self) -> None:
        cur = normalize_hex_color(self._notes_widget.current_draft_color()) or "#F5F7FA"
        self._cp_target_key = "__notes_color__"
        self._cp_title.setText("Pick Color: Notes & Overlay")
        self._hide_rei_forms(keep=self._color_picker_box)
        self._set_color_picker_value(QColor(cur))
        self._color_picker_box.show()

    def _apply_color_picker(self) -> None:
        key = self._cp_target_key
        norm = normalize_hex_color(self._cp_hex.text())
        if key == "__notes_color__" and norm:
            self._notes_widget.apply_notes_color(norm)
        elif key in self._theme_color_inputs and norm:
            _swatch, edit = self._theme_color_inputs[key]
            edit.setText(norm)
        self._color_picker_box.hide()

    def _on_theme_combo_changed(self) -> None:
        selected = str(self._theme_combo.currentData() or DEFAULT_THEME_NAME)
        customs = self._settings.get_custom_themes()
        pal = dict(REI_DARK_PALETTE)
        if selected in customs:
            pal.update(customs[selected])
        self._load_palette_into_inputs(pal)
        self._update_theme_delete_state()

    def _open_save_theme_form(self) -> None:
        _palette, bad_key = self._collect_theme_inputs()
        if bad_key is not None:
            self._emit_local(
                "theme_save",
                Emotion.IDLE,
                "Save Theme",
                f"Invalid hex color for {bad_key}. Use #RRGGBB format.",
            )
            return
        self._hide_rei_forms(keep=self._theme_name_box)
        selected = str(self._theme_combo.currentData() or DEFAULT_THEME_NAME)
        self._tn_edit.setText("" if selected == DEFAULT_THEME_NAME else selected)
        self._theme_name_box.show()
        self._set_rei_idle_prompt("Save Theme", "What would you like to name this theme?")
        self._tn_edit.setFocus()
        self._tn_edit.selectAll()

    def _save_custom_theme(self) -> None:
        name = self._tn_edit.text().strip()
        if not name or name == DEFAULT_THEME_NAME:
            self._emit_local(
                "theme_save",
                Emotion.IDLE,
                "Custom Theme",
                f"Enter a custom theme name (other than '{DEFAULT_THEME_NAME}').",
            )
            return
        palette, bad_key = self._collect_theme_inputs()
        if bad_key is not None:
            self._emit_local(
                "theme_save",
                Emotion.IDLE,
                "Custom Theme",
                f"Invalid hex color for {bad_key}. Use #RRGGBB format.",
            )
            return
        self._theme_name_box.hide()
        self._settings.save_custom_theme(name, palette)
        self._reload_theme_combo(select_name=name)
        self._emit_local(
            "theme_save",
            Emotion.HAPPY,
            "Custom Theme",
            f"Saved theme '{name}'. Restart to apply all colors.",
        )

    def _delete_selected_theme(self) -> None:
        selected = str(self._theme_combo.currentData() or DEFAULT_THEME_NAME)
        if selected == DEFAULT_THEME_NAME:
            return
        if not self._settings.delete_custom_theme(selected):
            return
        remaining_theme = self._settings.get_theme()
        self._reload_theme_combo(select_name=remaining_theme)
        self._on_theme_combo_changed()
        self._emit_local(
            "theme_delete",
            Emotion.HAPPY,
            "Custom Theme",
            f"Deleted theme '{selected}'. Active theme is now '{remaining_theme}'.",
        )

    def _export_theme(self) -> None:
        palette, bad_key = self._collect_theme_inputs()
        if bad_key is not None:
            self._emit_local(
                "theme_export",
                Emotion.IDLE,
                "Export Theme",
                f"Invalid hex color for {bad_key}. Use #RRGGBB format.",
            )
            return
        name = str(self._theme_combo.currentData() or DEFAULT_THEME_NAME)
        safe_stem = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in name).strip("_") or "theme"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Theme",
            f"{safe_stem}.json",
            "Reistant Theme (*.json)",
        )
        if not path:
            return
        try:
            payload = {"name": name, "colors": palette}
            Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")
            self._emit_local("theme_export", Emotion.HAPPY, "Export Theme", f"Exported theme to '{path}'.")
        except OSError as exc:
            self._emit_local("theme_export", Emotion.WARNING, "Export Theme", f"Export failed: {exc}")

    def _import_theme(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Theme",
            "",
            "Reistant Theme (*.json);;All Files (*)",
        )
        if not path:
            return
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self._emit_local("theme_import", Emotion.WARNING, "Import Theme", f"Invalid theme file: {exc}")
            return

        if not isinstance(raw, dict):
            self._emit_local("theme_import", Emotion.IDLE, "Import Theme", "Theme JSON must be an object.")
            return

        colors_raw = raw.get("colors", raw)
        if not isinstance(colors_raw, dict):
            self._emit_local("theme_import", Emotion.IDLE, "Import Theme", "Missing 'colors' mapping in file.")
            return

        palette = dict(REI_DARK_PALETTE)
        matched = 0
        for key in REI_DARK_PALETTE:
            norm = normalize_hex_color(str(colors_raw.get(key, "")))
            if norm:
                palette[key] = norm
                matched += 1
        if matched == 0:
            self._emit_local("theme_import", Emotion.IDLE, "Import Theme", "No valid theme color keys found.")
            return

        name = str(raw.get("name", "")).strip() or Path(path).stem
        if name == DEFAULT_THEME_NAME:
            name = f"{Path(path).stem} (Imported)"
        self._settings.save_custom_theme(name, palette)
        self._reload_theme_combo(select_name=name)
        self._on_theme_combo_changed()
        self._emit_local(
            "theme_import",
            Emotion.HAPPY,
            "Import Theme",
            f"Imported theme '{name}'. Restart to apply all colors.",
        )

    def _has_unsaved_app_settings(self) -> bool:
        selected_scale = float(self._scale_combo.currentData() or 1.0)
        selected_theme = str(self._theme_combo.currentData() or DEFAULT_THEME_NAME)
        palette, bad_key = self._collect_theme_inputs()
        saved_palette = resolve_active_palette(self._settings)
        colors_changed = bad_key is None and palette != saved_palette
        return (
            abs(selected_scale - self._settings.get_gui_scale()) > 1e-3
            or selected_theme != self._settings.get_theme()
            or colors_changed
        )

    def _reset_app_settings_inputs(self) -> None:
        saved = self._settings.get_gui_scale()
        idx = next(
            (i for i in range(self._scale_combo.count()) if abs(float(self._scale_combo.itemData(i)) - saved) < 1e-3),
            -1,
        )
        if idx < 0:
            self._scale_combo.addItem(f"{int(round(saved * 100))}%", round(saved, 2))
            idx = self._scale_combo.count() - 1
        if idx >= 0:
            self._scale_combo.setCurrentIndex(idx)

        self._reload_theme_combo()
        self._load_palette_into_inputs(resolve_active_palette(self._settings))

    def _save_app_settings(self, *, restart: bool) -> None:
        scale = float(self._scale_combo.currentData() or 1.0)
        theme = str(self._theme_combo.currentData() or DEFAULT_THEME_NAME)
        palette, bad_key = self._collect_theme_inputs()
        if bad_key is not None:
            self._emit_local(
                "app_settings_save",
                Emotion.IDLE,
                "App Settings",
                f"Invalid hex color for {bad_key}. Use #RRGGBB format.",
            )
            return

        scale_changed = abs(scale - self._settings.get_gui_scale()) > 1e-3
        theme_changed = theme != self._settings.get_theme()
        saved_palette = resolve_active_palette(self._settings)
        colors_changed = palette != saved_palette

        if scale_changed:
            self._settings.set_gui_scale(scale)
        if theme_changed:
            self._settings.set_theme(theme)
        if colors_changed or theme_changed:
            self._settings.set_theme_overrides(palette if palette != REI_DARK_PALETTE else None)

        if restart:
            self.restart_requested.emit()
            return

        changed_parts: list[str] = []
        if scale_changed:
            changed_parts.append(f"GUI Scale ({int(scale * 100)}%)")
        if theme_changed or colors_changed:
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
                return rei_response("startup_toggle", "Windows Startup",
                    f"Could not update startup entry: {res.stderr}",
                    success=False, warning=True)
            return rei_response("startup_toggle", "Windows Startup",
                "Enabled launch on Windows startup." if checked else "Disabled launch on Windows startup.",
            )

        self._dispatch_local("startup_toggle", _op)

    def _on_minimize_on_close_toggled(self, checked: bool) -> None:
        self._settings.set_minimize_on_close(checked)
        self._dispatch_local(
            "minimize_on_close_toggle",
            lambda: rei_response("minimize_on_close_toggle", "App Settings",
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
        self._confirm_yes_btn = self._make_btn("Confirm", self._on_confirm_yes, primary=True)
        c_btns.addWidget(self._confirm_yes_btn)
        c_layout.addWidget(c_lbl)
        c_layout.addLayout(c_btns)
        self._confirm_box.hide()
        layout.addWidget(self._confirm_box)
        self._confirm_enter_sc = QShortcut(QKeySequence(Qt.Key.Key_Return), self, self._on_confirm_yes)
        self._confirm_num_enter_sc = QShortcut(QKeySequence(Qt.Key.Key_Enter), self, self._on_confirm_yes)
        self._confirm_enter_sc.setEnabled(False)
        self._confirm_num_enter_sc.setEnabled(False)
        self._rei_form_boxes: list[QWidget] = [self._confirm_box]

        # Inline Folder Shortcut form (right above the chat input)
        self._editing_shortcut_old_name = ""
        self._last_crop_source: tuple[str, QImage] | None = None
        self._shortcut_form_box, sf_lay, self._sf_title = self._make_rei_form_box(
            panel, layout, "Add Folder Shortcut"
        )

        sf_path_row = QHBoxLayout()
        sf_path_row.setSpacing(6)
        self._sf_path = QLineEdit(self._shortcut_form_box)
        self._sf_path.setPlaceholderText("Folder or file path...")
        sf_path_row.addWidget(self._sf_path, 1)
        sf_path_row.addWidget(self._make_btn("Folder...", self._browse_shortcut_folder))
        sf_path_row.addWidget(self._make_btn("File...", self._browse_shortcut_file))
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

        # Inline Note Timing form (in Rei's standard panel spot)
        self._note_timing_box, nt_lay, _nt_title = self._make_rei_form_box(
            panel, layout, "Set Note Timing"
        )

        nt_row = QHBoxLayout()
        nt_row.setSpacing(6)
        self._nt_mode = QComboBox(self._note_timing_box)
        self._nt_mode.addItem("In", "in")
        self._nt_mode.addItem("At", "at")
        self._nt_mode.currentIndexChanged.connect(self._on_nt_mode_changed)

        self._nt_amount = QSpinBox(self._note_timing_box)
        self._nt_amount.setRange(1, 999999)
        self._nt_amount.setValue(30)
        self._nt_amount.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)

        self._nt_unit = QComboBox(self._note_timing_box)
        for u_val, u_lbl in (("sec", "sec"), ("min", "min"), ("hour", "hour"), ("day", "day")):
            self._nt_unit.addItem(u_lbl, u_val)
        self._nt_unit.setCurrentIndex(1)

        self._nt_date = QComboBox(self._note_timing_box)
        self._nt_date.setEditable(True)
        self._nt_date.setToolTip("Target date (YYYY-MM-DD)")
        self._nt_date.hide()

        self._nt_time = QComboBox(self._note_timing_box)
        self._nt_time.setEditable(True)
        self._nt_time.setToolTip("Target time (HH:mm)")
        for h in range(24):
            for m in (0, 30):
                self._nt_time.addItem(f"{h:02d}:{m:02d}")
        self._nt_time.hide()

        nt_row.addWidget(self._nt_mode)
        nt_row.addWidget(self._nt_amount, 1)
        nt_row.addWidget(self._nt_unit)
        nt_row.addWidget(self._nt_date, 1)
        nt_row.addWidget(self._nt_time, 1)
        nt_lay.addLayout(nt_row)

        nt_btns = QHBoxLayout()
        nt_btns.setSpacing(6)
        self._nt_repeat = QCheckBox("Repeat", self._note_timing_box)
        nt_btns.addWidget(self._nt_repeat)
        nt_btns.addStretch(1)
        nt_btns.addWidget(self._make_btn("Cancel", self._note_timing_box.hide))
        nt_btns.addWidget(self._make_btn("Apply", self._apply_note_timing_form, primary=True))
        nt_lay.addLayout(nt_btns)

        # Inline Theme Color Picker (in Rei's standard panel spot)
        self._cp_target_key = ""
        self._cp_guard = False
        self._color_picker_box, cp_lay, self._cp_title = self._make_rei_form_box(
            panel, layout, "Pick Color"
        )
        cp_top = QHBoxLayout()
        cp_top.setSpacing(8)
        self._cp_preview = QLabel("", self._color_picker_box)
        self._cp_preview.setFixedSize(44, 24)
        self._cp_hex = QLineEdit(self._color_picker_box)
        self._cp_hex.setMaxLength(9)
        self._cp_hex.setPlaceholderText("#RRGGBB")
        self._cp_hex.textEdited.connect(self._on_cp_hex_edited)
        cp_top.addWidget(self._cp_preview)
        cp_top.addWidget(self._cp_hex, 1)
        cp_lay.addLayout(cp_top)

        self._cp_r, self._cp_r_spin = self._make_cp_slider(cp_lay, "R")
        self._cp_g, self._cp_g_spin = self._make_cp_slider(cp_lay, "G")
        self._cp_b, self._cp_b_spin = self._make_cp_slider(cp_lay, "B")

        cp_btns = QHBoxLayout()
        cp_btns.setSpacing(6)
        cp_btns.addStretch(1)
        cp_btns.addWidget(self._make_btn("Cancel", self._color_picker_box.hide))
        cp_btns.addWidget(self._make_btn("Apply Color", self._apply_color_picker, primary=True))
        cp_lay.addLayout(cp_btns)

        # Inline Theme Name prompt (in Rei's standard panel spot)
        self._theme_name_box, tn_lay, _tn_title = self._make_rei_form_box(
            panel, layout, "Save Custom Theme"
        )
        self._tn_edit = QLineEdit(self._theme_name_box)
        self._tn_edit.setPlaceholderText("Theme name...")
        self._tn_edit.returnPressed.connect(self._save_custom_theme)
        tn_lay.addWidget(self._tn_edit)
        tn_btns = QHBoxLayout()
        tn_btns.setSpacing(6)
        tn_btns.addStretch(1)
        tn_btns.addWidget(self._make_btn("Cancel", self._theme_name_box.hide))
        tn_btns.addWidget(self._make_btn("Save", self._save_custom_theme, primary=True))
        tn_lay.addLayout(tn_btns)

        # Inline Custom Profile form (in Rei's standard panel spot)
        self._editing_profile_old_name = ""
        self._profile_form_box, pf_lay, self._pf_title = self._make_rei_form_box(
            panel, layout, "New Quick Mode"
        )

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

        # Inline Port Inspector form (in Rei's standard panel spot)
        self._port_query_box, pq_lay, _pq_title = self._make_rei_form_box(
            panel, layout, "Port Inspector"
        )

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

        # Inline Disk Scan scope picker (in Rei's standard panel spot)
        self._disk_scan_box, ds_lay, _ds_title = self._make_rei_form_box(
            panel, layout, "Large File Finder"
        )

        self._ds_scope = QComboBox(self._disk_scan_box)
        ds_lay.addWidget(self._ds_scope)

        ds_btns = QHBoxLayout()
        ds_btns.setSpacing(6)
        ds_btns.addWidget(self._make_btn("Folder...", self._scan_custom_folder))
        ds_btns.addStretch(1)
        ds_btns.addWidget(self._make_btn("Close", self._disk_scan_box.hide))
        ds_btns.addWidget(self._make_btn("Scan", self._run_disk_scan, primary=True))
        ds_lay.addLayout(ds_btns)

        # Inline 1:1 Icon Cropper (in Rei's standard panel spot)
        self._crop_box, cr_lay, _cr_title = self._make_rei_form_box(
            panel, layout, "Crop Square Icon (Scroll: Zoom, Drag: Move/Pan)"
        )
        self._crop_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

        self._crop_widget = SquareCropWidget(self._crop_box)
        cr_lay.addWidget(self._crop_widget, 0, Qt.AlignmentFlag.AlignCenter)

        cr_btns = QHBoxLayout()
        cr_btns.setSpacing(6)
        cr_btns.addStretch(1)
        cr_btns.addWidget(self._make_btn("Cancel", self._cancel_icon_crop))
        cr_btns.addWidget(self._make_btn("Use Crop", self._apply_icon_crop, primary=True))
        cr_lay.addLayout(cr_btns)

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

    def _make_cp_slider(self, parent_layout: QVBoxLayout, channel: str) -> tuple[QSlider, QSpinBox]:
        row = QHBoxLayout()
        row.setSpacing(6)
        lbl = QLabel(channel, self._color_picker_box)
        lbl.setFixedWidth(14)
        slider = QSlider(Qt.Orientation.Horizontal, self._color_picker_box)
        slider.setRange(0, 255)
        spin = QSpinBox(self._color_picker_box)
        spin.setRange(0, 255)
        spin.setFixedWidth(52)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        slider.valueChanged.connect(self._on_cp_slider_changed)
        spin.valueChanged.connect(self._on_cp_spin_changed)
        row.addWidget(lbl)
        row.addWidget(slider, 1)
        row.addWidget(spin)
        parent_layout.addLayout(row)
        return slider, spin

    def _make_rei_form_box(
        self, panel: QWidget, parent_layout: QVBoxLayout, title: str
    ) -> tuple[QFrame, QVBoxLayout, QLabel]:
        box = QFrame(panel)
        box.setObjectName("ShortcutFormBox")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)
        title_lbl = QLabel(title, box)
        title_lbl.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 12px; font-weight: 700;")
        lay.addWidget(title_lbl)
        box.hide()
        parent_layout.addWidget(box)
        self._rei_form_boxes.append(box)
        return box, lay, title_lbl

    def _hide_rei_forms(self, keep: QWidget | None = None) -> None:
        if keep is not self._confirm_box and hasattr(self, "_confirm_enter_sc"):
            self._confirm_enter_sc.setEnabled(False)
            self._confirm_num_enter_sc.setEnabled(False)
        for box in self._rei_form_boxes:
            if box is not keep:
                box.hide()

    def _set_rei_idle_prompt(self, title: str, message: str) -> None:
        self._set_emotion_badge(Emotion.IDLE)
        self._rei_title.setText(title)
        self._rei_body.setText(format_feedback_html(message, Emotion.IDLE))

    def _open_shortcut_form(self, entry: dict[str, str] | None) -> None:
        self._hide_rei_forms(keep=self._shortcut_form_box)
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

    def _browse_shortcut_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select File or App",
            "",
            "All Files (*);;Programs & Shortcuts (*.exe *.lnk *.bat *.cmd)",
        )
        if path:
            self._sf_path.setText(path)
            if not self._sf_name.text().strip():
                self._sf_name.setText(Path(path).stem or path)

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
        self._last_crop_source = (path, img)
        self._open_crop_for_image(img)

    def _crop_existing_shortcut_icon(self) -> None:
        path = self._sf_icon.text().strip()
        if not path:
            self._browse_shortcut_icon()
            return
        if self._last_crop_source is not None and self._last_crop_source[0] == path:
            self._open_crop_for_image(self._last_crop_source[1])
            return
        img = QImage(path)
        if img.isNull():
            self._dispatch_local(
                "shortcut_crop",
                lambda: rei_response("shortcut_crop", "Crop Icon",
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
        icons_dir = get_storage_dir() / "shortcut_icons"
        icons_dir.mkdir(parents=True, exist_ok=True)
        out_path = icons_dir / f"{uuid.uuid4().hex[:10]}.png"
        cropped.save(str(out_path), "PNG")
        if self._last_crop_source is not None:
            self._last_crop_source = (str(out_path), self._last_crop_source[1])
        self._sf_icon.setText(str(out_path))
        self._crop_box.hide()
        self._shortcut_form_box.show()

    def _save_shortcut_form(self) -> None:
        name = self._sf_name.text().strip()
        target = self._sf_path.text().strip()
        icon = self._sf_icon.text().strip()

        def op() -> ActionResponse:
            if not name or not target:
                return rei_response("shortcut_add", "Folder Shortcut", "Name and folder path are required."
                , emotion=Emotion.IDLE)
            old = self._editing_shortcut_old_name
            if old and old.lower() != name.lower():
                self._shortcuts.remove_shortcut(old)
            self._shortcuts.add_shortcut(name, target, icon=icon)
            self._shortcut_form_box.hide()
            self._folder_shortcuts.refresh_tiles()
            verb = "Updated" if old else "Saved"
            return rei_response("shortcut_save", "Folder Shortcut", f"{verb} folder shortcut '{name}'."
            )

        self._dispatch_local("shortcut_save", op)

    def _on_confirm_yes(self) -> None:
        aid = self._pending_confirm_id
        self._confirm_box.hide()
        self._confirm_enter_sc.setEnabled(False)
        self._confirm_num_enter_sc.setEnabled(False)
        self._pending_confirm_id = ""
        if aid:
            self.confirm_accepted.emit(aid)

    def _on_confirm_no(self) -> None:
        aid = self._pending_confirm_id
        self._confirm_box.hide()
        self._confirm_enter_sc.setEnabled(False)
        self._confirm_num_enter_sc.setEnabled(False)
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
                lambda: rei_response("notes_overlay", "Notes Overlay",
                    "No notes have Overlay enabled. Turn on 'Overlay' on at least one note first.",
                    success=False,
                ),
            )
            return
        self.overlay_toggled.emit(requested)

    def _open_note_timing_form(self, spec: dict[str, Any]) -> None:
        self._hide_rei_forms(keep=self._note_timing_box)
        mode = str(spec.get("mode", "in"))
        idx = self._nt_mode.findData("at" if mode == "at" else "in")
        if idx >= 0:
            self._nt_mode.setCurrentIndex(idx)

        self._nt_amount.setValue(max(1, min(999999, int(spec.get("amount", 30)))))
        u_idx = self._nt_unit.findData(str(spec.get("unit", "min")))
        if u_idx >= 0:
            self._nt_unit.setCurrentIndex(u_idx)

        self._nt_date.blockSignals(True)
        self._nt_date.clear()
        today = datetime.now().date()
        for d_off in range(31):
            d_str = (today + timedelta(days=d_off)).strftime("%Y-%m-%d")
            self._nt_date.addItem(d_str, d_str)
        target_date = str(spec.get("date", "")).strip() or today.strftime("%Y-%m-%d")
        self._nt_date.setCurrentText(target_date)
        self._nt_date.blockSignals(False)

        target_time = str(spec.get("time", "")).strip() or "21:00"
        self._nt_time.setCurrentText(target_time)
        self._nt_repeat.setChecked(bool(spec.get("repeat", False)))

        self._on_nt_mode_changed()
        self._note_timing_box.show()
        self._set_rei_idle_prompt(
            "Note Timer",
            "Choose 'In' (duration) or 'At' (date & time), toggle Repeat if needed, then click Apply.",
        )

    def _on_nt_mode_changed(self) -> None:
        is_at = self._nt_mode.currentData() == "at"
        self._nt_amount.setVisible(not is_at)
        self._nt_unit.setVisible(not is_at)
        self._nt_date.setVisible(is_at)
        self._nt_time.setVisible(is_at)

    def _apply_note_timing_form(self) -> None:
        mode = str(self._nt_mode.currentData() or "in")
        amount = self._nt_amount.value()
        unit = str(self._nt_unit.currentData() or "min")
        date_str = self._nt_date.currentText().strip()
        time_str = self._nt_time.currentText().strip()
        repeat = self._nt_repeat.isChecked()
        if mode == "at":
            try:
                datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
            except ValueError:
                self._dispatch_local(
                    "note_timing_set",
                    lambda: rei_response(
                        "note_timing_set",
                        "Note Timer",
                        "Invalid date/time. Use YYYY-MM-DD and HH:mm.",
                        success=False,
                    ),
                )
                return
        self._notes_widget.set_timing_spec(
            mode,
            amount=amount,
            unit=unit,
            date_str=date_str,
            time_str=time_str,
            repeat=repeat,
        )
        self._note_timing_box.hide()
        desc = f"At {date_str} {time_str}" if mode == "at" else f"In {amount} {unit}"
        if repeat:
            desc += " (Repeat)"
        self._dispatch_local(
            "note_timing_set",
            lambda d=desc: rei_response("note_timing_set", "Note Timer",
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
                return rei_response("profile_delete", "Quick Mode", f"Removed mode '{prof['name']}'."
                , emotion=Emotion.IDLE)

            self._dispatch_local("profile_delete", _op)

    def _open_profile_form(self, prof: dict[str, Any] | None) -> None:
        self._hide_rei_forms(keep=self._profile_form_box)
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
                return rei_response("profile_save", "Quick Mode", "Mode name is required.", success=False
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
            return rei_response("profile_save", "Quick Mode", f"{verb} mode '{name}'.")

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
        self._hide_rei_forms()

        def _op() -> ActionResponse:
            self._rei_image_preview.clear()
            self._rei_image_preview.hide()
            items = self._backend.list_top_ram_processes(limit=8)
            if not items:
                self._cb_list_host.hide()
                return rei_response("ram_consumers", "Top RAM Consumers", "No process metrics available.", success=False
                )
            self._populate_process_rows([(pid, name, f"{mb:.1f} MB") for pid, name, mb in items])
            return rei_response("ram_consumers", "Top RAM Consumers",
                "Click End next to a process to terminate it (asks confirmation):",
            )

        self._dispatch_local("ram_consumers", _op)

    def _open_port_query_form(self) -> None:
        self._hide_rei_forms(keep=self._port_query_box)
        self._cb_list_host.hide()
        self._rei_image_preview.clear()
        self._rei_image_preview.hide()
        self._port_query_box.show()
        self._set_rei_idle_prompt("Port Inspector", "Enter a port number below and click Find.")
        self._pq_port.setFocus()

    def _run_port_check(self) -> None:
        port = self._pq_port.value()

        def _op() -> ActionResponse:
            self._rei_image_preview.clear()
            self._rei_image_preview.hide()
            items = self._backend.find_port_processes(port)
            if not items:
                self._cb_list_host.hide()
                return rei_response("port_check", f"Port {port}", f"No active process is bound to port {port}."
                , emotion=Emotion.IDLE)
            self._populate_process_rows([(pid, name, status) for pid, name, status in items])
            return rei_response("port_check", f"Port {port}",
                f"Found {len(items)} process(es) on port {port}. Click End to terminate:",
            )

        self._dispatch_local("port_check", _op)

    def _open_disk_scan_form(self) -> None:
        self._hide_rei_forms(keep=self._disk_scan_box)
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
        self._set_rei_idle_prompt(
            "Large File Finder",
            "Select a scan scope below and click Scan (or pick a custom folder).",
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
                lambda m=msg: rei_response("note_timer_due", "Note Timer", m),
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
        dlg = ImagePreviewDialog(img, self)
        dlg.exec()

    def _on_list_clipboard(self) -> None:
        self._hide_rei_forms()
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
                return rei_response("clipboard_show", "Clipboard History",
                    "Clipboard history is empty.", emotion=Emotion.IDLE)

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
                    img_lbl = ClickableImageLabel(self._cb_list_host)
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
            return rei_response("clipboard_show", "Clipboard History (Last 15)",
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
            lambda n=idx + 1, d=desc: rei_response("clipboard_pick", "Clipboard",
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
            return rei_response("power_timer_sleep_start", "Power Timer",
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
                return rei_response("power_timer_cancel_sleep", "Power Timer",
                    "Scheduled sleep timer cancelled.", emotion=Emotion.IDLE)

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
                rei_response(action_id, "Operation In Progress",
                    "Another operation is currently executing. Wait for completion before starting a new one.",
                    success=False, warning=True)
            )
            return
        self.show_response(fn())

    def _on_unit_feedback(self, response: ActionResponse) -> None:
        self._dispatch_local(response.action_id, lambda r=response: r)

    def _emit_local(self, action_id: str, emotion: Emotion, title: str, detail: str) -> None:
        self._dispatch_local(
            action_id,
            lambda: rei_response(action_id, title, detail, emotion=emotion),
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
            QComboBox {{
                padding-right: 22px;
            }}
            QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 22px;
                border: none;
                background: transparent;
            }}
            QComboBox::down-arrow {{
                image: url({themed_chevron_url(TEXT_MUTED)});
                width: 12px;
                height: 12px;
                border: none;
                background: transparent;
            }}
            QComboBox::down-arrow:hover {{
                image: url({themed_chevron_url(ACCENT_ORANGE)});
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
