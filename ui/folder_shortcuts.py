"""Collapsible, scrollable square-tile grid for Custom Folder Shortcuts."""

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.tools import ShortcutsStore
from ui.theme import ACCENT_ORANGE, BG_DARK, BG_PANEL, BORDER_SUBTLE, TEXT_MUTED, TEXT_PRIMARY, button_qss

_TILE_SIZE = 84
_GRID_COLS = 3


class AddFolderShortcutDialog(QDialog):
    """Modal dialog for adding or editing a folder shortcut."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        initial: dict[str, str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Folder Shortcut" if initial else "Add Folder Shortcut")
        self.resize(420, 220)
        self.setStyleSheet(
            f"""
            QDialog {{ background-color: {BG_DARK}; color: {TEXT_PRIMARY}; }}
            QLabel {{ color: {TEXT_PRIMARY}; background: transparent; }}
            QLineEdit {{
                background-color: {BG_PANEL};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 6px;
                padding: 6px 8px;
                color: {TEXT_PRIMARY};
            }}
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        # Folder path
        layout.addWidget(QLabel("Folder / Target Path:", self))
        path_row = QHBoxLayout()
        self._path_edit = QLineEdit(self)
        self._path_edit.setPlaceholderText("C:\\Users\\... or folder path")
        browse_dir_btn = QPushButton("Browse...", self)
        browse_dir_btn.setStyleSheet(button_qss())
        browse_dir_btn.clicked.connect(self._browse_folder)
        path_row.addWidget(self._path_edit, 1)
        path_row.addWidget(browse_dir_btn)
        layout.addLayout(path_row)

        # Name
        layout.addWidget(QLabel("Shortcut Name:", self))
        self._name_edit = QLineEdit(self)
        self._name_edit.setPlaceholderText("e.g. Projects")
        layout.addWidget(self._name_edit)

        # Icon image
        layout.addWidget(QLabel("Icon Image (Optional):", self))
        icon_row = QHBoxLayout()
        self._icon_edit = QLineEdit(self)
        self._icon_edit.setPlaceholderText("Optional .png / .jpg / .ico / .svg")
        browse_icon_btn = QPushButton("Browse...", self)
        browse_icon_btn.setStyleSheet(button_qss())
        browse_icon_btn.clicked.connect(self._browse_icon)
        icon_row.addWidget(self._icon_edit, 1)
        icon_row.addWidget(browse_icon_btn)
        layout.addLayout(icon_row)

        # Actions
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel", self)
        cancel_btn.setStyleSheet(button_qss())
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save", self)
        save_btn.setStyleSheet(button_qss(primary=True))
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

        if initial:
            self._path_edit.setText(initial.get("target", ""))
            self._name_edit.setText(initial.get("name", ""))
            self._icon_edit.setText(initial.get("icon", ""))

    def values(self) -> tuple[str, str, str]:
        return (
            self._name_edit.text().strip(),
            self._path_edit.text().strip(),
            self._icon_edit.text().strip(),
        )

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder")
        if folder:
            self._path_edit.setText(folder)
            if not self._name_edit.text().strip():
                self._name_edit.setText(Path(folder).name or folder)

    def _browse_icon(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Icon Image",
            "",
            "Images (*.png *.jpg *.jpeg *.ico *.svg *.webp);;All Files (*)",
        )
        if path:
            self._icon_edit.setText(path)

    def _on_save(self) -> None:
        if self._name_edit.text().strip() and self._path_edit.text().strip():
            self.accept()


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
        self.refresh_tiles()

    def refresh_tiles(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        items = self._store.list_shortcuts()
        for idx, entry in enumerate(items):
            tile = self._build_shortcut_tile(entry["name"], entry["target"], entry.get("icon", ""))
            self._grid.addWidget(tile, idx // _GRID_COLS, idx % _GRID_COLS)

        plus_idx = len(items)
        self._grid.addWidget(self._build_plus_tile(), plus_idx // _GRID_COLS, plus_idx % _GRID_COLS)

    def _build_plus_tile(self) -> QWidget:
        wrap = QWidget(self._grid_host)
        wrap.setFixedWidth(_TILE_SIZE + 6)
        wlay = QVBoxLayout(wrap)
        wlay.setContentsMargins(0, 0, 0, 0)
        wlay.setSpacing(4)
        wlay.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        btn = QPushButton("+", wrap)
        btn.setFixedSize(_TILE_SIZE, _TILE_SIZE)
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
        scaled = src.scaled(
            size,
            size,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        cx = max(0, (scaled.width() - size) // 2)
        cy = max(0, (scaled.height() - size) // 2)
        cropped = scaled.copy(cx, cy, size, size)
        out = QPixmap(size, size)
        out.fill(Qt.GlobalColor.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, cropped)
        painter.end()
        return out

    def _build_shortcut_tile(self, name: str, target: str, icon_path: str) -> QWidget:
        wrap = QWidget(self._grid_host)
        wrap.setFixedWidth(_TILE_SIZE + 6)
        wlay = QVBoxLayout(wrap)
        wlay.setContentsMargins(0, 0, 0, 0)
        wlay.setSpacing(4)
        wlay.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        tile = QPushButton(wrap)
        tile.setFixedSize(_TILE_SIZE, _TILE_SIZE)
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
            icon_lbl.setFixedSize(_TILE_SIZE - 2, _TILE_SIZE - 2)
            icon_lbl.setPixmap(self._rounded_square_pixmap(pm, _TILE_SIZE - 2, radius=11))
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
