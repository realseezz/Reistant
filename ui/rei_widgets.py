"""Reusable image preview, clickable thumbnail, and 1:1 square cropper widgets."""

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ui.theme import ACCENT_ORANGE, BG_PANEL, BORDER_SUBTLE


class ClickableImageLabel(QLabel):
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


class ImagePreviewDialog(QDialog):
    """Centered proportional image preview; closes on click or Esc."""

    def __init__(self, img: QImage, parent: QWidget | None = None) -> None:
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


class SquareCropWidget(QWidget):
    """Interactive 1:1 square cropper with mouse-wheel zoom inside Rei's right panel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._orig = QImage()
        self._pm = QPixmap()
        self._sel = QRect(0, 0, 64, 64)
        self._mode = ""  # "" | "move" | "resize" | "pan"
        self._press_pos = QPoint()
        self._start_sel = QRect()
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._start_pan = (0.0, 0.0)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_image(self, img: QImage) -> None:
        self._orig = img
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._pm = QPixmap.fromImage(img).scaled(
            280, 155, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        w, h = max(24, self._pm.width()), max(24, self._pm.height())
        self.setFixedSize(w, h)
        side = max(24, min(w, h))
        self._sel = QRect((w - side) // 2, (h - side) // 2, side, side)
        self.update()

    def set_zoom(self, zoom: float) -> None:
        self._zoom = max(1.0, min(4.0, float(zoom)))
        self._clamp_pan()
        self.update()

    def _clamp_pan(self) -> None:
        if self._zoom <= 1.0:
            self._pan_x = 0.0
            self._pan_y = 0.0
            return
        max_px = self.width() * (self._zoom - 1.0)
        max_py = self.height() * (self._zoom - 1.0)
        self._pan_x = max(0.0, min(self._pan_x, max_px))
        self._pan_y = max(0.0, min(self._pan_y, max_py))

    def cropped_image(self) -> QImage:
        if self._orig.isNull() or self._pm.isNull():
            return self._orig
        disp_w = max(1.0, self._pm.width() * self._zoom)
        disp_h = max(1.0, self._pm.height() * self._zoom)
        sx = self._orig.width() / disp_w
        sy = self._orig.height() / disp_h
        ox = max(0, int(round((self._sel.x() + self._pan_x) * sx)))
        oy = max(0, int(round((self._sel.y() + self._pan_y) * sy)))
        oside = max(1, int(round(self._sel.width() * min(sx, sy))))
        oside = min(oside, self._orig.width() - ox, self._orig.height() - oy)
        return self._orig.copy(ox, oy, oside, oside)

    def _br_handle(self) -> QRect:
        return QRect(self._sel.right() - 9, self._sel.bottom() - 9, 12, 12)

    def paintEvent(self, _event) -> None:
        if self._pm.isNull():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        dest = QRect(
            int(round(-self._pan_x)),
            int(round(-self._pan_y)),
            int(round(self._pm.width() * self._zoom)),
            int(round(self._pm.height() * self._zoom)),
        )
        p.drawPixmap(dest, self._pm)
        dim = QColor(0, 0, 0, 95)
        w, h = self.width(), self.height()
        r = self._sel
        p.fillRect(0, 0, w, r.top(), dim)
        p.fillRect(0, r.bottom() + 1, w, h - r.bottom() - 1, dim)
        p.fillRect(0, r.top(), r.left(), r.height(), dim)
        p.fillRect(r.right() + 1, r.top(), w - r.right() - 1, r.height(), dim)
        p.setPen(QPen(QColor(ACCENT_ORANGE), 2))
        p.drawRect(r)
        p.fillRect(QRect(r.right() - 7, r.bottom() - 7, 8, 8), QColor(ACCENT_ORANGE))

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        if self._pm.isNull():
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        old_zoom = self._zoom
        factor = 1.15 if delta > 0 else (1.0 / 1.15)
        new_zoom = max(1.0, min(4.0, old_zoom * factor))
        if abs(new_zoom - old_zoom) < 1e-4:
            return
        pos = event.position()
        ratio = new_zoom / old_zoom
        self._pan_x = (self._pan_x + pos.x()) * ratio - pos.x()
        self._pan_y = (self._pan_y + pos.y()) * ratio - pos.y()
        self._zoom = new_zoom
        self._clamp_pan()
        self.update()
        event.accept()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.RightButton and self._zoom > 1.0:
            self._mode = "pan"
            self._press_pos = event.pos()
            self._start_pan = (self._pan_x, self._pan_y)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.pos()
            if self._br_handle().contains(pos):
                self._mode = "resize"
            elif self._sel.contains(pos):
                self._mode = "move"
            elif self._zoom > 1.0:
                self._mode = "pan"
                self._start_pan = (self._pan_x, self._pan_y)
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
            elif self._zoom > 1.0:
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        dx = pos.x() - self._press_pos.x()
        dy = pos.y() - self._press_pos.y()
        if self._mode == "pan":
            self._pan_x = self._start_pan[0] - dx
            self._pan_y = self._start_pan[1] - dy
            self._clamp_pan()
        elif self._mode == "move":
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
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._mode = ""
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)
