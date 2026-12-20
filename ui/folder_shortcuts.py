"""Collapsible, scrollable square-tile grid for Custom Folder Shortcuts."""

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.tools import ShortcutsStore
from ui.theme import ACCENT_ORANGE, BG_DARK, BG_PANEL, BORDER_SUBTLE, TEXT_MUTED, TEXT_PRIMARY

_BASE_TILE_SIZE = 84
_MIN_TILE_SIZE = 72
_MAX_TILE_SIZE = 96
_GRID_SPACING = 10
_GRID_MARGIN = 10


class CustomFolderShortcutsWidget(QFrame):
    """Collapsible fixed-height container with wrapping square shortcut tiles."""

    launch_requested = Signal(str)
    add_requested = Signal()
    edit_requested = Signal(dict)
    remove_requested = Signal(str)

    def __init__(self, store: ShortcutsStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = store
        self._expanded = True
        self.setObjectName("FolderShortcutsBox")
        self.setStyleSheet(
            f"""
            QFrame#FolderShortcutsBox {{
                background-color: transparent;
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 8px;
            }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(8)

        header_lbl = QLabel("Custom Folder Shortcuts", self)
        header_lbl.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-weight: 700; padding: 2px 4px; background: transparent; border: none;"
        )
        root.addWidget(header_lbl)

        # Fixed-height scroll area
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFixedHeight(205)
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

        self._grid_host = QWidget(self._scroll)
        self._grid_host.setStyleSheet(f"background-color: {BG_DARK};")
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(10, 10, 10, 10)
        self._grid.setSpacing(10)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._grid_host)

        root.addWidget(self._scroll)
        self._tile_widgets: list[QWidget] = []
        self._last_cols = 0
        self._last_tile_size = _BASE_TILE_SIZE
        self.refresh_tiles()

    def _compute_grid_metrics(self) -> tuple[int, int]:
        vw = self._scroll.viewport().width()
        if vw <= 40:
            vw = max(300, self.width() - 24)
        avail_w = max(80, vw - (_GRID_MARGIN * 2))
        ideal_step = _BASE_TILE_SIZE + 6 + _GRID_SPACING
        cols = max(1, round((avail_w + _GRID_SPACING) / ideal_step))
        cell_w = (avail_w - (cols - 1) * _GRID_SPACING) // cols
        tile_size = max(_MIN_TILE_SIZE, min(_MAX_TILE_SIZE, cell_w - 6))
        while cols > 1 and (cols * (tile_size + 6) + (cols - 1) * _GRID_SPACING) > avail_w:
            cols -= 1
            cell_w = (avail_w - (cols - 1) * _GRID_SPACING) // cols
            tile_size = max(_MIN_TILE_SIZE, min(_MAX_TILE_SIZE, cell_w - 6))
        return cols, tile_size

    def _relayout_grid(self, *, force: bool = False) -> None:
        cols, tile_size = self._compute_grid_metrics()
        if not force and cols == self._last_cols and tile_size == self._last_tile_size:
            return
        self._last_cols = cols
        self._last_tile_size = tile_size
        for idx, widget in enumerate(self._tile_widgets):
            widget.setFixedWidth(tile_size + 6)
            btn = widget.findChild(QPushButton)
            if btn is not None:
                btn.setFixedSize(tile_size, tile_size)
                lbl = btn.findChild(QLabel)
                if lbl is not None:
                    lbl.setFixedSize(tile_size - 2, tile_size - 2)
                    orig_pm = lbl.property("orig_pm")
                    if isinstance(orig_pm, QPixmap) and not orig_pm.isNull():
                        lbl.setPixmap(self._rounded_square_pixmap(orig_pm, tile_size - 2, radius=11))
            self._grid.addWidget(widget, idx // cols, idx % cols)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self._tile_widgets:
            self._relayout_grid()

    def refresh_tiles(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._tile_widgets.clear()

        _cols, tile_size = self._compute_grid_metrics()
        items = self._store.list_shortcuts()
        for entry in items:
            self._tile_widgets.append(
                self._build_shortcut_tile(entry["name"], entry["target"], entry.get("icon", ""), tile_size)
            )
        self._tile_widgets.append(self._build_plus_tile(tile_size))
        self._relayout_grid(force=True)

    def _build_plus_tile(self, tile_size: int = _BASE_TILE_SIZE) -> QWidget:
        wrap = QWidget(self._grid_host)
        wrap.setFixedWidth(tile_size + 6)
        wlay = QVBoxLayout(wrap)
        wlay.setContentsMargins(0, 0, 0, 0)
        wlay.setSpacing(4)
        wlay.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        btn = QPushButton("+", wrap)
        btn.setFixedSize(tile_size, tile_size)
        btn.setToolTip("Add folder shortcut")
        btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {BG_PANEL};
                color: {TEXT_MUTED};
                border: 2px dashed {BORDER_SUBTLE};
                border-radius: 12px;
                font-size: 26px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                border-color: {ACCENT_ORANGE};
                color: {ACCENT_ORANGE};
            }}
            """
        )
        btn.clicked.connect(self._on_add_clicked)

        cap = QLabel("Add", wrap)
        cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cap.setStyleSheet(f"color: {TEXT_MUTED}; background: transparent; border: none; font-size: 11px;")
        wlay.addWidget(btn)
        wlay.addWidget(cap)
        return wrap

    @staticmethod
    def _rounded_square_pixmap(src: QPixmap, size: int, radius: int = 11) -> QPixmap:
        dpr = 2.0
        px = int(size * dpr)
        pr = radius * dpr
        scaled = src.scaled(
            px,
            px,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        cx = max(0, (scaled.width() - px) // 2)
        cy = max(0, (scaled.height() - px) // 2)
        cropped = scaled.copy(cx, cy, px, px)
        out = QPixmap(px, px)
        out.fill(Qt.GlobalColor.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, px, px), pr, pr)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, cropped)
        painter.end()
        out.setDevicePixelRatio(dpr)
        return out

    def _build_shortcut_tile(self, name: str, target: str, icon_path: str, tile_size: int = _BASE_TILE_SIZE) -> QWidget:
        wrap = QWidget(self._grid_host)
        wrap.setFixedWidth(tile_size + 6)
        wlay = QVBoxLayout(wrap)
        wlay.setContentsMargins(0, 0, 0, 0)
        wlay.setSpacing(4)
        wlay.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        tile = QPushButton(wrap)
        tile.setFixedSize(tile_size, tile_size)
        tile.setToolTip(f"{name}\n{target}\n(Right-click to edit or remove)")
        tile.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tile.customContextMenuRequested.connect(
            lambda pos, e={"name": name, "target": target, "icon": icon_path}, w=tile: self._open_tile_menu(
                e, w.mapToGlobal(pos)
            )
        )
        tile.clicked.connect(lambda _checked=False, n=name: self.launch_requested.emit(n))
        tile.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {BG_PANEL};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 12px;
                padding: 0px;
            }}
            QPushButton:hover {{ border: 2px solid {ACCENT_ORANGE}; }}
            """
        )

        lay = QVBoxLayout(tile)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_lbl = QLabel(tile)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setStyleSheet("background: transparent; border: none;")
        icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        pm = QPixmap(icon_path) if icon_path and Path(icon_path).exists() else QPixmap()
        if not pm.isNull():
            icon_lbl.setProperty("orig_pm", pm)
            icon_lbl.setFixedSize(tile_size - 2, tile_size - 2)
            icon_lbl.setPixmap(self._rounded_square_pixmap(pm, tile_size - 2, radius=11))
        else:
            icon_lbl.setText("[DIR]")
            icon_lbl.setStyleSheet(
                f"color: {ACCENT_ORANGE}; background: transparent; border: none; font-size: 14px; font-weight: 700;"
            )

        lay.addWidget(icon_lbl)

        short_name = name if len(name) <= 12 else f"{name[:11]}."
        text_lbl = QLabel(short_name, wrap)
        text_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        text_lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; background: transparent; border: none; font-size: 11px; font-weight: 600;")

        wlay.addWidget(tile)
        wlay.addWidget(text_lbl)
        return wrap

    def _on_add_clicked(self) -> None:
        self.add_requested.emit()

    def _open_tile_menu(self, entry: dict[str, str], global_pos) -> None:
        name = entry["name"]
        menu = QMenu(self)
        act_edit = menu.addAction(f"Edit '{name}'")
        act_remove = menu.addAction(f"Remove '{name}'")
        chosen = menu.exec(global_pos)
        if chosen == act_edit:
            self.edit_requested.emit(entry)
        elif chosen == act_remove:
            self.remove_requested.emit(name)
