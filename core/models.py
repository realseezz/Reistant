"""Standardized contracts for actions, emotions, and UI responses."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any


class Emotion(StrEnum):
    """Supported Adachi Rei expression states."""

    IDLE = "idle"
    HAPPY = "happy"
    WORKING = "working"
    WARNING = "warning"


@dataclass(slots=True, frozen=True)
class ActionResponse:
    """Standardized response contract returned by all backend/core actions."""

    action_id: str
    emotion: Emotion
    title: str
    body: str
    requires_confirm: bool
    success: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize response to a plain dictionary matching the UI contract."""
        data = asdict(self)
        data["emotion"] = self.emotion.value
        return data


@dataclass(slots=True, frozen=True)
class ActionSpec:
    """Metadata describing a registered assistant action."""

    action_id: str
    label: str
    category: str
    requires_confirm: bool = False
    confirm_title: str = ""
    confirm_body: str = ""
    confirm_body_fn: Callable[[dict[str, Any] | None], str] | None = None


def make_response(
    action_id: str,
    emotion: Emotion | str,
    title: str,
    body: str,
    *,
    requires_confirm: bool = False,
    success: bool = True,
) -> ActionResponse:
    """Build a validated ActionResponse instance."""
    resolved_emotion = emotion if isinstance(emotion, Emotion) else Emotion(emotion)
    return ActionResponse(
        action_id=action_id,
        emotion=resolved_emotion,
        title=title,
        body=body,
        requires_confirm=requires_confirm,
        success=success,
    )
