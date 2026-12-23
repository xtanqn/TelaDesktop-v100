"""RefMod artefacts: the ``.safetensors`` files under ``<model root>/refmods``.

A RefMod is a pre-encoded reference latent produced by ``tela refmod``, not a
render. Unlike storyboards there is nothing to persist in ``config/``: the engine
writes its own metadata block into the safetensors header, so the file *is* the
record. That keeps external files usable too - anything dropped into
``refmods/`` lists with the same concept / description / source fields.

Only the primary model root is managed here. A borrowed ComfyUI tree is
read-only by policy (``app.modelfiles``), so pretending we can rename or delete
files there would just produce a 403 later.
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

from .modelfiles import ModelFileError, delete_model
from .substitute import safe_output_name

REFMOD_SUFFIX = ".safetensors"
REFMOD_DIR = "refmods"
DTYPES = ("f32", "f16", "bf16")
MAX_CONCEPT = 64
MAX_DESCRIPTION = 1000
MAX_REFMOD_FRAMES = 2000
MAX_REFMOD_SECONDS = 600
# The metadata block lives in the first few hundred bytes; a cap only keeps a
# corrupt/hostile file from making the scan allocate gigabytes.
_MAX_HEADER_BYTES = 64 * 1024 * 1024


class RefModError(ValueError):
    """A user-correctable RefMod problem."""

    def __init__(self, message: str, code: str = "REFMOD_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def clean_name(value: Any) -> str:
    """``outName`` without a trailing ``.safetensors`` (never a path)."""
    text = str(value or "").strip()
    if text.lower().endswith(REFMOD_SUFFIX):
        text = text[: -len(REFMOD_SUFFIX)]
    return text.strip()


def target_path(models_root: str | Path | None, out_name: Any) -> Path | None:
    """Where ``outName`` lands, or ``None`` when the name cannot be a file.

    Always an absolute path under ``<root>/refmods``: the engine treats ``-o``
    as ``name|path``, so passing the resolved path is what makes the preview,
    the queue and the final file agree.
    """
    if not models_root:
        return None
    name = clean_name(out_name)
    if not name:
        return None
    try:
        filename = safe_output_name(name, REFMOD_SUFFIX)
    except ValueError:
        return None
    if not filename.lower().endswith(REFMOD_SUFFIX):
        return None
    return Path(models_root) / REFMOD_DIR / filename


def _read_header(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    with path.open("rb") as handle:
        raw = handle.read(8)
        if len(raw) < 8:
            return {}, {}
        (length,) = struct.unpack("<Q", raw)
        if length <= 0 or length > _MAX_HEADER_BYTES:
            return {}, {}
        header = json.loads(handle.read(length))
    if not isinstance(header, dict):
        return {}, {}
    metadata = header.get("__metadata__")
    return (metadata if isinstance(metadata, dict) else {}), header


def _meta_from(metadata: dict[str, Any], header: dict[str, Any]) -> dict[str, Any]:
    raw = metadata.get("refmod_meta")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {}
    else:
        parsed = raw
    if not isinstance(parsed, dict):
        return {}
    config: dict[str, Any] = {}
    raw_config = parsed.get("refmod_config")
    if isinstance(raw_config, str):
        try:
            loaded = json.loads(raw_config)
        except ValueError:
            loaded = {}
        if isinstance(loaded, dict):
            config = loaded
    elif isinstance(raw_config, dict):
        config = raw_config

    dtype = ""
    tensor = header.get("latent")
    if isinstance(tensor, dict):
        dtype = str(tensor.get("dtype") or "").lower()
    return {
        "title": str(parsed.get("name") or "").strip(),
        "concept": str(parsed.get("concept_type") or "").strip(),
        "description": str(parsed.get("description") or "").strip(),
        "source": str(parsed.get("source") or parsed.get("kind") or "").strip(),
        "sampleRate": parsed.get("sample_rate"),
        "formatVersion": parsed.get("_format_version"),
        "retention": config.get("retention"),
        "latent": {
            "height": parsed.get("latent_h"),
            "width": parsed.get("latent_w"),
            "length": parsed.get("latent_t"),
        },
        "dtype": dtype,
    }


def read_metadata(path: Path) -> dict[str, Any]:
    """Parse the engine's ``refmod_meta`` block; ``{}`` when it is absent."""
    try:
        metadata, header = _read_header(path)
    except (OSError, ValueError, struct.error):
        return {}
    return _meta_from(metadata, header)


def _read_header_safe(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        return _read_header(path)
    except (OSError, ValueError, struct.error):
        return {}, {}


def item_for_path(path: Path) -> dict[str, Any] | None:
    """One list row, or ``None`` for a file that is not a readable RefMod."""
    try:
        stat = path.stat()
        metadata, header = _read_header(path)
    except (OSError, ValueError, struct.error):
        return None
    if not header:
        # A truncated download or an unrelated file with the right extension;
        # listing it as a RefMod would only offer operations the engine rejects.
        return None
    meta = _meta_from(metadata, header)
    return {
        "id": path.stem,
        "name": path.stem,
        "fileName": path.name,
        "path": str(path),
        "sizeBytes": stat.st_size,
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime)),
        "title": meta.get("title") or path.stem,
        "concept": meta.get("concept") or "",
        "description": meta.get("description") or "",
        "source": meta.get("source") or "",
        "dtype": meta.get("dtype") or "",
        "formatVersion": meta.get("formatVersion"),
        "retention": meta.get("retention"),
        "latent": meta.get("latent") or {},
        "readable": bool(meta),
    }


def scan_refmods(models_root: str | Path | None) -> list[dict[str, Any]]:
    """Every ``*.safetensors`` directly in ``<root>/refmods``, newest first."""
    if not models_root:
        return []
    directory = Path(models_root) / REFMOD_DIR
    if not directory.is_dir():
        return []
    items: list[dict[str, Any]] = []
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    for path in entries:
        try:
            if not path.is_file() or path.suffix.lower() != REFMOD_SUFFIX:
                continue
        except OSError:
            continue
        item = item_for_path(path)
        if item is not None:
            items.append(item)
    items.sort(key=lambda item: (item["createdAt"], item["name"]), reverse=True)
    return items


def find_refmod(models_root: str | Path | None, refmod_id: str) -> dict[str, Any]:
    """One row by file stem; raises ``REFMOD_NOT_FOUND`` instead of 404-ing twice."""
    if not clean_name(refmod_id):
        raise RefModError("缺少 RefMod 标识", "REFMOD_ID_INVALID")
    # Go through ``target_path`` so a traversal attempt or an illegal device
    # name can never resolve to a file outside ``<root>/refmods``.
    target = target_path(models_root, refmod_id)
    item = item_for_path(target) if target is not None and target.is_file() else None
    if item is None:
        raise RefModError(f"RefMod 不存在：{refmod_id}", "REFMOD_NOT_FOUND")
    return item


def validate_target(
    models_root: str | Path | None,
    out_name: Any,
    *,
    overwrite: bool = False,
) -> Path:
    """Resolve the output path and refuse to silently replace an existing file."""
    if not models_root:
        raise RefModError("还没有设置模型目录", "REFMOD_ROOT_MISSING")
    name = clean_name(out_name)
    if not name:
        raise RefModError("请填写输出文件名", "REFMOD_NAME_REQUIRED")
    target = target_path(models_root, name)
    if target is None:
        raise RefModError(
            "输出文件名不合法：不能包含路径分隔符、非法字符或使用 Windows 保留设备名",
            "REFMOD_NAME_INVALID",
        )
    if target.exists() and not overwrite:
        raise RefModError(
            f"同名 RefMod 已存在：{target.name}",
            "REFMOD_EXISTS",
        )
    return target


def rename_refmod(models_root: str | Path | None, refmod_id: str, new_name: Any) -> dict[str, Any]:
    """Rename the file inside the primary ``refmods`` directory."""
    if not models_root:
        raise RefModError("还没有设置模型目录", "REFMOD_ROOT_MISSING")
    source = Path(find_refmod(models_root, refmod_id)["path"])
    target = target_path(models_root, new_name)
    if target is None:
        raise RefModError("新名称不合法", "REFMOD_NAME_INVALID")
    if target == source:
        return find_refmod(models_root, new_name)
    if target.exists():
        raise RefModError(f"同名 RefMod 已存在：{target.name}", "REFMOD_EXISTS")
    try:
        os.replace(source, target)
    except OSError as exc:
        raise RefModError(f"重命名失败：{exc}", "REFMOD_OP_FAILED") from exc
    return find_refmod(models_root, target.stem)


def import_refmods(
    models_root: str | Path | None,
    sources: Sequence[str | Path],
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Copy external RefMod files into the primary ``<root>/refmods``.

    Only files carrying the engine's ``refmod_meta`` header are accepted: a
    generic safetensors file from another model would be listed as a RefMod and
    then rejected by the engine at render time. Nothing is copied until every
    source and destination has been checked, so a bad file in the middle cannot
    leave half a batch behind.
    """
    if not models_root:
        raise RefModError("还没有设置模型目录", "REFMOD_ROOT_MISSING")
    files = [Path(str(item)).expanduser() for item in sources if str(item or "").strip()]
    if not files:
        raise RefModError("请选择要导入的 RefMod 文件", "REFMOD_INVALID")
    if len(files) > 50:
        raise RefModError("一次最多导入 50 个 RefMod", "REFMOD_INVALID")

    directory = Path(models_root) / REFMOD_DIR
    targets: list[tuple[Path, Path]] = []
    names: set[str] = set()
    conflicts: list[str] = []
    for source in files:
        if not source.is_file() or source.suffix.lower() != REFMOD_SUFFIX:
            raise RefModError(
                f"只接受 .safetensors 文件：{source.name}", "REFMOD_INVALID"
            )
        metadata, _header = _read_header_safe(source)
        if not metadata.get("refmod_meta"):
            raise RefModError(
                f"{source.name} 不是 tela 生成的 RefMod（缺少 refmod_meta 头）",
                "REFMOD_INVALID",
            )
        target = target_path(models_root, source.stem)
        if target is None:
            raise RefModError(f"文件名不合法：{source.name}", "REFMOD_NAME_INVALID")
        key = target.name.lower()
        if key in names:
            raise RefModError(f"批次里有重名文件：{target.name}", "REFMOD_EXISTS")
        names.add(key)
        if target.exists() and not overwrite:
            conflicts.append(target.name)
        targets.append((source, target))
    if conflicts:
        raise RefModError(
            "目标目录已存在同名 RefMod：" + "、".join(conflicts), "REFMOD_EXISTS"
        )

    directory.mkdir(parents=True, exist_ok=True)
    imported: list[dict[str, Any]] = []
    for source, target in targets:
        temp = directory / (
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
            raise RefModError(
                f"导入 {source.name} 失败：{exc}", "REFMOD_OP_FAILED"
            ) from exc
        item = item_for_path(target)
        if item is None:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            raise RefModError(
                f"{source.name} 复制后无法解析为 RefMod", "REFMOD_INVALID"
            )
        imported.append(item)
    return {"imported": imported, "count": len(imported), "dir": str(directory)}


def delete_refmod(
    roots: Sequence[Path | str] | Path | str,
    models_root: str | Path | None,
    refmod_id: str,
    *,
    recycler: Any | None = None,
) -> dict[str, Any]:
    """Send the file to the Recycle Bin, never a plain unlink."""
    item = find_refmod(models_root, refmod_id)
    try:
        return delete_model(roots, item["path"], recycler=recycler)
    except ModelFileError as exc:
        raise RefModError(exc.message, exc.code) from exc


def estimate(out_name: Any, *, dtype: str = "f32", frames: int = 1) -> dict[str, Any]:
    """Rough size/time hint for the wizard; labelled as an estimate everywhere.

    The engine does not report a total up front, and the real file depends on
    the reference resolution. One measured 5-frame image build was 98 KB and
    took 0.9 s after weights were loaded, so the heuristic starts at ~40 KB and
    adds ~14 KB per sampled frame, with a fixed ~3 s for model load.
    """
    factor = {"f32": 1.0, "f16": 0.5, "bf16": 0.5}.get(dtype, 1.0)
    safe_frames = max(1, min(int(frames or 1), MAX_REFMOD_FRAMES))
    size = int((40_000 + 14_000 * safe_frames) * factor)
    name = clean_name(out_name)
    try:
        target = safe_output_name(name, REFMOD_SUFFIX) if name else ""
    except ValueError:
        target = ""
    return {
        "sizeBytes": size,
        "seconds": 3 + 0.2 * safe_frames,
        "note": "按参考分辨率与帧数估算，实际以引擎输出为准",
        "target": target,
    }


def limits() -> dict[str, Any]:
    return {
        "dtypes": list(DTYPES),
        "maxConcept": MAX_CONCEPT,
        "maxDescription": MAX_DESCRIPTION,
        "maxFrames": MAX_REFMOD_FRAMES,
        "maxSeconds": MAX_REFMOD_SECONDS,
        "suffix": REFMOD_SUFFIX,
    }
