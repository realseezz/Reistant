"""Frameless, box-free desktop overlay and dedicated dimmed position/size editor."""

import math

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QWidget

from core.tools import AppSettingsStore, NotesStore, format_note_remaining
from ui.theme import ACCENT_ORANGE, BG_PANEL, BORDER_SUBTLE, TEXT_PRIMARY, make_button


def _build_overlay_lines(
    notes: NotesStore,
    timer_text: str = "",
    default_color: str = "",
    default_family: str = "Segoe UI",
) -> list[tuple[str, QColor, bool, str]]:
    """Build (display_text, fill_color, bold, font_family) lines with zero brackets or frames."""
    lines: list[tuple[str, QColor, bool, str]] = []
    base_fam = default_family or "Segoe UI"
    if timer_text.strip():
        lines.append((timer_text.strip(), QColor("#FF8A4C"), True, base_fam))

    fallback_qcolor = QColor(default_color) if default_color and QColor(default_color).isValid() else None
    overlay_notes = notes.list_overlay()
    for item in overlay_notes[:8]:
        title = str(item.get("title", "")).strip()
        raw_text = str(item.get("text", ""))
        preview = " ".join(raw_text.splitlines()).strip()
        label = f"{title}: {preview}" if title else preview
        if len(label) > 56:
            label = label[:53] + "..."

        done = bool(item.get("done", False))
        due_at = str(item.get("due_at", ""))
        rem_txt, is_due = format_note_remaining(due_at) if not done else ("", False)
        if rem_txt:
            label = f"{label}  ({rem_txt})"

        item_col_str = str(item.get("color", "")).strip()
        item_qcol = QColor(item_col_str) if item_col_str and QColor(item_col_str).isValid() else fallback_qcolor
        item_fam = str(item.get("font_family", "")).strip() or base_fam

        if done:
            color = QColor("#9AA4B8")
        elif is_due:
            color = QColor("#F59E0B")
        elif item_qcol is not None:
            color = QColor(item_qcol)
        else:
            color = QColor("#F5F7FA")
        lines.append((label, color, False, item_fam))

    if not lines:
        lines.append(("No overlay notes selected", fallback_qcolor or QColor("#CFD6E3"), False, base_fam))
    return lines


def _font_for(bold: bool, scale: float, family: str = "Segoe UI", gui_scale: float = 1.0) -> QFont:
    font = QFont(family or "Segoe UI")
    div = gui_scale if gui_scale > 0.1 else 1.0
    font.setPointSizeF(max(4.0, (12.0 if bold else 11.0) * scale / div))
    font.setBold(bold)
    return font


def _outline_width(scale: float, gui_scale: float = 1.0) -> float:
    div = gui_scale if gui_scale > 0.1 else 1.0
    return max(1.2, min(10.0, (3.0 * scale) / div))


def _paint_outlined_lines(
    painter: QPainter,
    lines: list[tuple[str, QColor, bool, str]],
    *,
    scale: float = 1.0,
    gui_scale: float = 1.0,
    pad_x: int = 8,
    pad_y: int = 6,
) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    div = gui_scale if gui_scale > 0.1 else 1.0
    eff = scale / div
    pen_w = _outline_width(scale, gui_scale)
    outline_pen = QPen(
        QColor(10, 12, 16, 238),
        pen_w,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    pad_stroke = math.ceil(pen_w)
    px = max(5, round(pad_x * min(1.5, eff)))
    py = max(4, round(pad_y * min(1.5, eff)))
    gap = max(2, round(5 * eff))
    y = py + pad_stroke
    for display, color, bold, fam in lines:
        font = _font_for(bold, scale, fam, gui_scale)
        fm = QFontMetrics(font)
        baseline_y = y + fm.ascent()
        path = QPainterPath()
        path.addText(px + pad_stroke, baseline_y, font, display)
        painter.strokePath(path, outline_pen)
        painter.fillPath(path, color)
        y += fm.height() + pad_stroke + gap


def _measure_overlay_size(
    lines: list[tuple[str, QColor, bool, str]],
    *,
    scale: float = 1.0,
    gui_scale: float = 1.0,
    pad_x: int = 8,
    pad_y: int = 6,
) -> tuple[int, int]:
    div = gui_scale if gui_scale > 0.1 else 1.0
    eff = scale / div
    pen_pad = math.ceil(_outline_width(scale, gui_scale))
    px = max(5, round(pad_x * min(1.5, eff)))
    py = max(4, round(pad_y * min(1.5, eff)))
    gap = max(2, round(5 * eff))
    max_w = 24
    total_h = py + pen_pad
    for display, _color, bold, fam in lines:
        fm = QFontMetrics(_font_for(bold, scale, fam, gui_scale))
        text_w = max(fm.horizontalAdvance(display), fm.boundingRect(display).width())
        max_w = max(max_w, text_w + (px + pen_pad) * 2)
        total_h += fm.height() + pen_pad + gap
    return int(math.ceil(max_w)), int(math.ceil(total_h - gap + py))


class DesktopOverlayWidget(QWidget):
    """Click-through, box-free desktop HUD rendering strictly outlined text."""

    def __init__(
        self,
        notes: NotesStore,
        settings: AppSettingsStore,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._notes = notes
        self._settings = settings
        self._timer_text = ""
        self._lines: list[tuple[str, QColor, bool, str]] = []

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.apply_saved_layout()

    def apply_saved_layout(self) -> None:
        self.refresh_content()
        saved_pos = self._settings.get_overlay_pos()
        if saved_pos is not None:
            self.move(saved_pos[0], saved_pos[1])
            return
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.right() - self.width() - 24, geo.top() + 36)

    def set_timer_text(self, text: str) -> None:
        clean = text.strip()
        if clean == self._timer_text:
            return
        self._timer_text = clean
        self.refresh_content()

    def refresh_content(self) -> None:
        scale = self._settings.get_overlay_scale()
        gui_scale = self._settings.get_gui_scale()
        family = self._settings.get_notes_font_family()
        note_color = self._settings.get_notes_color()
        self._lines = _build_overlay_lines(self._notes, self._timer_text, note_color, family)
        w, h = _measure_overlay_size(self._lines, scale=scale, gui_scale=gui_scale)
        self.setFixedSize(w, h)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        _paint_outlined_lines(
            painter,
            self._lines,
            scale=self._settings.get_overlay_scale(),
            gui_scale=self._settings.get_gui_scale(),
        )


class _DraggableOverlayPreview(QWidget):
    """Draggable and 8-handle resizable outlined-text preview for OverlayPositionEditorDialog."""

    _HANDLE_HALF = 5
    _HANDLES = ("tl", "tm", "tr", "ml", "mr", "bl", "bm", "br")

    def __init__(
        self,
        lines: list[tuple[str, QColor, bool, str]],
        initial_scale: float,
        gui_scale: float,
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self._lines = lines
        self._gui_scale = gui_scale
        self.overlay_scale = max(0.3, min(8.0, initial_scale))
        self._mode = ""  # "" | "move" | handle name
        self._press_parent_pos = QPoint()
        self._start_geo = QRect()
        self._start_scale = self.overlay_scale

        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._update_size()

    def _update_size(self) -> None:
        w, h = _measure_overlay_size(
            self._lines,
            scale=self.overlay_scale,
            gui_scale=self._gui_scale,
            pad_x=9,
            pad_y=7,
        )
        self.setFixedSize(w, h)
        self.update()

    def _handle_rects(self) -> dict[str, QRect]:
        r = self._HANDLE_HALF
        w, h = self.width(), self.height()
        pts = {
            "tl": (r, r),
            "tm": (w // 2, r),
            "tr": (w - r - 1, r),
            "ml": (r, h // 2),
            "mr": (w - r - 1, h // 2),
            "bl": (r, h - r - 1),
            "bm": (w // 2, h - r - 1),
            "br": (w - r - 1, h - r - 1),
        }
        return {k: QRect(cx - r, cy - r, r * 2, r * 2) for k, (cx, cy) in pts.items()}

    def _hit_handle(self, pos: QPoint) -> str:
        for name, rect in self._handle_rects().items():
            if rect.adjusted(-3, -3, 3, 3).contains(pos):
                return name
        return ""

    def _cursor_for(self, handle: str) -> Qt.CursorShape:
        if handle in ("tl", "br"):
            return Qt.CursorShape.SizeFDiagCursor
        if handle in ("tr", "bl"):
            return Qt.CursorShape.SizeBDiagCursor
        if handle in ("ml", "mr"):
            return Qt.CursorShape.SizeHorCursor
        if handle in ("tm", "bm"):
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.OpenHandCursor

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        _paint_outlined_lines(
            painter,
            self._lines,
            scale=self.overlay_scale,
            gui_scale=self._gui_scale,
            pad_x=9,
            pad_y=7,
        )

        # Subtle guide frame and 8 resize handles tightly framing text corners
        pen = QPen(QColor(ACCENT_ORANGE), 1.5, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        r = self._HANDLE_HALF
        painter.drawRect(r, r, self.width() - (r * 2) - 1, self.height() - (r * 2) - 1)

        painter.setPen(QPen(QColor("#111318"), 1))
        painter.setBrush(QColor(ACCENT_ORANGE))
        for rect in self._handle_rects().values():
            painter.drawRect(rect)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._hit_handle(event.pos())
            self._mode = handle if handle else "move"
            self._press_parent_pos = self.mapToParent(event.pos())
            self._start_geo = self.geometry()
            self._start_scale = self.overlay_scale
            if self._mode == "move":
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        parent = self.parentWidget()
        if not self._mode:
            self.setCursor(self._cursor_for(self._hit_handle(event.pos())))
            return
        if parent is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            return

        cur = self.mapToParent(event.pos())
        dx = cur.x() - self._press_parent_pos.x()
        dy = cur.y() - self._press_parent_pos.y()

        if self._mode == "move":
            nx = max(0, min(self._start_geo.x() + dx, max(0, parent.width() - self.width())))
            ny = max(0, min(self._start_geo.y() + dy, max(0, parent.height() - self.height())))
            self.move(nx, ny)
            event.accept()
            return

        # 8-handle uniform font scaling anchored on opposite edge/corner
        w0 = max(40, self._start_geo.width())
        h0 = max(24, self._start_geo.height())
        rx = (w0 + (-dx if "l" in self._mode else (dx if "r" in self._mode else 0))) / w0
        ry = (h0 + (-dy if "t" in self._mode else (dy if "b" in self._mode else 0))) / h0
        if self._mode in ("ml", "mr"):
            factor = rx
        elif self._mode in ("tm", "bm"):
            factor = ry
        else:
            factor = rx if abs(rx - 1.0) >= abs(ry - 1.0) else ry

        new_scale = max(0.3, min(8.0, round(self._start_scale * max(0.15, factor), 2)))
        if abs(new_scale - self.overlay_scale) >= 0.01:
            self.overlay_scale = new_scale
            self._update_size()
            nx = self._start_geo.right() - self.width() + 1 if "l" in self._mode else self._start_geo.x()
            ny = self._start_geo.bottom() - self.height() + 1 if "t" in self._mode else self._start_geo.y()
            nx = max(0, min(nx, max(0, parent.width() - self.width())))
            ny = max(0, min(ny, max(0, parent.height() - self.height())))
            self.move(nx, ny)
        event.accept()

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        delta = event.angleDelta().y()
        if delta == 0:
            return
        step = 0.08 if delta > 0 else -0.08
        new_scale = max(0.3, min(8.0, round(self.overlay_scale + step, 2)))
        if abs(new_scale - self.overlay_scale) >= 0.01:
            self.overlay_scale = new_scale
            self._update_size()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._mode = ""
            self.setCursor(self._cursor_for(self._hit_handle(event.pos())))
            event.accept()
            return
        super().mouseReleaseEvent(event)


class OverlayPositionEditorDialog(QDialog):
    """Dimmed full-screen modal allowing dragging, 8-handle resizing, and Save/Cancel."""

    def __init__(
        self,
        notes: NotesStore,
        settings: AppSettingsStore,
        timer_text: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Dialog
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)

        screen = QGuiApplication.primaryScreen()
        geo = screen.geometry() if screen is not None else self.geometry()
        self.setGeometry(geo)

        lines = _build_overlay_lines(
            notes,
            timer_text,
            settings.get_notes_color(),
            settings.get_notes_font_family(),
        )
        self._preview = _DraggableOverlayPreview(
            lines,
            settings.get_overlay_scale(),
            settings.get_gui_scale(),
            self,
        )

        saved_pos = settings.get_overlay_pos()
        if saved_pos is not None:
            local = self.mapFromGlobal(QPoint(saved_pos[0], saved_pos[1]))
            self._preview.move(
                max(0, min(local.x(), max(0, geo.width() - self._preview.width()))),
                max(0, min(local.y(), max(0, geo.height() - self._preview.height()))),
            )
        else:
            self._preview.move(max(20, geo.width() - self._preview.width() - 24), 36)

        bar = QFrame(self)
        bar.setStyleSheet(
            f"QFrame {{ background-color: {BG_PANEL}; border: 1px solid {BORDER_SUBTLE}; border-radius: 10px; }}"
        )
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(14, 8, 14, 8)
        bar_lay.setSpacing(10)

        hint = QLabel("Drag center to move, drag corners/edges to resize", bar)
        hint.setStyleSheet(f"border: none; color: {TEXT_PRIMARY}; font-size: 12px; font-weight: 600;")
        cancel_btn = make_button(bar, "Cancel", self.reject)
        save_btn = make_button(bar, "Save", self._on_save, primary=True)

        bar_lay.addWidget(hint)
        bar_lay.addWidget(cancel_btn)
        bar_lay.addWidget(save_btn)
        bar.adjustSize()
        bar.move((geo.width() - bar.width()) // 2, 18)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(10, 12, 16, 150))

    def _on_save(self) -> None:
        global_pos = self.mapToGlobal(self._preview.pos())
        self._settings.set_overlay_pos(global_pos.x(), global_pos.y())
        self._settings.set_overlay_scale(self._preview.overlay_scale)
        self.accept()
