"""Regression tests for the native Windows dialogs.

The bug these lock down: ``SHBrowseForFolderW`` returns a PIDL (a pointer), but
without an explicit ``restype`` ctypes assumes a 32-bit ``c_long``. On x64 the
shell returns pointers above 4 GiB, so the high half was dropped and the next
use of the PIDL died with an access violation. The user saw it as
"无法打开选择框 / 发生未预期的错误".
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

import pytest

from app import dialogs

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows shell dialogs")


@windows_only
def test_shell_signatures_use_pointer_return_types() -> None:
    dialogs._init_signatures()
    shell32 = ctypes.windll.shell32
    ole32 = ctypes.windll.ole32

    # The bug: SHBrowseForFolderW returns a PIDL; a 32-bit c_long truncates it.
    assert shell32.SHBrowseForFolderW.restype is ctypes.c_void_p
    # These two take/return pointers or BOOLs and must be explicitly declared,
    # otherwise ctypes passes pointers as 32-bit ints.
    assert shell32.SHGetPathFromIDListW.argtypes is not None
    assert shell32.SHGetPathFromIDListW.argtypes[0] is ctypes.c_void_p
    assert shell32.SHGetPathFromIDListW.restype is wintypes.BOOL
    assert ole32.CoTaskMemFree.argtypes == [ctypes.c_void_p]


@windows_only
def test_initial_dir_pidl_roundtrips(tmp_path) -> None:
    dialogs._init_signatures()
    pidl = dialogs._initial_dir_pidl(str(tmp_path))
    assert pidl, "expected a PIDL for an existing directory"
    try:
        buf = ctypes.create_unicode_buffer(32768)
        ok = ctypes.windll.shell32.SHGetPathFromIDListW(ctypes.c_void_p(pidl), buf)
        assert ok
        assert buf.value.lower().rstrip("\\") == str(tmp_path).lower().rstrip("\\")
    finally:
        ctypes.windll.ole32.CoTaskMemFree(ctypes.c_void_p(pidl))


@windows_only
@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        r"C:\definitely-not-here-xyz-123",
        "???",
        r"\\?\invalid",
        "not/a/real/dir",
    ],
)
def test_initial_dir_pidl_degrades_to_none(value: str) -> None:
    """A bad starting directory must fall back to the default, never raise."""
    assert dialogs._initial_dir_pidl(value) is None


def test_pick_dispatches_dir_without_touching_files() -> None:
    """``pick('dir')`` must call pick_folder, not the file dialog."""
    calls: list[tuple] = []

    def fake_folder(*, title: str = "", initial_dir: str = "") -> str:
        calls.append(("folder", title, initial_dir))
        return r"C:\chosen"

    def fake_file(**kwargs) -> list[str]:  # noqa: ANN003
        calls.append(("file", kwargs))
        return []

    original_folder, original_file = dialogs.pick_folder, dialogs.pick_file
    dialogs.pick_folder, dialogs.pick_file = fake_folder, fake_file
    try:
        result = dialogs.pick("dir", title="选择模型根", initial_dir=r"C:\start")
    finally:
        dialogs.pick_folder, dialogs.pick_file = original_folder, original_file

    assert result == [r"C:\chosen"]
    assert calls == [("folder", "选择模型根", r"C:\start")]


def test_pick_returns_empty_when_cancelled() -> None:
    original = dialogs.pick_folder
    dialogs.pick_folder = lambda **kwargs: ""  # noqa: ARG005
    try:
        assert dialogs.pick("dir") == []
    finally:
        dialogs.pick_folder = original


def test_run_on_thread_propagates_failure_as_runtime_error() -> None:
    def boom() -> str:
        raise ValueError("shell exploded")

    with pytest.raises(RuntimeError) as excinfo:
        dialogs._run_on_thread(boom)
    assert "shell exploded" in str(excinfo.value)


def test_run_on_thread_returns_value() -> None:
    assert dialogs._run_on_thread(lambda: 42) == 42
