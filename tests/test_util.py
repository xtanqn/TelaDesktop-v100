from __future__ import annotations

import json
import threading
import zipfile
from pathlib import Path

import pytest

from app.util import (
    ZipSafetyError,
    atomic_write_json,
    engine_payload_root,
    find_engine_exe,
    safe_extract_zip,
    version_key,
)


def test_atomic_write_json_creates_parents(tmp_path: Path) -> None:
    target = tmp_path / "deep" / "nested" / "data.json"
    atomic_write_json(target, {"a": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}


def test_atomic_write_json_survives_concurrent_writers(tmp_path: Path) -> None:
    """Regression: a fixed ``<name>.tmp`` made concurrent writers race.

    Two writers sharing one temp file meant one ``os.replace`` consumed the temp
    file the other was renaming, raising FileNotFoundError inside the job runner
    when the worker thread and an HTTP thread updated the same snapshot.
    """
    target = tmp_path / "job.json"
    target.write_text("{}", encoding="utf-8")
    errors: list[BaseException] = []

    def writer(tag: int) -> None:
        try:
            for index in range(60):
                atomic_write_json(target, {"tag": tag, "index": index})
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(tag,)) for tag in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == [], errors
    data = json.loads(target.read_text(encoding="utf-8"))
    assert set(data) == {"tag", "index"}
    # No stray temp files left behind.
    assert list(tmp_path.glob("*.tmp")) == []


def test_find_engine_exe_layouts(tmp_path: Path) -> None:
    root_exe = tmp_path / "flat"
    root_exe.mkdir()
    (root_exe / "tela.exe").write_text("1.0.0")
    assert find_engine_exe(root_exe) == root_exe / "tela.exe"

    bin_exe = tmp_path / "binlayout"
    (bin_exe / "bin").mkdir(parents=True)
    (bin_exe / "bin" / "tela.exe").write_text("1.0.0")
    assert find_engine_exe(bin_exe) == bin_exe / "bin" / "tela.exe"

    nested = tmp_path / "nested"
    (nested / "tela-windows-x86_64").mkdir(parents=True)
    (nested / "tela-windows-x86_64" / "tela.exe").write_text("1.0.0")
    assert find_engine_exe(nested) == nested / "tela-windows-x86_64" / "tela.exe"

    assert find_engine_exe(tmp_path / "missing") is None


def test_engine_payload_root() -> None:
    assert engine_payload_root(Path("C:/x/tela.exe")) == Path("C:/x")
    assert engine_payload_root(Path("C:/x/bin/tela.exe")) == Path("C:/x")


def test_version_key_sorts_numerically() -> None:
    assert version_key("0.4.34") > version_key("0.4.9")
    assert version_key("v1.2.3") == (1, 2, 3)
    assert sorted(["0.4.9", "0.10.0", "0.4.34"], key=version_key) == [
        "0.4.9",
        "0.4.34",
        "0.10.0",
    ]


def test_safe_extract_rejects_traversal(tmp_path: Path) -> None:
    bad = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../evil.txt", "nope")
    dest = tmp_path / "out"
    with pytest.raises(ZipSafetyError):
        safe_extract_zip(bad, dest)
    assert not (tmp_path / "evil.txt").exists()


def test_safe_extract_rejects_absolute_paths(tmp_path: Path) -> None:
    bad = tmp_path / "abs.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("/windows/system32/evil.dll", "nope")
    with pytest.raises(ZipSafetyError):
        safe_extract_zip(bad, tmp_path / "out")


def test_safe_extract_rejects_symlinks(tmp_path: Path) -> None:
    bad = tmp_path / "link.zip"
    info = zipfile.ZipInfo("link")
    info.external_attr = (0o120777 << 16)
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr(info, "target")
    with pytest.raises(ZipSafetyError):
        safe_extract_zip(bad, tmp_path / "out")


def test_safe_extract_writes_files(tmp_path: Path) -> None:
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("a/b.txt", "hello")
        zf.writestr("c.txt", "world")
    dest = tmp_path / "out"
    count = safe_extract_zip(good, dest)
    assert count == 2
    assert (dest / "a" / "b.txt").read_text() == "hello"
    assert (dest / "c.txt").read_text() == "world"
