"""Adachi Rei character identity, legal attribution, and response formatting."""

from core.models import ActionResponse, Emotion, make_response

APP_NAME = "Reistant"
APP_VERSION = "0.1.2.4-alpha"

LEGAL_NOTICE_SHORT = (
    "Unofficial, non-commercial fan/utility project. "
    "Adachi Rei character rights belong to Missile (みさいる)."
)

LEGAL_NOTICE_FULL = (
    "This application is not an official Adachi Rei product; it is an individual, "
    "non-commercial development and desktop utility project.\n"
    "All rights to the Adachi Rei (足立レイ) character belong to her creator, Missile (みさいる).\n"
    "No copyrighted official artwork or voicebank assets are bundled in this application."
)

_EMOTION_PREFIXES: dict[Emotion, str] = {
    Emotion.IDLE: "[IDLE]",
    Emotion.HAPPY: "[DONE]",
    Emotion.WORKING: "[WORKING]",
    Emotion.WARNING: "[WARNING]",
}


def resolve_emotion(
    emotion: Emotion | str | None = None,
    *,
    success: bool = True,
    requires_confirm: bool = False,
    warning: bool = False,
) -> Emotion:
    """Centralized emotion policy: WARNING on confirm/error, HAPPY on success, IDLE on minor validation."""
    if emotion is not None:
        return emotion if isinstance(emotion, Emotion) else Emotion(emotion)
    if requires_confirm or warning:
        return Emotion.WARNING
    return Emotion.HAPPY if success else Emotion.IDLE


def format_rei_response(
    action_id: str,
    emotion: Emotion | str | None,
    title: str,
    detail: str,
    *,
    requires_confirm: bool = False,
    success: bool = True,
    warning: bool = False,
) -> ActionResponse:
    """Format an ActionResponse using Adachi Rei's mechanical, helpful tone."""
    resolved_emotion = resolve_emotion(
        emotion,
        success=success,
        requires_confirm=requires_confirm,
        warning=warning,
    )
    prefix = _EMOTION_PREFIXES[resolved_emotion]
    clean_detail = detail.strip()
    body = f"{prefix} {clean_detail}" if clean_detail else prefix
    return make_response(
        action_id=action_id,
        emotion=resolved_emotion,
        title=title.strip(),
        body=body,
        requires_confirm=requires_confirm,
        success=success,
    )


def rei_response(
    action_id: str,
    title: str,
    detail: str,
    *,
    success: bool = True,
    requires_confirm: bool = False,
    warning: bool = False,
    emotion: Emotion | str | None = None,
) -> ActionResponse:
    """Build a standardized ActionResponse using the central emotion policy."""
    return format_rei_response(
        action_id,
        emotion,
        title,
        detail,
        requires_confirm=requires_confirm,
        success=success,
        warning=warning,
    )


def format_confirm_prompt(action_id: str, title: str, impact_summary: str) -> ActionResponse:
    """Build a standardized confirmation prompt response in Rei's persona."""
    body = (
        f"[CONFIRMATION REQUIRED] {impact_summary.strip()} "
        "Do you authorize me to execute this operation?"
    )
    return make_response(
        action_id=action_id,
        emotion=Emotion.WARNING,
        title=title.strip(),
        body=body,
        requires_confirm=True,
        success=False,
    )
