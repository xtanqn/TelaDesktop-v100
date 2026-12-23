"""Spec drafts persisted as one JSON file per draft under ``config/specs``."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .util import atomic_write_json, now_iso, read_json

DRAFT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
# Windows reserves these device names for any extension.
RESERVED = {"con", "prn", "aux", "nul", "com1", "com2", "com3", "com4", "lpt1", "lpt2", "lpt3"}
MAX_SPEC_BYTES = 2 * 1024 * 1024


class DraftError(ValueError):
    """A user-correctable draft problem."""

    def __init__(self, message: str, code: str = "DRAFT_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def valid_draft_id(value: Any) -> bool:
    text = str(value or "")
    if not DRAFT_ID_RE.match(text):
        return False
    return text.split(".")[0].lower() not in RESERVED


def _sanitize_id(value: Any) -> str:
    if not valid_draft_id(value):
        raise DraftError(f"草稿标识不合法：{value}", "DRAFT_ID_INVALID")
    return str(value)


def _sort_key(entry: dict[str, Any], path: Path) -> tuple[float, str]:
    """Prefer the stored epoch; fall back to mtime for hand-written drafts."""
    raw = entry.get("savedAtEpoch")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw), path.stem
    try:
        return path.stat().st_mtime, path.stem
    except OSError:
        return 0.0, path.stem


class DraftStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _path(self, draft_id: str) -> Path:
        return self.root / f"{_sanitize_id(draft_id)}.json"

    def list(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in self.root.glob("*.json"):
            if not valid_draft_id(path.stem):
                continue
            raw = read_json(path, None)
            if not isinstance(raw, dict):
                continue
            spec = raw.get("spec") if isinstance(raw.get("spec"), dict) else {}
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            items.append(
                {
                    "id": path.stem,
                    "title": str(raw.get("title") or path.stem),
                    "mode": str(spec.get("mode") or ""),
                    "updatedAt": str(raw.get("updatedAt") or ""),
                    "createdAt": str(raw.get("createdAt") or ""),
                    "sizeBytes": size,
                    "_sort": _sort_key(raw, path),
                }
            )
        items.sort(key=lambda item: item["_sort"], reverse=True)
        for item in items:
            item.pop("_sort", None)
        return items

    def load(self, draft_id: str) -> dict[str, Any]:
        path = self._path(draft_id)
        raw = read_json(path, None)
        if not isinstance(raw, dict) or not isinstance(raw.get("spec"), dict):
            raise DraftError(f"草稿不存在或已损坏：{draft_id}", "DRAFT_NOT_FOUND")
        return {
            "id": path.stem,
            "title": str(raw.get("title") or path.stem),
            "spec": raw["spec"],
            "createdAt": str(raw.get("createdAt") or ""),
            "updatedAt": str(raw.get("updatedAt") or ""),
        }

    def save(self, draft_id: str, spec: Any, title: str = "") -> dict[str, Any]:
        if not isinstance(spec, dict):
            raise DraftError("spec 必须是 JSON 对象", "DRAFT_SPEC_INVALID")
        path = self._path(draft_id)
        try:
            encoded = json.dumps(spec, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise DraftError(f"spec 无法序列化：{exc}", "DRAFT_SPEC_INVALID") from exc
        if len(encoded) > MAX_SPEC_BYTES:
            raise DraftError("草稿内容过大（上限 2 MB）", "DRAFT_TOO_LARGE")
        existing = read_json(path, None) if path.is_file() else None
        if not isinstance(existing, dict):
            existing = {}
        stamp = now_iso()
        payload = {
            "schema": 1,
            "id": path.stem,
            "title": (title or "").strip() or str(existing.get("title") or "") or path.stem,
            "spec": spec,
            "createdAt": str(existing.get("createdAt") or "") or stamp,
            "updatedAt": stamp,
            "savedAtEpoch": time.time(),
        }
        atomic_write_json(path, payload)
        return {
            "id": path.stem,
            "title": payload["title"],
            "spec": spec,
            "createdAt": payload["createdAt"],
            "updatedAt": payload["updatedAt"],
        }

    def delete(self, draft_id: str) -> bool:
        path = self._path(draft_id)
        if not path.is_file():
            raise DraftError(f"草稿不存在：{draft_id}", "DRAFT_NOT_FOUND")
        path.unlink()
        return True
