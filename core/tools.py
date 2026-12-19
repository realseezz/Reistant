"""Local utility stores for quick notes and custom shortcuts."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from typing import Any
import uuid

def format_note_remaining(due_at: str) -> tuple[str, bool]:
    """Return (remaining_label, is_due) for an ISO due_at string."""
    clean = due_at.strip()
    if not clean:
        return "", False
    try:
        due_dt = datetime.fromisoformat(clean)
    except ValueError:
        return "", False
    secs = int((due_dt - datetime.now(timezone.utc)).total_seconds())
    if secs <= 0:
        return "DUE", True
    hrs, rem = divmod(secs, 3600)
    mins, s = divmod(rem, 60)
    if hrs >= 24:
        days, hrs = divmod(hrs, 24)
        return f"{days}d {hrs}h", False
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{s:02d}", False
    return f"{mins:02d}:{s:02d}", False
def get_storage_dir(app_root: Path | None = None) -> Path:
    """Return persistent storage directory (repo storage/ in dev, %AppData%/Reistant/storage when installed)."""
    root = app_root or Path(__file__).resolve().parent.parent
    if (root / ".git").exists():
        return root / "storage"

    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
        target = base / "Reistant" / "storage"
    else:
        target = Path.home() / ".local" / "share" / "Reistant" / "storage"

    legacy = root / "storage"
    if legacy.is_dir() and legacy.resolve() != target.resolve():
        try:
            target.mkdir(parents=True, exist_ok=True)
            for item in legacy.iterdir():
                if item.name == ".gitkeep":
                    continue
                dest = target / item.name
                if item.is_dir():
                    if not dest.exists():
                        shutil.copytree(item, dest)
                elif not dest.exists():
                    shutil.copy2(item, dest)
        except OSError:
            pass
    return target


_STORAGE_DIR = get_storage_dir()
DEFAULT_NOTES_PATH = _STORAGE_DIR / "notes.json"
DEFAULT_SHORTCUTS_PATH = _STORAGE_DIR / "shortcuts.json"
DEFAULT_SETTINGS_PATH = _STORAGE_DIR / "settings.json"
DEFAULT_SNIPPETS_PATH = _STORAGE_DIR / "snippets.json"
DEFAULT_PROFILES_PATH = _STORAGE_DIR / "profiles.json"


class _JsonListStore:
    """Thread-safe JSON list persistence helper."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def load(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        try:
            with self._lock:
                data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def save(self, items: list[dict[str, Any]]) -> bool:
        try:
            with self._lock:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._path.write_text(
                    json.dumps(items, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            return True
        except OSError:
            return False


class NotesStore:
    """Manages unified quick notes, tasks, and pinned copyable snippets."""

    def __init__(
        self,
        path: Path = DEFAULT_NOTES_PATH,
        migrate_snippets_path: Path | None = DEFAULT_SNIPPETS_PATH,
    ) -> None:
        self._store = _JsonListStore(path)
        if migrate_snippets_path is not None and migrate_snippets_path.exists():
            self._migrate_legacy_snippets(migrate_snippets_path)

    def _migrate_legacy_snippets(self, snippets_path: Path) -> None:
        legacy = _JsonListStore(snippets_path).load()
        if not legacy:
            try:
                snippets_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        notes = self._store.load()
        existing = {(str(n.get("title", "")).strip(), str(n.get("text", ""))) for n in notes}
        added = False
        for item in legacy:
            title = str(item.get("label", "")).strip()
            text = str(item.get("text", ""))
            if not text.strip() or (title, text) in existing:
                continue
            notes.append(
                {
                    "id": str(item.get("id") or uuid.uuid4().hex[:8]),
                    "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "title": title,
                    "text": text,
                    "pinned": True,
                    "overlay": False,
                    "is_task": False,
                    "done": False,
                    "due_at": "",
                    "alarm_notified": False,
                }
            )
            added = True
        if added:
            self._store.save(notes)
        try:
            snippets_path.unlink(missing_ok=True)
        except OSError:
            pass

    def add_note(
        self,
        text: str,
        *,
        title: str = "",
        pinned: bool = False,
        overlay: bool = False,
        is_task: bool = True,
        due_at: str = "",
    ) -> dict[str, Any]:
        clean = text.strip()
        if not clean:
            raise ValueError("Note text cannot be empty.")
        notes = self._store.load()
        entry = {
            "id": uuid.uuid4().hex[:8],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "title": title.strip(),
            "text": text if "\n" in text else clean,
            "pinned": bool(pinned),
            "overlay": bool(overlay),
            "is_task": bool(is_task),
            "done": False,
            "due_at": due_at.strip(),
            "alarm_notified": False,
        }
        notes.append(entry)
        self._store.save(notes)
        return entry

    def list_notes(self, limit: int = 100) -> list[dict[str, Any]]:
        notes = self._store.load()
        changed = False
        for item in notes:
            if "id" not in item:
                item["id"] = uuid.uuid4().hex[:8]
                changed = True
            if "title" not in item:
                item["title"] = ""
                changed = True
            if "pinned" not in item:
                item["pinned"] = False
                changed = True
            if "overlay" not in item:
                item["overlay"] = False
                changed = True
            if "is_task" not in item:
                item["is_task"] = True
                changed = True
            if "done" not in item:
                item["done"] = False
                changed = True
            if "due_at" not in item:
                item["due_at"] = ""
                changed = True
            if "alarm_notified" not in item:
                item["alarm_notified"] = False
                changed = True
        if changed:
            self._store.save(notes)
        return notes[-limit:] if limit > 0 else notes

    def list_pinned(self) -> list[dict[str, Any]]:
        return [n for n in self.list_notes(limit=0) if n.get("pinned", False)]

    def list_overlay(self) -> list[dict[str, Any]]:
        return [n for n in self.list_notes(limit=0) if n.get("overlay", False)]

    def update_note(
        self,
        note_id: str,
        *,
        title: str | None = None,
        text: str | None = None,
        pinned: bool | None = None,
        overlay: bool | None = None,
        is_task: bool | None = None,
        due_at: str | None = None,
        alarm_notified: bool | None = None,
    ) -> bool:
        notes = self.list_notes(limit=0)
        for item in notes:
            if item.get("id") == note_id:
                if title is not None:
                    item["title"] = title.strip()
                if text is not None:
                    if not text.strip():
                        raise ValueError("Note text cannot be empty.")
                    item["text"] = text if "\n" in text else text.strip()
                if pinned is not None:
                    item["pinned"] = bool(pinned)
                if overlay is not None:
                    item["overlay"] = bool(overlay)
                if is_task is not None:
                    item["is_task"] = bool(is_task)
                if due_at is not None:
                    clean_due = due_at.strip()
                    if clean_due != item.get("due_at", ""):
                        item["due_at"] = clean_due
                        item["alarm_notified"] = False
                if alarm_notified is not None:
                    item["alarm_notified"] = bool(alarm_notified)
                self._store.save(notes)
                return True
        return False

    def toggle_pin(self, note_id: str) -> bool:
        notes = self.list_notes(limit=0)
        for item in notes:
            if item.get("id") == note_id:
                item["pinned"] = not bool(item.get("pinned", False))
                self._store.save(notes)
                return bool(item["pinned"])
        return False

    def toggle_overlay(self, note_id: str) -> bool:
        notes = self.list_notes(limit=0)
        for item in notes:
            if item.get("id") == note_id:
                item["overlay"] = not bool(item.get("overlay", False))
                self._store.save(notes)
                return bool(item["overlay"])
        return False

    def check_due_notes(self, now_iso: str | None = None) -> list[dict[str, Any]]:
        """Mark newly expired note timers as notified and return them."""
        now_dt = datetime.fromisoformat(now_iso) if now_iso else datetime.now(timezone.utc)
        notes = self.list_notes(limit=0)
        triggered: list[dict[str, Any]] = []
        changed = False
        for item in notes:
            due_str = str(item.get("due_at", "")).strip()
            if not due_str or item.get("alarm_notified", False) or item.get("done", False):
                continue
            try:
                due_dt = datetime.fromisoformat(due_str)
            except ValueError:
                continue
            if now_dt >= due_dt:
                item["alarm_notified"] = True
                triggered.append(dict(item))
                changed = True
        if changed:
            self._store.save(notes)
        return triggered

    def toggle_note(self, note_id: str) -> bool:
        notes = self.list_notes(limit=0)
        for item in notes:
            if item.get("id") == note_id:
                item["done"] = not bool(item.get("done", False))
                self._store.save(notes)
                return bool(item["done"])
        return False

    def delete_note(self, note_id: str) -> bool:
        notes = self.list_notes(limit=0)
        filtered = [i for i in notes if i.get("id") != note_id]
        if len(filtered) == len(notes):
            return False
        self._store.save(filtered)
        return True

    def clear_done(self) -> int:
        notes = self.list_notes(limit=0)
        kept = [i for i in notes if not i.get("done", False)]
        removed = len(notes) - len(kept)
        if removed > 0:
            self._store.save(kept)
        return removed

    def clear_notes(self) -> int:
        notes = self._store.load()
        count = len(notes)
        self._store.save([])
        return count


class ShortcutsStore:
    """Manages user-defined quick shortcuts (apps, folders, URLs)."""

    def __init__(self, path: Path = DEFAULT_SHORTCUTS_PATH) -> None:
        self._store = _JsonListStore(path)

    def list_shortcuts(self) -> list[dict[str, str]]:
        return [
            {
                "name": str(item.get("name", "")),
                "target": str(item.get("target", "")),
                "icon": str(item.get("icon", "")),
            }
            for item in self._store.load()
            if item.get("name") and item.get("target")
        ]

    def add_shortcut(self, name: str, target: str, icon: str = "") -> dict[str, str]:
        clean_name = name.strip()
        clean_target = target.strip()
        if not clean_name or not clean_target:
            raise ValueError("Shortcut name and target cannot be empty.")
        items = [i for i in self.list_shortcuts() if i["name"].lower() != clean_name.lower()]
        entry = {"name": clean_name, "target": clean_target, "icon": icon.strip()}
        items.append(entry)
        self._store.save(items)
        return entry

    def remove_shortcut(self, name: str) -> bool:
        items = self.list_shortcuts()
        filtered = [i for i in items if i["name"].lower() != name.strip().lower()]
        if len(filtered) == len(items):
            return False
        self._store.save(filtered)
        return True

    def launch(self, name: str) -> str:
        target = next(
            (i["target"] for i in self.list_shortcuts() if i["name"].lower() == name.strip().lower()),
            None,
        )
        if not target:
            raise KeyError(f"Shortcut '{name}' was not found.")
        if os.path.isdir(target):
            subprocess.Popen(["explorer", os.path.normpath(target)])
        else:
            os.startfile(target)  # type: ignore[attr-defined]
        return target


class AppSettingsStore:
    """Persists application-level preferences such as GUI scale."""

    def __init__(self, path: Path = DEFAULT_SETTINGS_PATH) -> None:
        self._path = path
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        if not self._path.exists():
            return {}
        try:
            with self._lock:
                data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save(self, data: dict[str, Any]) -> bool:
        try:
            with self._lock:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return True
        except OSError:
            return False

    def get_gui_scale(self) -> float:
        raw = self.load().get("gui_scale", 1.0)
        try:
            val = float(raw)
            return val if 0.5 <= val <= 2.5 else 1.0
        except (TypeError, ValueError):
            return 1.0

    def set_gui_scale(self, scale: float) -> bool:
        data = self.load()
        data["gui_scale"] = round(float(scale), 2)
        return self.save(data)

    def get_sidebar_collapsed(self) -> bool:
        return bool(self.load().get("sidebar_collapsed", False))

    def set_sidebar_collapsed(self, collapsed: bool) -> bool:
        data = self.load()
        data["sidebar_collapsed"] = bool(collapsed)
        return self.save(data)

    def get_overlay_enabled(self) -> bool:
        return bool(self.load().get("overlay_enabled", False))

    def set_overlay_enabled(self, enabled: bool) -> bool:
        data = self.load()
        data["overlay_enabled"] = bool(enabled)
        return self.save(data)

    def get_overlay_pos(self) -> tuple[int, int] | None:
        raw = self.load().get("overlay_pos")
        if isinstance(raw, list) and len(raw) == 2:
            try:
                return int(raw[0]), int(raw[1])
            except (TypeError, ValueError):
                return None
        return None

    def set_overlay_pos(self, x: int, y: int) -> bool:
        data = self.load()
        data["overlay_pos"] = [int(x), int(y)]
        return self.save(data)

    def get_overlay_scale(self) -> float:
        raw = self.load().get("overlay_scale", 1.0)
        try:
            val = float(raw)
            return max(0.7, min(2.5, round(val, 2)))
        except (TypeError, ValueError):
            return 1.0

    def set_overlay_scale(self, scale: float) -> bool:
        data = self.load()
        data["overlay_scale"] = max(0.7, min(2.5, round(float(scale), 2)))
        return self.save(data)

    def get_theme(self) -> str:
        raw = str(self.load().get("theme", "Rei Dark")).strip()
        return raw or "Rei Dark"

    def set_theme(self, theme_name: str) -> bool:
        data = self.load()
        data["theme"] = str(theme_name).strip() or "Rei Dark"
        return self.save(data)

    def get_minimize_on_close(self) -> bool:
        return bool(self.load().get("minimize_on_close", True))

    def set_minimize_on_close(self, enabled: bool) -> bool:
        data = self.load()
        data["minimize_on_close"] = bool(enabled)
        return self.save(data)

    def get_perf_interval_sec(self) -> int:
        raw = self.load().get("perf_interval_sec", 1)
        try:
            val = int(raw)
            return val if val in (1, 2, 5) else 1
        except (TypeError, ValueError):
            return 1

    def set_perf_interval_sec(self, seconds: int) -> bool:
        val = int(seconds) if int(seconds) in (1, 2, 5) else 1
        data = self.load()
        data["perf_interval_sec"] = val
        return self.save(data)

    def get_hotkeys(self) -> dict[str, str]:
        raw = self.load().get("hotkeys", {})
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v).strip() for k, v in raw.items() if str(k).strip() and str(v).strip()}

    def get_hotkey(self, action_key: str) -> str:
        return self.get_hotkeys().get(str(action_key).strip(), "")

    def set_hotkey(self, action_key: str, combo: str) -> bool:
        key = str(action_key).strip()
        if not key:
            return False
        data = self.load()
        raw = data.get("hotkeys", {})
        hotkeys = dict(raw) if isinstance(raw, dict) else {}
        cleaned = str(combo).strip()
        if cleaned:
            hotkeys[key] = cleaned
        else:
            hotkeys.pop(key, None)
        data["hotkeys"] = hotkeys
        return self.save(data)


class ProfilesStore:
    """Manages one-click workflow profiles (power plan, sleep lock, app/folder launches)."""

    def __init__(self, path: Path = DEFAULT_PROFILES_PATH) -> None:
        self._store = _JsonListStore(path)
        self._path = path

    def list_profiles(self) -> list[dict[str, Any]]:
        items = []
        for raw in self._store.load():
            name = str(raw.get("name", "")).strip()
            if not name:
                continue
            targets = raw.get("launch_targets", [])
            clean_targets = [str(t).strip() for t in targets if str(t).strip()] if isinstance(targets, list) else []
            items.append(
                {
                    "name": name,
                    "power_plan": str(raw.get("power_plan", "")).strip(),
                    "prevent_sleep": bool(raw.get("prevent_sleep", False)),
                    "launch_targets": clean_targets,
                }
            )
        return items

    def get_profile(self, name: str) -> dict[str, Any] | None:
        key = name.strip().lower()
        return next((p for p in self.list_profiles() if p["name"].lower() == key), None)

    def save_profile(
        self,
        name: str,
        *,
        power_plan: str = "",
        prevent_sleep: bool = False,
        launch_targets: list[str] | None = None,
        old_name: str = "",
    ) -> dict[str, Any]:
        clean = name.strip()
        if not clean:
            raise ValueError("Profile name cannot be empty.")
        entry = {
            "name": clean,
            "power_plan": power_plan.strip(),
            "prevent_sleep": bool(prevent_sleep),
            "launch_targets": [t.strip() for t in (launch_targets or []) if t.strip()],
        }
        items = self.list_profiles()
        drop_keys = {clean.lower()}
        if old_name.strip():
            drop_keys.add(old_name.strip().lower())
        kept = [p for p in items if p["name"].lower() not in drop_keys]
        kept.append(entry)
        self._store.save(kept)
        return entry

    def delete_profile(self, name: str) -> bool:
        key = name.strip().lower()
        items = self.list_profiles()
        filtered = [p for p in items if p["name"].lower() != key]
        if len(filtered) == len(items):
            return False
        self._store.save(filtered)
        return True
