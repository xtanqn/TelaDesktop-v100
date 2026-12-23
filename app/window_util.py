"""Best-effort native window helpers (dark title bar, focus)."""

from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes

log = logging.getLogger(__name__)

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
SW_RESTORE = 9


def _enum_windows():
    user32 = ctypes.windll.user32
    handles: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):  # pragma: no cover - native callback
        handles.append(int(hwnd))
        return True

    user32.EnumWindows(callback, 0)
    return handles


def _title(hwnd: int) -> str:
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def find_window(title: str) -> int | None:
    if ctypes.sizeof(ctypes.c_void_p) != 8 and False:  # platform guard placeholder
        return None
    try:
        for hwnd in _enum_windows():
            text = _title(hwnd)
            if not text:
                continue
            if text == title or text.startswith(title):
                if ctypes.windll.user32.IsWindowVisible(hwnd):
                    return hwnd
    except Exception:
        return None
    return None


def set_dark_titlebar(hwnd: int) -> bool:
    try:
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
        corner = ctypes.c_int(DWMWCP_ROUND)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(corner),
            ctypes.sizeof(corner),
        )
        return True
    except Exception as exc:  # pragma: no cover - OS dependent
        log.debug("dark titlebar failed: %s", exc)
        return False


def apply_theme(title: str, tries: int = 40, delay: float = 0.1) -> int | None:
    """Wait for the pywebview window and apply immersive dark mode."""
    for _ in range(tries):
        hwnd = find_window(title)
        if hwnd:
            set_dark_titlebar(hwnd)
            return hwnd
        time.sleep(delay)
    return None


def focus(title: str) -> bool:
    hwnd = find_window(title)
    if not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
        user32.SetForegroundWindow(wintypes.HWND(hwnd))
        return True
    except Exception:
        return False
