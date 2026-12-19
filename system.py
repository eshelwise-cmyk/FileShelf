"""The few things Windows and macOS do differently."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
BIN_NAME = "Trash" if IS_MAC else "Recycle Bin"


def open_path(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def reveal(path: Path) -> None:
    subprocess.Popen(["open", "-R", str(path)] if IS_MAC else ["explorer", "/select,", str(path)])


@lru_cache(maxsize=1)
def _mac_reduces_motion() -> bool:
    out = subprocess.run(
        ["defaults", "read", "com.apple.universalaccess", "reduceMotion"],
        capture_output=True,
        text=True,
    )
    return out.stdout.strip() == "1"


def animations_enabled() -> bool:
    """Follow the system's own "animation effects" / "reduce motion" switch."""
    if IS_MAC:
        return not _mac_reduces_motion()
    if not IS_WIN:
        return True
    enabled = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
    return bool(enabled.value)


def isolate_child_programs() -> None:
    """Stop the packaged app's private libraries leaking into the converters it starts."""
    if IS_WIN and getattr(sys, "frozen", False):
        ctypes.windll.kernel32.SetDllDirectoryW(None)


def _registry_path() -> list[str]:
    """Windows' current PATH settings. A running app doesn't see what an installer just added."""
    import winreg

    found = []
    for root, key in (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    ):
        try:
            with winreg.OpenKey(root, key) as k:
                found.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            continue
    return found


def tool_path() -> str:
    """PATH for the converters. Mac apps start with a bare one that lacks Homebrew."""
    path = os.environ.get("PATH", "")
    if IS_WIN:
        path = os.pathsep.join([path, *_registry_path()])
    if IS_MAC:
        path = os.pathsep.join(["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", path])
    return path
