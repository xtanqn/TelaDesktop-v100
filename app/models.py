"""Model root scanning and required-file checks."""

from __future__ import annotations

import json
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from .util import now_iso

MODEL_EXTS = {".safetensors", ".gguf", ".bin", ".pt", ".ckpt"}
ROLE_DIRS: dict[str, tuple[str, ...]] = {
    "diffusion": ("diffusion_models",),
    "text_encoder": ("text_encoders", "text_encoder"),
    "vae": ("vae",),
    "lora": ("loras", "lora"),
    "refmod": ("refmods",),
    "latent_upscaler": ("latent_upscale_models",),
}
ROLE_LABELS = {
    "diffusion": "DiT / Checkpoint",
    "text_encoder": "文本编码器",
    "vae": "VAE",
    "lora": "LoRA",
    "refmod": "RefMod",
    "latent_upscaler": "潜空间放大器",
}
_PRECISION = re.compile(r"(fp8_scaled|nvfp4a8|nvfp4|w4a8|w4a4|int4|int8|bf16|fp16|fp32)", re.I)

# Filenames the engine opens by fixed name (extracted from tela.exe). It does not
# glob or fuzzy-match, and it never recurses, so a role is only usable when one
# of these names sits directly in the role directory of a configured root
# (TELA_MODELS or COMFYUI_MODELS).
#
# The video VAE entry is the *decoder*: `minimax_h3_video_vae_fp16.safetensors`
# is only used for encoding, and a root holding just that fails with
# "video VAE decoder not found" once sampling finishes. Verified by rendering.
ENGINE_FIXED_ASSETS: dict[str, tuple[str, ...]] = {
    "text_encoder": ("qwen3vl_32b_minimax_h3_int8_convrot.safetensors",),
    "vae": ("minimax_h3_video_vae_int8_convrot.safetensors",),
}


def infer_precision(name: str) -> str:
    match = _PRECISION.search(name or "")
    return match.group(1).lower() if match else ""


def infer_quant(name: str) -> str:
    precision = infer_precision(name)
    if precision in {"int4", "w4a8"}:
        return "w4a8"
    if precision in {"nvfp4", "nvfp4a8"}:
        return "nvfp4"
    return ""


# tela's int8 loader accepts exactly one quant descriptor. ComfyUI stores it as
# the payload of per-layer ``*.comfy_quant`` tensors (not file metadata), so the
# check has to read those tiny tensors — a few hundred bytes each.
TELA_QUANT_DESCRIPTORS = ("int8_tensorwise", "float8_e4m3fn")

# How the DiT encodes its AdaLN projection. tela < 0.5.21 only opened the
# *pruned* shape (``adaln_t_table``); 0.5.21 added load-time rank-8 projection
# for Comfy-Org's *unpruned* checkpoints, which keep ``time_embedder`` and the
# full-width ``adaln_proj.linear`` rows instead. Keeping the three states apart
# matters: a half export with only ``time_embedder`` must still be rejected.
DIT_LAYOUT_PRUNED = "pruned"
DIT_LAYOUT_UNPRUNED = "unpruned"
DIT_LAYOUT_UNSUPPORTED = "unsupported"


def read_dit_layout(path: Path) -> str | None:
    """Classify a DiT checkpoint by the layout its AdaLN weights use.

    Mirrors the engine's own probe (``native/src/models/h3/adaln_prune.h``):

    * ``pruned`` — has ``adaln_t_table``; loadable by every tela release.
    * ``unpruned`` — no ``adaln_t_table`` but a full ``time_embedder`` plus the
      non-block tensors a complete Comfy-Org checkpoint carries. tela 0.5.21+
      projects the AdaLN layers to rank-8 at load time.
    * ``unsupported`` — neither shape, or a quant descriptor tela rejects. A
      file with only ``time_embedder`` (a ComfyUI partial export) lands here,
      not in ``unpruned``: the engine needs ``token_refiner.final_norm.weight``
      and ``condition_proj.weight`` to build the weights at all.

    Every ``comfy_quant`` descriptor must still be tela's INT8 convrot scheme
    (Sulphur_3-style per-row INT8 is rejected at load time). Returns ``None``
    when the header cannot be read, so an odd file is never silently hidden.
    """
    try:
        with path.open("rb") as handle:
            raw = handle.read(8)
            if len(raw) < 8:
                return None
            (length,) = struct.unpack("<Q", raw)
            if length <= 0 or length > 64 * 1024 * 1024:
                return None
            header = json.loads(handle.read(length))
            header.pop("__metadata__", None)
            # The engine picks the tensor prefix the same way: an unprefixed
            # header means an unprefixed checkpoint, everything else is
            # ``model.diffusion_model.``.
            root = (
                ""
                if ("adaln_t_table" in header or "time_embedder.proj_in.weight" in header)
                else "model.diffusion_model."
            )
            if (root + "adaln_t_table") in header:
                layout = DIT_LAYOUT_PRUNED
            elif (
                root + "time_embedder.proj_in.weight" in header
                and root + "token_refiner.final_norm.weight" in header
                and root + "condition_proj.weight" in header
            ):
                layout = DIT_LAYOUT_UNPRUNED
            else:
                return DIT_LAYOUT_UNSUPPORTED
            data_start = 8 + length
            for key, spec in header.items():
                if not key.endswith("comfy_quant"):
                    continue
                offsets = spec.get("data_offsets") or ()
                if len(offsets) != 2:
                    return DIT_LAYOUT_UNSUPPORTED
                start, end = offsets
                size = end - start
                if size <= 0 or size > 4096:
                    return DIT_LAYOUT_UNSUPPORTED
                handle.seek(data_start + start)
                text = handle.read(size).rstrip(b"\x00").decode("utf-8", "replace")
                try:
                    descriptor = json.loads(text)
                except ValueError:
                    return DIT_LAYOUT_UNSUPPORTED
                descriptor_format = descriptor.get("format")
                if descriptor_format not in TELA_QUANT_DESCRIPTORS:
                    return DIT_LAYOUT_UNSUPPORTED
                # convrot is required only by tela's INT8 loader. The V100
                # fp8_scaled checkpoints use float8_e4m3fn descriptors without
                # convrot and are supported by the V100 resident FP8 path.
                if descriptor_format == "int8_tensorwise" and not descriptor.get("convrot"):
                    return DIT_LAYOUT_UNSUPPORTED
    except (OSError, ValueError, struct.error):
        return None
    return layout


# LoRA headers are read on demand (selected files only), so a tiny memo keeps a
# debounced validation pass from re-reading multi-GB files on every keystroke.
_ADALN_LORA_CACHE: dict[tuple[str, int, int], bool | None] = {}
_ADALN_LORA_LOCK = threading.Lock()


def lora_targets_adaln(path: Path) -> bool | None:
    """Whether a LoRA file carries ``adaln_proj.linear`` factors.

    The engine rejects those LoRAs on an unpruned H3 checkpoint (the AdaLN
    rows are synthesized at load time, so there is nothing to fold onto).
    Only the safetensors header is read. ``None`` means it could not be read.
    """
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path).lower(), stat.st_mtime_ns, stat.st_size)
    with _ADALN_LORA_LOCK:
        if key in _ADALN_LORA_CACHE:
            return _ADALN_LORA_CACHE[key]
    try:
        with path.open("rb") as handle:
            raw = handle.read(8)
            if len(raw) < 8:
                result: bool | None = None
            else:
                (length,) = struct.unpack("<Q", raw)
                if length <= 0 or length > 64 * 1024 * 1024:
                    result = None
                else:
                    header = json.loads(handle.read(length))
                    header.pop("__metadata__", None)
                    result = any(
                        str(name).endswith(
                            (
                                "adaln_proj.linear.weight",
                                "adaln_proj.linear.bias",
                                "adaln_proj.linear.lora_A.weight",
                                "adaln_proj.linear.lora_B.weight",
                                "adaln_proj.linear.lora_down.weight",
                                "adaln_proj.linear.lora_up.weight",
                                "adaln_proj.linear.diff_b",
                            )
                        )
                        for name in header
                    )
    except (OSError, ValueError, struct.error):
        result = None
    with _ADALN_LORA_LOCK:
        if len(_ADALN_LORA_CACHE) > 64:
            _ADALN_LORA_CACHE.clear()
        _ADALN_LORA_CACHE[key] = result
    return result


def _normalise_roots(roots: Path | str | Sequence[Path | str]) -> list[Path]:
    """Return the requested model roots, deduped by resolved path, primary first.

    A single path stays a single path so every existing caller keeps working;
    a sequence lets the caller merge the writable root with a borrowed tree
    (ComfyUI) whose models the engine can still be pointed at by absolute path.
    Symlink/junction aliases of the primary root are collapsed into the first
    occurrence so one physical tree never becomes two logical roots.
    """
    raw = [roots] if isinstance(roots, (str, Path)) else list(roots or [])
    result: list[Path] = []
    seen: set[str] = set()
    for item in raw:
        text = str(item or "").strip()
        if not text:
            continue
        path = Path(text).expanduser()
        try:
            resolved = str(path.resolve())
        except OSError:
            resolved = str(path)
        key = os.path.normcase(resolved).rstrip("\\/")
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result or [Path("").expanduser()]


def scan_models(roots: Path | str | Sequence[Path | str]) -> dict[str, Any]:
    """Scan one or more model roots, grouping every hit by role.

    ``root`` stays the primary (first) root: it is the one the engine reads by
    relative name via ``TELA_MODELS``. Extra roots contribute entries too, and
    each entry records the ``root`` it came from so the UI can tell them apart
    and the caller can pass an absolute path to the engine.
    """
    root_list = _normalise_roots(roots)
    primary = root_list[0]
    roles: dict[str, list[dict[str, Any]]] = {key: [] for key in ROLE_DIRS}
    seen: set[str] = set()
    for index, root in enumerate(root_list):
        if not root.is_dir():
            continue
        is_primary = index == 0
        for role, dirnames in ROLE_DIRS.items():
            for dirname in dirnames:
                base = root / dirname
                if not base.is_dir():
                    continue
                for path in base.rglob("*"):
                    if not path.is_file() or path.suffix.lower() not in MODEL_EXTS:
                        continue
                    if path.name.startswith("."):
                        continue
                    try:
                        resolved = str(path.resolve()).lower()
                    except OSError:
                        continue
                    if resolved in seen:
                        continue
                    seen.add(resolved)
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    entry = {
                        "name": path.name,
                        "relPath": path.relative_to(root).as_posix(),
                        "path": str(path),
                        "root": str(root),
                        "isPrimary": is_primary,
                        # The scan is recursive (rglob) so the asset page can
                        # show everything that exists, but the engine resolves
                        # bare names at ``<any configured root>/<role dir>/
                        # <name>`` — one level, no recursion. Both TELA_MODELS
                        # and COMFYUI_MODELS roots are searched. Record that
                        # here so readiness, validation and the dropdown all
                        # share one definition instead of re-parsing relPath.
                        "engineResolvable": path.relative_to(root).as_posix().count("/") == 1,
                        "role": role,
                        "sizeBytes": stat.st_size,
                        "precision": infer_precision(path.name),
                        "quant": infer_quant(path.name),
                        "modifiedAt": time.strftime(
                            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime)
                        ),
                    }
                    if role == "diffusion":
                        # Header-only probe (~0.7 ms) so the dropdown can
                        # avoid offering checkpoints no tela release can open.
                        # The layout is kept separately from the boolean: an
                        # unpruned checkpoint needs tela >= 0.5.21, and that
                        # gate lives in validation (which knows the engine
                        # version) rather than in the scan.
                        layout = read_dit_layout(path)
                        entry["ditLayout"] = layout
                        entry["engineLoadable"] = (
                            None if layout is None else layout != DIT_LAYOUT_UNSUPPORTED
                        )
                    roles[role].append(entry)
    for items in roles.values():
        # Primary-root entries win the bare-name lookup in ``find_model``, so
        # they must sort first; the name order inside each group stays stable.
        items.sort(key=lambda item: (0 if item["isPrimary"] else 1, item["name"].lower()))
    # ``--dial`` assets are not a model role: they live in ``dials/`` or
    # ``loras/dials/`` and are referenced by bare name. Keep them in a separate
    # list so the asset page's role groups do not grow a pseudo-role.
    dials: list[dict[str, Any]] = []
    for index, root in enumerate(root_list):
        for dirname in ("dials", os.path.join("loras", "dials")):
            base = root / dirname
            if not base.is_dir():
                continue
            for path in base.glob("*"):
                if not path.is_file() or path.suffix.lower() != ".safetensors":
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                dials.append(
                    {
                        "name": path.stem,
                        "path": str(path),
                        "root": str(root),
                        "isPrimary": index == 0,
                        "sizeBytes": size,
                    }
                )
    dials.sort(key=lambda item: (0 if item["isPrimary"] else 1, item["name"].lower()))
    count = sum(len(items) for items in roles.values()) + len(dials)
    total = sum(item["sizeBytes"] for items in roles.values() for item in items) + sum(
        item["sizeBytes"] for item in dials
    )
    return {
        "root": str(primary),
        "roots": [str(root) for root in root_list],
        "exists": any(root.is_dir() for root in root_list),
        "scannedAt": now_iso(),
        "roles": roles,
        "roleLabels": ROLE_LABELS,
        "dials": dials,
        "count": count,
        "totalBytes": total,
    }


class ModelCatalog:
    def __init__(
        self, root_provider: Callable[[], Path | Sequence[Path]], ttl: float = 10.0
    ) -> None:
        self._root_provider = root_provider
        self._ttl = ttl
        self._lock = threading.Lock()
        self._data: dict[str, Any] | None = None
        self._at = 0.0

    def scan(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            if not refresh and self._data is not None and now - self._at < self._ttl:
                return self._data
            self._data = scan_models(self._root_provider())
            self._at = now
            return self._data


def find_model(
    catalog: dict[str, Any] | None, value: str, role: str | None = None
) -> dict[str, Any] | None:
    needle = str(value or "").strip()
    if not needle or catalog is None:
        return None
    roles = catalog.get("roles") or {}
    candidates: list[dict[str, Any]]
    if role and role in roles:
        candidates = list(roles[role])
    else:
        candidates = [item for items in roles.values() for item in items]

    # Prefer the catalog entry over a synthetic dict: entries carry the scan
    # metadata (engineResolvable / engineLoadable / isPrimary) that callers and
    # validation rely on. Matching on the absolute path covers every value the
    # dropdown writes, including borrowed roots.
    path = Path(needle).expanduser()
    if path.is_absolute() or path.drive:
        try:
            target_key = os.path.normcase(str(path.resolve()))
        except OSError:
            target_key = os.path.normcase(str(path))
        for item in candidates:
            item_path = Path(str(item.get("path", "")))
            try:
                item_key = os.path.normcase(str(item_path.resolve()))
            except OSError:
                item_key = os.path.normcase(str(item_path))
            if item_key == target_key:
                return item

    lowered = needle.lower()
    for item in candidates:
        if item["name"].lower() == lowered or str(item.get("relPath", "")).lower() == lowered:
            return item
    for item in candidates:
        if item["name"].lower() == Path(needle).name.lower():
            return item
    if path.is_file():
        # Not in any scanned root, but the file exists: describe it minimally.
        try:
            return {
                "name": path.name,
                "path": str(path),
                "role": role or "",
                "sizeBytes": path.stat().st_size,
                "precision": infer_precision(path.name),
                "quant": infer_quant(path.name),
            }
        except OSError:
            return None
    return None


def _engine_can_resolve(catalog: dict[str, Any], value: str, role: str) -> bool:
    """Whether the engine itself can open this spec value.

    ``--checkpoint`` / ``--lora`` accept an absolute path; anything relative is
    joined onto ``<role dir>/<name>`` beside each configured model root
    (``TELA_MODELS`` and ``COMFYUI_MODELS``) with no recursion. The engine
    searches all of those roots, so validation must check them all too.
    """
    text = str(value or "").strip()
    if not text:
        return True
    path = Path(text).expanduser()
    if path.is_absolute() or path.drive:
        return path.is_file()
    root_texts = [str(item) for item in (catalog.get("roots") or []) if str(item or "").strip()]
    if not root_texts:
        root_text = str(catalog.get("root") or "").strip()
        if root_text:
            root_texts = [root_text]
    if not root_texts:
        return True
    dirs = ROLE_DIRS.get(role) or tuple(d for names in ROLE_DIRS.values() for d in names)
    for root_text in root_texts:
        root = Path(root_text).expanduser()
        if any((root / dirname / text).is_file() for dirname in dirs):
            return True
    return False


def _unresolvable(
    catalog: dict[str, Any], value: str, role: str, field_name: str, label: str
) -> dict[str, Any] | None:
    """Describe a model value the catalog knows but the engine cannot reach."""
    if find_model(catalog, value, role) is None:
        return {
            "field": field_name,
            "value": value,
            "role": role,
            "label": label,
        }
    if _engine_can_resolve(catalog, value, role):
        return None
    return {
        "field": field_name,
        "value": value,
        "role": role,
        "label": label,
        "reason": "relative",
    }


def missing_models(
    spec: dict[str, Any], catalog: dict[str, Any] | None
) -> list[dict[str, Any]]:
    if catalog is None:
        return []
    missing: list[dict[str, Any]] = []
    model = spec.get("model") or {}
    checkpoint = str(model.get("checkpoint") or "").strip()
    preset = str(model.get("preset") or "").strip()
    if not checkpoint and not preset:
        missing.append(
            {
                "field": "model.checkpoint",
                "value": "",
                "role": "diffusion",
                "label": "未选择 checkpoint 或 preset",
            }
        )
    elif checkpoint:
        problem = _unresolvable(
            catalog, checkpoint, "diffusion", "model.checkpoint", checkpoint
        )
        if problem:
            missing.append(problem)
    for index, lora in enumerate(model.get("loras") or []):
        path = str(lora.get("path") or "").strip()
        if not path or path == "none":
            continue
        problem = _unresolvable(catalog, path, "lora", f"model.loras.{index}.path", path)
        if problem:
            missing.append(problem)
    dwd = str(model.get("dwdAdapter") or "").strip()
    if dwd:
        problem = _unresolvable(catalog, dwd, "diffusion", "model.dwdAdapter", dwd)
        if problem:
            missing.append(problem)
    image_vae = str(model.get("imageVae") or "").strip()
    if image_vae and image_vae not in {"auto", "off"}:
        problem = _unresolvable(catalog, image_vae, "vae", "model.imageVae", image_vae)
        if problem:
            missing.append(problem)
    # V100 profiles pass component paths explicitly to tela, so they do not need
    # to be present under the fixed-name catalog roles. Verify that each value
    # resolves either as an absolute file or as a bare name under a configured
    # model root (the engine accepts both).
    for key, field, role in (
        ("textEncoder", "model.textEncoder", "text_encoder"),
        ("videoVae", "model.videoVae", "vae"),
        ("videoVaeDecode", "model.videoVaeDecode", "vae"),
        ("audioVae", "model.audioVae", "vae"),
    ):
        value = str(model.get(key) or "").strip()
        if not value:
            continue
        if catalog is None:
            if not Path(value).expanduser().is_file():
                missing.append(
                    {"field": field, "value": value, "role": "file", "label": f"找不到文件：{value}"}
                )
            continue
        problem = _unresolvable(catalog, value, role, field, value)
        if problem:
            missing.append(problem)
    return missing
