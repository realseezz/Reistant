"""Lightweight thread-safe local activity logger."""

from datetime import datetime, timezone
import json
from pathlib import Path
import threading
from typing import Any

from core.models import ActionResponse
from core.tools import get_storage_dir

DEFAULT_LOG_PATH = get_storage_dir() / "activity.log"


class ActivityLogger:
    """Appends structured JSONL action records without blocking or crashing."""

    def __init__(self, log_path: Path = DEFAULT_LOG_PATH) -> None:
        self._path = log_path
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def log_response(self, response: ActionResponse, *, note: str = "") -> None:
        record: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "action_id": response.action_id,
            "emotion": response.emotion.value,
            "success": response.success,
            "requires_confirm": response.requires_confirm,
            "title": response.title,
        }
        if note:
            record["note"] = note
        self._append_line(json.dumps(record, ensure_ascii=False))

    def read_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        if limit <= 0 or not self._path.exists():
            return []
        try:
            with self._lock:
                lines = self._path.read_text(encoding="utf-8", errors="replace").splitlines()
            entries: list[dict[str, Any]] = []
            for line in lines[-limit:]:
                if line.strip():
                    entries.append(json.loads(line))
            return entries
        except (OSError, json.JSONDecodeError):
            return []

    def _append_line(self, line: str) -> None:
        try:
            with self._lock:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        except OSError:
            pass
