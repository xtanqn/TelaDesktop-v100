"""Model download manifest: which files tela needs, and where to get them.

The manifest ships with the app under ``resources/models/manifest.json`` and is
purely declarative. It never downloads anything by itself; ``downloader.py``
turns an entry into a resumable transfer. Keeping the data out of Python means
the list can be refreshed without touching the logic, and tests can inject a
small fixture manifest instead of the real 30 GB one.

Sizes are *approximate* on purpose: the real byte count comes from the HTTP
``Content-Length`` at download time. ``sha256`` may be empty, in which case the
download is verified by size only — an honest "unknown" rather than a made-up
hash that would reject a perfectly good file.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

from .util import read_json

MANIFEST_SCHEMA = 1
DEFAULT_REVISION = "main"
DEFAULT_ENDPOINT = "https://huggingface.co"

# Hugging Face supports ``{endpoint}/{repo}/resolve/{rev}/{file}`` for any hub
# host (hf-mirror.com and friends mirror this layout), so a mirror is just a
# different origin.
VALID_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
VALID_REPO = re.compile(r"^[A-Za-z0-9][\w.-]*/[\w.-]+$")
VALID_ROLES = {"diffusion", "text_encoder", "vae", "lora", "refmod"}


class ManifestError(Exception):
    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


def normalize_endpoint(value: str | None) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        return DEFAULT_ENDPOINT
    if not text.lower().startswith(("http://", "https://")):
        raise ManifestError("镜像地址必须以 http:// 或 https:// 开头", text[:200])
    return text


def download_url(repo: str, file: str, revision: str = DEFAULT_REVISION, endpoint: str = DEFAULT_ENDPOINT) -> str:
    """Build the resolve URL for one file in a Hugging Face repository."""
    clean = "/".join(part for part in str(file or "").replace("\\", "/").split("/") if part)
    return f"{normalize_endpoint(endpoint)}/{repo}/resolve/{revision or DEFAULT_REVISION}/{clean}?download=true"


def _coerce_entry(raw: dict[str, Any], default_revision: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ManifestError("清单条目必须是对象")
    model_id = str(raw.get("id") or "").strip()
    if not VALID_ID.match(model_id):
        raise ManifestError("清单条目 id 非法", model_id[:80])
    role = str(raw.get("role") or "").strip()
    if role not in VALID_ROLES:
        raise ManifestError(f"清单条目 {model_id} 的 role 非法", role)
    repo = str(raw.get("repo") or "").strip()
    if not VALID_REPO.match(repo):
        raise ManifestError(f"清单条目 {model_id} 的 repo 非法", repo[:120])
    file = str(raw.get("file") or "").strip().replace("\\", "/")
    if not file or ".." in file.split("/") or file.startswith("/"):
        raise ManifestError(f"清单条目 {model_id} 的 file 非法", file[:200])
    target = str(raw.get("target") or "").strip()
    if not target or ".." in target or "/" in target or "\\" in target:
        raise ManifestError(f"清单条目 {model_id} 的 target 非法", target[:120])
    try:
        size = int(raw.get("sizeBytes") or 0)
    except (TypeError, ValueError) as exc:
        raise ManifestError(f"清单条目 {model_id} 的 sizeBytes 非法") from exc
    if size < 0:
        raise ManifestError(f"清单条目 {model_id} 的 sizeBytes 非法", str(size))
    sha = str(raw.get("sha256") or "").strip().lower()
    if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ManifestError(f"清单条目 {model_id} 的 sha256 非法", sha[:80])
    return {
        "id": model_id,
        "role": role,
        "label": str(raw.get("label") or model_id),
        "repo": repo,
        "revision": str(raw.get("revision") or default_revision),
        "file": file,
        "target": target,
        "sizeBytes": size,
        "sha256": sha,
        "precision": str(raw.get("precision") or ""),
        "quantHint": dict(raw.get("quantHint") or {}),
        "arch": list(raw.get("arch") or []),
        "modes": list(raw.get("modes") or []),
        "packs": list(raw.get("packs") or []),
        "optional": bool(raw.get("optional")),
        "fixedName": bool(raw.get("fixedName")),
        "license": str(raw.get("license") or ""),
        "homepage": str(raw.get("homepage") or ""),
        # The engine only opens ``<role dir>/<basename>`` — one level, exact name.
        "fileName": file.rsplit("/", 1)[-1],
    }


def parse_manifest(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ManifestError("模型清单格式异常")
    schema = raw.get("schema")
    if schema != MANIFEST_SCHEMA:
        raise ManifestError("模型清单版本不受支持", f"schema={schema!r}")
    default_revision = str((raw.get("defaults") or {}).get("revision") or DEFAULT_REVISION)
    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw.get("models") or []:
        entry = _coerce_entry(item, default_revision)
        if entry["id"] in seen:
            raise ManifestError("模型清单里 id 重复", entry["id"])
        seen.add(entry["id"])
        models.append(entry)
    packs: dict[str, dict[str, Any]] = {}
    for key, pack in (raw.get("packs") or {}).items():
        pack_id = str(key)
        if not VALID_ID.match(pack_id):
            raise ManifestError("清单 pack id 非法", pack_id[:80])
        pack = pack if isinstance(pack, dict) else {}
        model_ids = [str(item) for item in (pack.get("modelIds") or [])]
        unknown = [item for item in model_ids if item not in seen]
        if unknown:
            raise ManifestError(f"清单 pack {pack_id} 引用了不存在的模型", "、".join(unknown))
        packs[pack_id] = {
            "id": pack_id,
            "label": str(pack.get("label") or pack_id),
            "summary": str(pack.get("summary") or ""),
            "requiresArch": list(pack.get("requiresArch") or []),
            "modelIds": model_ids,
        }
    return {
        "schema": schema,
        "revision": str(raw.get("revision") or ""),
        "note": str(raw.get("note") or ""),
        "models": models,
        "packs": packs,
    }


def load_manifest(path: Path) -> dict[str, Any]:
    raw = read_json(path, None)
    if raw is None:
        raise ManifestError("找不到模型清单", str(path))
    return parse_manifest(raw)


def recommend_pack(
    manifest: dict[str, Any],
    *,
    vram_total_mb: int | None = None,
    arch: str = "",
) -> str:
    """Pick the pack that fits the GPU.

    Thresholds mirror design.md §6.5.4: Blackwell cards with a lot of VRAM get
    the NVFP4 pack (native FP4 is the whole point of those parts), mid-range
    cards the standard pack, and anything smaller the minimal pack. An
    unknown VRAM count falls back to ``standard`` only if the card is Blackwell
    with enough memory; otherwise the conservative minimal pack.
    """
    packs = manifest.get("packs") or {}
    b = int(vram_total_mb or 0)
    is_blackwell = arch in {"sm_120", "sm_121"}
    if b >= 46000 and is_blackwell and "nvfp4" in packs:
        return "nvfp4"
    if b >= 16000 and "standard" in packs:
        return "standard"
    if b >= 6000 and "minimal" in packs:
        return "minimal"
    return "minimal" if "minimal" in packs else next(iter(packs), "")


def models_for_pack(manifest: dict[str, Any], pack_id: str) -> list[dict[str, Any]]:
    pack = (manifest.get("packs") or {}).get(pack_id)
    if not pack:
        return []
    wanted = set(pack.get("modelIds") or [])
    return [item for item in manifest.get("models") or [] if item["id"] in wanted]


def requirable_models(manifest: dict[str, Any]) -> Iterable[dict[str, Any]]:
    for item in manifest.get("models") or []:
        if not item.get("optional"):
            yield item
