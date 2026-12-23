"""Native Windows file/folder dialogs (ctypes, no extra dependency).

The dialogs are created on a dedicated thread with COM initialised, which is
safe regardless of which HTTP worker thread asks for them.

Every shell function used here has an explicit ``argtypes``/``restype``. That is
not cosmetic: ``SHBrowseForFolderW`` returns a PIDL, a *pointer*, and ctypes'
default ``restype`` is a 32-bit ``c_long``. On x64 the shell hands back pointers
above 4 GiB, so the default declaration silently truncates the high half and the
next use of that PIDL dies with an access violation — which surfaced to the user
as "无法打开选择框 / 发生未预期的错误".
"""

from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Any


class _OpenFileNameW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", wintypes.DWORD),
        ("hwndOwner", wintypes.HWND),
        ("hInstance", wintypes.HINSTANCE),
        ("lpstrFilter", wintypes.LPCWSTR),
        ("lpstrCustomFilter", wintypes.LPWSTR),
        ("nMaxCustFilter", wintypes.DWORD),
        ("nFilterIndex", wintypes.DWORD),
        ("lpstrFile", wintypes.LPWSTR),
        ("nMaxFile", wintypes.DWORD),
        ("lpstrFileTitle", wintypes.LPWSTR),
        ("nMaxFileTitle", wintypes.DWORD),
        ("lpstrInitialDir", wintypes.LPCWSTR),
        ("lpstrTitle", wintypes.LPCWSTR),
        ("Flags", wintypes.DWORD),
        ("nFileOffset", wintypes.WORD),
        ("nFileExtension", wintypes.WORD),
        ("lpstrDefExt", wintypes.LPCWSTR),
        ("lCustData", wintypes.LPARAM),
        ("lpfnHook", ctypes.c_void_p),
        ("lpTemplateName", wintypes.LPCWSTR),
        ("pvReserved", ctypes.c_void_p),
        ("dwReserved", wintypes.DWORD),
        ("FlagsEx", wintypes.DWORD),
    ]


OFN_OVERWRITEPROMPT = 0x00000002
OFN_HIDEREADONLY = 0x00000004
OFN_PATHMUSTEXIST = 0x00000800
OFN_FILEMUSTEXIST = 0x00001000
OFN_ALLOWMULTISELECT = 0x00000200
OFN_EXPLORER = 0x00080000
OFN_NOCHANGEDIR = 0x00000008

BIF_RETURNONLYFSDIRS = 0x00000001
BIF_NEWDIALOGSTYLE = 0x00000040
BIF_EDITBOX = 0x00000010
BIF_USENEWUI = BIF_NEWDIALOGSTYLE | BIF_EDITBOX

MAX_PATH = 32768


class _BrowseInfoW(ctypes.Structure):
    _fields_ = [
        ("hwndOwner", wintypes.HWND),
        ("pidlRoot", ctypes.c_void_p),
        ("pszDisplayName", wintypes.LPWSTR),
        ("lpszTitle", wintypes.LPCWSTR),
        ("ulFlags", wintypes.UINT),
        ("lpfn", ctypes.c_void_p),
        ("lParam", wintypes.LPARAM),
        ("iImage", ctypes.c_int),
    ]


_filter_cache: dict[str, str] = {}

# Explicit signatures. Without these, ctypes assumes ``int`` return values, which
# truncates the 64-bit PIDLs the shell returns on x64.
_SIGNATURES_SET = False


def _init_signatures() -> None:
    global _SIGNATURES_SET
    if _SIGNATURES_SET or os.name != "nt":
        return
    comdlg32 = ctypes.windll.comdlg32
    shell32 = ctypes.windll.shell32
    ole32 = ctypes.windll.ole32

    comdlg32.GetOpenFileNameW.argtypes = [ctypes.POINTER(_OpenFileNameW)]
    comdlg32.GetOpenFileNameW.restype = wintypes.BOOL

    # Returns a PIDL (pointer!), not an int.
    shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(_BrowseInfoW)]
    shell32.SHBrowseForFolderW.restype = ctypes.c_void_p

    shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR]
    shell32.SHGetPathFromIDListW.restype = wintypes.BOOL

    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None

    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None

    _SIGNATURES_SET = True


def _build_filter(filters: list[dict[str, str]] | None) -> tuple[str, int]:
    if not filters:
        return "所有文件 (*.*)\x00*.*\x00\x00", 1
    chunks: list[str] = []
    index = 1
    for i, item in enumerate(filters, 1):
        label = str(item.get("label") or item.get("name") or "文件")
        pattern = str(item.get("pattern") or item.get("extensions") or "*.*")
        patterns = [p.strip() for p in pattern.replace(",", ";").split(";") if p.strip()]
        if not patterns:
            patterns = ["*.*"]
        chunks.append(f"{label} ({';'.join(patterns)})\x00{';'.join(patterns)}\x00")
        if i == 1:
            index = 1
    chunks.append("所有文件 (*.*)\x00*.*\x00")
    text = "".join(chunks) + "\x00"
    return text, index


def _run_on_thread(func):
    result: dict[str, Any] = {}

    def runner() -> None:
        initialized = False
        try:
            if os.name == "nt":
                _init_signatures()
                # S_OK / S_FALSE both mean "this thread can use COM now".
                # RPC_E_CHANGED_MODE means someone already set a different
                # apartment: still usable, but *we* must not uninitialise it.
                hr = ctypes.windll.ole32.CoInitializeEx(None, 0x2)  # STA
                initialized = hr in (0, 1)
            result["value"] = func()
        except Exception as exc:  # pragma: no cover - dialog failures
            result["error"] = str(exc)
            result["traceback"] = __import__("traceback").format_exc()
        finally:
            if initialized:
                try:
                    ctypes.windll.ole32.CoUninitialize()
                except Exception:
                    pass

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()
    if "error" in result:
        raise RuntimeError(result["error"])
    return result.get("value")


def pick_file(
    *,
    title: str = "选择文件",
    initial_dir: str = "",
    filters: list[dict[str, str]] | None = None,
    save: bool = False,
    default_name: str = "",
) -> list[str]:
    def work() -> list[str]:
        _init_signatures()
        filter_text, filter_index = _build_filter(filters)
        buffer = ctypes.create_unicode_buffer(MAX_PATH)
        if default_name:
            buffer.value = default_name
        struct = _OpenFileNameW()
        struct.lStructSize = ctypes.sizeof(_OpenFileNameW)
        struct.hwndOwner = None
        struct.lpstrFilter = filter_text
        struct.nFilterIndex = filter_index
        struct.lpstrFile = ctypes.cast(buffer, wintypes.LPWSTR)
        struct.nMaxFile = MAX_PATH
        struct.lpstrInitialDir = initial_dir or None
        struct.lpstrTitle = title
        flags = OFN_EXPLORER | OFN_NOCHANGEDIR | OFN_HIDEREADONLY
        if save:
            flags |= OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST
        else:
            flags |= OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_ALLOWMULTISELECT
        struct.Flags = flags

        ok = ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(struct))
        if not ok:
            return []
        raw = buffer[:]
        # Multi-select returns "dir\0file1\0file2\0\0"; single select is a path.
        parts = [p for p in raw.split("\x00") if p]
        if len(parts) <= 1:
            return [parts[0]] if parts else []
        base = Path(parts[0])
        return [str(base / name) for name in parts[1:]]

    return _run_on_thread(work)


def pick_folder(*, title: str = "选择文件夹", initial_dir: str = "") -> str:
    def work() -> str:
        _init_signatures()
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        display = ctypes.create_unicode_buffer(MAX_PATH)
        info = _BrowseInfoW()
        info.hwndOwner = None
        info.pidlRoot = _initial_dir_pidl(initial_dir)
        info.pszDisplayName = ctypes.cast(display, wintypes.LPWSTR)
        info.lpszTitle = title
        info.ulFlags = BIF_RETURNONLYFSDIRS | BIF_USENEWUI
        try:
            pidl = shell32.SHBrowseForFolderW(ctypes.byref(info))
            if not pidl:
                return ""
            try:
                path_buf = ctypes.create_unicode_buffer(MAX_PATH)
                if not shell32.SHGetPathFromIDListW(pidl, path_buf):
                    return ""
                return path_buf.value
            finally:
                ole32.CoTaskMemFree(pidl)
        finally:
            if info.pidlRoot:
                ole32.CoTaskMemFree(info.pidlRoot)

    return _run_on_thread(work)


def _initial_dir_pidl(path: str) -> int | None:
    """Turn a starting directory into a PIDL for ``BROWSEINFO.pidlRoot``.

    Returns ``None`` when the path is empty or cannot be resolved, so the dialog
    simply falls back to its default location instead of failing.
    """
    text = str(path or "").strip()
    if not text:
        return None
    try:
        target = Path(text).expanduser()
    except (OSError, ValueError, RuntimeError):
        return None
    if not target.is_dir():
        return None

    shell32 = ctypes.windll.shell32
    shell32.SHParseDisplayName.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    shell32.SHParseDisplayName.restype = ctypes.c_long
    pidl = ctypes.c_void_p()
    attrs = wintypes.DWORD(0)
    try:
        hr = shell32.SHParseDisplayName(str(target), None, ctypes.byref(pidl), 0, ctypes.byref(attrs))
    except (OSError, ValueError):
        return None
    if hr != 0 or not pidl.value:
        return None
    return pidl.value


def pick(kind: str, *, title: str = "", initial_dir: str = "", filters=None, default_name: str = "") -> list[str]:
    kind = (kind or "file").lower()
    if kind == "dir":
        value = pick_folder(title=title or "选择文件夹", initial_dir=initial_dir)
        return [value] if value else []
    if kind == "save":
        return pick_file(
            title=title or "保存文件",
            initial_dir=initial_dir,
            filters=filters,
            save=True,
            default_name=default_name,
        )
    return pick_file(
        title=title or "选择文件",
        initial_dir=initial_dir,
        filters=filters,
        save=False,
    )
