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


def format_rei_response(
    action_id: str,
    emotion: Emotion | str,
    title: str,
    detail: str,
    *,
    requires_confirm: bool = False,
    success: bool = True,
) -> ActionResponse:
    """Format an ActionResponse using Adachi Rei's mechanical, helpful tone."""
    resolved_emotion = emotion if isinstance(emotion, Emotion) else Emotion(emotion)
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
