"""High-DPI policy, multi-monitor screen lookup, and boundary clamping."""

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QCursor, QGuiApplication, QScreen
from PySide6.QtWidgets import QApplication, QWidget


def configure_high_dpi() -> None:
    """Apply fractional-DPI rounding policy before QApplication is created."""
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )


def get_active_screen(
    pos: QPoint | None = None,
    widget: QWidget | None = None,
) -> QScreen:
    """Resolve the active QScreen for a widget, point, or cursor."""
    if widget is not None:
        handle = widget.windowHandle()
        if handle is not None and handle.screen() is not None:
            return handle.screen()
    if pos is not None:
        screen = QGuiApplication.screenAt(pos)
        if screen is not None:
            return screen
    cursor_screen = QGuiApplication.screenAt(QCursor.pos())
    if cursor_screen is not None:
        return cursor_screen
    return QGuiApplication.primaryScreen()


def clamp_rect_to_bounds(rect: QRect, bounds: QRect, *, margin: int = 8) -> QRect:
    """Clamp rect inside bounds (availableGeometry) so it never overflows off-screen."""
    safe = bounds.adjusted(margin, margin, -margin, -margin)
    w = min(rect.width(), max(1, safe.width()))
    h = min(rect.height(), max(1, safe.height()))
    x = max(safe.left(), min(rect.x(), safe.right() - w + 1))
    y = max(safe.top(), min(rect.y(), safe.bottom() - h + 1))
    return QRect(x, y, w, h)


def compute_corner_position(
    widget_size: QSize,
    bounds: QRect,
    *,
    corner: str = "bottom_right",
    margin: QPoint | None = None,
) -> QPoint:
    """Compute a screen-corner position within availableGeometry."""
    m = margin or QPoint(18, 18)
    right_x = bounds.right() - widget_size.width() - m.x() + 1
    left_x = bounds.left() + m.x()
    bottom_y = bounds.bottom() - widget_size.height() - m.y() + 1
    top_y = bounds.top() + m.y()

    x = left_x if "left" in corner else right_x
    y = top_y if "top" in corner else bottom_y
    clamped = clamp_rect_to_bounds(QRect(QPoint(x, y), widget_size), bounds, margin=4)
    return clamped.topLeft()


def compute_anchored_rect(
    anchor_rect: QRect,
    popup_size: QSize,
    bounds: QRect,
    *,
    offset: QPoint | None = None,
    prefer_side: str = "left",
) -> QRect:
    """Position a popup relative to an anchor rect, flipping if out of bounds."""
    off = offset or QPoint(-12, 0)

    if prefer_side == "left":
        x = anchor_rect.left() - popup_size.width() + off.x()
        if x < bounds.left() + 8:
            x = anchor_rect.right() - off.x()
        y = anchor_rect.top() + off.y()
    elif prefer_side == "right":
        x = anchor_rect.right() + abs(off.x())
        if x + popup_size.width() > bounds.right() - 8:
            x = anchor_rect.left() - popup_size.width() - abs(off.x())
        y = anchor_rect.top() + off.y()
    else:  # "above"
        x = anchor_rect.left() + off.x()
        y = anchor_rect.top() - popup_size.height() - abs(off.y())
        if y < bounds.top() + 8:
            y = anchor_rect.bottom() + abs(off.y())

    return clamp_rect_to_bounds(QRect(QPoint(x, y), popup_size), bounds)
