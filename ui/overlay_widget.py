"""Frameless, box-free desktop overlay and dedicated dimmed position/size editor."""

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


def _build_overlay_lines(notes: NotesStore, timer_text: str = "") -> list[tuple[str, QColor, bool]]:
    """Build (display_text, fill_color, bold) lines with zero brackets or frames."""
    lines: list[tuple[str, QColor, bool]] = []
    if timer_text.strip():
        lines.append((timer_text.strip(), QColor("#FF8A4C"), True))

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

        if done:
            color = QColor("#9AA4B8")
        elif is_due:
            color = QColor("#F59E0B")
        else:
            color = QColor("#F5F7FA")
        lines.append((label, color, False))

    if not lines:
        lines.append(("No overlay notes selected", QColor("#CFD6E3"), False))
    return lines


def _font_for(bold: bool, scale: float) -> QFont:
    pt = max(7, round((12 if bold else 11) * scale))
    font = QFont("Segoe UI", pt)
    font.setBold(bold)
    return font


def _paint_outlined_lines(
    painter: QPainter,
    lines: list[tuple[str, QColor, bool]],
    *,
    scale: float = 1.0,
    pad_x: int = 10,
    pad_y: int = 6,
) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    pen_w = max(2.0, min(5.5, 3.0 * scale))
    outline_pen = QPen(
        QColor(10, 12, 16, 238),
        pen_w,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    gap = max(4, round(6 * scale))
    y = pad_y
    for display, color, bold in lines:
        font = _font_for(bold, scale)
        fm = QFontMetrics(font)
        baseline_y = y + fm.ascent() + 1
        path = QPainterPath()
        path.addText(pad_x, baseline_y, font, display)
        painter.strokePath(path, outline_pen)
        painter.fillPath(path, color)
        y += fm.height() + 4 + gap


def _measure_overlay_size(
    lines: list[tuple[str, QColor, bool]],
    *,
    scale: float = 1.0,
    pad_x: int = 10,
    pad_y: int = 6,
) -> tuple[int, int]:
    gap = max(4, round(6 * scale))
    max_w = 120
    total_h = pad_y
    for display, _color, bold in lines:
        fm = QFontMetrics(_font_for(bold, scale))
        rect = fm.boundingRect(display)
        max_w = max(max_w, rect.width() + pad_x * 2)
        total_h += fm.height() + 4 + gap
    return max_w + 10, total_h + pad_y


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
        self._lines: list[tuple[str, QColor, bool]] = []

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._apply_window_flags(self._settings.get_overlay_topmost())
        self.apply_saved_layout()

    def set_topmost(self, topmost: bool) -> None:
        self._settings.set_overlay_topmost(topmost)
        self._apply_window_flags(topmost)

    def _apply_window_flags(self, topmost: bool) -> None:
        was_visible = self.isVisible()
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        if topmost:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if was_visible:
            self.show()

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
        self._lines = _build_overlay_lines(self._notes, self._timer_text)
        w, h = _measure_overlay_size(self._lines, scale=scale)
        self.setFixedSize(w, h)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        _paint_outlined_lines(painter, self._lines, scale=self._settings.get_overlay_scale())


class _DraggableOverlayPreview(QWidget):
    """Draggable and 8-handle resizable outlined-text preview for OverlayPositionEditorDialog."""

    _HANDLE_HALF = 5
    _HANDLES = ("tl", "tm", "tr", "ml", "mr", "bl", "bm", "br")

    def __init__(self, lines: list[tuple[str, QColor, bool]], initial_scale: float, parent: QWidget) -> None:
        super().__init__(parent)
        self._lines = lines
        self.overlay_scale = max(0.7, min(2.5, initial_scale))
        self._mode = ""  # "" | "move" | handle name
        self._press_parent_pos = QPoint()
        self._start_geo = QRect()
        self._start_scale = self.overlay_scale

        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._update_size()

    def _update_size(self) -> None:
        w, h = _measure_overlay_size(self._lines, scale=self.overlay_scale, pad_x=14, pad_y=10)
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
        _paint_outlined_lines(painter, self._lines, scale=self.overlay_scale, pad_x=14, pad_y=10)

        # Subtle guide frame and 8 resize handles shown ONLY inside Edit Pos
        pen = QPen(QColor(ACCENT_ORANGE), 1.5, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self._HANDLE_HALF, self._HANDLE_HALF, self.width() - 10, self.height() - 10)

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

        new_scale = max(0.7, min(2.5, round(self._start_scale * max(0.3, factor), 2)))
        if abs(new_scale - self.overlay_scale) >= 0.01:
            self.overlay_scale = new_scale
            self._update_size()
            nx = self._start_geo.right() - self.width() + 1 if "l" in self._mode else self._start_geo.x()
            ny = self._start_geo.bottom() - self.height() + 1 if "t" in self._mode else self._start_geo.y()
            nx = max(0, min(nx, max(0, parent.width() - self.width())))
            ny = max(0, min(ny, max(0, parent.height() - self.height())))
            self.move(nx, ny)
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

        lines = _build_overlay_lines(notes, timer_text)
        self._preview = _DraggableOverlayPreview(lines, settings.get_overlay_scale(), self)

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
