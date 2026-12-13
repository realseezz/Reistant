"""OS-specific backend implementations isolated from core logic."""

import sys

from platform_layer.base import SystemBackend


def get_backend() -> SystemBackend:
    """Return the SystemBackend implementation for the current OS."""
    if sys.platform == "win32":
        from platform_layer.windows import WindowsBackend

        return WindowsBackend()
    raise NotImplementedError(f"Unsupported platform: {sys.platform}")
