"""Unity-style anchor configuration for Rei figure, bubble, and menus."""

from dataclasses import dataclass

from PySide6.QtCore import QPoint, QSize


@dataclass(slots=True)
class AnchorConfig:
    """Reference sizes and offsets; adjust here when swapping custom Rei artwork."""

    # rei_sprite_anchor
    figure_size: QSize = None  # type: ignore[assignment]
    screen_margin: QPoint = None  # type: ignore[assignment]
    default_corner: str = "bottom_right"

    # bubble_anchor (relative to figure rect)
    bubble_size: QSize = None  # type: ignore[assignment]
    bubble_offset: QPoint = None  # type: ignore[assignment]

    # quick_menu_anchor (relative to figure rect)
    quick_menu_size: QSize = None  # type: ignore[assignment]
    quick_menu_offset: QPoint = None  # type: ignore[assignment]

    # confirm_anchor (relative to figure rect)
    confirm_size: QSize = None  # type: ignore[assignment]
    confirm_offset: QPoint = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.figure_size is None:
            self.figure_size = QSize(180, 220)
        if self.screen_margin is None:
            self.screen_margin = QPoint(18, 18)
        if self.bubble_size is None:
            self.bubble_size = QSize(320, 125)
        if self.bubble_offset is None:
            self.bubble_offset = QPoint(-14, 12)
        if self.quick_menu_size is None:
            self.quick_menu_size = QSize(220, 210)
        if self.quick_menu_offset is None:
            self.quick_menu_offset = QPoint(-12, 0)
        if self.confirm_size is None:
            self.confirm_size = QSize(340, 175)
        if self.confirm_offset is None:
            self.confirm_offset = QPoint(-14, 0)
