"""Keep Windows awake while a render is running.

``SetThreadExecutionState`` is *thread scoped*: the flag applies to the thread
that called it and is cleared when that thread exits. The only caller is the
JobRunner worker thread, which acquires before reading the child process and
releases in the same worker's cleanup path, so the two calls always share a
thread. On non-Windows platforms every operation is a no-op.
"""

from __future__ import annotations

import ctypes
import logging
import sys

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

# Only system sleep is blocked. Keeping the display on as well would be a much
# louder side effect (the monitor never blanks) for no rendering benefit.
_AWAKE_FLAGS = ES_CONTINUOUS | ES_SYSTEM_REQUIRED


def _apply(flags: int) -> bool:
    """Call the Win32 API; returns False on non-Windows or on failure."""
    if sys.platform != "win32":
        return False
    try:
        # The API returns the previous execution state, or 0 on failure.
        result = ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))
        return bool(result)
    except Exception:  # pragma: no cover - defensive, API always exists on Windows
        log.warning("SetThreadExecutionState(0x%X) failed", flags, exc_info=True)
        return False


class SleepGuard:
    """Re-entrant-safe guard around one render.

    ``enabled`` is read when the job starts, so flipping the setting affects the
    next job rather than an already running one.
    """

    def __init__(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self.active = False

    def acquire(self) -> bool:
        if not self.enabled or self.active:
            return self.active
        self.active = _apply(_AWAKE_FLAGS)
        if not self.active:
            log.info("could not request system-awake state; continuing without it")
        return self.active

    def release(self) -> None:
        if not self.active:
            return
        _apply(ES_CONTINUOUS)
        self.active = False

    def __enter__(self) -> "SleepGuard":
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()
