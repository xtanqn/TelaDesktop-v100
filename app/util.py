"""Small shared helpers: subprocess, JSON, hashing, safe extraction."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable

CREATE_NO_WINDOW = 0x08000000


def run_capture(
    argv: list[str],
    *,
    timeout: float = 30.0,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> tuple[int, str]:
    """Run a process without a console window and capture merged output."""
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "cwd": str(cwd) if cwd else None,
    }
    merged_env = os.environ.copy()
    if env:
        merged_env.update({str(k): str(v) for k, v in env.items()})
    kwargs["env"] = merged_env
    if sys.platform == "win32":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        proc = subprocess.run(argv, **kwargs)
        out = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode, out
    except subprocess.TimeoutExpired as exc:
        out = ""
        for chunk in (exc.stdout, exc.stderr):
            if chunk:
                out += chunk if isinstance(chunk, str) else chunk.decode("utf-8", "replace")
        return 124, out
    except FileNotFoundError:
        return 127, f"executable not found: {argv[0]}"
    except OSError as exc:
        return 126, str(exc)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        pass
    return default


def _atomic_write(path: Path, text: str, *, encoding: str) -> None:
    """Write via a unique temp file in the same directory, then replace.

    The temp name must be unique per call: a fixed ``<name>.tmp`` breaks when the
    runner thread and an HTTP thread update the same file concurrently — one
    ``os.replace`` consumes the temp file the other one is about to rename.

    On Windows a concurrent ``os.replace`` onto the same target can fail with
    ``PermissionError`` while the other handle is still closing, so retry briefly.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding=encoding)
        last: OSError | None = None
        for attempt in range(12):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as exc:  # Windows: target briefly locked
                last = exc
                time.sleep(0.01 * (attempt + 1))
        assert last is not None
        raise last
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def atomic_write_json(path: Path, data: Any, *, bom: bool = False) -> None:
    _atomic_write(
        Path(path),
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8-sig" if bom else "utf-8",
    )


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    _atomic_write(Path(path), text, encoding=encoding)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Binary sibling of :func:`atomic_write_text` (preview PNGs)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(data)
        last: OSError | None = None
        for attempt in range(12):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as exc:  # Windows: target briefly locked
                last = exc
                time.sleep(0.01 * (attempt + 1))
        assert last is not None
        raise last
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def sha256_file(path: Path, *, chunk: int = 1 << 20, progress: Callable[[int], None] | None = None) -> str:
    import hashlib

    h = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
            total += len(block)
            if progress:
                progress(total)
    return h.hexdigest()


def human_bytes(value: int | float | None) -> str:
    if value is None:
        return "—"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024.0 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{size:.1f} TB"


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def parse_version(text: str) -> str | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return f"{m.group(1)}.{m.group(2)}.{m.group(3)}" if m else None


def version_key(version: str) -> tuple[int, int, int]:
    m = re.match(r"[vV]?(\d+)\.(\d+)\.(\d+)", version or "")
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def cuda_key(text: str) -> tuple[int, int, int]:
    """Comparable tuple for driver/CUDA versions such as ``12.8`` or ``13.4.1``.

    ``version_key`` requires all three components, so two-part CUDA strings
    (everything ``max_cuda_for_driver`` produces) collapse to ``(0, 0, 0)`` and
    every comparison comes out equal. Use this helper for driver ceilings and
    toolkit versions instead.
    """
    parts = re.findall(r"\d+", str(text or ""))
    if not parts:
        return (0, 0, 0)
    return (
        int(parts[0]),
        int(parts[1]) if len(parts) > 1 else 0,
        int(parts[2]) if len(parts) > 2 else 0,
    )


def directory_size(path: Path) -> int:
    """Recursive size; junction/symlink directories are not followed."""
    total = 0
    if not path.exists():
        return 0
    for root, dirs, files in os.walk(path):
        keep = []
        for d in dirs:
            child = Path(root) / d
            try:
                if child.is_symlink() or os.path.isjunction(child):
                    continue
            except OSError:
                continue
            keep.append(d)
        dirs[:] = keep
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def remove_tree_safe(path: Path) -> None:
    """Remove a directory without following junctions or symlinks."""
    if not path.exists():
        return
    try:
        if path.is_symlink() or os.path.isjunction(path):
            os.rmdir(path)
            return
    except OSError:
        pass
    shutil.rmtree(path, ignore_errors=False)


def find_engine_exe(root: Path) -> Path | None:
    """Accept both ``<root>/tela.exe`` and ``<root>/bin/tela.exe`` layouts."""
    for candidate in (root / "tela.exe", root / "bin" / "tela.exe"):
        if candidate.is_file():
            return candidate
    # One level of wrapping directory (release zips sometimes nest).
    try:
        children = [p for p in root.iterdir() if p.is_dir()]
    except OSError:
        return None
    if len(children) == 1:
        for candidate in (children[0] / "tela.exe", children[0] / "bin" / "tela.exe"):
            if candidate.is_file():
                return candidate
    return None


def engine_payload_root(exe: Path) -> Path:
    """Directory that should become ``versions/<ver>`` for a discovered exe."""
    return exe.parent.parent if exe.parent.name.lower() == "bin" else exe.parent


class ZipSafetyError(ValueError):
    pass


def safe_extract_zip(
    zip_path: Path,
    dest: Path,
    *,
    max_uncompressed: int = 3 * 1024**3,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> int:
    """Extract a zip after validating every entry; returns file count."""
    dest = dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        for index, info in enumerate(infos, 1):
            if cancelled and cancelled():
                raise InterruptedError("cancelled")
            name = info.filename.replace("\\", "/")
            parts = PurePosixPath(name).parts
            if not name or name.startswith("/") or ".." in parts:
                raise ZipSafetyError(f"unsafe zip entry: {info.filename}")
            if name.endswith("/"):
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ZipSafetyError(f"symlink entry rejected: {info.filename}")
            total += info.file_size
            if total > max_uncompressed:
                raise ZipSafetyError("zip expands beyond the allowed size")
            target = (dest / Path(*parts)).resolve()
            if dest not in target.parents and target != dest:
                raise ZipSafetyError(f"zip entry escapes destination: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out, length=1 << 20)
            count += 1
            if progress:
                progress(index, len(infos))
    return count


def tail_text(path: Path, lines: int = 80, *, max_bytes: int = 256 * 1024) -> str:
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            data = fh.read().decode("utf-8", "replace")
        return "\n".join(data.splitlines()[-lines:])
    except OSError:
        return ""


def looks_like_url(value: str) -> bool:
    return bool(re.match(r"^https?://", value or "", re.I))


def unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
