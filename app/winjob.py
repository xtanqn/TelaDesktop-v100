"""Windows Job Object wrapper shared by the renderer and llama-server.

A Job Object makes cancellation kill the whole child tree (tela and its helper
processes, or llama-server and its workers) rather than only the parent.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Any


class JobObject:
    """Thin wrapper over a Windows Job Object; a no-op elsewhere."""

    def __init__(self) -> None:
        self._handle: Any = None
        if sys.platform != "win32":
            return
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.CreateJobObjectW(None, None)
            if handle:
                self._handle = handle
                self._kernel32 = kernel32
        except Exception:  # pragma: no cover - defensive
            self._handle = None

    @property
    def available(self) -> bool:
        return self._handle is not None

    def assign(self, pid: int) -> bool:
        if not self._handle:
            return False
        try:
            # PROCESS_SET_QUOTA | PROCESS_TERMINATE
            process = self._kernel32.OpenProcess(0x0100 | 0x0001, False, int(pid))
            if not process:
                return False
            try:
                return bool(self._kernel32.AssignProcessToJobObject(self._handle, process))
            finally:
                self._kernel32.CloseHandle(process)
        except Exception:  # pragma: no cover - defensive
            return False

    def terminate(self) -> bool:
        if not self._handle:
            return False
        try:
            return bool(self._kernel32.TerminateJobObject(self._handle, 1))
        except Exception:  # pragma: no cover - defensive
            return False

    def close(self) -> None:
        if not self._handle:
            return
        try:
            self._kernel32.CloseHandle(self._handle)
        except Exception:  # pragma: no cover - defensive
            pass
        finally:
            self._handle = None
