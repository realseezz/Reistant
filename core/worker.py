"""Background worker running action handlers off the Qt UI thread."""

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal

from core.identity import rei_response
from core.models import ActionResponse


class WorkerSignals(QObject):
    """Signals emitted by ActionWorker upon completion."""

    finished = Signal(object)


class ActionWorker(QRunnable):
    """Executes a callable in QThreadPool and returns an ActionResponse."""

    def __init__(
        self,
        action_id: str,
        title: str,
        fn: Callable[[dict[str, Any] | None], ActionResponse],
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__()
        self._action_id = action_id
        self._title = title
        self._fn = fn
        self._payload = payload
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            result = self._fn(self._payload)
        except PermissionError as exc:
            result = rei_response(
                self._action_id,
                self._title,
                f"Administrator privileges required or access denied: {exc}",
                success=False,
                warning=True,
            )
        except Exception as exc:
            result = rei_response(
                self._action_id,
                self._title,
                f"An unexpected execution error occurred: {exc}",
                success=False,
                warning=True,
            )
        try:
            self.signals.finished.emit(result)
        except RuntimeError:
            pass
