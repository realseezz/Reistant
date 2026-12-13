"""Shared color palette, button factory, and QSS builders for all Rei UI components."""

from collections.abc import Callable
import html
import re

from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget

from core.models import Emotion
from core.tools import AppSettingsStore

THEMES: dict[str, dict[str, str]] = {
    "Rei Dark": {
        "BG_SIDEBAR": "#08090C",
        "BG_DARK": "#0D0F14",
        "BG_PANEL": "#141720",
        "BORDER_SUBTLE": "#262B38",
        "TEXT_PRIMARY": "#FF6B2B",
        "TEXT_MUTED": "#B85B32",
        "ACCENT_ORANGE": "#FF6B2B",
        "ACCENT_HOVER": "#FF834D",
        "BTN_HOVER": "#1F2430",
        "PRIMARY_FG": "#111318",
    },
    "Rei Light": {
        "BG_SIDEBAR": "#ECEEF3",
        "BG_DARK": "#F6F7FA",
        "BG_PANEL": "#FFFFFF",
        "BORDER_SUBTLE": "#D5DCE6",
        "TEXT_PRIMARY": "#FF6B2B",
        "TEXT_MUTED": "#C76338",
        "ACCENT_ORANGE": "#FF6B2B",
        "ACCENT_HOVER": "#FF834D",
        "BTN_HOVER": "#EAECEF",
        "PRIMARY_FG": "#111318",
    },
    "Miku Blue (Dark)": {
        "BG_SIDEBAR": "#080D10",
        "BG_DARK": "#0D1318",
        "BG_PANEL": "#141D24",
        "BORDER_SUBTLE": "#233440",
        "TEXT_PRIMARY": "#4CC9F0",
        "TEXT_MUTED": "#389AB8",
        "ACCENT_ORANGE": "#4CC9F0",
        "ACCENT_HOVER": "#6FD6F5",
        "BTN_HOVER": "#1B2933",
        "PRIMARY_FG": "#071318",
    },
    "Miku Blue (Light)": {
        "BG_SIDEBAR": "#E9F4F8",
        "BG_DARK": "#F4FAFC",
        "BG_PANEL": "#FFFFFF",
        "BORDER_SUBTLE": "#CBE2EB",
        "TEXT_PRIMARY": "#4CC9F0",
        "TEXT_MUTED": "#42A5C4",
        "ACCENT_ORANGE": "#4CC9F0",
        "ACCENT_HOVER": "#6FD6F5",
        "BTN_HOVER": "#E3F1F6",
        "PRIMARY_FG": "#071318",
    },
    "Neru Yellow (Dark)": {
        "BG_SIDEBAR": "#0C0B07",
        "BG_DARK": "#12110B",
        "BG_PANEL": "#1B1911",
        "BORDER_SUBTLE": "#363220",
        "TEXT_PRIMARY": "#FFD426",
        "TEXT_MUTED": "#BFA026",
        "ACCENT_ORANGE": "#FFD426",
        "ACCENT_HOVER": "#FFE05C",
        "BTN_HOVER": "#282518",
        "PRIMARY_FG": "#141105",
    },
    "Neru Yellow (Light)": {
        "BG_SIDEBAR": "#F5F2E4",
        "BG_DARK": "#FBF9F1",
        "BG_PANEL": "#FFFFFF",
        "BORDER_SUBTLE": "#E6DFC2",
        "TEXT_PRIMARY": "#FFD426",
        "TEXT_MUTED": "#C9A828",
        "ACCENT_ORANGE": "#FFD426",
        "ACCENT_HOVER": "#FFE05C",
        "BTN_HOVER": "#F1ECE0",
        "PRIMARY_FG": "#141105",
    },
    "Teto Red (Dark)": {
        "BG_SIDEBAR": "#0E0808",
        "BG_DARK": "#140D0D",
        "BG_PANEL": "#1E1313",
        "BORDER_SUBTLE": "#382121",
        "TEXT_PRIMARY": "#F02424",
        "TEXT_MUTED": "#B52828",
        "ACCENT_ORANGE": "#F02424",
        "ACCENT_HOVER": "#F54C4C",
        "BTN_HOVER": "#2C1B1B",
        "PRIMARY_FG": "#FFFFFF",
    },
    "Teto Red (Light)": {
        "BG_SIDEBAR": "#F6EAEA",
        "BG_DARK": "#FCF5F5",
        "BG_PANEL": "#FFFFFF",
        "BORDER_SUBTLE": "#E6CCCC",
        "TEXT_PRIMARY": "#F02424",
        "TEXT_MUTED": "#C43333",
        "ACCENT_ORANGE": "#F02424",
        "ACCENT_HOVER": "#F54C4C",
        "BTN_HOVER": "#F3E4E4",
        "PRIMARY_FG": "#FFFFFF",
    },
    "Gumi Green (Dark)": {
        "BG_SIDEBAR": "#080D08",
        "BG_DARK": "#0D140D",
        "BG_PANEL": "#141F14",
        "BORDER_SUBTLE": "#263B25",
        "TEXT_PRIMARY": "#84E15A",
        "TEXT_MUTED": "#63A844",
        "ACCENT_ORANGE": "#84E15A",
        "ACCENT_HOVER": "#9EE87C",
        "BTN_HOVER": "#1D2D1C",
        "PRIMARY_FG": "#0B1508",
    },
    "Gumi Green (Light)": {
        "BG_SIDEBAR": "#EBF4E7",
        "BG_DARK": "#F5FAF3",
        "BG_PANEL": "#FFFFFF",
        "BORDER_SUBTLE": "#CEE3C6",
        "TEXT_PRIMARY": "#84E15A",
        "TEXT_MUTED": "#6BB849",
        "ACCENT_ORANGE": "#84E15A",
        "ACCENT_HOVER": "#9EE87C",
        "BTN_HOVER": "#E4F0DF",
        "PRIMARY_FG": "#0B1508",
    },
}

THEME_NAMES: tuple[str, ...] = tuple(THEMES.keys())
_THEME_ALIASES = {
    "Kasane Red (Dark)": "Teto Red (Dark)",
    "Kasane Red (Light)": "Teto Red (Light)",
}
_RAW_THEME = AppSettingsStore().get_theme()
_ACTIVE_PALETTE = THEMES.get(_THEME_ALIASES.get(_RAW_THEME, _RAW_THEME), THEMES["Rei Dark"])

BG_SIDEBAR = _ACTIVE_PALETTE["BG_SIDEBAR"]
BG_DARK = _ACTIVE_PALETTE["BG_DARK"]
BG_PANEL = _ACTIVE_PALETTE["BG_PANEL"]
BORDER_SUBTLE = _ACTIVE_PALETTE["BORDER_SUBTLE"]
TEXT_PRIMARY = _ACTIVE_PALETTE["TEXT_PRIMARY"]
TEXT_MUTED = _ACTIVE_PALETTE["TEXT_MUTED"]
ACCENT_ORANGE = _ACTIVE_PALETTE["ACCENT_ORANGE"]
ACCENT_HOVER = _ACTIVE_PALETTE["ACCENT_HOVER"]
BTN_HOVER = _ACTIVE_PALETTE["BTN_HOVER"]
PRIMARY_FG = _ACTIVE_PALETTE["PRIMARY_FG"]

EMOTION_COLORS: dict[Emotion, str] = {
    Emotion.IDLE: TEXT_MUTED,
    Emotion.HAPPY: "#10B981" if BG_DARK.startswith("#F") else "#34D399",
    Emotion.WORKING: ACCENT_ORANGE,
    Emotion.WARNING: "#D97706" if BG_DARK.startswith("#F") else "#F59E0B",
}

_TAG_RE = re.compile(r"^\[(IDLE|DONE|WORKING|WARNING)\]\s*", re.DOTALL)
_CONFIRM_TAG_RE = re.compile(r"^\[CONFIRMATION REQUIRED\]\s*", re.DOTALL)
_KEY_LINE_RE = re.compile(r"^([A-Za-z0-9_ /\\().-]+?):\s*(.+)$")


def card_qss(border_color: str = BORDER_SUBTLE, radius: int = 12) -> str:
    """Return consistent frameless card styling."""
    return f"""
        QWidget#CardContainer {{
            background-color: {BG_DARK};
            border: 1px solid {border_color};
            border-radius: {radius}px;
        }}
        QLabel {{
            color: {TEXT_PRIMARY};
            background: transparent;
            border: none;
        }}
    """


def button_qss(primary: bool = False) -> str:
    """Return consistent button styling."""
    bg = ACCENT_ORANGE if primary else BG_PANEL
    fg = PRIMARY_FG if primary else TEXT_PRIMARY
    hover = ACCENT_HOVER if primary else BTN_HOVER
    border = ACCENT_ORANGE if primary else BORDER_SUBTLE
    return f"""
        QPushButton {{
            background-color: {bg};
            color: {fg};
            border: 1px solid {border};
            border-radius: 6px;
            padding: 7px 16px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: {hover};
        }}
    """


def make_button(
    parent: QWidget,
    text: str,
    handler: Callable[[], None],
    *,
    primary: bool = False,
    compact: bool = True,
) -> QPushButton:
    """Create a consistently styled QPushButton."""
    btn = QPushButton(text, parent)
    btn.setStyleSheet(button_qss(primary=primary))
    if compact:
        btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    btn.clicked.connect(lambda _checked=False: handler())
    return btn


def format_feedback_html(body: str, emotion: Emotion) -> str:
    """Render Rei's feedback text as clean, structured rich HTML."""
    accent = EMOTION_COLORS.get(emotion, EMOTION_COLORS[Emotion.IDLE])
    raw = body.strip()

    confirm_banner = ""
    if _CONFIRM_TAG_RE.match(raw):
        raw = _CONFIRM_TAG_RE.sub("", raw, count=1)
        confirm_banner = (
            f'<div style="color:{accent}; font-weight:700; margin-bottom:6px;">'
            "Confirmation Required</div>"
        )
    else:
        raw = _TAG_RE.sub("", raw, count=1)

    # Split pipe-separated metrics onto separate clean lines
    expanded_lines: list[str] = []
    for line in raw.splitlines():
        parts = [p.strip() for p in line.split(" | ") if p.strip()]
        expanded_lines.extend(parts)

    rendered: list[str] = []
    for line in expanded_lines:
        esc = html.escape(line)
        if esc.startswith("- "):
            item = esc[2:]
            kv = _KEY_LINE_RE.match(item)
            if kv:
                item = (
                    f'<span style="color:{TEXT_MUTED};">{kv.group(1)}:</span> '
                    f'<b style="color:{TEXT_PRIMARY};">{kv.group(2)}</b>'
                )
            rendered.append(
                f'<div style="margin:2px 0 2px 6px;">'
                f'<span style="color:{accent}; font-weight:700;">&bull;</span> {item}</div>'
            )
            continue

        kv = _KEY_LINE_RE.match(esc)
        if kv:
            rendered.append(
                f'<div style="margin:3px 0;">'
                f'<span style="color:{TEXT_MUTED}; font-weight:600;">{kv.group(1)}:</span> '
                f'<b style="color:{TEXT_PRIMARY};">{kv.group(2)}</b></div>'
            )
        else:
            rendered.append(f'<div style="margin:3px 0; color:{TEXT_PRIMARY};">{esc}</div>')

    content = "".join(rendered)
    return f'<div style="color:{TEXT_PRIMARY}; line-height:1.45;">{confirm_banner}{content}</div>'
