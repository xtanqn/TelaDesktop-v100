"""Move files and directories to the Windows Recycle Bin.

The desktop build has no console, so the obvious ``os.remove`` / ``shutil.rmtree``
would destroy user models and cache without any way back. ``SHFileOperationW``
with ``FOF_ALLOWUNDO`` gives the user the same recovery path Explorer does.

The classic pitfall is the ``pFrom`` field: it is a **double-NUL terminated**
wide string. Passing a plain ``c_wchar_p`` (which only carries one terminator)
makes the shell parse an empty list, return success and delete nothing, so the
path buffer is built explicitly and the raw call is kept in ``_shell_delete``
for tests to monkeypatch.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger(__name__)

FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400

_FLAGS = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI


class RecycleError(Exception):
    def __init__(
        self, message: str, code: str = "RECYCLE_FAILED", detail: str = ""
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def __str__(self) -> str:
        return self.message


class _SHFILEOPSTRUCTW(ctypes.Structure):
    # Mirrors SHFILEOPSTRUCTW: BOOL fields are 4-byte ints, FILEOP_FLAGS is a
    # WORD, and the pointers use natural x64 alignment (sizeof == 56).
    _fields_ = (
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    )


def _shell_delete(target: Path) -> int:
    """Raw shell call; returns SHFileOperationW's result code.

    Kept separate so tests can replace it without touching the real Recycle Bin.
    Raises ``RecycleError`` before calling the shell when the path is missing,
    because ``FOF_NOERRORUI`` turns that case into a silent success.
    """
    if sys.platform != "win32":
        raise RecycleError("仅支持 Windows")
    if not target.exists() and not target.is_symlink():
        raise RecycleError("要移入回收站的路径不存在", detail=str(target))

    # Double-NUL terminated: the trailing "\0" plus create_unicode_buffer's own
    # terminator produces the two consecutive NULs SHFileOperationW expects.
    text = os.path.abspath(str(target))
    from_buffer = ctypes.create_unicode_buffer(text + "\0")

    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(from_buffer, ctypes.c_wchar_p)
    op.pTo = None
    op.fFlags = _FLAGS
    op.fAnyOperationsAborted = 0
    op.hNameMappings = None
    op.lpszProgressTitle = None

    shell32 = ctypes.windll.shell32
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(_SHFILEOPSTRUCTW)]
    shell32.SHFileOperationW.restype = ctypes.c_int
    result = shell32.SHFileOperationW(ctypes.byref(op))
    if not result and op.fAnyOperationsAborted:
        # Status code 0 with the aborted flag set is still a failure: nothing
        # was moved, and reporting success would make callers drop the file
        # from their model list while it is still on disk.
        raise RecycleError("回收站操作被取消", detail=text)
    return int(result)


def move_to_recycle_bin(path: Path) -> None:
    result = _shell_delete(Path(path))
    if result:
        raise RecycleError("无法移入回收站", detail=str(result))
    log.info("moved to recycle bin: %s", path)
