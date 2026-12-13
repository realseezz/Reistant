"""Frameless, translucent desktop corner figure with Steam-style quick menu."""

from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QWidget

from core.models import Emotion
from ui.anchors import AnchorConfig
from ui.positioning import (
    clamp_rect_to_bounds,
    compute_anchored_rect,
    compute_corner_position,
    get_active_screen,
)
from ui.theme import BG_DARK, BG_PANEL, BORDER_SUBTLE, EMOTION_COLORS, TEXT_PRIMARY

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"


class ReiFigureWindow(QWidget):
    """Draggable corner sprite window with emotion states and compact quick menu."""

    quick_action_triggered = Signal(str)
    open_main_panel_requested = Signal()
    hide_requested = Signal()
    quit_requested = Signal()

    def __init__(self, anchors: AnchorConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._anchors = anchors
        self._emotion = Emotion.IDLE
        self._sleep_prevent_active = False
        self._drag_offset: QPoint | None = None
        self._drag_moved = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(self._anchors.figure_size)

        self._sprites = self._load_custom_sprites()
        self.snap_to_corner()

    def set_emotion(self, emotion: Emotion) -> None:
        if self._emotion != emotion:
            self._emotion = emotion
            self.update()

    def set_sleep_prevent_active(self, active: bool) -> None:
        self._sleep_prevent_active = active

    def snap_to_corner(self) -> None:
        bounds = get_active_screen(widget=self).availableGeometry()
        pos = compute_corner_position(
            self.size(),
            bounds,
            corner=self._anchors.default_corner,
            margin=self._anchors.screen_margin,
        )
        self.move(pos)

    def _load_custom_sprites(self) -> dict[Emotion, QPixmap]:
        loaded: dict[Emotion, QPixmap] = {}
        for emotion in Emotion:
            for ext in (".png", ".webp", ".svg"):
                candidate = ASSETS_DIR / f"rei_{emotion.value}{ext}"
                if candidate.exists():
                    pm = QPixmap(str(candidate))
                    if not pm.isNull():
                        loaded[emotion] = pm
                        break
        return loaded

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        sprite = self._sprites.get(self._emotion) or self._sprites.get(Emotion.IDLE)
        if sprite is not None:
            scaled = sprite.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
            return

        # Placeholder vector silhouette when user artwork is not yet placed in assets/
        accent = QColor(EMOTION_COLORS.get(self._emotion, EMOTION_COLORS[Emotion.IDLE]))
        body_rect = self.rect().adjusted(10, 10, -10, -10)

        painter.setBrush(QColor(BG_DARK))
        painter.setPen(QPen(accent, 2))
        painter.drawRoundedRect(body_rect, 18, 18)

        # Mechanical visor / antenna motif
        painter.setBrush(QColor(BG_PANEL))
        painter.setPen(QPen(QColor(BORDER_SUBTLE), 1))
        visor = QRect(body_rect.left() + 22, body_rect.top() + 36, body_rect.width() - 44, 44)
        painter.drawRoundedRect(visor, 10, 10)

        painter.setPen(accent)
        painter.drawText(visor, Qt.AlignmentFlag.AlignCenter, "REI-0")

        footer = QRect(body_rect.left() + 12, body_rect.bottom() - 44, body_rect.width() - 24, 30)
        painter.setPen(QColor(TEXT_PRIMARY))
        painter.drawText(
            footer,
            Qt.AlignmentFlag.AlignCenter,
            f"[{self._emotion.value.upper()}]",
        )

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._drag_moved = False
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self._drag_moved = True
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            moved = self._drag_moved
            self._drag_offset = None
            self._drag_moved = False
            if moved:
                bounds = get_active_screen(pos=self.geometry().center(), widget=self).availableGeometry()
                clamped = clamp_rect_to_bounds(self.geometry(), bounds, margin=4)
                self.move(clamped.topLeft())
            else:
                self._open_quick_menu()
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            self._open_quick_menu()
            event.accept()

    def changeEvent(self, event) -> None:  # type: ignore[override]
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ThemeChange, QEvent.Type.ScreenChangeInternal):
            self.update()
        super().changeEvent(event)

    def _open_quick_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            f"""
            QMenu {{
                background-color: {BG_DARK};
                color: {TEXT_PRIMARY};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 8px;
                padding: 6px;
            }}
            QMenu::item {{
                padding: 6px 14px;
                border-radius: 4px;
            }}
            QMenu::item:selected {{
                background-color: {BG_PANEL};
            }}
            """
        )

        act_pulse = menu.addAction("Sistem Nabzi")
        sleep_label = "Uyku Engellemeyi Kapat" if self._sleep_prevent_active else "Uykuyu Engelle (Gecici)"
        act_sleep = menu.addAction(sleep_label)
        act_dns = menu.addAction("DNS Onbellegi Temizle")
        act_explorer = menu.addAction("Gezgin Gorunurlugu")
        menu.addSeparator()
        act_panel = menu.addAction("Ana Kontrol Paneli")
        act_hide = menu.addAction("Figuru Gizle")
        act_quit = menu.addAction("Cikis")

        menu.adjustSize()
        bounds = get_active_screen(pos=self.geometry().center(), widget=self).availableGeometry()
        menu_rect = compute_anchored_rect(
            self.geometry(),
            menu.sizeHint(),
            bounds,
            offset=self._anchors.quick_menu_offset,
            prefer_side="left",
        )
        chosen = menu.exec(menu_rect.topLeft())
        if chosen == act_pulse:
            self.quick_action_triggered.emit("system_pulse")
        elif chosen == act_sleep:
            self.quick_action_triggered.emit(
                "sleep_prevent_off" if self._sleep_prevent_active else "sleep_prevent_on"
            )
        elif chosen == act_dns:
            self.quick_action_triggered.emit("flush_dns")
        elif chosen == act_explorer:
            self.quick_action_triggered.emit("explorer_status")
        elif chosen == act_panel:
            self.open_main_panel_requested.emit()
        elif chosen == act_hide:
            self.hide_requested.emit()
        elif chosen == act_quit:
            self.quit_requested.emit()
