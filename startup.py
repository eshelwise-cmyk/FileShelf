"""Login item registration, only changed by the user's Settings checkbox."""
from __future__ import annotations

import sys
from pathlib import Path

import system


def available() -> bool:
    if not system.IS_MAC or not getattr(sys, "frozen", False):
        return False
    try:
        from ServiceManagement import SMAppService
        return SMAppService.mainAppService() is not None
    except (ImportError, AttributeError):
        return False


def _service():
    from ServiceManagement import SMAppService
    return SMAppService.mainAppService()


def status() -> tuple[bool, str]:
    if not available():
        return False, "Available in the installed Mac app on macOS 13 or later."
    try:
        value = int(_service().status())
        return (value == 1, {0: "Disabled", 1: "Enabled", 2: "Approval required in System Settings",
                            3: "App not found"}.get(value, "Unavailable"))
    except Exception as exc:
        return False, str(exc)


def set_enabled(enabled: bool) -> None:
    service = _service()
    operation = service.registerAndReturnError_ if enabled else service.unregisterAndReturnError_
    ok, error = operation(None)
    if not ok:
        raise RuntimeError(str(error.localizedDescription()) if error else "Could not change login item.")
