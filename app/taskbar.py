"""Taskbar progress for the main window via ``ITaskbarList3``.

The runner emits progress from its worker thread, so the COM object is created
lazily on that thread (``CoInitialize`` is per-thread). If there is no window
(headless / smoke runs) or the shell rejects the object, every method is a
no-op; progress reporting must never disturb a render.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from ctypes import wintypes

from . import paths, window_util

log = logging.getLogger(__name__)

CLSCTX_INPROC_SERVER = 0x1

TBPF_NOPROGRESS = 0x00000000
TBPF_INDETERMINATE = 0x00000001
TBPF_NORMAL = 0x00000002
TBPF_ERROR = 0x00000004

# {56FDF344-FD6D-11D0-958A-006097C9A090} = TaskbarList
# {EA1AFB91-9E28-4B86-90E9-9E9F8A5EEA84} = ITaskbarList3
_CLSID_TASKBAR_LIST = "56FDF344-FD6D-11D0-958A-006097C9A090"
_IID_TASKBAR_LIST3 = "EA1AFB91-9E28-4B86-90E9-9E9F8A5EEA84"


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> _GUID:
    """Parse a canonical GUID string into the Win32 layout."""
    parts = text.strip("{}").split("-")
    data4 = bytes.fromhex(parts[3] + parts[4])
    value = _GUID()
    value.Data1 = int(parts[0], 16)
    value.Data2 = int(parts[1], 16)
    value.Data3 = int(parts[2], 16)
    for index, byte in enumerate(data4):
        value.Data4[index] = byte
    return value


_CLSID = _guid(_CLSID_TASKBAR_LIST)
_IID = _guid(_IID_TASKBAR_LIST3)


class _TaskbarApi:
    """Thin vtable wrapper: only HrInit / SetProgressState / SetProgressValue."""

    def __init__(self, hwnd: int) -> None:
        ole32 = ctypes.windll.ole32
        ole32.CoInitialize(None)
        obj = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID), None, CLSCTX_INPROC_SERVER, ctypes.byref(_IID), ctypes.byref(obj)
        )
        if int(hr) != 0 or not obj.value:
            raise OSError(f"CoCreateInstance(ITaskbarList3) failed: 0x{int(hr) & 0xFFFFFFFF:X}")
        vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        hresult = ctypes.c_long
        self._obj = obj
        self._hwnd = hwnd
        # IUnknown(0-2), ITaskbarList: HrInit(3) … ITaskbarList3: SetProgressValue(9),
        # SetProgressState(10).
        self._hr_init = ctypes.WINFUNCTYPE(hresult, ctypes.c_void_p)(vtable[3])
        self._set_value = ctypes.WINFUNCTYPE(
            hresult, ctypes.c_void_p, wintypes.HWND, ctypes.c_ulonglong, ctypes.c_ulonglong
        )(vtable[9])
        self._set_state = ctypes.WINFUNCTYPE(hresult, ctypes.c_void_p, wintypes.HWND, ctypes.c_uint)(
            vtable[10]
        )
        if int(self._hr_init(obj)) != 0:
            raise OSError("ITaskbarList3::HrInit failed")

    def state(self, flag: int) -> None:
        self._set_state(self._obj, self._hwnd, flag)

    def value(self, completed: int, total: int) -> None:
        self._set_value(self._obj, self._hwnd, completed, total)


def _create_api(hwnd: int) -> _TaskbarApi:
    return _TaskbarApi(hwnd)


class TaskbarProgress:
    """Own a taskbar API for the lifetime of the process; never raises."""

    def __init__(self, title: str | None = None) -> None:
        self.title = title or paths.APP_TITLE
        self._api: _TaskbarApi | None = None
        self._failed = False

    def _ensure(self) -> _TaskbarApi | None:
        if self._api is not None:
            return self._api
        if self._failed or sys.platform != "win32":
            return None
        hwnd = window_util.find_window(self.title)
        if not hwnd:
            # The window may not exist yet (server starts before the shell).
            return None
        try:
            self._api = _create_api(int(hwnd))
            return self._api
        except Exception:  # pragma: no cover - shell/COM dependent
            log.debug("taskbar progress unavailable", exc_info=True)
            self._failed = True
            return None

    def _state(self, flag: int) -> None:
        api = self._ensure()
        if api is None:
            return
        try:
            api.state(flag)
        except Exception:  # pragma: no cover - defensive
            log.debug("taskbar state failed", exc_info=True)

    def start(self) -> None:
        self._state(TBPF_NORMAL)

    def update(self, pct: float | None) -> None:
        api = self._ensure()
        if api is None:
            return
        try:
            if pct is None:
                api.state(TBPF_INDETERMINATE)
                return
            api.state(TBPF_NORMAL)
            completed = max(0, min(1000, int(round(float(pct) * 10))))
            api.value(completed, 1000)
        except Exception:  # pragma: no cover - defensive
            log.debug("taskbar update failed", exc_info=True)

    def finish(self, *, error: bool = False) -> None:
        api = self._ensure()
        if api is None:
            return
        try:
            if error:
                api.state(TBPF_ERROR)
                timer = threading.Timer(4.0, lambda: self._state(TBPF_NOPROGRESS))
                timer.daemon = True
                timer.start()
            else:
                api.state(TBPF_NOPROGRESS)
        except Exception:  # pragma: no cover - defensive
            log.debug("taskbar finish failed", exc_info=True)
