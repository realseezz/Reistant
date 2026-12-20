"""System-wide Windows hotkey manager using RegisterHotKey and QAbstractNativeEventFilter."""

from ctypes import wintypes
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import QPushButton, QWidget

from platform_layer.windows import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    register_hotkey,
    unregister_hotkey,
)

WM_HOTKEY = 0x0312

_SPECIAL_VKS: dict[str, int] = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "BACKSPACE": 0x08,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "`": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
}


def parse_hotkey_combo(combo: str) -> tuple[int, int] | None:
    """Parse a human-readable combo (e.g. 'Ctrl+Alt+S') into (win32_modifiers, vk)."""
    parts = [p.strip() for p in str(combo).split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key_part = ""
    for part in parts:
        upper = part.upper()
        if upper in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif upper == "ALT":
            mods |= MOD_ALT
        elif upper == "SHIFT":
            mods |= MOD_SHIFT
        elif upper in ("WIN", "META", "SUPER"):
            mods |= MOD_WIN
        else:
            if key_part:
                return None
            key_part = upper

    if not key_part or mods == 0:
        return None

    vk: int | None = None
    if len(key_part) == 1 and ("A" <= key_part <= "Z" or "0" <= key_part <= "9"):
        vk = ord(key_part)
    elif key_part.startswith("F") and key_part[1:].isdigit():
        num = int(key_part[1:])
        if 1 <= num <= 24:
            vk = 0x70 + (num - 1)
    elif key_part in _SPECIAL_VKS:
        vk = _SPECIAL_VKS[key_part]

    if vk is None:
        return None
    return (mods | MOD_NOREPEAT, vk)


class _HotkeyNativeFilter(QAbstractNativeEventFilter):
    def __init__(self, callback) -> None:
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, eventType, message):  # noqa: N802
        if sys.platform == "win32" and eventType == b"windows_generic_MSG" and message is not None:
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    self._callback(int(msg.wParam))
                    return True, 0
            except Exception:
                pass
        return False, 0


class GlobalHotkeyManager(QObject):
    """Registers system-wide hotkeys on a host hwnd and emits action keys."""

    hotkey_triggered = Signal(str)

    def __init__(self, hwnd: int, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._hwnd = int(hwnd)
        self._next_id = 100
        self._id_to_action: dict[int, str] = {}
        self._action_to_id: dict[str, int] = {}
        self._filter = _HotkeyNativeFilter(self._on_wm_hotkey)

    def native_filter(self) -> QAbstractNativeEventFilter:
        return self._filter

    def _on_wm_hotkey(self, hotkey_id: int) -> None:
        action_key = self._id_to_action.get(hotkey_id)
        if action_key:
            self.hotkey_triggered.emit(action_key)

    def register(self, action_key: str, combo: str) -> tuple[bool, str]:
        self.unregister(action_key)
        cleaned = str(combo).strip()
        if not cleaned:
            return True, ""

        parsed = parse_hotkey_combo(cleaned)
        if parsed is None:
            return False, f"Invalid hotkey format: {cleaned}. Use Modifier+Key (e.g. Ctrl+Alt+S)."

        mods, vk = parsed
        hk_id = self._next_id
        self._next_id += 1
        if not register_hotkey(self._hwnd, hk_id, mods, vk):
            return False, f"Could not register '{cleaned}'. It may be in use by another app."

        self._id_to_action[hk_id] = action_key
        self._action_to_id[action_key] = hk_id
        return True, ""

    def unregister(self, action_key: str) -> None:
        hk_id = self._action_to_id.pop(action_key, None)
        if hk_id is not None:
            self._id_to_action.pop(hk_id, None)
            unregister_hotkey(self._hwnd, hk_id)

    def unregister_all(self) -> None:
        for hk_id in list(self._id_to_action.keys()):
            unregister_hotkey(self._hwnd, hk_id)
        self._id_to_action.clear()
        self._action_to_id.clear()


def format_qt_key_combo(event: QKeyEvent) -> str | None:
    """Convert a Qt key press event into a normalized Modifier+Key string, or None if incomplete."""
    key = event.key()
    if key in (
        Qt.Key.Key_Control,
        Qt.Key.Key_Shift,
        Qt.Key.Key_Alt,
        Qt.Key.Key_AltGr,
        Qt.Key.Key_Meta,
        Qt.Key.Key_unknown,
    ):
        return None

    mods = event.modifiers()
    parts: list[str] = []
    if mods & Qt.KeyboardModifier.ControlModifier:
        parts.append("Ctrl")
    if mods & Qt.KeyboardModifier.AltModifier:
        parts.append("Alt")
    if mods & Qt.KeyboardModifier.ShiftModifier:
        parts.append("Shift")
    if mods & Qt.KeyboardModifier.MetaModifier:
        parts.append("Win")

    if not parts:
        return ""

    if key == Qt.Key.Key_Space:
        key_name = "Space"
    elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        key_name = "Enter"
    else:
        key_name = QKeySequence(key).toString(QKeySequence.SequenceFormat.PortableText).strip()
        if not key_name:
            return ""
        if len(key_name) == 1:
            key_name = key_name.upper()

    parts.append(key_name)
    return "+".join(parts)


class HotkeyRecorderButton(QPushButton):
    """Inline button that records a 2-3 key global hotkey combination on click."""

    combo_recorded = Signal(str)
    recording_started = Signal()

    def __init__(self, initial_combo: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._combo = str(initial_combo).strip()
        self._recording = False
        self.setMinimumWidth(170)
        self._refresh_label()
        self.clicked.connect(self._start_recording)

    def combo(self) -> str:
        return self._combo

    def set_combo(self, combo: str) -> None:
        self._combo = str(combo).strip()
        self._recording = False
        self._refresh_label()

    def _refresh_label(self) -> None:
        if self._recording:
            self.setText("Press keys... (Esc)")
        elif self._combo:
            self.setText(self._combo)
        else:
            self.setText("Click to set...")

    def _start_recording(self) -> None:
        if self._recording:
            self._cancel_recording()
            return
        had_combo = bool(self._combo)
        self._combo = ""
        self._recording = True
        self._refresh_label()
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.grabKeyboard()
        if had_combo:
            self.recording_started.emit()

    def _cancel_recording(self) -> None:
        if self._recording:
            self._recording = False
            self.releaseKeyboard()
            self._refresh_label()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if not self._recording:
            super().keyPressEvent(event)
            return

        if event.key() == Qt.Key.Key_Escape:
            self._cancel_recording()
            event.accept()
            return

        combo = format_qt_key_combo(event)
        if combo is None:
            event.accept()
            return
        if combo == "":
            self.setText("Need Ctrl/Alt/Shift + Key")
            event.accept()
            return

        self._recording = False
        self.releaseKeyboard()
        self._combo = combo
        self._refresh_label()
        self.combo_recorded.emit(combo)
        event.accept()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._cancel_recording()
        super().focusOutEvent(event)
