"""Windowed desktop assistant UI: left sidebar, center pages, right Rei panel."""

from collections.abc import Callable
from pathlib import Path
import sys
from typing import Any

from PySide6.QtCore import QSize, QTime, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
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
    QListWidget,
    QListWidgetItem,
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
from core.tools import AppSettingsStore, NotesStore, ShortcutsStore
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


def _load_nav_icon(stem: str, code: str) -> QIcon:
    for ext in (".png", ".svg", ".webp"):
        candidate = _NAV_ICONS_DIR / f"{stem}{ext}"
        if candidate.exists():
            icon = QIcon(str(candidate))
            if not icon.isNull():
                return icon
    pm = QPixmap(24, 24)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(BG_PANEL))
    painter.setPen(QPen(QColor(BORDER_SUBTLE), 1))
    painter.drawRoundedRect(1, 1, 22, 22, 6, 6)
    painter.setPen(QColor(ACCENT_ORANGE))
    painter.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, code)
    painter.end()
    return QIcon(pm)


class MainControlPanel(QWidget):
    """Main windowed application with left nav, center pages, and right Rei panel."""

    action_requested = Signal(str, object)
    confirm_accepted = Signal(str)
    confirm_rejected = Signal(str)
    local_feedback = Signal(object)
    restart_requested = Signal()
    overlay_toggled = Signal(bool)
    overlay_pos_saved = Signal()
    overlay_topmost_changed = Signal(bool)
    overlay_sync_needed = Signal()
    alarm_triggered = Signal(str)

    def __init__(
        self,
        backend: SystemBackend,
        shortcuts: ShortcutsStore,
        logger: ActivityLogger | None = None,
        notes: NotesStore | None = None,
        settings: AppSettingsStore | None = None,
        local_runner: Callable[[str, Callable[[], ActionResponse]], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._shortcuts = shortcuts
        self._notes = notes or NotesStore()
        self._settings = settings or AppSettingsStore()
        self._logger = logger or ActivityLogger()
        self._local_runner = local_runner
        self._pending_confirm_id = ""
        self._is_busy = False
        self._working_action_id = ""
        self._last_nav_index = 0
        self._nav_guard = False
        self._sidebar_collapsed = self._settings.get_sidebar_collapsed()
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

        self.setWindowTitle(APP_NAME)
        self._apply_theme()

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._sidebar = self._build_sidebar()
        self._rei_panel = self._build_rei_panel()
        self._center_scroll = QScrollArea(self)
        self._center_scroll.setWidgetResizable(True)
        self._center_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._center_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._center_scroll.setWidget(self._build_center_pages())

        root.addWidget(self._sidebar)
        root.addWidget(self._center_scroll, 1)
        root.addWidget(self._rei_panel)

        self._two_col_threshold = self._measure_center_min_width(two_col=True)
        self._one_col_min_w = self._measure_center_min_width(two_col=False)
        self._apply_sidebar_state()
        self._sync_note_alarm_timer()
        default_2col_w = 190 + self._two_col_threshold + self._rei_panel.width() + 24
        self.resize(max(self.minimumWidth(), default_2col_w), 660)
        self._reflow_bento_pages()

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

    def _measure_center_min_width(self, *, two_col: bool) -> int:
        self._apply_column_mode(two_col)
        widths = [self._perf_page.minimum_content_width()]
        for i in range(self._pages.count()):
            page = self._pages.widget(i)
            if page is not self._perf_page:
                widths.append(page.minimumSizeHint().width())
        return max(widths) + 18

    def _reflow_bento_pages(self) -> None:
        center_w = self._center_scroll.viewport().width() if hasattr(self, "_center_scroll") else 500
        self._apply_column_mode(center_w >= self._two_col_threshold)

    # --- Public slots for dispatcher integration ---

    def set_working(self, action_id: str) -> None:
        self._is_busy = True
        self._working_action_id = action_id
        self._rei_image_preview.clear()
        self._rei_image_preview.hide()
        self._set_emotion_badge(Emotion.WORKING)
        self._rei_title.setText("Executing Operation")
        self._rei_body.setText(
            format_feedback_html(f"[WORKING] Running '{action_id}' in background...", Emotion.WORKING)
        )
        self._confirm_box.hide()
        self._note_timing_box.hide()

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

    def show_response(self, response: ActionResponse) -> None:
        self._is_busy = False
        self._confirm_box.hide()
        self._note_timing_box.hide()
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
        self._set_emotion_badge(Emotion.WARNING)
        self._rei_title.setText(f"Are you sure? — {response.title}")
        self._rei_body.setText(format_feedback_html(response.body, Emotion.WARNING))
        self._confirm_box.show()
        self._note_timing_box.hide()

    # --- Left Sidebar ---

    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame(self)
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(190)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(10, 14, 10, 12)
        layout.setSpacing(6)
        self._sidebar_layout = layout

        top_row = QHBoxLayout()
        top_row.setSpacing(4)
        self._brand_lbl = QLabel("REISTANT", sidebar)
        self._brand_lbl.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 13px; font-weight: 700;")
        self._sidebar_toggle_btn = QPushButton("<<", sidebar)
        self._sidebar_toggle_btn.setFixedSize(28, 26)
        self._sidebar_toggle_btn.setToolTip("Collapse / Expand Sidebar")
        self._sidebar_toggle_btn.setStyleSheet(button_qss())
        self._sidebar_toggle_btn.clicked.connect(self._toggle_sidebar)
        top_row.addWidget(self._brand_lbl, 1)
        top_row.addWidget(self._sidebar_toggle_btn)
        layout.addLayout(top_row)

        self._sub_brand_lbl = QLabel("Adachi Rei Assistant", sidebar)
        self._sub_brand_lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        layout.addWidget(self._sub_brand_lbl)
        layout.addSpacing(8)

        self._nav_list = QListWidget(sidebar)
        self._nav_list.setObjectName("NavList")
        self._nav_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._nav_list.setIconSize(QSize(22, 22))
        for label, stem, code in _NAV_ITEMS:
            item = QListWidgetItem(_load_nav_icon(stem, code), label)
            item.setToolTip(label)
            self._nav_list.addItem(item)
        self._nav_list.setCurrentRow(0)
        self._nav_list.currentRowChanged.connect(self._on_nav_changed)
        layout.addWidget(self._nav_list, 1)

        self._tray_hint_lbl = QLabel("Closing the window minimizes to system tray.", sidebar)
        self._tray_hint_lbl.setWordWrap(True)
        self._tray_hint_lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 10px;")
        layout.addWidget(self._tray_hint_lbl)
        return sidebar

    def _toggle_sidebar(self) -> None:
        self._sidebar_collapsed = not self._sidebar_collapsed
        self._settings.set_sidebar_collapsed(self._sidebar_collapsed)
        self._apply_sidebar_state()
        self._reflow_bento_pages()

    def _apply_sidebar_state(self) -> None:
        collapsed = self._sidebar_collapsed
        sidebar_w = 74 if collapsed else 190
        self._sidebar_layout.setContentsMargins(6 if collapsed else 10, 14, 6 if collapsed else 10, 12)
        self._sidebar.setFixedWidth(sidebar_w)
        self._brand_lbl.setVisible(not collapsed)
        self._sub_brand_lbl.setVisible(not collapsed)
        self._tray_hint_lbl.setVisible(not collapsed)
        self._sidebar_toggle_btn.setText(">>" if collapsed else "<<")
        for idx, (label, _stem, _code) in enumerate(_NAV_ITEMS):
            item = self._nav_list.item(idx)
            if item is not None:
                item.setText("" if collapsed else label)
        min_w = sidebar_w + self._one_col_min_w + self._rei_panel.width()
        self.setMinimumSize(min_w, 540)

    def _on_nav_changed(self, index: int) -> None:
        if self._nav_guard or index == self._last_nav_index:
            return
        if not (0 <= index < self._pages.count()):
            return

        if self._pages.currentWidget() is self._app_settings_page and self._has_unsaved_app_settings():
            decision = self._prompt_unsaved_app_settings()
            if decision == "cancel":
                self._nav_guard = True
                self._nav_list.setCurrentRow(self._last_nav_index)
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
        self._pages.setCurrentIndex(index)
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
        self._pages = QStackedWidget(self)
        self._perf_page = PerformanceMonitorPage(backend=self._backend, settings=self._settings, parent=self)
        self._perf_page.unit_feedback.connect(self._on_unit_feedback)
        self._perf_page.action_requested.connect(self.action_requested)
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

        self._topmost_chk = QCheckBox("Keep Notes Overlay Always on Top", behavior_box)
        self._topmost_chk.setChecked(self._settings.get_overlay_topmost())
        self._topmost_chk.toggled.connect(self._on_overlay_topmost_toggled)

        b_lay.addWidget(self._startup_chk)
        b_lay.addWidget(self._close_to_tray_chk)
        b_lay.addWidget(self._topmost_chk)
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

    def _on_overlay_topmost_toggled(self, checked: bool) -> None:
        self.overlay_topmost_changed.emit(checked)
        self._dispatch_local(
            "overlay_topmost_toggle",
            lambda: format_rei_response(
                "overlay_topmost_toggle",
                Emotion.HAPPY,
                "Notes Overlay",
                "Overlay set to Always on Top." if checked else "Overlay set to normal desktop layer.",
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
        body_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self._rei_body = QLabel(body_scroll)
        self._rei_body.setTextFormat(Qt.TextFormat.RichText)
        self._rei_body.setText(format_feedback_html(LEGAL_NOTICE_SHORT, Emotion.IDLE))
        self._rei_body.setWordWrap(True)
        self._rei_body.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._rei_body.setStyleSheet("font-size: 13px; background: transparent; padding-right: 4px;")

        self._rei_image_preview = QLabel(bubble)
        self._rei_image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._rei_image_preview.setStyleSheet(
            f"background-color: {BG_DARK}; border: 1px solid {BORDER_SUBTLE}; border-radius: 6px; padding: 4px;"
        )
        self._rei_image_preview.hide()

        body_host = QWidget(body_scroll)
        body_host.setStyleSheet("background: transparent;")
        bh_lay = QVBoxLayout(body_host)
        bh_lay.setContentsMargins(0, 0, 0, 0)
        bh_lay.setSpacing(8)
        bh_lay.addWidget(self._rei_body)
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

        self._nt_clock = QTimeEdit(self._note_timing_box)
        self._nt_clock.setDisplayFormat("HH:mm")
        self._nt_clock.setTime(QTime.currentTime().addSecs(1800))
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

    def _browse_shortcut_icon(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Icon Image",
            "",
            "Images (*.png *.jpg *.jpeg *.ico *.svg *.webp);;All Files (*)",
        )
        if path:
            self._sf_icon.setText(path)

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

    def _on_list_clipboard(self) -> None:
        def _inspect() -> ActionResponse:
            cb = QGuiApplication.clipboard()
            mime = cb.mimeData()
            img = cb.image()
            if mime is not None and mime.hasImage() and not img.isNull():
                pm = QPixmap.fromImage(img).scaled(
                    290,
                    180,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._rei_image_preview.setPixmap(pm)
                self._rei_image_preview.show()
                return format_rei_response(
                    "clipboard_show",
                    Emotion.HAPPY,
                    "Clipboard Buffer",
                    f"Image detected in clipboard ({img.width()}x{img.height()} px). Preview shown below.",
                )
            self._rei_image_preview.clear()
            self._rei_image_preview.hide()
            text = cb.text()
            if text:
                limit = 400
                preview = text[:limit] + ("..." if len(text) > limit else "")
                return format_rei_response(
                    "clipboard_show",
                    Emotion.HAPPY,
                    "Clipboard Buffer",
                    f"Detected {len(text)} character(s):\n{preview}",
                )
            return format_rei_response(
                "clipboard_show",
                Emotion.IDLE,
                "Clipboard Buffer",
                "Clipboard buffer is currently empty.",
            )

        self._dispatch_local("clipboard_show", _inspect)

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
        self._timer_minutes.setFixedWidth(92)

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
