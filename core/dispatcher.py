"""Central event-driven action dispatcher with confirmation and hook support."""

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThreadPool, Signal

from core.identity import format_confirm_prompt, format_rei_response
from core.logger import ActivityLogger
from core.models import ActionResponse, ActionSpec, Emotion
from core.worker import ActionWorker

ActionHandler = Callable[[dict[str, Any] | None], ActionResponse]
ResponseHook = Callable[[ActionResponse], None]


class ActionDispatcher(QObject):
    """Routes UI action_id triggers to background workers and emits responses."""

    working_started = Signal(str)
    confirm_requested = Signal(object)
    response_ready = Signal(object)
    busy_rejected = Signal(object)

    def __init__(
        self,
        logger: ActivityLogger | None = None,
        thread_pool: QThreadPool | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._logger = logger or ActivityLogger()
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._registry: dict[str, tuple[ActionSpec, ActionHandler]] = {}
        self._hooks: list[ResponseHook] = []
        self._active_workers: set[ActionWorker] = set()
        self._pending_payloads: dict[str, dict[str, Any] | None] = {}

    def register_action(self, spec: ActionSpec, handler: ActionHandler) -> None:
        """Register an action specification and its execution handler."""
        self._registry[spec.action_id] = (spec, handler)

    def register_hook(self, hook: ResponseHook) -> None:
        """Attach an observer hook (e.g. Easter eggs or Phase 2 extensions)."""
        self._hooks.append(hook)

    def list_specs(self) -> list[ActionSpec]:
        """Return all registered action specifications."""
        return [spec for spec, _ in self._registry.values()]

    def is_busy(self) -> bool:
        """Return True while a background worker is currently executing."""
        return bool(self._active_workers)

    def _reject_if_busy(self, action_id: str) -> bool:
        if not self.is_busy():
            return False
        busy_resp = format_rei_response(
            action_id,
            Emotion.WARNING,
            "Operation In Progress",
            "Another operation is currently executing. Wait for completion before starting a new one.",
            success=False,
        )
        self.busy_rejected.emit(busy_resp)
        return True

    def run_local(self, action_id: str, fn: Callable[[], ActionResponse]) -> bool:
        """Execute a synchronous GUI-thread operation through the central busy gate."""
        if self._reject_if_busy(action_id):
            return False
        try:
            resp = fn()
        except Exception as exc:
            resp = format_rei_response(
                action_id,
                Emotion.WARNING,
                action_id,
                f"Operation failed: {exc}",
                success=False,
            )
        self._finalize_response(resp)
        return True

    def trigger(
        self,
        action_id: str,
        *,
        confirmed: bool = False,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Trigger an action asynchronously, enforcing single-active-task and confirmation."""
        if self._reject_if_busy(action_id):
            return
        entry = self._registry.get(action_id)
        if entry is None:
            resp = format_rei_response(
                action_id,
                Emotion.WARNING,
                "Unknown Command",
                f"No action is registered under ID '{action_id}'.",
                success=False,
            )
            self._finalize_response(resp)
            return

        spec, handler = entry
        if spec.requires_confirm and not confirmed:
            self._pending_payloads[action_id] = payload
            body_text = (
                spec.confirm_body_fn(payload)
                if spec.confirm_body_fn is not None
                else (spec.confirm_body or f"{spec.label} will modify system or app state.")
            )
            prompt = format_confirm_prompt(
                spec.action_id,
                spec.confirm_title or spec.label,
                body_text,
            )
            self._logger.log_response(prompt, note="confirm_prompt")
            self.confirm_requested.emit(prompt)
            return

        effective_payload = payload if payload is not None else self._pending_payloads.pop(action_id, None)
        self.working_started.emit(action_id)
        worker = ActionWorker(action_id, spec.label, handler, effective_payload)
        self._active_workers.add(worker)
        worker.signals.finished.connect(
            lambda resp, w=worker: self._on_worker_finished(w, resp)
        )
        self._pool.start(worker)

    def _on_worker_finished(self, worker: ActionWorker, response: ActionResponse) -> None:
        self._active_workers.discard(worker)
        self._finalize_response(response)

    def _finalize_response(self, response: ActionResponse) -> None:
        self._logger.log_response(response)
        for hook in self._hooks:
            try:
                hook(response)
            except Exception:
                pass
        self.response_ready.emit(response)
