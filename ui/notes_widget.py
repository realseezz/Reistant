"""Unified Notes & Snippets widget with inline optional title, Rei-panel timing, and clipboard footer."""

from datetime import datetime, timedelta, timezone
import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.identity import format_rei_response
from core.models import ActionResponse, Emotion
from core.tools import NotesStore, format_note_remaining
from ui.theme import (
    ACCENT_ORANGE,
    BG_DARK,
    BG_PANEL,
    BORDER_SUBTLE,
    PRIMARY_FG,
    TEXT_MUTED,
    TEXT_PRIMARY,
    make_button,
)


class QuickNotesWidget(QWidget):
    """Unified notes, tasks, and snippets with per-note deadlines and overlay controls."""

    local_op_requested = Signal(str, object)
    notes_changed = Signal()
    overlay_toggle_requested = Signal(bool)
    edit_overlay_pos_requested = Signal()
    clipboard_inspect_requested = Signal()
    set_timing_requested = Signal(str, int, str)  # mode ("minutes"|"clock"), minutes, "HH:mm"

    def __init__(
        self,
        store: NotesStore,
        *,
        overlay_enabled: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._filter_mode = "all"  # all | tasks | pinned | overlay
        self._editing_id: str | None = None
        self._overlay_enabled = overlay_enabled
        self._timing_mode = "minutes"  # "minutes" | "clock"
        self._timing_minutes = 30
        self._timing_hhmm = "21:00"

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # Row 1: Overlay controls
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        self._overlay_btn = make_button(self, "Notes Overlay: OFF", self._on_toggle_overlay_btn)
        self._overlay_btn.setToolTip("Show/hide desktop text overlay for notes marked Overlay")
        self._edit_pos_btn = make_button(self, "Edit Pos", self.edit_overlay_pos_requested.emit)
        self._edit_pos_btn.setToolTip("Reposition and resize the Notes Overlay on your screen")
        self.set_overlay_toggle_state(overlay_enabled)

        top_bar.addWidget(self._overlay_btn)
        top_bar.addWidget(self._edit_pos_btn)
        top_bar.addStretch(1)
        root.addLayout(top_bar)

        # Row 2: Optional Title + Note Input + Add/Update + Cancel + Clear Done
        input_row = QHBoxLayout()
        input_row.setSpacing(6)
        self._title_input = QLineEdit(self)
        self._title_input.setPlaceholderText("Title (optional)...")
        self._title_input.setFixedWidth(130)
        self._title_input.returnPressed.connect(self._on_submit_note)

        self._input = QLineEdit(self)
        self._input.setPlaceholderText("Write a note (press Enter)...")
        self._input.returnPressed.connect(self._on_submit_note)

        self._add_btn = make_button(self, "Add", self._on_submit_note, primary=True)
        self._cancel_edit_btn = make_button(self, "Cancel", self._cancel_edit)
        self._cancel_edit_btn.hide()
        clear_btn = make_button(self, "Clear Done", self._on_clear_done)

        input_row.addWidget(self._title_input)
        input_row.addWidget(self._input, 1)
        input_row.addWidget(self._add_btn)
        input_row.addWidget(self._cancel_edit_btn)
        input_row.addWidget(clear_btn)
        root.addLayout(input_row)

        # Row 3: Timer checkbox + Set Timing button + summary + Task toggle
        opts_row = QHBoxLayout()
        opts_row.setSpacing(8)
        self._timer_chk = QCheckBox("Timer", self)
        self._timer_chk.toggled.connect(self._on_timer_chk_toggled)

        self._set_timing_btn = make_button(self, "Set Timing", self._on_request_timing)
        self._set_timing_btn.setEnabled(False)
        self._set_timing_btn.setToolTip("Configure note timer duration or target clock time in Rei panel")

        self._timing_summary = QLabel("", self)
        self._update_timing_summary()

        self._task_chk = QCheckBox("Task", self)
        self._task_chk.setChecked(True)
        self._task_chk.setToolTip("Show completion checkbox on this note")

        opts_row.addWidget(self._timer_chk)
        opts_row.addWidget(self._set_timing_btn)
        opts_row.addWidget(self._timing_summary)
        opts_row.addStretch(1)
        opts_row.addWidget(self._task_chk)
        root.addLayout(opts_row)

        # Row 4: Search + Filter pills
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self._search_input = QLineEdit(self)
        self._search_input.setPlaceholderText("Search notes...")
        self._search_input.textChanged.connect(lambda _t: self.refresh_notes())

        self._filter_btns: dict[str, QPushButton] = {}
        for mode, label in (("all", "All"), ("tasks", "Tasks"), ("pinned", "Pinned"), ("overlay", "Overlay")):
            btn = make_button(self, label, lambda m=mode: self._set_filter(m))
            self._filter_btns[mode] = btn

        filter_row.addWidget(self._search_input, 1)
        for mode in ("all", "tasks", "pinned", "overlay"):
            filter_row.addWidget(self._filter_btns[mode])
        root.addLayout(filter_row)

        # Row 5: Scrollable notes list
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setMinimumHeight(175)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            f"""
            QScrollArea {{
                background-color: {BG_DARK};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 8px;
            }}
            """
        )

        self._list_host = QWidget(self._scroll)
        self._list_host.setStyleSheet(f"background-color: {BG_DARK};")
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(8, 8, 8, 8)
        self._list_layout.setSpacing(6)
        self._list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._list_host)
        root.addWidget(self._scroll, 1)

        # Row 6: Horizontal separator line
        divider = QFrame(self)
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background-color: {BORDER_SUBTLE}; border: none;")
        root.addWidget(divider)

        # Row 7: Clipboard utilities below divider
        cb_row = QHBoxLayout()
        cb_row.setSpacing(6)
        list_cb_btn = make_button(self, "List Clipboard", self.clipboard_inspect_requested.emit)
        list_cb_btn.setToolTip("Inspect current clipboard text or image in Rei panel")
        clean_cb_btn = make_button(self, "Clean CB", self._on_clean_clipboard)
        clean_cb_btn.setToolTip("Trim leading/trailing whitespace from clipboard")
        clear_cb_btn = make_button(self, "Clear CB", self._on_clear_clipboard)
        clear_cb_btn.setToolTip("Clear clipboard contents")
        cb_row.addWidget(list_cb_btn)
        cb_row.addWidget(clean_cb_btn)
        cb_row.addWidget(clear_cb_btn)
        cb_row.addStretch(1)
        root.addLayout(cb_row)

        self._update_filter_styles()
        self.refresh_notes()

    def set_overlay_toggle_state(self, enabled: bool) -> None:
        self._overlay_enabled = bool(enabled)
        self._overlay_btn.setText("Notes Overlay: ON" if self._overlay_enabled else "Notes Overlay: OFF")

    def _on_toggle_overlay_btn(self) -> None:
        self.overlay_toggle_requested.emit(not self._overlay_enabled)

    def _on_timer_chk_toggled(self, checked: bool) -> None:
        self._set_timing_btn.setEnabled(checked)
        self._update_timing_summary()

    def _on_request_timing(self) -> None:
        self.set_timing_requested.emit(self._timing_mode, self._timing_minutes, self._timing_hhmm)

    def set_timing_spec(self, mode: str, minutes: int, hhmm: str) -> None:
        self._timing_mode = "clock" if mode == "clock" else "minutes"
        self._timing_minutes = max(1, min(1440, int(minutes)))
        self._timing_hhmm = hhmm.strip() or "21:00"
        if not self._timer_chk.isChecked():
            self._timer_chk.setChecked(True)
        self._update_timing_summary()

    def _update_timing_summary(self) -> None:
        if not self._timer_chk.isChecked():
            self._timing_summary.setText("No timer")
            self._timing_summary.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
            return
        label = (
            f"At {self._timing_hhmm}"
            if self._timing_mode == "clock"
            else f"In {self._timing_minutes} min"
        )
        self._timing_summary.setText(label)
        self._timing_summary.setStyleSheet(f"color: {ACCENT_ORANGE}; font-size: 11px; font-weight: 600;")

    def _compute_due_at(self) -> str:
        if not self._timer_chk.isChecked():
            return ""
        now_utc = datetime.now(timezone.utc)
        if self._timing_mode == "minutes":
            return (now_utc + timedelta(minutes=self._timing_minutes)).isoformat(timespec="seconds")
        try:
            hh_s, mm_s = self._timing_hhmm.split(":", 1)
            hh, mm = int(hh_s), int(mm_s)
        except (ValueError, AttributeError):
            return ""
        now_local = datetime.now().astimezone()
        due_local = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if due_local <= now_local:
            due_local += timedelta(days=1)
        return due_local.astimezone(timezone.utc).isoformat(timespec="seconds")

    def _set_filter(self, mode: str) -> None:
        self._filter_mode = mode
        self._update_filter_styles()
        self.refresh_notes()

    def _update_filter_styles(self) -> None:
        for mode, btn in self._filter_btns.items():
            active = mode == self._filter_mode
            if active:
                btn.setStyleSheet(
                    f"""
                    QPushButton {{
                        background-color: {ACCENT_ORANGE};
                        color: {PRIMARY_FG};
                        border: 1px solid {ACCENT_ORANGE};
                        border-radius: 6px;
                        padding: 4px 10px;
                        font-size: 12px;
                        font-weight: 700;
                    }}
                    """
                )
            else:
                btn.setStyleSheet("")

    def refresh_notes(self) -> None:
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        notes = self._store.list_notes(limit=150)
        query = self._search_input.text().strip().lower()

        filtered = []
        for entry in notes:
            if self._filter_mode == "tasks" and not entry.get("is_task", True):
                continue
            if self._filter_mode == "pinned" and not entry.get("pinned", False):
                continue
            if self._filter_mode == "overlay" and not entry.get("overlay", False):
                continue
            if query:
                hay = f"{entry.get('title', '')} {entry.get('text', '')}".lower()
                if query not in hay:
                    continue
            filtered.append(entry)

        if not filtered:
            msg = "No matching notes." if (notes and (query or self._filter_mode != "all")) else "No saved notes yet."
            empty = QLabel(msg, self._list_host)
            empty.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px; padding: 6px;")
            self._list_layout.addWidget(empty)
            return

        ordered = sorted(
            reversed(filtered),
            key=lambda item: bool(item.get("pinned", False)),
            reverse=True,
        )
        for entry in ordered:
            self._list_layout.addWidget(self._build_note_row(entry))

    def _build_note_row(self, entry: dict) -> QWidget:
        note_id = str(entry.get("id", ""))
        title = str(entry.get("title", "")).strip()
        text = str(entry.get("text", ""))
        done = bool(entry.get("done", False))
        pinned = bool(entry.get("pinned", False))
        on_overlay = bool(entry.get("overlay", False))
        is_task = bool(entry.get("is_task", True))
        due_at = str(entry.get("due_at", ""))
        rem_txt, is_due = format_note_remaining(due_at) if not done else ("", False)

        row = QFrame(self._list_host)
        border_col = ACCENT_ORANGE if (pinned or is_due) else BORDER_SUBTLE
        row.setStyleSheet(
            f"QFrame {{ background-color: {BG_PANEL}; border: 1px solid {border_col}; border-radius: 6px; }}"
        )
        lay = QHBoxLayout(row)
        lay.setContentsMargins(8, 5, 6, 5)
        lay.setSpacing(6)

        if is_task:
            chk = QCheckBox(row)
            chk.setChecked(done)
            chk.setCursor(Qt.CursorShape.PointingHandCursor)
            chk.clicked.connect(lambda _c=False, nid=note_id: self._on_toggle(nid))
            lay.addWidget(chk)

        preview = " ".join(text.splitlines()).strip()
        if len(preview) > 84:
            preview = preview[:81] + "..."
        esc_title = html.escape(title)
        esc_preview = html.escape(preview)
        display = f"<b>{esc_title}</b>: {esc_preview}" if title else esc_preview
        if rem_txt:
            badge_col = "#F59E0B" if is_due else ACCENT_ORANGE
            display += f' <span style="color:{badge_col}; font-weight:700;">[{html.escape(rem_txt)}]</span>'

        lbl = QLabel(display, row)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setWordWrap(True)
        lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lbl.setToolTip(text[:400])
        color = TEXT_MUTED if (is_task and done) else TEXT_PRIMARY
        strike = "text-decoration: line-through;" if (is_task and done) else ""
        lbl.setStyleSheet(f"border: none; color: {color}; font-size: 12px; {strike}")
        lay.addWidget(lbl, 1)

        pin_btn = self._small_action_btn("Pinned" if pinned else "Pin", active=pinned, tip="Pin to top of list")
        pin_btn.clicked.connect(lambda _c=False, nid=note_id: self._on_toggle_pin(nid))

        ov_btn = self._small_action_btn(
            "On HUD" if on_overlay else "Overlay", active=on_overlay, tip="Show on desktop overlay"
        )
        ov_btn.clicked.connect(lambda _c=False, nid=note_id: self._on_toggle_overlay(nid))

        copy_btn = self._small_action_btn("Copy", tip="Copy note text to clipboard")
        copy_btn.clicked.connect(lambda _c=False, t=text, ttl=title: self._on_copy_note(t, ttl))

        edit_btn = self._small_action_btn("Edit", tip="Edit note in input bar")
        edit_btn.clicked.connect(lambda _c=False, e=entry: self._start_edit(e))

        del_btn = QPushButton("x", row)
        del_btn.setFixedSize(22, 22)
        del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_btn.setToolTip("Delete note")
        del_btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: transparent;
                border: none;
                color: {TEXT_MUTED};
                font-weight: 700;
                font-size: 12px;
            }}
            QPushButton:hover {{
                color: #F44336;
            }}
            """
        )
        del_btn.clicked.connect(lambda _c=False, nid=note_id: self._on_delete(nid))

        lay.addWidget(pin_btn)
        lay.addWidget(ov_btn)
        lay.addWidget(copy_btn)
        lay.addWidget(edit_btn)
        lay.addWidget(del_btn)
        return row

    def _small_action_btn(self, label: str, *, active: bool = False, tip: str = "") -> QPushButton:
        btn = QPushButton(label, self)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if tip:
            btn.setToolTip(tip)
        fg = ACCENT_ORANGE if active else TEXT_MUTED
        border = ACCENT_ORANGE if active else BORDER_SUBTLE
        btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {BG_DARK};
                border: 1px solid {border};
                border-radius: 4px;
                color: {fg};
                font-size: 11px;
                font-weight: {'700' if active else '500'};
                padding: 2px 6px;
            }}
            QPushButton:hover {{
                border-color: {ACCENT_ORANGE};
                color: {TEXT_PRIMARY};
            }}
            """
        )
        return btn

    def _start_edit(self, entry: dict) -> None:
        self._editing_id = str(entry.get("id", ""))
        self._title_input.setText(str(entry.get("title", "")))
        self._input.setText(str(entry.get("text", "")))
        self._task_chk.setChecked(bool(entry.get("is_task", True)))
        due_str = str(entry.get("due_at", "")).strip()
        if due_str:
            try:
                due_local = datetime.fromisoformat(due_str).astimezone()
                self._timing_mode = "clock"
                self._timing_hhmm = f"{due_local.hour:02d}:{due_local.minute:02d}"
                self._timer_chk.setChecked(True)
            except ValueError:
                self._timer_chk.setChecked(False)
        else:
            self._timer_chk.setChecked(False)
        self._update_timing_summary()
        self._add_btn.setText("Update")
        self._cancel_edit_btn.show()
        self._input.setFocus()

    def _cancel_edit(self) -> None:
        self._editing_id = None
        self._title_input.clear()
        self._input.clear()
        self._task_chk.setChecked(True)
        self._timer_chk.setChecked(False)
        self._add_btn.setText("Add")
        self._cancel_edit_btn.hide()

    def _on_submit_note(self) -> None:
        title = self._title_input.text().strip()
        text = self._input.text().strip()
        is_task = self._task_chk.isChecked()
        if not text:
            def _empty() -> ActionResponse:
                return format_rei_response(
                    "note_add",
                    Emotion.IDLE,
                    "Notes & Snippets",
                    "Note text cannot be empty.",
                    success=False,
                )

            self.local_op_requested.emit("note_add", _empty)
            return

        due_at = self._compute_due_at()
        editing_id = self._editing_id
        pin_default = self._filter_mode == "pinned"
        ov_default = self._filter_mode == "overlay"

        def _op() -> ActionResponse:
            if editing_id:
                self._store.update_note(
                    editing_id,
                    title=title,
                    text=text,
                    is_task=is_task,
                    due_at=due_at,
                )
                msg = f"Updated '{title or text[:40]}'."
                self._cancel_edit()
            else:
                self._store.add_note(
                    text,
                    title=title,
                    pinned=pin_default,
                    overlay=ov_default,
                    is_task=is_task,
                    due_at=due_at,
                )
                msg = f"Saved '{title or text[:40]}'."
                self._title_input.clear()
                self._input.clear()
                self._timer_chk.setChecked(False)
            self.refresh_notes()
            self.notes_changed.emit()
            return format_rei_response("note_add", Emotion.HAPPY, "Notes & Snippets", msg)

        self.local_op_requested.emit("note_add", _op)

    def _on_toggle(self, note_id: str) -> None:
        def _op() -> ActionResponse:
            done = self._store.toggle_note(note_id)
            self.refresh_notes()
            self.notes_changed.emit()
            return format_rei_response(
                "note_toggle",
                Emotion.HAPPY,
                "Notes & Snippets",
                "Note marked as completed." if done else "Note marked as active.",
            )

        self.local_op_requested.emit("note_toggle", _op)

    def _on_toggle_pin(self, note_id: str) -> None:
        def _op() -> ActionResponse:
            pinned = self._store.toggle_pin(note_id)
            self.refresh_notes()
            self.notes_changed.emit()
            return format_rei_response(
                "note_pin",
                Emotion.HAPPY,
                "Notes & Snippets",
                "Pinned to top of notes list." if pinned else "Unpinned from top.",
            )

        self.local_op_requested.emit("note_pin", _op)

    def _on_toggle_overlay(self, note_id: str) -> None:
        def _op() -> ActionResponse:
            on_ov = self._store.toggle_overlay(note_id)
            self.refresh_notes()
            self.notes_changed.emit()
            return format_rei_response(
                "note_overlay",
                Emotion.HAPPY,
                "Notes Overlay",
                "Added note to desktop overlay." if on_ov else "Removed note from desktop overlay.",
            )

        self.local_op_requested.emit("note_overlay", _op)

    def _on_copy_note(self, text: str, title: str) -> None:
        def _op() -> ActionResponse:
            QGuiApplication.clipboard().setText(text)
            label = f"'{title}'" if title else "note"
            return format_rei_response(
                "note_copy",
                Emotion.HAPPY,
                "Notes & Snippets",
                f"Copied {label} to clipboard ({len(text)} chars).",
            )

        self.local_op_requested.emit("note_copy", _op)

    def _on_delete(self, note_id: str) -> None:
        def _op() -> ActionResponse:
            if self._editing_id == note_id:
                self._cancel_edit()
            self._store.delete_note(note_id)
            self.refresh_notes()
            self.notes_changed.emit()
            return format_rei_response("note_delete", Emotion.IDLE, "Notes & Snippets", "Deleted note.")

        self.local_op_requested.emit("note_delete", _op)

    def _on_clear_done(self) -> None:
        def _op() -> ActionResponse:
            removed = self._store.clear_done()
            self.refresh_notes()
            self.notes_changed.emit()
            if removed == 0:
                return format_rei_response(
                    "note_clear_done", Emotion.IDLE, "Notes & Snippets", "No completed tasks to clear."
                )
            return format_rei_response(
                "note_clear_done",
                Emotion.HAPPY,
                "Notes & Snippets",
                f"Cleared {removed} completed task(s).",
            )

        self.local_op_requested.emit("note_clear_done", _op)

    def _on_clean_clipboard(self) -> None:
        def _op() -> ActionResponse:
            cb = QGuiApplication.clipboard()
            raw = cb.text()
            if not raw:
                return format_rei_response(
                    "clipboard_clean",
                    Emotion.IDLE,
                    "Clipboard",
                    "Clipboard contains no text to clean.",
                    success=False,
                )
            cb.setText(raw.strip())
            return format_rei_response(
                "clipboard_clean",
                Emotion.HAPPY,
                "Clipboard",
                "Trimmed leading and trailing whitespace from clipboard.",
            )

        self.local_op_requested.emit("clipboard_clean", _op)

    def _on_clear_clipboard(self) -> None:
        def _op() -> ActionResponse:
            QGuiApplication.clipboard().clear()
            return format_rei_response(
                "clipboard_clear",
                Emotion.HAPPY,
                "Clipboard",
                "Clipboard contents cleared.",
            )

        self.local_op_requested.emit("clipboard_clear", _op)
