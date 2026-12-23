"""Model file management: import, move, delete and cache cleanup.

Design notes:

* **Only the primary model root is writable.** ``SettingsStore.model_roots()``
  returns the user's model directory first and may append a borrowed ComfyUI
  tree. The engine can read the borrowed tree, but this module never writes to
  it and never deletes from it.
* **Import never overwrites.** A destination that already holds the same name
  aborts the whole batch (``MODEL_EXISTS``) before a single byte is copied, and
  two sources with the same basename in one batch conflict as well. Files go
  through a unique hidden temp name in the destination directory and
  ``os.replace`` lands them under the real name, so a failed copy cannot leave
  a half file there (and the temp is removed on failure).
* **Safetensors are validated before copying.** The first 8 bytes are the
  little-endian header length, followed by a JSON header. A 200-OK HTML error
  page or a truncated download fails this test with ``MODEL_FILE_INVALID``
  instead of being installed as a model the engine then refuses to load.
* **Delete always goes through the Recycle Bin.** No ``unlink`` /
  ``rmtree`` in this module; ``recycler`` is injectable so tests record the
  operation rather than touching the real bin.
* **Skipped vs rejected sources.** A *directory* source is expanded
  recursively and only files whose suffix is in ``MODEL_EXTS`` are imported;
  unrelated files inside it (README, preview images) are skipped and logged.
  A *single file* source with an unsupported suffix raises
  ``MODEL_FILE_UNSUPPORTED``: an explicit selection that silently imports
  nothing is worse than a clear error.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import struct
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .models import MODEL_EXTS, ROLE_DIRS
from .recycle import RecycleError, move_to_recycle_bin

log = logging.getLogger(__name__)

Recycler = Callable[[Path], None]

# Same bound app.models uses when probing a safetensors header: any larger
# value is either a corrupt length prefix or not a safetensors file at all.
HEADER_LIMIT = 64 * 1024 * 1024


class ModelFileError(Exception):
    def __init__(
        self, message: str, code: str = "MODEL_OP_FAILED", detail: str = ""
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def __str__(self) -> str:
        return self.message


# -- path helpers -------------------------------------------------------


def _absolute(path: Path) -> Path:
    """Absolute path without resolving symlinks (``os.path.abspath``)."""
    try:
        return Path(os.path.abspath(os.fspath(path)))
    except (OSError, ValueError, TypeError):
        return path


def _root_list(roots: Sequence[Path] | Path | str) -> list[Path]:
    raw = [roots] if isinstance(roots, (str, Path)) else list(roots or [])
    result: list[Path] = []
    seen: set[str] = set()
    for item in raw:
        text = str(item or "").strip()
        if not text:
            continue
        path = Path(text).expanduser()
        key = os.path.normcase(os.path.abspath(str(path)))
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


def _roots_or_error(roots: Sequence[Path] | Path | str) -> list[Path]:
    items = _root_list(roots)
    if not items:
        raise ModelFileError(
            "未配置模型目录，无法执行文件操作", code="MODEL_ROOT_MISSING"
        )
    return items


def _within(child: Path, parent: Path) -> bool:
    """Whether ``child`` is inside ``parent`` (absolute, case-insensitive)."""
    child_path = _absolute(Path(child).expanduser())
    parent_path = _absolute(Path(parent).expanduser())
    try:
        common = os.path.commonpath([str(child_path), str(parent_path)])
    except ValueError:  # different drives on Windows
        return False
    return str(common).lower() == str(parent_path).lower()


def _role_key(role: str) -> str:
    key = str(role or "").strip()
    if key not in ROLE_DIRS:
        raise ModelFileError(
            f"未知的模型角色：{role}",
            code="MODEL_ROLE_INVALID",
            detail="可选：" + "、".join(ROLE_DIRS),
        )
    return key


def _recycler_or_default(recycler: Recycler | None) -> Recycler:
    return recycler if recycler is not None else move_to_recycle_bin


# -- safetensors sanity -------------------------------------------------

_HEADER_REASON = {
    "missing": "文件太短，缺少 8 字节头长度",
    "range": "头长度超出 0–64 MiB 范围",
    "short": "头部数据不完整（文件可能被截断）",
    "json": "头部不是合法 JSON（可能下到了 HTML 错误页）",
    "object": "头部 JSON 不是对象",
}


def _check_safetensors(path: Path) -> None:
    """Raise ``MODEL_FILE_INVALID`` unless the header parses as safetensors."""
    if path.suffix.lower() != ".safetensors":
        return
    reason = ""
    try:
        with path.open("rb") as handle:
            raw = handle.read(8)
            if len(raw) != 8:
                reason = "missing"
            else:
                (length,) = struct.unpack("<Q", raw)
                if length <= 0 or length > HEADER_LIMIT:
                    reason = "range"
                else:
                    header_bytes = handle.read(length)
                    if len(header_bytes) != length:
                        reason = "short"
                    else:
                        try:
                            header = json.loads(header_bytes)
                        except ValueError:
                            reason = "json"
                        else:
                            if not isinstance(header, dict):
                                reason = "object"
    except OSError as exc:
        raise ModelFileError(
            f"{path.name} 不是有效的 safetensors 文件（可能下载不完整或不是模型文件）",
            code="MODEL_FILE_INVALID",
            detail=str(exc),
        ) from exc
    if reason:
        raise ModelFileError(
            f"{path.name} 不是有效的 safetensors 文件（可能下载不完整或不是模型文件）",
            code="MODEL_FILE_INVALID",
            detail=f"{_HEADER_REASON[reason]}: {path}",
        )


# -- import -------------------------------------------------------------


def _collect_files(sources: Iterable[str] | str | Path) -> list[Path]:
    if isinstance(sources, (str, Path)):
        sources = [sources]
    collected: list[Path] = []
    seen: set[str] = set()

    def add(candidate: Path) -> None:
        key = os.path.normcase(os.path.abspath(str(candidate)))
        if key in seen:
            return
        seen.add(key)
        collected.append(candidate)

    for raw in sources or []:
        text = str(raw or "").strip()
        if not text:
            continue
        path = Path(text).expanduser()
        if path.is_dir():
            found = 0
            for child in sorted(path.rglob("*")):
                if not child.is_file():
                    continue
                if child.name.startswith("."):
                    continue
                if child.suffix.lower() not in MODEL_EXTS:
                    log.debug("skipping non-model file during import: %s", child)
                    continue
                add(child)
                found += 1
            if not found:
                log.info("no model files under directory source: %s", path)
        elif path.is_file():
            if path.suffix.lower() not in MODEL_EXTS:
                raise ModelFileError(
                    f"不支持的文件类型：{path.name}",
                    code="MODEL_FILE_UNSUPPORTED",
                    detail=str(path),
                )
            add(path)
        else:
            raise ModelFileError(
                f"路径不存在：{text}", code="MODEL_FILE_NOT_FOUND", detail=text
            )
    if not collected:
        raise ModelFileError(
            "没有可导入的模型文件",
            code="MODEL_FILE_UNSUPPORTED",
            detail="支持：" + "、".join(sorted(MODEL_EXTS)),
        )
    return collected


def import_models(
    roots: Sequence[Path] | Path | str,
    role: str,
    sources: list[str],
    *,
    recycler: Recycler | None = None,
) -> dict[str, Any]:
    """Copy model files into ``<primary>/<role dir>``; never overwrites.

    ``recycler`` is accepted for API symmetry with the other operations but is
    not used here: a failed import removes its own temp file and leaves the
    destination untouched, so nothing needs to reach the Recycle Bin.
    """
    del recycler
    root_list = _roots_or_error(roots)
    primary = root_list[0]
    role_key = _role_key(role)
    files = _collect_files(sources)
    for item in files:
        _check_safetensors(item)

    dest_dir = _absolute(primary / ROLE_DIRS[role_key][0])
    dest_dir.mkdir(parents=True, exist_ok=True)

    targets = [dest_dir / item.name for item in files]
    conflicts: list[str] = []
    names_seen: set[str] = set()
    for target in targets:
        key = target.name.lower()
        if (target.exists() or target.is_symlink()) or key in names_seen:
            if target.name not in conflicts:
                conflicts.append(target.name)
        names_seen.add(key)
    if conflicts:
        raise ModelFileError(
            "目标目录已存在同名模型：" + "、".join(conflicts),
            code="MODEL_EXISTS",
            detail="; ".join(str(dest_dir / name) for name in conflicts),
        )

    imported: list[dict[str, Any]] = []
    for source, target in zip(files, targets):
        temp = dest_dir / (
            f".{target.name}.{os.getpid()}.{threading.get_ident()}."
            f"{uuid.uuid4().hex[:8]}.tmp"
        )
        try:
            shutil.copy2(source, temp)
            os.replace(temp, target)
        except OSError as exc:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            raise ModelFileError(
                f"导入 {source.name} 失败：{exc}",
                code="MODEL_OP_FAILED",
                detail=f"{source} -> {target}",
            ) from exc
        try:
            size = target.stat().st_size
        except OSError as exc:
            raise ModelFileError(
                f"导入后无法读取 {target.name}",
                code="MODEL_OP_FAILED",
                detail=str(target),
            ) from exc
        imported.append({"name": target.name, "path": str(target), "sizeBytes": size})
        log.info("imported model %s -> %s", source, target)

    return {
        "role": role_key,
        "dir": str(dest_dir),
        "imported": imported,
        "count": len(imported),
    }


# -- delete -------------------------------------------------------------


def _locate_writable(roots: list[Path], path: str) -> Path:
    """Validate a model path for delete/move; returns the absolute path."""
    raw = str(path or "").strip()
    if not raw:
        raise ModelFileError("缺少模型文件路径", code="MODEL_FILE_NOT_FOUND")
    target = _absolute(Path(raw).expanduser())
    if not target.is_file():
        raise ModelFileError(
            f"模型文件不存在：{Path(raw).name or raw}",
            code="MODEL_FILE_NOT_FOUND",
            detail=str(target),
        )
    if target.suffix.lower() not in MODEL_EXTS:
        raise ModelFileError(
            f"不是支持的模型文件：{target.name}",
            code="MODEL_FILE_UNSUPPORTED",
            detail=str(target),
        )
    if not _within(target, roots[0]):
        for extra in roots[1:]:
            if _within(target, extra):
                raise ModelFileError(
                    f"{target.name} 位于只读模型目录，不能修改",
                    code="MODEL_READ_ONLY",
                    detail=str(extra),
                )
        raise ModelFileError(
            f"模型文件不在主模型目录内：{target.name}",
            code="MODEL_FILE_NOT_FOUND",
            detail=str(target),
        )
    return target


def delete_model(
    roots: Sequence[Path] | Path | str,
    path: str,
    *,
    recycler: Recycler | None = None,
) -> dict[str, Any]:
    """Send one model file inside the primary root to the Recycle Bin."""
    root_list = _roots_or_error(roots)
    target = _locate_writable(root_list, path)
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise ModelFileError(
            f"无法读取模型文件：{target.name}",
            code="MODEL_FILE_NOT_FOUND",
            detail=str(target),
        ) from exc
    try:
        _recycler_or_default(recycler)(target)
    except RecycleError as exc:
        raise ModelFileError(
            "无法移入回收站：" + str(exc),
            code="MODEL_OP_FAILED",
            detail=exc.detail or str(exc),
        ) from exc
    except OSError as exc:
        raise ModelFileError(
            f"无法移入回收站：{exc}",
            code="MODEL_OP_FAILED",
            detail=str(target),
        ) from exc
    log.info("deleted model to recycle bin: %s", target)
    return {
        "path": str(target),
        "name": target.name,
        "sizeBytes": size,
        "recycle": True,
    }


# -- move ---------------------------------------------------------------


def move_model(
    roots: Sequence[Path] | Path | str, path: str, role: str
) -> dict[str, Any]:
    """Move a primary-root model into another role directory."""
    root_list = _roots_or_error(roots)
    role_key = _role_key(role)
    source = _locate_writable(root_list, path)
    dest = _absolute(root_list[0] / ROLE_DIRS[role_key][0] / source.name)

    if os.path.normcase(str(dest)) == os.path.normcase(str(source)):
        raise ModelFileError(
            f"{source.name} 已在目标目录中",
            code="MODEL_SAME_PATH",
            detail=str(source),
        )
    if dest.exists() or dest.is_symlink():
        raise ModelFileError(
            f"目标目录已存在同名模型：{dest.name}",
            code="MODEL_EXISTS",
            detail=str(dest),
        )

    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, dest)
    except OSError as replace_error:
        # Cross-device moves raise EXDEV here; ``shutil.move`` handles the
        # copy+delete fallback. It also covers a transient Windows lock.
        try:
            shutil.move(str(source), str(dest))
        except OSError as exc:
            raise ModelFileError(
                f"移动 {source.name} 失败：{exc}",
                code="MODEL_OP_FAILED",
                detail=f"{source} -> {dest}",
            ) from exc
        log.debug("os.replace failed (%s); used shutil.move", replace_error)
    log.info("moved model %s -> %s", source, dest)
    return {
        "from": str(source),
        "to": str(dest),
        "name": source.name,
        "role": role_key,
    }


# -- cache --------------------------------------------------------------


def _walk_stats(root: Path) -> tuple[int, int, float | None]:
    files = 0
    total = 0
    newest: float | None = None
    for current, dirnames, filenames in os.walk(root):
        keep: list[str] = []
        for name in dirnames:
            child = Path(current) / name
            try:
                if child.is_symlink() or os.path.isjunction(child):
                    continue
            except OSError:
                continue
            keep.append(name)
        dirnames[:] = keep
        for name in filenames:
            entry = Path(current) / name
            try:
                if entry.is_symlink():
                    continue
                stat = entry.stat()
            except OSError:
                continue
            files += 1
            total += stat.st_size
            if newest is None or stat.st_mtime > newest:
                newest = stat.st_mtime
    return files, total, newest


def cache_stats(path: Path) -> dict[str, Any]:
    """Recursive file count / size / newest mtime; symlinks are not followed."""
    target = Path(path).expanduser()
    if not target.exists():
        return {
            "path": str(target),
            "exists": False,
            "files": 0,
            "bytes": 0,
            "modifiedAt": "",
        }
    if not target.is_dir() or target.is_symlink() or os.path.isjunction(target):
        # A file or a reparse point is not a walkable cache tree.
        return {
            "path": str(target),
            "exists": True,
            "files": 0,
            "bytes": 0,
            "modifiedAt": "",
        }
    files, total, newest = _walk_stats(target)
    modified = (
        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(newest))
        if newest is not None
        else ""
    )
    return {
        "path": str(target),
        "exists": True,
        "files": files,
        "bytes": total,
        "modifiedAt": modified,
    }


def clean_cache(
    path: Path,
    *,
    protected: Sequence[Path | str] = (),
    recycler: Recycler | None = None,
) -> dict[str, Any]:
    """Move the whole cache directory to the Recycle Bin, then recreate it.

    ``protected`` is the safety net for a cache setting pointing at the wrong
    place: if the cache directory contains a protected root (data root, model
    root, output directory, ...), the operation is refused before anything is
    touched. A drive root or a reparse point is refused for the same reason.
    """
    target = Path(path).expanduser()
    if not target.exists():
        raise ModelFileError(
            f"缓存目录不存在：{target}", code="CACHE_NOT_FOUND", detail=str(target)
        )
    absolute = _absolute(target)
    if absolute.parent == absolute:
        raise ModelFileError(
            "拒绝清理磁盘根目录或没有父目录的路径",
            code="CACHE_UNSAFE",
            detail=str(absolute),
        )
    if not absolute.is_dir() or absolute.is_symlink() or os.path.isjunction(absolute):
        raise ModelFileError(
            "缓存路径不是可清理的普通目录",
            code="CACHE_UNSAFE",
            detail=str(absolute),
        )
    for item in protected or ():
        text = str(item or "").strip()
        if not text:
            continue
        guard = Path(text).expanduser()
        if _within(guard, absolute):
            raise ModelFileError(
                "缓存目录包含受保护路径，拒绝清理（缓存设置可能指错了位置）",
                code="CACHE_UNSAFE",
                detail=str(guard),
            )

    stats = cache_stats(absolute)
    try:
        _recycler_or_default(recycler)(absolute)
    except RecycleError as exc:
        raise ModelFileError(
            "清理缓存失败：无法移入回收站",
            code="MODEL_OP_FAILED",
            detail=exc.detail or str(exc),
        ) from exc
    except OSError as exc:
        raise ModelFileError(
            f"清理缓存失败：{exc}",
            code="MODEL_OP_FAILED",
            detail=str(absolute),
        ) from exc
    try:
        absolute.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ModelFileError(
            f"缓存目录重建失败：{exc}",
            code="MODEL_OP_FAILED",
            detail=str(absolute),
        ) from exc
    log.info(
        "cleaned cache %s (%d files, %d bytes)", absolute, stats["files"], stats["bytes"]
    )
    return {
        "path": str(target),
        "files": stats["files"],
        "bytes": stats["bytes"],
        "freedBytes": stats["bytes"],
    }
