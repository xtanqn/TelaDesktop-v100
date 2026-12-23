"""Reusable specs: user presets on disk plus read-only built-in examples.

A preset is *just a spec*, so loading one is the same operation as loading a draft
and both go through ``prepare_spec`` afterwards. Built-ins live in code (not in
``config/``) so they cannot be edited away and always match the current
``MODE_IDS`` / default-spec shape.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .drafts import DRAFT_ID_RE
from .spec import default_spec
from .util import atomic_write_json, now_iso, read_json

MAX_PRESET_BYTES = 512 * 1024

BUILTIN_PREFIX = "example:"


class PresetError(ValueError):
    """A user-correctable preset problem."""

    def __init__(self, message: str, code: str = "PRESET_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def _example(
    preset_id: str, title: str, description: str, mode: str, **sections: dict[str, Any]
) -> dict[str, Any]:
    spec = default_spec(mode)
    for section, values in sections.items():
        spec.setdefault(section, {}).update(values)
    return {
        "id": preset_id,
        "title": title,
        "description": description,
        "mode": mode,
        "spec": spec,
        "builtin": True,
        "createdAt": "",
        "updatedAt": "",
    }


#: Built-in examples. They reference **no** media files, so they load on a machine
#: that has models but no assets yet.
BUILTIN_EXAMPLES: tuple[dict[str, Any], ...] = (
    _example(
        "example:t2v",
        "示例 · 文生视频（最省显存）",
        "320×320、73 帧、euler 4 步，第一次跑通引擎最稳的起点。",
        "t2v",
        sampling={"sampler": "euler", "steps": 4, "cfg": 1.0},
        # ``default_spec`` derives width/height from aspect+megapixels; the
        # legacy ``size`` expression is not part of the current spec shape.
        # 0.1 MP at 1:1 snaps to 320×320 on the 32 grid.
        output={"aspect": "1:1", "megapixels": 0.1, "frames": 73},
    ),
    _example(
        "example:i2v",
        "示例 · 单图动画",
        "选一张首帧图，生成 73 帧带语音的视频。",
        "i2v",
    ),
    _example(
        "example:fl2va",
        "示例 · 首尾帧",
        "首帧与尾帧约束中间过程，适合循环或过渡镜头。",
        "fl2va-keyframes",
    ),
    _example(
        "example:long-video",
        "示例 · 长视频 30 秒",
        "30 秒分窗渲染，提示词按窗口用 || 分段。",
        "long-video",
    ),
    _example(
        "example:image",
        "示例 · 4–8 MP 静图",
        "中等分辨率静图，适合快速迭代构图。",
        "image-4-8mp",
    ),
    _example(
        "example:v100-fp8",
        "V100 · FP8 · turbo 4步",
        "0.4mp/73f/seed666；绑定 V100 专版 FP8 检查点、convrot TE、SolVAE fp16。",
        "t2v",
        model={"profile": "v100-h3-fp8-turbo-4step", "checkpoint": "", "loras": []},
        output={"aspect": "16:9", "megapixels": 0.4, "width": 864, "height": 480, "durationS": 3, "frames": 73, "seed": 666},
        sampling={"sampler": "euler", "steps": 4, "cfg": 1.0, "shift": "12/3"},
        quant={"text": "w4a8", "dit": "bf16", "attn-dense": "sol", "vae-video-dec": "fp16"},
        memory={"vramBudget": "16gb"},
        accel={"spark": False},
        audio={"mode": "none", "path": ""},
    ),
    _example(
        "example:v100-int8",
        "V100 · INT8 · turbo 4步",
        "0.4mp/73f/seed666；绑定 V100 专版 INT8 hybrid 检查点与 SolVAE fp16 解码。",
        "t2v",
        model={"profile": "v100-h3-int8-turbo-4step", "checkpoint": "", "loras": []},
        output={"aspect": "16:9", "megapixels": 0.4, "width": 864, "height": 480, "durationS": 3, "frames": 73, "seed": 666},
        sampling={"sampler": "euler", "steps": 4, "cfg": 1.0, "shift": "12/3"},
        quant={"text": "w4a8", "dit": "bf16", "attn-dense": "sol", "vae-video-dec": "fp16"},
        memory={"vramBudget": "16gb"},
        accel={"spark": False},
        audio={"mode": "none", "path": ""},
    ),
    _example(
        "example:v100-int8-native",
        "V100 · INT8 原生 · turbo 4步",
        "0.4mp/73f/seed666；dit=int8 走 W8A16 cuBLASLt FP16 Tensor Core，1-byte 权重常驻显存。",
        "t2v",
        model={"profile": "v100-h3-int8-native-turbo-4step", "checkpoint": "", "loras": []},
        output={"aspect": "16:9", "megapixels": 0.4, "width": 864, "height": 480, "durationS": 3, "frames": 73, "seed": 666},
        sampling={"sampler": "euler", "steps": 4, "cfg": 1.0, "shift": "12/3"},
        quant={"text": "w4a8", "dit": "int8", "attn-dense": "sol", "vae-video-dec": "fp16"},
        memory={"vramBudget": "16gb"},
        accel={"spark": False},
        audio={"mode": "none", "path": ""},
    ),
)


def _public(preset: dict[str, Any]) -> dict[str, Any]:
    """Shallow copy so callers cannot mutate the module-level built-ins."""
    out = dict(preset)
    out["spec"] = json.loads(json.dumps(preset["spec"]))
    return out


def builtin_presets() -> list[dict[str, Any]]:
    return [_public(preset) for preset in BUILTIN_EXAMPLES]


def _is_builtin_id(value: Any) -> bool:
    return str(value or "").startswith(BUILTIN_PREFIX)


class PresetStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _path(self, preset_id: str) -> Path:
        if _is_builtin_id(preset_id):
            raise PresetError("内置示例只读", "PRESET_BUILTIN_READONLY")
        if not DRAFT_ID_RE.match(str(preset_id or "")):
            raise PresetError(f"配方标识不合法：{preset_id}", "PRESET_ID_INVALID")
        return self.root / f"{preset_id}.json"

    def list(self) -> list[dict[str, Any]]:
        items = builtin_presets()
        if self.root.is_dir():
            for path in sorted(self.root.glob("*.json")):
                raw = read_json(path, None)
                if not isinstance(raw, dict) or not isinstance(raw.get("spec"), dict):
                    continue
                items.append(
                    {
                        "id": path.stem,
                        "title": str(raw.get("title") or path.stem),
                        "description": "",
                        "mode": str((raw.get("spec") or {}).get("mode") or ""),
                        "spec": raw["spec"],
                        "builtin": False,
                        "createdAt": str(raw.get("createdAt") or ""),
                        "updatedAt": str(raw.get("updatedAt") or ""),
                    }
                )
        return items

    def get(self, preset_id: str) -> dict[str, Any]:
        for preset in self.list():
            if preset["id"] == preset_id:
                return preset
        raise PresetError(f"配方不存在：{preset_id}", "PRESET_NOT_FOUND")

    def save(self, preset_id: str, spec: Any, *, title: str = "") -> dict[str, Any]:
        path = self._path(preset_id)
        if not isinstance(spec, dict):
            raise PresetError("spec 必须是 JSON 对象", "PRESET_SPEC_INVALID")
        try:
            encoded = json.dumps(spec, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise PresetError(f"spec 无法序列化：{exc}", "PRESET_SPEC_INVALID") from exc
        if len(encoded) > MAX_PRESET_BYTES:
            raise PresetError("配方内容过大（上限 512 KB）", "PRESET_TOO_LARGE")
        self.root.mkdir(parents=True, exist_ok=True)
        existing = read_json(path, None)
        existing = existing if isinstance(existing, dict) else {}
        stamp = now_iso()
        atomic_write_json(
            path,
            {
                "schema": 1,
                "id": preset_id,
                "title": (title or "").strip() or str(existing.get("title") or "") or preset_id,
                "spec": spec,
                "createdAt": str(existing.get("createdAt") or "") or stamp,
                "updatedAt": stamp,
                "savedAtEpoch": time.time(),
            },
        )
        return self.get(preset_id)

    def delete(self, preset_id: str) -> bool:
        path = self._path(preset_id)
        if not path.is_file():
            raise PresetError(f"配方不存在：{preset_id}", "PRESET_NOT_FOUND")
        path.unlink()
        return True
