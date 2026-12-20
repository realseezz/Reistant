"""Shared color palette, button factory, and QSS builders for all Rei UI components."""

from collections.abc import Callable
import html
from pathlib import Path
import re
import tempfile

from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget

from core.models import Emotion
from core.tools import AppSettingsStore

DEFAULT_THEME_NAME = "Rei Dark"

REI_DARK_PALETTE: dict[str, str] = {
    "BG_SIDEBAR": "#140F0D",
    "BG_DARK": "#1C1512",
    "BG_PANEL": "#261D19",
    "BORDER_SUBTLE": "#4D3529",
    "TEXT_PRIMARY": "#F4F4F5",
    "TEXT_MUTED": "#D4B2A1",
    "ACCENT_ORANGE": "#FF6B1A",
    "ACCENT_HOVER": "#FF9B5E",
    "BTN_HOVER": "#322620",
    "PRIMARY_FG": "#18181B",
}

THEME_COLOR_FIELDS: tuple[tuple[str, str], ...] = (
    ("BG_DARK", "Main Background"),
    ("BG_SIDEBAR", "Title Bar & Side Panel"),
    ("BG_PANEL", "Cards & Inputs"),
    ("BORDER_SUBTLE", "Borders & Dividers"),
    ("TEXT_PRIMARY", "Primary Text"),
    ("TEXT_MUTED", "Secondary Text"),
    ("ACCENT_ORANGE", "Primary Accent"),
    ("ACCENT_HOVER", "Hover / Secondary Accent"),
    ("BTN_HOVER", "Button Hover Surface"),
    ("PRIMARY_FG", "Text on Accent"),
)

THEMES: dict[str, dict[str, str]] = {DEFAULT_THEME_NAME: REI_DARK_PALETTE}
THEME_NAMES: tuple[str, ...] = (DEFAULT_THEME_NAME,)


def normalize_hex_color(raw: str) -> str | None:
    """Validate and normalize '#RGB' or '#RRGGBB' hex color string."""
    s = str(raw or "").strip()
    if not s:
        return None
    if not s.startswith("#"):
        s = f"#{s}"
    if re.fullmatch(r"#[0-9a-fA-F]{6}", s):
        return s.upper()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", s):
        r, g, b = s[1], s[2], s[3]
        return f"#{r}{r}{g}{g}{b}{b}".upper()
    return None


def resolve_active_palette(settings: AppSettingsStore | None = None) -> dict[str, str]:
    """Build active theme palette from Rei Dark + saved custom theme or overrides."""
    store = settings or AppSettingsStore()
    pal = dict(REI_DARK_PALETTE)
    customs = store.get_custom_themes()
    theme_name = store.get_theme()
    if theme_name in customs:
        for k, v in customs[theme_name].items():
            norm = normalize_hex_color(v)
            if k in pal and norm:
                pal[k] = norm
    for k, v in store.get_theme_overrides().items():
        norm = normalize_hex_color(v)
        if k in pal and norm:
            pal[k] = norm
    return pal


def _is_light_color(hex_color: str) -> bool:
    norm = normalize_hex_color(hex_color) or "#1C1512"
    r = int(norm[1:3], 16)
    g = int(norm[3:5], 16)
    b = int(norm[5:7], 16)
    return (0.299 * r + 0.587 * g + 0.114 * b) > 150


_ACTIVE_PALETTE = resolve_active_palette()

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

_IS_LIGHT = _is_light_color(BG_DARK)
EMOTION_COLORS: dict[Emotion, str] = {
    Emotion.IDLE: TEXT_MUTED,
    Emotion.HAPPY: "#10B981" if _IS_LIGHT else "#34D399",
    Emotion.WORKING: ACCENT_ORANGE,
    Emotion.WARNING: "#D97706" if _IS_LIGHT else "#F59E0B",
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


def themed_chevron_url(color: str = TEXT_MUTED) -> str:
    """Render chevron_down.svg with the active theme color and return a QSS-safe file URL."""
    src = Path(__file__).resolve().parent.parent / "assets" / "icons" / "chevron_down.svg"
    if not src.exists():
        return ""
    norm = (normalize_hex_color(color) or "#A1A1AA").lstrip("#")
    out = Path(tempfile.gettempdir()) / f"reistant_chevron_{norm}.svg"
    try:
        svg = src.read_text(encoding="utf-8").replace("currentColor", f"#{norm}")
        out.write_text(svg, encoding="utf-8")
        return out.resolve().as_posix()
    except OSError:
        return src.resolve().as_posix()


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
