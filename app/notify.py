"""Windows notifications for finished renders.

WinRT toasts need either package identity or a registered AppUserModelID; an
unpackaged PyInstaller build gets ``0x80073D54`` from ``CreateToastNotifier``
(verified locally), so this module uses the older ``Shell_NotifyIcon`` balloon
instead. Windows 10/11 surfaces balloons as system notifications, and the tray
icon is registered for a few seconds and then removed again.

Every failure is swallowed: a missing notification must never affect the job.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from ctypes import wintypes
from pathlib import Path

from . import paths, window_util

log = logging.getLogger(__name__)

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

NIIF_INFO = 0x00000001
NIIF_WARNING = 0x00000002
NIIF_ERROR = 0x00000003

IDI_APPLICATION = 32512
_ICON_ID = 0x7E1A
_ICON_TTL_S = 12.0


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NotifyIconData(ctypes.Structure):
    """NOTIFYICONDATAW as laid out by the Windows SDK (x64)."""

    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("hWnd", wintypes.HWND),
        ("uID", ctypes.c_uint),
        ("uFlags", ctypes.c_uint),
        ("uCallbackMessage", ctypes.c_uint),
        ("hIcon", wintypes.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", ctypes.c_uint),
        ("dwStateMask", ctypes.c_uint),
        ("szInfo", ctypes.c_wchar * 256),
        ("uTimeoutOrVersion", ctypes.c_uint),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", ctypes.c_uint),
        ("guidItem", _GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


def _window_handle() -> int | None:
    """The main WebView window, or None in headless / pre-window runs."""
    try:
        return window_util.find_window(paths.APP_TITLE)
    except Exception:  # pragma: no cover - native enumeration is defensive
        return None


def _is_foreground(hwnd: int) -> bool:
    try:
        return int(ctypes.windll.user32.GetForegroundWindow()) == int(hwnd)
    except Exception:  # pragma: no cover - OS dependent
        return False


def _shell_add(data: _NotifyIconData) -> bool:
    return bool(ctypes.windll.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data)))


def _shell_modify(data: _NotifyIconData) -> bool:
    return bool(ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data)))


def _shell_remove(data: _NotifyIconData) -> None:
    try:
        ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))
    except Exception:  # pragma: no cover - best effort cleanup
        pass


def _remove_later(data: _NotifyIconData, delay: float = _ICON_TTL_S) -> None:
    """Drop the temporary tray icon after the balloon has had time to show."""
    timer = threading.Timer(delay, lambda: _shell_remove(data))
    timer.daemon = True
    timer.start()


def _make_data(hwnd: int, title: str, body: str, *, error: bool) -> _NotifyIconData:
    data = _NotifyIconData()
    data.cbSize = ctypes.sizeof(_NotifyIconData)
    data.hWnd = hwnd
    data.uID = _ICON_ID
    data.hIcon = ctypes.windll.user32.LoadIconW(0, IDI_APPLICATION)
    data.szTip = "Tela Desktop"
    data.szInfoTitle = (title or "Tela Desktop")[:63]
    data.szInfo = (body or "")[:255]
    data.dwInfoFlags = NIIF_ERROR if error else NIIF_INFO
    return data


def notify(title: str, body: str, *, error: bool = False) -> bool:
    """Show a system notification; returns whether the shell accepted it.

    A focused window means the in-app toast already told the user, so the
    system notification is suppressed instead of duplicated.
    """
    if sys.platform != "win32":
        return False
    hwnd = _window_handle()
    if not hwnd:
        return False
    if _is_foreground(hwnd):
        return False
    try:
        data = _make_data(hwnd, title, body, error=error)
        data.uFlags = NIF_ICON | NIF_TIP
        if not _shell_add(data):
            return False
        data.uFlags = NIF_INFO
        if not _shell_modify(data):
            _shell_remove(data)
            return False
        _remove_later(data)
        return True
    except Exception:  # pragma: no cover - native failures are non-fatal
        log.debug("system notification failed", exc_info=True)
        return False


def job_message(status: str, title: str, duration_s: float | None, error_message: str = "") -> tuple[str, str, bool]:
    """Map a terminal job state to (title, body, is_error)."""
    name = (title or "渲染任务").strip() or "渲染任务"
    duration = ""
    if duration_s is not None and duration_s > 0:
        seconds = int(round(duration_s))
        duration = f" · 用时 {seconds} 秒" if seconds < 60 else f" · 用时 {seconds // 60} 分 {seconds % 60} 秒"
    if status == "succeeded":
        return "渲染完成", f"{name}{duration}", False
    if status == "cancelled":
        return "渲染已取消", name, False
    return "渲染失败", f"{name} · {error_message or '引擎退出异常'}", True
