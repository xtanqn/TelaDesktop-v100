# M1-A · Spec、模型扫描、命令构建与校验 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建立 M1 的后端权威层：把任意 JSON Spec 归一化成稳定结构，扫描本地模型，构建与 tela CLI 一致的 argv，执行 27 条硬约束校验，并通过只读 API 暴露给前端。

**Architecture:** 新增 `app/spec.py`（模式元数据、默认值、归一化）、`app/models.py`（模型根扫描与缺失检测）、`app/command.py`（Spec → argv）、`app/validate.py`（规则引擎）。`app/server.py` 只做参数解析、线程池调用与 JSON 信封，不承载业务逻辑。所有规则与命令构建都有 pytest 覆盖，不依赖 GPU 或真实引擎。

**Tech Stack:** Python 3.12+、FastAPI、pytest、标准库 `pathlib` / `re` / `tempfile` / `sqlite3`（本阶段不建库）。

> **实施记录（2026-12-07）：** Task 1 在代码质量复审后增加了恶意 JSON 防护、模式默认回退、部分宽高处理与 `_json_safe`；Task 3 增加了 `format_mask` 等格式化函数的容错；Task 4 增加 `_cuda_key` 兼容两段式 CUDA 上限，并补全未覆盖规则的测试。最终 `tests/` 共 **147 passed**，具体提交见主计划 Phase A 状态。

---

## 文件结构

| 文件 | 责任 |
|---|---|
| `app/spec.py` | Spec 版本、模式元数据、默认值、帧数/尺寸吸附、`prepare_spec` |
| `app/models.py` | 模型目录扫描、角色分组、精度推断、缺失文件检测 |
| `app/command.py` | `build_args`、命令展示/导出、预览信封 |
| `app/validate.py` | 27 条规则、`ValidationContext`、issue 汇总 |
| `app/server.py` | 新增 `/api/spec/*`、`/api/validate`、`/api/command/preview`、`/api/models*` |
| `tests/test_spec.py` | 归一化、吸附、默认值 |
| `tests/test_models.py` | 扫描、查找、缺失检测、缓存 |
| `tests/test_command.py` | 黄金 argv、格式化、预览 |
| `tests/test_validate.py` | 规则分级与修复 |
| `tests/test_api_spec.py` | API 形状与鉴权后的调用 |
| `README.md` | API 表新增行 |

---

## Task 1: Spec 归一化与模式默认值

**Files:**
- Create: `app/spec.py`
- Test: `tests/test_spec.py`

- [ ] **Step 1: 写失败测试 `tests/test_spec.py`**

```python
from __future__ import annotations

import pytest

from app.spec import (
    SpecError,
    default_spec,
    normalize_spec,
    prepare_spec,
    snap_dimension,
    snap_frames,
)


def test_snap_frames_keeps_valid_grid() -> None:
    assert snap_frames(1) == 1
    assert snap_frames(5) == 5
    assert snap_frames(73) == 73
    assert snap_frames(124) == 124


def test_snap_frames_moves_to_nearest_grid() -> None:
    assert snap_frames(0) == 1
    assert snap_frames(2) == 5
    assert snap_frames(72) == 73
    assert snap_frames(80) == 73
    assert snap_frames(82) == 90


def test_snap_dimension_rounds_to_32() -> None:
    assert snap_dimension(1280) == 1280
    assert snap_dimension(1281) == 1280
    assert snap_dimension(1296) == 1312
    assert snap_dimension(1) == 32


def test_default_spec_is_independent_copy() -> None:
    first = default_spec("ref2va-swap")
    second = default_spec("ref2va-swap")
    first["refs"].append({"id": "r1", "kind": "image", "path": "a.png"})
    assert second["refs"] == []


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(SpecError) as excinfo:
        default_spec("nope")
    assert excinfo.value.code == "SPEC_MODE_INVALID"


def test_prepare_infers_kind_and_assigns_ids() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "ref2va-swap",
            "refs": [
                {"path": "D:/assets/a.png"},
                {"path": "D:/assets/b.mp4"},
                {"path": "D:/assets/c.wav"},
            ],
        }
    )
    assert [ref["kind"] for ref in spec["refs"]] == ["image", "video", "audio"]
    assert [ref["id"] for ref in spec["refs"]] == ["r1", "r2", "r3"]


def test_prepare_snaps_frames_and_reports_info() -> None:
    spec, issues = prepare_spec({"mode": "i2v", "output": {"frames": 72}})
    assert spec["output"]["frames"] == 73
    codes = [issue["code"] for issue in issues]
    assert "V03_FRAMES_GRID" in codes
    assert all(issue["level"] == "info" for issue in issues if issue["code"] == "V03_FRAMES_GRID")


def test_prepare_snaps_explicit_dimensions() -> None:
    spec, issues = prepare_spec(
        {"mode": "i2v", "output": {"width": 1001, "height": 777}}
    )
    assert spec["output"]["width"] == 992
    assert spec["output"]["height"] == 768
    assert "size" not in spec["output"]
    assert "V04_DIM_MULTIPLE" in [issue["code"] for issue in issues]


def test_prepare_auto_branches_int4_lora() -> None:
    spec, issues = prepare_spec(
        {
            "mode": "ref2va-swap",
            "model": {
                "checkpoint": "minimax_h3_ref2va_int4.safetensors",
                "loras": [{"path": "swap.safetensors", "strength": 0.9}],
            },
        }
    )
    assert spec["model"]["loras"][0]["mode"] == "branch"
    assert "V13_LORA_BRANCH" in [issue["code"] for issue in issues]


def test_prepare_normalizes_audio_string() -> None:
    spec, _issues = prepare_spec({"mode": "ref2va-swap", "audio": "forced"})
    assert spec["audio"] == {"mode": "forced", "path": ""}


def test_normalize_spec_matches_prepare() -> None:
    raw = {"mode": "image-16mp", "output": {"frames": 9}}
    assert normalize_spec(raw)["output"]["frames"] == 1
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/test_spec.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'app.spec'`

- [ ] **Step 3: 写 `app/spec.py`**

```python
"""Canonical render spec: mode metadata, defaults, and normalization."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

SPEC_VERSION = 1
FRAME_STEP = 17
FRAME_BASE = 5
DIM_STEP = 32

MODE_IDS: tuple[str, ...] = (
    "ref2va-swap",
    "ref2va-multi",
    "i2v",
    "t2v",
    "fl2va-keyframes",
    "image-16mp",
    "image-4-8mp",
    "pih3-fast",
    "viggle-remake",
    "long-video",
    "storyboard",
    "inpaint",
    "refmod",
    "quantize",
)

IMAGE_MODES = frozenset({"image-16mp", "image-4-8mp"})
VIDEO_MODES = frozenset(MODE_IDS) - IMAGE_MODES - {"refmod", "quantize"}

MODE_META: dict[str, dict[str, Any]] = {
    "ref2va-swap": {
        "label": "角色替换 Ref2VA",
        "description": "用参考人物替换 guide 视频中的角色，保留动作与音频。",
        "output": "mp4",
        "p0": True,
        "requires": ["checkpoint", "refs"],
    },
    "ref2va-multi": {
        "label": "多参考合成",
        "description": "人物、道具、场景多图参考合成。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "refs"],
    },
    "i2v": {
        "label": "单图动画 I2V",
        "description": "以首帧图驱动生成视频，可自动生成语音。",
        "output": "mp4",
        "p0": True,
        "requires": ["checkpoint", "firstFrame"],
    },
    "t2v": {
        "label": "文生视频 + 语音",
        "description": "六段式提示词直接生成带语音的视频。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "prompt"],
    },
    "fl2va-keyframes": {
        "label": "首尾帧 FL2VA",
        "description": "首帧与尾帧约束生成视频。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "firstFrame"],
    },
    "image-16mp": {
        "label": "16.82 MP 静图",
        "description": "3552x4736 高分辨率静图生成。",
        "output": "png",
        "p0": True,
        "requires": ["checkpoint", "prompt"],
    },
    "image-4-8mp": {
        "label": "4–8 MP 静图",
        "description": "中等分辨率静图，适合快速迭代。",
        "output": "png",
        "p0": False,
        "requires": ["checkpoint", "prompt"],
    },
    "pih3-fast": {
        "label": "pi-H3 1.5 快速",
        "description": "4/2 步 DWD 快速生成。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "prompt"],
    },
    "viggle-remake": {
        "label": "Viggle Remake",
        "description": "源视频 + sheet / RefMod 重制。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "refs"],
    },
    "long-video": {
        "label": "长视频",
        "description": "分窗生成并混合，支持多窗口提示词。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "prompt"],
    },
    "storyboard": {
        "label": "故事板",
        "description": "多镜头 JSON 一次性渲染。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "shots"],
    },
    "inpaint": {
        "label": "局部重绘 / FaceFix",
        "description": "canvas + mask 局部重绘。",
        "output": "mp4",
        "p0": False,
        "requires": ["checkpoint", "canvas", "mask"],
    },
    "refmod": {
        "label": "RefMod 构建",
        "description": "从参考素材生成可复用参考潜变量。",
        "output": "safetensors",
        "p0": False,
        "requires": ["refs"],
    },
    "quantize": {
        "label": "量化",
        "description": "把 checkpoint 量化为 INT4 / NVFP4。",
        "output": "safetensors",
        "p0": False,
        "requires": ["input"],
    },
}

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
_SIZE_RE = re.compile(r"^\s*(\d+)\s*[xX*]\s*(\d+)\s*$")
_LOW_PRECISION = ("int4", "nvfp4", "w4a8", "w4a4")

QUANT_PARTS = (
    "dit",
    "attn",
    "attn-dense",
    "attn-sparse",
    "vae-video-enc",
    "vae-video-dec",
    "text",
)


class SpecError(ValueError):
    """A user-correctable spec problem."""

    def __init__(self, message: str, code: str = "SPEC_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def make_issue(
    code: str,
    rule_id: int,
    level: str,
    message: str,
    *,
    field: str = "",
    hint: str = "",
    fix: dict[str, Any] | None = None,
) -> dict[str, Any]:
    issue: dict[str, Any] = {
        "code": code,
        "ruleId": rule_id,
        "level": level,
        "message": message,
    }
    if field:
        issue["field"] = field
    if hint:
        issue["hint"] = hint
    if fix:
        issue["fix"] = fix
    return issue


def infer_kind(path: str) -> str:
    suffix = Path(str(path)).suffix.lower()
    if suffix in _AUDIO_EXTS:
        return "audio"
    if suffix in _VIDEO_EXTS:
        return "video"
    return "image"


def snap_frames(value: Any) -> int:
    try:
        frames = int(value)
    except (TypeError, ValueError):
        frames = FRAME_BASE
    if frames <= 1:
        return 1
    if frames < FRAME_BASE:
        return FRAME_BASE
    steps = round((frames - FRAME_BASE) / FRAME_STEP)
    return FRAME_STEP * max(0, steps) + FRAME_BASE


def is_valid_frames(value: Any) -> bool:
    try:
        frames = int(value)
    except (TypeError, ValueError):
        return False
    return frames == 1 or (frames >= FRAME_BASE and (frames - FRAME_BASE) % FRAME_STEP == 0)


def snap_dimension(value: Any) -> int:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return DIM_STEP
    return max(DIM_STEP, int(round(size / DIM_STEP)) * DIM_STEP)


def normalize_size_expr(value: str) -> str:
    match = _SIZE_RE.match(value or "")
    if not match:
        return str(value or "").strip()
    return f"{snap_dimension(match.group(1))}x{snap_dimension(match.group(2))}"


def _merge(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, dict):
        result = copy.deepcopy(base)
        for key, value in patch.items():
            result[key] = _merge(result[key], value) if key in result else copy.deepcopy(value)
        return result
    return copy.deepcopy(patch)


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _is_low_precision(name: str) -> bool:
    lowered = (name or "").lower()
    return any(token in lowered for token in _LOW_PRECISION)


def _base_spec() -> dict[str, Any]:
    return {
        "specVersion": SPEC_VERSION,
        "mode": "ref2va-swap",
        "engine": {"version": ""},
        "model": {
            "checkpoint": "",
            "preset": "",
            "loras": [],
            "dwdAdapter": "",
            "imageVae": "",
        },
        "refs": [],
        "firstFrame": "",
        "lastFrame": "",
        "refmods": [],
        "prompt": {"text": "", "negative": "", "fileMode": True},
        "output": {
            "dir": "",
            "name": "",
            "size": "0.92mp",
            "frames": 73,
            "seed": -1,
            "crf": 16,
            "pixFmt": "yuv420p",
        },
        "sampling": {
            "sampler": "lcm",
            "steps": 6,
            "cfg": 1.0,
            "shift": "12/3",
            "knots": "",
        },
        "quant": {},
        "accel": {},
        "memory": {},
        "audio": {"mode": "none", "path": ""},
        "inpaint": {},
        "storyboard": {"source": "inline", "filePath": "", "shots": []},
        "viggle": {"pins": "", "keyframeUntil": None, "remake": False},
        "advanced": {"extraArgs": []},
    }


def default_spec(mode: str = "ref2va-swap") -> dict[str, Any]:
    if mode not in MODE_IDS:
        raise SpecError(f"未知生成模式：{mode}", "SPEC_MODE_INVALID")
    spec = _base_spec()
    spec["mode"] = mode
    if mode in IMAGE_MODES:
        spec["output"].update({"frames": 1, "size": "3552x4736"})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "3/3"})
        spec["audio"] = {"mode": "none", "path": ""}
        spec["model"]["imageVae"] = "auto"
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "ref2va-swap":
        spec["audio"] = {"mode": "forced", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
    elif mode in {"i2v", "t2v"}:
        spec["output"].update({"frames": 73, "size": "0.92mp"})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
        spec["audio"] = {"mode": "generate", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "fl2va-keyframes":
        spec["output"].update({"frames": 124, "size": "0.92mp"})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
        spec["audio"] = {"mode": "generate", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
    elif mode == "pih3-fast":
        spec["output"].update({"frames": 73, "size": "0.92mp"})
        spec["sampling"].update({"sampler": "piflow", "steps": 4, "cfg": 1.0, "shift": "12/3"})
        spec["quant"] = {"dit": "w4a8"}
    return spec


def _normalize_loras(value: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in value or []:
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        lora: dict[str, Any] = {"path": path}
        if item.get("strength") is not None:
            lora["strength"] = _as_float(item.get("strength"), 1.0)
        mode = str(item.get("mode") or "").strip()
        if mode in {"fold", "branch", "ref", "none"}:
            lora["mode"] = mode
        result.append(lora)
    return result


def prepare_spec(raw: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Merge defaults, coerce types, snap frames/dimensions, and return notices."""
    if not isinstance(raw, dict):
        raise SpecError("spec 必须是 JSON 对象")
    mode = str(raw.get("mode") or "ref2va-swap").strip()
    spec = _merge(default_spec(mode), raw)
    issues: list[dict[str, Any]] = []
    spec["specVersion"] = SPEC_VERSION
    spec["mode"] = mode

    engine = spec.get("engine") if isinstance(spec.get("engine"), dict) else {}
    spec["engine"] = {"version": str(engine.get("version") or "")}

    model = spec.get("model") if isinstance(spec.get("model"), dict) else {}
    spec["model"] = {
        "checkpoint": str(model.get("checkpoint") or ""),
        "preset": str(model.get("preset") or ""),
        "loras": _normalize_loras(model.get("loras")),
        "dwdAdapter": str(model.get("dwdAdapter") or ""),
        "imageVae": str(model.get("imageVae") or ""),
    }
    if _is_low_precision(spec["model"]["checkpoint"]):
        for lora in spec["model"]["loras"]:
            if lora.get("path") and lora["path"] != "none" and not lora.get("mode"):
                lora["mode"] = "branch"
                issues.append(
                    make_issue(
                        "V13_LORA_BRANCH",
                        13,
                        "info",
                        f"LoRA {lora['path']} 已自动使用 branch 模式",
                        field="model.loras",
                        hint="INT4 / NVFP4 checkpoint 的 LoRA 必须走 branch。",
                        fix={"kind": "set", "label": "保持 branch", "value": "branch"},
                    )
                )

    refs: list[dict[str, Any]] = []
    for index, item in enumerate(spec.get("refs") or []):
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in {"image", "video", "audio"}:
            kind = infer_kind(path)
        ref: dict[str, Any] = {
            "id": str(item.get("id") or f"r{index + 1}"),
            "kind": kind,
            "path": path,
        }
        size_expr = str(item.get("sizeExpr") or "").strip()
        if size_expr:
            ref["sizeExpr"] = size_expr
        if item.get("pinnedIndex") is not None:
            ref["pinnedIndex"] = _as_int(item.get("pinnedIndex"), 0)
        refs.append(ref)
    spec["refs"] = refs

    refmods: list[dict[str, Any]] = []
    for item in spec.get("refmods") or []:
        if not isinstance(item, dict):
            continue
        ref = str(item.get("ref") or item.get("path") or "").strip()
        if not ref:
            continue
        entry: dict[str, Any] = {"ref": ref}
        if item.get("strength") is not None:
            entry["strength"] = _as_float(item.get("strength"), 1.0)
        if item.get("copies") is not None:
            entry["copies"] = _as_int(item.get("copies"), 1)
        refmods.append(entry)
    spec["refmods"] = refmods

    spec["firstFrame"] = str(spec.get("firstFrame") or "")
    spec["lastFrame"] = str(spec.get("lastFrame") or "")

    prompt = spec.get("prompt")
    if isinstance(prompt, str):
        prompt = {"text": prompt}
    if not isinstance(prompt, dict):
        prompt = {}
    spec["prompt"] = {
        "text": str(prompt.get("text") or ""),
        "negative": str(prompt.get("negative") or ""),
        "fileMode": True,
    }

    out = spec.get("output") if isinstance(spec.get("output"), dict) else {}
    frames = _as_int(out.get("frames"), 1 if mode in IMAGE_MODES else 73)
    fixed_frames = 1 if mode in IMAGE_MODES else snap_frames(frames)
    if fixed_frames != frames:
        issues.append(
            make_issue(
                "V03_FRAMES_GRID",
                3,
                "info",
                f"帧数 {frames} 已吸附到 {fixed_frames}",
                field="output.frames",
                hint="视频帧数必须是 1 或 17k+5（5, 22, 39, 56, 73, …）。",
                fix={"kind": "set", "label": f"使用 {fixed_frames}", "value": fixed_frames},
            )
        )
    out["frames"] = fixed_frames

    size = str(out.get("size") or "").strip()
    normalized_size = normalize_size_expr(size)
    if normalized_size != size:
        issues.append(
            make_issue(
                "V04_DIM_MULTIPLE",
                4,
                "info",
                f"尺寸 {size} 已吸附到 {normalized_size}",
                field="output.size",
                hint="宽高必须是 32 的倍数。",
                fix={"kind": "set", "label": f"使用 {normalized_size}", "value": normalized_size},
            )
        )
    out["size"] = normalized_size

    raw_width = _as_int(out.get("width"), 0)
    raw_height = _as_int(out.get("height"), 0)
    if raw_width > 0 or raw_height > 0:
        width = snap_dimension(raw_width or DIM_STEP)
        height = snap_dimension(raw_height or DIM_STEP)
        if (width, height) != (raw_width, raw_height):
            issues.append(
                make_issue(
                    "V04_DIM_MULTIPLE",
                    4,
                    "info",
                    f"宽高 {raw_width}x{raw_height} 已吸附到 {width}x{height}",
                    field="output.width",
                    hint="宽高必须是 32 的倍数。",
                    fix={"kind": "set", "label": "使用吸附后的宽高", "value": [width, height]},
                )
            )
        out["width"] = width
        out["height"] = height
        out.pop("size", None)
    else:
        out.pop("width", None)
        out.pop("height", None)

    out["dir"] = str(out.get("dir") or "")
    out["name"] = str(out.get("name") or "")
    out["seed"] = _as_int(out.get("seed"), -1)
    out["crf"] = _as_int(out.get("crf"), 16)
    out["pixFmt"] = str(out.get("pixFmt") or "yuv420p")
    spec["output"] = out

    sampling = spec.get("sampling") if isinstance(spec.get("sampling"), dict) else {}
    spec["sampling"] = {
        "sampler": str(sampling.get("sampler") or ""),
        "steps": _as_int(sampling.get("steps"), 0),
        "cfg": _as_float(sampling.get("cfg"), 1.0),
        "shift": str(sampling.get("shift") or ""),
        "knots": str(sampling.get("knots") or ""),
    }

    quant_raw = spec.get("quant") if isinstance(spec.get("quant"), dict) else {}
    spec["quant"] = {
        key: str(value)
        for key, value in quant_raw.items()
        if key in QUANT_PARTS and str(value or "").strip()
    }

    spec["accel"] = spec.get("accel") if isinstance(spec.get("accel"), dict) else {}
    spec["memory"] = spec.get("memory") if isinstance(spec.get("memory"), dict) else {}

    audio = spec.get("audio")
    if isinstance(audio, str):
        audio = {"mode": audio}
    if not isinstance(audio, dict):
        audio = {}
    audio_mode = str(audio.get("mode") or "none").lower()
    if audio_mode not in {"forced", "generate", "none", "file"}:
        audio_mode = "none"
    spec["audio"] = {"mode": audio_mode, "path": str(audio.get("path") or "")}

    spec["inpaint"] = spec.get("inpaint") if isinstance(spec.get("inpaint"), dict) else {}
    storyboard = spec.get("storyboard") if isinstance(spec.get("storyboard"), dict) else {}
    spec["storyboard"] = {
        "source": str(storyboard.get("source") or "inline"),
        "filePath": str(storyboard.get("filePath") or ""),
        "shots": storyboard.get("shots") if isinstance(storyboard.get("shots"), list) else [],
    }
    viggle = spec.get("viggle") if isinstance(spec.get("viggle"), dict) else {}
    spec["viggle"] = {
        "pins": str(viggle.get("pins") or ""),
        "keyframeUntil": viggle.get("keyframeUntil"),
        "remake": bool(viggle.get("remake")),
    }
    advanced = spec.get("advanced") if isinstance(spec.get("advanced"), dict) else {}
    extra = advanced.get("extraArgs")
    spec["advanced"] = {"extraArgs": [str(item) for item in extra] if isinstance(extra, list) else []}

    return spec, issues


def normalize_spec(raw: Any) -> dict[str, Any]:
    spec, _issues = prepare_spec(raw)
    return spec
```

- [ ] **Step 4: 运行测试，确认通过**

Run: `python -m pytest tests/test_spec.py -q`
Expected: `11 passed`

- [ ] **Step 5: 提交**

```powershell
git add app/spec.py tests/test_spec.py
git commit -m "M1-A: add canonical render spec normalization"
```

---

## Task 2: 模型目录扫描与缺失检测

**Files:**
- Create: `app/models.py`
- Test: `tests/test_models.py`

- [ ] **Step 1: 写失败测试 `tests/test_models.py`**

```python
from __future__ import annotations

from pathlib import Path

from app.models import ModelCatalog, find_model, missing_models, scan_models
from app.spec import prepare_spec


def _touch(path: Path, size: int = 16) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def test_scan_groups_models_by_role(tmp_path: Path) -> None:
    _touch(tmp_path / "diffusion_models" / "minimax_h3_int4.safetensors")
    _touch(tmp_path / "vae" / "image_vae.safetensors")
    _touch(tmp_path / "loras" / "swap.safetensors")
    catalog = scan_models(tmp_path)
    assert catalog["count"] == 3
    assert catalog["roles"]["diffusion"][0]["precision"] == "int4"
    assert catalog["roles"]["diffusion"][0]["quant"] == "w4a8"


def test_find_model_matches_name_and_absolute_path(tmp_path: Path) -> None:
    model = _touch(tmp_path / "diffusion_models" / "h3.safetensors")
    catalog = scan_models(tmp_path)
    assert find_model(catalog, "h3.safetensors", "diffusion")["path"] == str(model)
    assert find_model(catalog, str(model), "diffusion")["name"] == "h3.safetensors"


def test_missing_models_reports_checkpoint_lora_and_vae(tmp_path: Path) -> None:
    catalog = scan_models(tmp_path)
    spec, _ = prepare_spec(
        {
            "mode": "image-16mp",
            "model": {
                "checkpoint": "missing_dit.safetensors",
                "loras": [{"path": "missing_lora.safetensors"}],
                "imageVae": "missing_vae.safetensors",
            },
        }
    )
    missing = missing_models(spec, catalog)
    fields = {item["field"] for item in missing}
    assert fields == {"model.checkpoint", "model.loras.0.path", "model.imageVae"}


def test_model_catalog_reuses_cache(tmp_path: Path) -> None:
    catalog = ModelCatalog(lambda: tmp_path)
    first = catalog.scan()
    second = catalog.scan()
    assert first is second
    _touch(tmp_path / "loras" / "new.safetensors")
    refreshed = catalog.scan(refresh=True)
    assert refreshed["count"] == 1
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/test_models.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'app.models'`

- [ ] **Step 3: 写 `app/models.py`**

```python
"""Model root scanning and required-file checks."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .util import now_iso

MODEL_EXTS = {".safetensors", ".gguf", ".bin", ".pt", ".ckpt"}
ROLE_DIRS: dict[str, tuple[str, ...]] = {
    "diffusion": ("diffusion_models",),
    "text_encoder": ("text_encoders", "text_encoder"),
    "vae": ("vae",),
    "lora": ("loras", "lora"),
    "refmod": ("refmods",),
}
ROLE_LABELS = {
    "diffusion": "DiT / Checkpoint",
    "text_encoder": "文本编码器",
    "vae": "VAE",
    "lora": "LoRA",
    "refmod": "RefMod",
}
_PRECISION = re.compile(r"(nvfp4a8|nvfp4|w4a8|w4a4|int4|int8|bf16|fp16|fp32)", re.I)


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


def scan_models(root: Path) -> dict[str, Any]:
    root = Path(root).expanduser()
    roles: dict[str, list[dict[str, Any]]] = {key: [] for key in ROLE_DIRS}
    seen: set[str] = set()
    if root.is_dir():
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
                    roles[role].append(
                        {
                            "name": path.name,
                            "relPath": path.relative_to(root).as_posix(),
                            "path": str(path),
                            "role": role,
                            "sizeBytes": stat.st_size,
                            "precision": infer_precision(path.name),
                            "quant": infer_quant(path.name),
                            "modifiedAt": time.strftime(
                                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime)
                            ),
                        }
                    )
    for items in roles.values():
        items.sort(key=lambda item: item["name"].lower())
    count = sum(len(items) for items in roles.values())
    total = sum(item["sizeBytes"] for items in roles.values() for item in items)
    return {
        "root": str(root),
        "exists": root.is_dir(),
        "scannedAt": now_iso(),
        "roles": roles,
        "roleLabels": ROLE_LABELS,
        "count": count,
        "totalBytes": total,
    }


class ModelCatalog:
    def __init__(self, root_provider: Callable[[], Path], ttl: float = 10.0) -> None:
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
            self._data = scan_models(Path(self._root_provider()))
            self._at = now
            return self._data


def find_model(
    catalog: dict[str, Any] | None, value: str, role: str | None = None
) -> dict[str, Any] | None:
    needle = str(value or "").strip()
    if not needle or catalog is None:
        return None
    path = Path(needle).expanduser()
    if path.is_file():
        return {
            "name": path.name,
            "path": str(path),
            "role": role or "",
            "sizeBytes": path.stat().st_size,
            "precision": infer_precision(path.name),
            "quant": infer_quant(path.name),
        }
    roles = catalog.get("roles") or {}
    candidates: list[dict[str, Any]]
    if role and role in roles:
        candidates = list(roles[role])
    else:
        candidates = [item for items in roles.values() for item in items]
    lowered = needle.lower()
    for item in candidates:
        if item["name"].lower() == lowered or str(item.get("relPath", "")).lower() == lowered:
            return item
    for item in candidates:
        if item["name"].lower() == Path(needle).name.lower():
            return item
    return None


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
    elif checkpoint and find_model(catalog, checkpoint, "diffusion") is None:
        missing.append(
            {
                "field": "model.checkpoint",
                "value": checkpoint,
                "role": "diffusion",
                "label": checkpoint,
            }
        )
    for index, lora in enumerate(model.get("loras") or []):
        path = str(lora.get("path") or "").strip()
        if not path or path == "none":
            continue
        if find_model(catalog, path, "lora") is None:
            missing.append(
                {
                    "field": f"model.loras.{index}.path",
                    "value": path,
                    "role": "lora",
                    "label": path,
                }
            )
    dwd = str(model.get("dwdAdapter") or "").strip()
    if dwd and find_model(catalog, dwd) is None:
        missing.append(
            {"field": "model.dwdAdapter", "value": dwd, "role": "diffusion", "label": dwd}
        )
    image_vae = str(model.get("imageVae") or "").strip()
    if image_vae and image_vae not in {"auto", "off"} and find_model(catalog, image_vae, "vae") is None:
        missing.append(
            {"field": "model.imageVae", "value": image_vae, "role": "vae", "label": image_vae}
        )
    return missing
```

- [ ] **Step 4: 运行测试**

Run: `python -m pytest tests/test_models.py -q`
Expected: `4 passed`

- [ ] **Step 5: 提交**

```powershell
git add app/models.py tests/test_models.py
git commit -m "M1-A: scan model roots and detect missing files"
```

---

## Task 3: 命令构建器

**Files:**
- Create: `app/command.py`
- Test: `tests/test_command.py`

- [ ] **Step 1: 写失败测试 `tests/test_command.py`**

```python
from __future__ import annotations

from app.command import (
    build_args,
    format_command_line,
    format_lora,
    format_mask,
    preview_command,
)
from app.spec import prepare_spec


def test_ref2va_golden_argv() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "ref2va-swap",
            "model": {
                "checkpoint": "minimax_h3_ref2va_int4.safetensors",
                "loras": [{"path": "swap.safetensors", "strength": 0.9, "mode": "branch"}],
            },
            "refs": [
                {"kind": "image", "path": "D:/assets/dama.png", "sizeExpr": "0.92mp"},
                {"kind": "video", "path": "D:/assets/crush.mp4", "sizeExpr": "0.28mp"},
                {"kind": "audio", "path": "D:/assets/crush.wav"},
            ],
            "prompt": {"text": "subject_definitions: x"},
            "sampling": {"sampler": "lcm", "steps": 6, "cfg": 1.0, "shift": "12/3"},
            "output": {
                "dir": "D:/out",
                "name": "dama_crush_s42.mp4",
                "size": "0.92mp",
                "frames": 73,
                "seed": 42,
            },
            "audio": {"mode": "forced"},
            "quant": {"dit": "w4a8"},
        }
    )
    args = build_args(
        spec,
        prompt_path="D:/jobs/1/assets/prompt.txt",
        output_path="D:/out/dama_crush_s42.mp4",
    )
    assert args == [
        "render",
        "--checkpoint",
        "minimax_h3_ref2va_int4.safetensors",
        "--lora",
        "swap.safetensors:0.9:branch",
        "--ref",
        "D:/assets/dama.png:0.92mp",
        "--ref",
        "D:/assets/crush.mp4:0.28mp",
        "--ref",
        "D:/assets/crush.wav",
        "--prompt",
        "@D:/jobs/1/assets/prompt.txt",
        "--sampler",
        "lcm",
        "--steps",
        "6",
        "--cfg",
        "1",
        "--shift",
        "12/3",
        "--quant",
        "dit=w4a8",
        "--audio",
        "forced",
        "--size",
        "0.92mp",
        "--frames",
        "73",
        "--seed",
        "42",
        "--crf",
        "16",
        "--pix-fmt",
        "yuv420p",
        "--name",
        "dama_crush_s42.mp4",
        "-o",
        "D:/out/dama_crush_s42.mp4",
    ]


def test_image_mode_uses_single_frame() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "image-16mp",
            "model": {"checkpoint": "image_int4.safetensors"},
            "prompt": {"text": "a cat"},
            "output": {"dir": "D:/out", "name": "cat.png"},
        }
    )
    args = build_args(spec, prompt_path="p.txt", output_path="D:/out/cat.png")
    assert args[args.index("--frames") + 1] == "1"
    assert args[-2:] == ["-o", "D:/out/cat.png"]


def test_format_lora_default_strength_is_omitted() -> None:
    assert format_lora({"path": "a.safetensors", "strength": 1.0}) == "a.safetensors"


def test_format_lora_mode_forces_strength() -> None:
    assert format_lora({"path": "a.safetensors", "mode": "fold"}) == "a.safetensors:1:fold"


def test_format_lora_none() -> None:
    assert format_lora({"path": "none"}) == "none"


def test_format_mask_order_is_fixed() -> None:
    assert (
        format_mask({"mask": "m.png", "invert": True, "grow": 8, "feather": 12})
        == "m.png:invert:grow=8:feather=12"
    )


def test_preview_uses_job_placeholder() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "ref2va-swap",
            "model": {"checkpoint": "x.safetensors"},
            "prompt": {"text": "hi"},
        }
    )
    preview = preview_command(spec, engine_exe="tela.exe")
    assert preview["argv"][0] == "tela.exe"
    assert "@<jobDir>/assets/prompt.txt" in preview["argv"]
    assert "--prompt" in preview["ps1"]


def test_command_line_quotes_spaces() -> None:
    assert format_command_line(["tela.exe", "--name", "a b.mp4"]) == 'tela.exe --name "a b.mp4"'
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/test_command.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'app.command'`

- [ ] **Step 3: 写 `app/command.py`**

```python
"""Spec to tela argv. Never builds a shell string."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

QUANT_ORDER = (
    "dit",
    "attn",
    "attn-dense",
    "attn-sparse",
    "vae-video-enc",
    "vae-video-dec",
    "text",
)
_SAFE = re.compile(r"^[A-Za-z0-9_@%+=:,./\\-]+$")


def _add(argv: list[str], flag: str, value: Any) -> None:
    if value is None:
        return
    if isinstance(value, bool):
        text = "on" if value else "off"
    elif isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        text = _number(value)
    else:
        text = str(value)
    if not text:
        return
    argv.extend([flag, text])


def _number(value: Any) -> str:
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:g}"


def format_ref(ref: dict[str, Any]) -> str:
    path = str(ref.get("path") or "")
    size = str(ref.get("sizeExpr") or "").strip()
    return f"{path}:{size}" if size else path


def format_lora(lora: dict[str, Any]) -> str:
    path = str(lora.get("path") or "").strip()
    if not path:
        return ""
    if path == "none":
        return "none"
    mode = str(lora.get("mode") or "").strip()
    strength = lora.get("strength")
    if mode:
        return f"{path}:{_number(1.0 if strength is None else strength)}:{mode}"
    if strength is not None and float(strength) != 1.0:
        return f"{path}:{_number(strength)}"
    return path


def format_refmod(item: dict[str, Any]) -> str:
    ref = str(item.get("ref") or "")
    strength = item.get("strength")
    copies = item.get("copies")
    if copies is not None:
        return f"{ref}:{_number(1.0 if strength is None else strength)}:{int(copies)}"
    if strength is not None:
        return f"{ref}:{_number(strength)}"
    return ref


def format_mask(inpaint: dict[str, Any]) -> str:
    mask = str(inpaint.get("mask") or "").strip()
    if not mask:
        return ""
    modifiers: list[str] = []
    if inpaint.get("invert"):
        modifiers.append("invert")
    if inpaint.get("grow") is not None:
        modifiers.append(f"grow={int(inpaint['grow'])}")
    if inpaint.get("feather") is not None:
        modifiers.append(f"feather={int(inpaint['feather'])}")
    return mask + "".join(f":{modifier}" for modifier in modifiers)


def default_output_path(spec: dict[str, Any]) -> str | None:
    out = spec.get("output") or {}
    directory = str(out.get("dir") or "").strip()
    if not directory:
        return None
    name = str(out.get("name") or "").strip()
    suffix = ".png" if int(out.get("frames") or 1) == 1 else ".mp4"
    if not name:
        mode = str(spec.get("mode") or "render")
        name = f"{mode}_{out.get('seed', -1)}{suffix}"
    elif not Path(name).suffix:
        name += suffix
    return str(Path(directory) / name)


def build_args(
    spec: dict[str, Any],
    *,
    prompt_path: str,
    negative_path: str | None = None,
    output_path: str | None = None,
) -> list[str]:
    argv: list[str] = ["render"]
    model = spec.get("model") or {}

    _add(argv, "--checkpoint", model.get("checkpoint"))
    _add(argv, "--preset", model.get("preset"))
    for lora in model.get("loras") or []:
        token = format_lora(lora)
        if token:
            argv.extend(["--lora", token])
    _add(argv, "--dwd-adapter", model.get("dwdAdapter"))
    _add(argv, "--image-vae", model.get("imageVae"))

    for ref in spec.get("refs") or []:
        token = format_ref(ref)
        if token:
            argv.extend(["--ref", token])
    for item in spec.get("refmods") or []:
        argv.extend(["--refmod", format_refmod(item)])
    storyboard = spec.get("storyboard") or {}
    if storyboard.get("filePath"):
        argv.extend(["--shots", f"@{storyboard['filePath']}"])
    _add(argv, "--first-frame", spec.get("firstFrame"))
    _add(argv, "--last-frame", spec.get("lastFrame"))

    inpaint = spec.get("inpaint") or {}
    _add(argv, "--canvas", inpaint.get("canvas"))
    _add(argv, "--mask", format_mask(inpaint))
    _add(argv, "--denoise", inpaint.get("denoise"))
    _add(argv, "--diff-diffusion", inpaint.get("diffDiffusion"))
    if inpaint.get("facefix"):
        argv.append("--facefix")

    viggle = spec.get("viggle") or {}
    _add(argv, "--pins", viggle.get("pins"))
    _add(argv, "--keyframe-until", viggle.get("keyframeUntil"))
    if viggle.get("remake"):
        argv.extend(["--remake", "on"])

    argv.extend(["--prompt", f"@{prompt_path}"])
    negative = str((spec.get("prompt") or {}).get("negative") or "").strip()
    if negative and negative_path:
        argv.extend(["--prompt-neg", f"@{negative_path}"])

    sampling = spec.get("sampling") or {}
    for flag, key in (
        ("--sampler", "sampler"),
        ("--steps", "steps"),
        ("--cfg", "cfg"),
        ("--shift", "shift"),
        ("--knots", "knots"),
    ):
        _add(argv, flag, sampling.get(key))

    quant = spec.get("quant") or {}
    for part in QUANT_ORDER:
        value = quant.get(part)
        if value:
            argv.extend(["--quant", f"{part}={value}"])

    accel = spec.get("accel") or {}
    for flag, key in (
        ("--cuda-graph", "cudaGraph"),
        ("--ref-cache", "refCache"),
        ("--ref-tokens", "refTokens"),
        ("--ref-mask", "refMask"),
        ("--ref-vlm-drop", "refVlmDrop"),
        ("--qkv-chunk", "qkvChunk"),
    ):
        _add(argv, flag, accel.get(key))
    if accel.get("preloadCodecs") is True:
        argv.extend(["--preload-codecs", "on"])
    elif accel.get("preloadCodecs") is False:
        argv.extend(["--preload-codecs", "off"])
    _add(argv, "--encode-cache", accel.get("encodeCache"))

    memory = spec.get("memory") or {}
    for flag, key in (
        ("--vram-budget", "vramBudget"),
        ("--window-frames", "windowFrames"),
        ("--window-overlap", "windowOverlap"),
        ("--window-blend", "windowBlend"),
        ("--window-rope", "windowRope"),
    ):
        _add(argv, flag, memory.get(key))

    audio = spec.get("audio") or {}
    audio_mode = str(audio.get("mode") or "none")
    if audio_mode == "file":
        _add(argv, "--audio", audio.get("path"))
    else:
        _add(argv, "--audio", audio_mode)

    out = spec.get("output") or {}
    width = int(out.get("width") or 0)
    height = int(out.get("height") or 0)
    if width > 0 and height > 0:
        argv.extend(["--width", str(width), "--height", str(height)])
    else:
        _add(argv, "--size", out.get("size"))
    _add(argv, "--frames", out.get("frames"))
    _add(argv, "--seed", out.get("seed"))
    _add(argv, "--crf", out.get("crf"))
    _add(argv, "--pix-fmt", out.get("pixFmt"))
    _add(argv, "--name", out.get("name"))
    if output_path:
        argv.extend(["-o", output_path])

    return argv


def _quote(arg: str) -> str:
    if _SAFE.match(arg) and " " not in arg:
        return arg
    return '"' + arg.replace('"', '\\"') + '"'


def _ps_quote(arg: str) -> str:
    if _SAFE.match(arg) and " " not in arg:
        return arg
    return "'" + arg.replace("'", "''") + "'"


def _bat_quote(arg: str) -> str:
    if _SAFE.match(arg) and " " not in arg:
        return arg
    return '"' + arg.replace('"', '""').replace("%", "%%") + '"'


def format_command_line(argv: list[str]) -> str:
    return " ".join(_quote(arg) for arg in argv)


def format_ps1(argv: list[str]) -> str:
    return "& " + " ".join(_ps_quote(arg) for arg in argv) if argv else ""


def format_bat(argv: list[str]) -> str:
    return " ".join(_bat_quote(arg) for arg in argv)


def preview_command(
    spec: dict[str, Any],
    *,
    engine_exe: str = "tela.exe",
    job_dir: str = "<jobDir>",
) -> dict[str, Any]:
    prompt_path = f"{job_dir}/assets/prompt.txt"
    negative_path = f"{job_dir}/assets/prompt-neg.txt"
    output_path = default_output_path(spec)
    argv = [
        engine_exe,
        *build_args(
            spec,
            prompt_path=prompt_path,
            negative_path=negative_path,
            output_path=output_path,
        ),
    ]
    return {
        "argv": argv,
        "display": format_command_line(argv),
        "ps1": format_ps1(argv),
        "bat": format_bat(argv),
        "promptPath": prompt_path,
        "outputPath": output_path,
    }
```

- [ ] **Step 4: 运行测试**

Run: `python -m pytest tests/test_command.py -q`
Expected: `8 passed`

- [ ] **Step 5: 提交**

```powershell
git add app/command.py tests/test_command.py
git commit -m "M1-A: build tela argv and command preview"
```

---

## Task 4: 27 条硬约束校验

**Files:**
- Create: `app/validate.py`
- Test: `tests/test_validate.py`

- [ ] **Step 1: 写失败测试 `tests/test_validate.py`**

```python
from __future__ import annotations

from pathlib import Path

from app.spec import prepare_spec
from app.validate import ValidationContext, summarize, validate_spec


def _spec(raw: dict) -> dict:
    spec, _issues = prepare_spec(raw)
    return spec


def _codes(issues: list[dict]) -> set[str]:
    return {issue["code"] for issue in issues}


def test_first_and_last_frame_conflict_with_refs() -> None:
    spec = _spec(
        {
            "mode": "fl2va-keyframes",
            "firstFrame": "a.png",
            "refs": [{"kind": "image", "path": "b.png"}],
        }
    )
    issues = validate_spec(spec)
    assert "V06_FIRSTLAST_REF_CONFLICT" in _codes(issues)
    assert any(issue["level"] == "block" for issue in issues)


def test_first_frame_requires_five_frames() -> None:
    spec = _spec({"mode": "i2v", "firstFrame": "a.png", "output": {"frames": 1}})
    assert "V07_FIRSTLAST_MIN_FRAMES" in _codes(validate_spec(spec))


def test_negative_prompt_warns_when_cfg_is_one() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "sampling": {"cfg": 1.0},
            "prompt": {"text": "hi", "negative": "blur"},
        }
    )
    issues = validate_spec(spec)
    issue = next(item for item in issues if item["code"] == "V12_NEG_CFG")
    assert issue["level"] == "warn"
    assert issue["fix"]["kind"] == "clear"


def test_int4_lora_without_branch_blocks() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "model": {
                "checkpoint": "h3_int4.safetensors",
                "loras": [{"path": "swap.safetensors"}],
            },
        }
    )
    spec["model"]["loras"][0].pop("mode", None)
    assert "V13_LORA_BRANCH" in _codes(validate_spec(spec))


def test_lcm_without_lora_warns() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "sampling": {"sampler": "lcm", "steps": 6},
            "model": {"checkpoint": "x.safetensors"},
        }
    )
    assert "V14_LCM_NO_LORA" in _codes(validate_spec(spec))


def test_blackwell_rejects_w4a4() -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_120"}, "driverCudaCeiling": "13.5"}
    spec = _spec({"mode": "ref2va-swap", "quant": {"dit": "w4a4"}})
    issues = validate_spec(spec, ValidationContext(hardware=hardware))
    assert "V15_BLACKWELL_QUANT" in _codes(issues)


def test_non_blackwell_rejects_nvfp4() -> None:
    hardware = {"gpu": {"present": True, "smArch": "sm_89"}, "driverCudaCeiling": "13.5"}
    spec = _spec({"mode": "ref2va-swap", "quant": {"dit": "nvfp4"}})
    assert "V16_NVFP4_NON_BLACKWELL" in _codes(validate_spec(spec, ValidationContext(hardware=hardware)))


def test_shift_format_is_validated() -> None:
    spec = _spec({"mode": "ref2va-swap", "sampling": {"shift": "12-3"}})
    assert "V18_SHIFT_FORMAT" in _codes(validate_spec(spec))


def test_picture_reference_out_of_range_blocks() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "refs": [{"kind": "image", "path": "a.png"}],
            "prompt": {"text": "<Picture 2> walks in"},
        }
    )
    assert "V19_PICTURE_RANGE" in _codes(validate_spec(spec))


def test_ref2va_short_prompt_warns() -> None:
    spec = _spec({"mode": "ref2va-swap", "prompt": {"text": "a woman"}})
    assert "V20_PROMPT_SECTIONS" in _codes(validate_spec(spec))


def test_dialogue_without_tags_warns() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "audio": {"mode": "generate"},
            "prompt": {"text": "她开口说道 hello"},
        }
    )
    assert "V21_DIALOGUE_TAGS" in _codes(validate_spec(spec))


def test_window_overlap_blocks() -> None:
    spec = _spec(
        {
            "mode": "long-video",
            "memory": {"windowFrames": 141, "windowOverlap": 141},
        }
    )
    assert "V24_WINDOW_OVERLAP" in _codes(validate_spec(spec))


def test_long_video_without_window_warns() -> None:
    spec = _spec(
        {
            "mode": "long-video",
            "output": {"frames": 243},
            "memory": {"vramBudget": "auto"},
        }
    )
    assert "V25_LONG_VIDEO_VRAM" in _codes(validate_spec(spec))


def test_output_dir_is_created_and_writable(tmp_path: Path) -> None:
    spec = _spec(
        {
            "mode": "image-16mp",
            "output": {"dir": str(tmp_path / "out"), "name": "a.png"},
        }
    )
    issues = validate_spec(spec, ValidationContext(output_dir=tmp_path / "out"))
    assert "V23_OUTPUT_DIR" not in _codes(issues)
    assert (tmp_path / "out").is_dir()


def test_unknown_flag_blocks_when_capabilities_are_known() -> None:
    spec = _spec(
        {
            "mode": "ref2va-swap",
            "model": {"checkpoint": "x.safetensors"},
            "sampling": {"shift": "12/3"},
        }
    )
    capabilities = {"flags": ["--prompt", "--shift", "--frames"]}
    issues = validate_spec(spec, ValidationContext(capabilities=capabilities))
    assert "V27_FLAG_UNSUPPORTED" in _codes(issues)


def test_summarize_counts_levels() -> None:
    summary = summarize(
        [
            {"level": "block"},
            {"level": "warn"},
            {"level": "warn"},
            {"level": "info"},
        ]
    )
    assert summary == {"block": 1, "warn": 2, "info": 1, "ok": False, "total": 4}
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/test_validate.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'app.validate'`

- [ ] **Step 3: 写 `app/validate.py`**

```python
"""Authoritative hard-constraint validation for render specs."""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .command import build_args
from .models import missing_models
from .spec import make_issue
from .util import version_key

MIN_CUDA = "12.8"
SUPPORTED_SM = {"sm_86", "sm_89", "sm_120", "sm_121"}
BLACKWELL = {"sm_120", "sm_121"}
SIX_SECTIONS = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)
HIDDEN_FLAGS = {
    "--spark",
    "--spark-topk",
    "--spark-warmup",
    "--spark-min-rows",
    "--step-cache",
    "--step-cache-thresh",
}
SHIFT_RE = re.compile(r"^\d+(?:\.\d+)?/\d+(?:\.\d+)?$")
PICTURE_RE = re.compile(r"<Picture\s+(\d+)>", re.I)
DIALOGUE_RE = re.compile(r"(说话|唱歌|开口|台词|says|sings|dialogue)", re.I)


@dataclass
class ValidationContext:
    hardware: dict[str, Any] | None = None
    models: dict[str, Any] | None = None
    capabilities: dict[str, Any] | None = None
    serve_running: bool = False
    output_dir: Path | None = None
    extra_allowed_flags: set[str] = field(default_factory=set)


def _add(
    issues: list[dict[str, Any]],
    code: str,
    rule: int,
    level: str,
    message: str,
    *,
    field: str = "",
    hint: str = "",
    fix: dict[str, Any] | None = None,
) -> None:
    issues.append(make_issue(code, rule, level, message, field=field, hint=hint, fix=fix))


def _dedupe(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str]] = set()
    result: list[dict[str, Any]] = []
    for issue in issues:
        key = (issue.get("code", ""), issue.get("field", ""), issue.get("message", ""))
        if key in seen:
            continue
        seen.add(key)
        result.append(issue)
    return result


def summarize(issues: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"block": 0, "warn": 0, "info": 0}
    for issue in issues:
        level = issue.get("level")
        if level in counts:
            counts[level] += 1
    return {**counts, "ok": counts["block"] == 0, "total": sum(counts.values())}


def validate_spec(
    spec: dict[str, Any], ctx: ValidationContext | None = None
) -> list[dict[str, Any]]:
    ctx = ctx or ValidationContext()
    issues: list[dict[str, Any]] = []
    _rule_gpu(spec, ctx, issues)
    _rule_frames(spec, ctx, issues)
    _rule_dimensions(spec, ctx, issues)
    _rule_output_kind(spec, ctx, issues)
    _rule_firstlast_refs(spec, ctx, issues)
    _rule_mask_canvas(spec, ctx, issues)
    _rule_pins(spec, ctx, issues)
    _rule_negative_cfg(spec, ctx, issues)
    _rule_lora_precision(spec, ctx, issues)
    _rule_lcm_lora(spec, ctx, issues)
    _rule_quant_arch(spec, ctx, issues)
    _rule_vram_budget(spec, ctx, issues)
    _rule_shift(spec, ctx, issues)
    _rule_picture_refs(spec, ctx, issues)
    _rule_prompt_sections(spec, ctx, issues)
    _rule_dialogue(spec, ctx, issues)
    _rule_models(spec, ctx, issues)
    _rule_output_dir(spec, ctx, issues)
    _rule_window(spec, ctx, issues)
    _rule_long_video(spec, ctx, issues)
    _rule_serve(spec, ctx, issues)
    _rule_flags(spec, ctx, issues)
    return _dedupe(issues)


def _rule_gpu(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    if not ctx.hardware:
        return
    gpu = ctx.hardware.get("gpu") or {}
    sm_arch = str(gpu.get("smArch") or "")
    if not gpu.get("present") or sm_arch not in SUPPORTED_SM:
        _add(
            issues,
            "V01_GPU_ARCH",
            1,
            "block",
            "当前 GPU 不在 tela 支持范围",
            field="engine.version",
            hint="仅支持 RTX 30/40/50（sm_86 / sm_89 / sm_120 / sm_121）。",
            fix={"kind": "openSettings", "label": "查看硬件", "route": "#/settings/diagnostics"},
        )
        return
    ceiling = str(ctx.hardware.get("driverCudaCeiling") or "")
    if ceiling and version_key(ceiling) < version_key(MIN_CUDA):
        _add(
            issues,
            "V02_DRIVER_CUDA",
            2,
            "block",
            f"驱动最高支持 CUDA {ceiling}，需要 {MIN_CUDA}+",
            field="engine.version",
            hint="请升级 NVIDIA 驱动。",
            fix={
                "kind": "download",
                "label": "打开驱动下载页",
                "value": "https://www.nvidia.com/Download/index.aspx",
            },
        )


def _rule_frames(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    out = spec.get("output") or {}
    frames = out.get("frames")
    try:
        value = int(frames)
    except (TypeError, ValueError):
        value = 0
    if value != 1 and (value < 5 or (value - 5) % 17 != 0):
        _add(
            issues,
            "V03_FRAMES_GRID",
            3,
            "block",
            f"帧数 {frames} 不在 17k+5 网格上",
            field="output.frames",
            hint="使用 1 或 5, 22, 39, 56, 73, 90, …",
            fix={"kind": "set", "label": "吸附到合法帧数", "value": 73},
        )


def _rule_dimensions(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    out = spec.get("output") or {}
    for key in ("width", "height"):
        try:
            value = int(out.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value and value % 32:
            _add(
                issues,
                "V04_DIM_MULTIPLE",
                4,
                "block",
                f"{key} {value} 不是 32 的倍数",
                field=f"output.{key}",
                hint="宽高必须是 32 的倍数。",
                fix={"kind": "set", "label": "取整到 32 的倍数", "value": value - value % 32 or 32},
            )
    size = str(out.get("size") or "")
    match = re.match(r"^(\d+)x(\d+)$", size)
    if match:
        width, height = int(match.group(1)), int(match.group(2))
        if width % 32 or height % 32:
            _add(
                issues,
                "V04_DIM_MULTIPLE",
                4,
                "block",
                f"尺寸 {size} 不是 32 的倍数",
                field="output.size",
                hint="宽高必须是 32 的倍数。",
                fix={"kind": "set", "label": "取整到 32 的倍数", "value": f"{width - width % 32 or 32}x{height - height % 32 or 32}"},
            )


def _rule_output_kind(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    out = spec.get("output") or {}
    name = str(out.get("name") or "").lower()
    try:
        frames = int(out.get("frames") or 1)
    except (TypeError, ValueError):
        frames = 1
    is_image = name.endswith((".png", ".jpg", ".jpeg", ".webp"))
    is_video = name.endswith((".mp4", ".mov", ".mkv", ".webm"))
    if is_image and frames > 1:
        _add(
            issues,
            "V05_OUTPUT_KIND",
            5,
            "warn",
            "输出扩展名是图片，但 frames > 1",
            field="output.name",
            hint="tela 会按图片扩展名自动把 frames 设为 1。",
            fix={"kind": "set", "label": "把 frames 设为 1", "value": 1},
        )
    if is_video and frames == 1:
        _add(
            issues,
            "V05_OUTPUT_KIND",
            5,
            "warn",
            "输出扩展名是视频，但 frames = 1",
            field="output.name",
            hint="单帧视频通常应改用 .png；否则确认这是有意为之。",
            fix={"kind": "set", "label": "改为 .png", "value": name.rsplit(".", 1)[0] + ".png"},
        )


def _rule_firstlast_refs(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    refs = [ref for ref in spec.get("refs") or [] if ref.get("kind") in {"image", "video"}]
    has_keyframe = bool(spec.get("firstFrame") or spec.get("lastFrame"))
    if has_keyframe and refs:
        _add(
            issues,
            "V06_FIRSTLAST_REF_CONFLICT",
            6,
            "block",
            "首帧/尾帧不能与图片或视频参考同时使用",
            field="refs.0",
            hint="音频参考不受影响；请移除首尾帧或移除图片/视频参考。",
        )
    if has_keyframe:
        try:
            frames = int((spec.get("output") or {}).get("frames") or 1)
        except (TypeError, ValueError):
            frames = 1
        if frames < 5:
            _add(
                issues,
                "V07_FIRSTLAST_MIN_FRAMES",
                7,
                "block",
                "使用首帧/尾帧时 frames 至少为 5",
                field="output.frames",
                hint="首尾帧模式不能生成单帧。",
                fix={"kind": "set", "label": "改为 5", "value": 5},
            )


def _rule_mask_canvas(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    inpaint = spec.get("inpaint") or {}
    canvas = str(inpaint.get("canvas") or "").strip()
    mask = str(inpaint.get("mask") or "").strip()
    if mask and not canvas:
        _add(
            issues,
            "V08_MASK_WITHOUT_CANVAS",
            8,
            "block",
            "使用遮罩时必须提供 canvas",
            field="inpaint.canvas",
            hint="遮罩只在局部重绘时生效。",
        )
    if inpaint.get("facefix") and not (canvas and mask):
        _add(
            issues,
            "V09_FACEFIX_REQUIRES_CANVAS_MASK",
            9,
            "block",
            "FaceFix 需要 canvas 与 mask",
            field="inpaint.facefix",
            hint="FaceFix 只作用于局部重绘区域。",
        )
    denoise = inpaint.get("denoise")
    if denoise is not None:
        try:
            value = float(denoise)
        except (TypeError, ValueError):
            value = 1.0
        if value < 1.0 and not canvas:
            _add(
                issues,
                "V10_DENOISE_WITHOUT_CANVAS",
                10,
                "block",
                "denoise < 1.0 只在局部重绘时有效",
                field="inpaint.denoise",
                hint="没有 canvas 时请把 denoise 设为 1.0 或移除。",
                fix={"kind": "set", "label": "恢复 1.0", "value": 1.0},
            )


def _rule_pins(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    pins = str((spec.get("viggle") or {}).get("pins") or "").strip()
    if pins and (spec.get("firstFrame") or spec.get("lastFrame")):
        _add(
            issues,
            "V11_PINS_FIRSTLAST",
            11,
            "block",
            "--pins 不能与首帧/尾帧同时使用",
            field="viggle.pins",
            hint="Viggle Remake 与首尾帧是互斥分支。",
        )


def _rule_negative_cfg(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    sampling = spec.get("sampling") or {}
    try:
        cfg = float(sampling.get("cfg") or 1.0)
    except (TypeError, ValueError):
        cfg = 1.0
    negative = str((spec.get("prompt") or {}).get("negative") or "").strip()
    if cfg <= 1.0 and negative:
        _add(
            issues,
            "V12_NEG_CFG",
            12,
            "warn",
            "cfg ≤ 1.0 时负面提示词不会生效",
            field="prompt.negative",
            hint="要么提高 cfg，要么清空负面提示词。",
            fix={"kind": "clear", "label": "清空负面提示词", "value": ""},
        )


def _rule_lora_precision(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    checkpoint = str((spec.get("model") or {}).get("checkpoint") or "").lower()
    low_precision = any(token in checkpoint for token in ("int4", "nvfp4", "w4a8", "w4a4"))
    if not low_precision:
        return
    for index, lora in enumerate((spec.get("model") or {}).get("loras") or []):
        path = str(lora.get("path") or "").strip()
        if not path or path == "none":
            continue
        if lora.get("mode") != "branch":
            _add(
                issues,
                "V13_LORA_BRANCH",
                13,
                "block",
                f"LoRA {path} 必须使用 branch 模式",
                field=f"model.loras.{index}.mode",
                hint="INT4 / NVFP4 checkpoint 的 LoRA 必须走 branch。",
                fix={"kind": "set", "label": "改为 branch", "value": "branch"},
            )


def _rule_lcm_lora(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    sampling = spec.get("sampling") or {}
    try:
        steps = int(sampling.get("steps") or 0)
    except (TypeError, ValueError):
        steps = 0
    loras = [
        lora
        for lora in (spec.get("model") or {}).get("loras") or []
        if str(lora.get("path") or "") not in {"", "none"}
    ]
    if str(sampling.get("sampler") or "") == "lcm" and steps <= 6 and not loras:
        _add(
            issues,
            "V14_LCM_NO_LORA",
            14,
            "warn",
            "6 步 lcm 且没有挂 LoRA，质量与成功率可能偏低",
            field="sampling.sampler",
            hint="建议改用 25 步 euler，或挂载适配 LoRA。",
            fix={"kind": "set", "label": "改用 euler / 25 步", "value": {"sampler": "euler", "steps": 25}},
        )


def _rule_quant_arch(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    if not ctx.hardware:
        return
    sm_arch = str((ctx.hardware.get("gpu") or {}).get("smArch") or "")
    if not sm_arch:
        return
    quant = spec.get("quant") or {}
    if sm_arch in BLACKWELL:
        if quant.get("dit") == "w4a4" or quant.get("vae-video-dec") == "int4":
            _add(
                issues,
                "V15_BLACKWELL_QUANT",
                15,
                "block",
                "Blackwell 不支持 w4a4 或 vae-video-dec=int4",
                field="quant.dit",
                hint="Blackwell 请使用 nvfp4 / nvfp4a8；int4 解码仅 sm_86/89 支持。",
                fix={"kind": "set", "label": "改用 nvfp4", "value": "nvfp4"},
            )
        return
    values = [str(value) for value in quant.values()]
    if any(value.startswith("nvfp4") for value in values) or quant.get("attn") == "fp4":
        _add(
            issues,
            "V16_NVFP4_NON_BLACKWELL",
            16,
            "block",
            f"{sm_arch} 不支持 NVFP4 / attn=fp4",
            field="quant.dit",
            hint="NVFP4 仅 sm_120 / sm_121 可用；请改用 INT4 / INT8。",
            fix={"kind": "set", "label": "改用 w4a8", "value": "w4a8"},
        )


def _rule_vram_budget(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    budget = str((spec.get("memory") or {}).get("vramBudget") or "").lower()
    if budget not in {"6gb", "8gb"}:
        return
    checkpoint = str((spec.get("model") or {}).get("checkpoint") or "").lower()
    dit = str((spec.get("quant") or {}).get("dit") or "").lower()
    if dit in {"w4a8", "w4a4"} or "int4" in checkpoint:
        return
    _add(
        issues,
        "V17_LOW_VRAM_INT4",
        17,
        "warn",
        f"{budget} 预算建议使用 INT4 w4a8 checkpoint",
        field="quant.dit",
        hint="当前 checkpoint 可能超出预算，容易 OOM。",
        fix={"kind": "set", "label": "改用 w4a8", "value": "w4a8"},
    )


def _rule_shift(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    shift = str((spec.get("sampling") or {}).get("shift") or "").strip()
    if shift and not SHIFT_RE.match(shift):
        _add(
            issues,
            "V18_SHIFT_FORMAT",
            18,
            "block",
            f"shift {shift} 不是 V/A 格式",
            field="sampling.shift",
            hint="示例：12/3、6/3、3/3。",
            fix={"kind": "set", "label": "改为 12/3", "value": "12/3"},
        )


def _rule_picture_refs(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    refs = [ref for ref in spec.get("refs") or [] if ref.get("kind") in {"image", "video"}]
    text = str((spec.get("prompt") or {}).get("text") or "")
    for match in PICTURE_RE.finditer(text):
        index = int(match.group(1))
        if index < 1 or index > len(refs):
            _add(
                issues,
                "V19_PICTURE_RANGE",
                19,
                "block",
                f"提示词引用了 <Picture {index}>，但只有 {len(refs)} 个图片/视频槽",
                field="prompt.text",
                hint="删除越界引用，或补充素材槽。",
            )


def _rule_prompt_sections(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    if not str(spec.get("mode") or "").startswith("ref2va"):
        return
    text = str((spec.get("prompt") or {}).get("text") or "")
    present = sum(1 for section in SIX_SECTIONS if section in text)
    if len(text) < 200 or present < 3:
        _add(
            issues,
            "V20_PROMPT_SECTIONS",
            20,
            "warn",
            "Ref2VA 提示词过短或缺少六段结构",
            field="prompt.text",
            hint="短提示词容易被 guide 视频覆盖；建议使用六段式模板。",
            fix={"kind": "set", "label": "插入六段骨架", "value": "\n".join(f"{name}: " for name in SIX_SECTIONS)},
        )


def _rule_dialogue(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    text = str((spec.get("prompt") or {}).get("text") or "")
    audio_mode = str((spec.get("audio") or {}).get("mode") or "none")
    if audio_mode in {"forced", "generate"} and DIALOGUE_RE.search(text) and "<d>" not in text:
        _add(
            issues,
            "V21_DIALOGUE_TAGS",
            21,
            "warn",
            "提示词包含说话/唱歌描述，但没有 <d>[语言] … </d> 台词标签",
            field="prompt.text",
            hint="没有台词标签时音频可能生成乱码。",
        )


def _rule_models(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    for item in missing_models(spec, ctx.models):
        _add(
            issues,
            "V22_MODEL_MISSING",
            22,
            "block",
            f"缺少模型文件：{item['label'] or item['value']}",
            field=item["field"],
            hint=f"角色：{item['role']}",
            fix={
                "kind": "openSettings",
                "label": "打开模型路径设置",
                "route": "#/settings/paths",
            },
        )


def _estimate_bytes(spec: dict[str, Any]) -> int:
    out = spec.get("output") or {}
    try:
        frames = int(out.get("frames") or 1)
    except (TypeError, ValueError):
        frames = 1
    if frames == 1:
        return 20 * 1024**2
    return int(max(10 * 1024**2, frames / 24.0 * 2 * 1024**2))


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=str(path), prefix=".tela-probe-", delete=True):
            return True
    except OSError:
        return False


def _rule_output_dir(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    raw = str((spec.get("output") or {}).get("dir") or "").strip()
    target = Path(raw).expanduser() if raw else ctx.output_dir
    if target is None:
        return
    if not _writable(target):
        _add(
            issues,
            "V23_OUTPUT_DIR",
            23,
            "block",
            "输出目录不可写",
            field="output.dir",
            hint="换一个当前用户可写的目录。",
            fix={"kind": "openSettings", "label": "更换输出目录", "route": "#/settings/paths"},
        )
        return
    try:
        usage = shutil.disk_usage(target)
    except OSError:
        return
    estimate = _estimate_bytes(spec)
    if usage.free < estimate:
        _add(
            issues,
            "V23_OUTPUT_DIR",
            23,
            "block",
            f"磁盘剩余空间不足（需要约 {estimate // (1024**2)} MB）",
            field="output.dir",
            hint="清理磁盘或更换输出目录。",
        )
    elif usage.free < 2 * 1024**3:
        _add(
            issues,
            "V23_OUTPUT_DIR",
            23,
            "warn",
            "磁盘剩余空间低于 2 GB",
            field="output.dir",
            hint="长视频可能写满磁盘。",
        )


def _rule_window(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    memory = spec.get("memory") or {}
    try:
        frames = int(memory.get("windowFrames") or 0)
        overlap = int(memory.get("windowOverlap") or 0)
    except (TypeError, ValueError):
        return
    if frames > 0 and overlap >= frames:
        _add(
            issues,
            "V24_WINDOW_OVERLAP",
            24,
            "block",
            "window-overlap 必须小于 window-frames",
            field="memory.windowOverlap",
            hint=f"当前 window-frames={frames}，overlap={overlap}。",
            fix={"kind": "set", "label": "改为 1/3 窗口", "value": max(0, frames // 3)},
        )


def _rule_long_video(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    out = spec.get("output") or {}
    memory = spec.get("memory") or {}
    try:
        frames = int(out.get("frames") or 1)
        window = int(memory.get("windowFrames") or 0)
    except (TypeError, ValueError):
        return
    budget = str(memory.get("vramBudget") or "auto")
    if frames > 209 and window == 0 and budget in {"", "auto"}:
        _add(
            issues,
            "V25_LONG_VIDEO_VRAM",
            25,
            "warn",
            f"{frames} 帧长视频未开窗，显存风险较高",
            field="memory.windowFrames",
            hint="建议设置 window-frames / overlap，或选择 6–12 GB 预算。",
            fix={"kind": "set", "label": "启用 warmup:4:5 窗口", "value": 141},
        )


def _rule_serve(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    if not ctx.serve_running:
        return
    _add(
        issues,
        "V26_SERVE_RUNNING",
        26,
        "warn",
        "tela serve 正在运行，本地渲染会争抢显存",
        field="engine.version",
        hint="建议先停止 serve，或改为调用 serve API。",
        fix={"kind": "switchMode", "label": "查看服务", "route": "#/serve"},
    )


def _rule_flags(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    if not ctx.capabilities:
        return
    flags = set(ctx.capabilities.get("flags") or [])
    if not flags:
        return
    allowed = flags | {"--checkpoint"} | set(ctx.extra_allowed_flags)
    args = build_args(
        spec,
        prompt_path="<preview>/prompt.txt",
        negative_path="<preview>/prompt-neg.txt",
    )
    missing = sorted(
        {
            token
            for token in args
            if token.startswith("--") and token not in allowed and token not in HIDDEN_FLAGS
        }
    )
    for flag in missing:
        _add(
            issues,
            "V27_FLAG_UNSUPPORTED",
            27,
            "block",
            f"当前引擎不支持参数 {flag}",
            field="engine.version",
            hint="升级 tela，或在参数面板移除该选项。",
        )
```

- [ ] **Step 4: 运行测试**

Run: `python -m pytest tests/test_validate.py -q`
Expected: `16 passed`

- [ ] **Step 5: 提交**

```powershell
git add app/validate.py tests/test_validate.py
git commit -m "M1-A: implement 27 hard-constraint validation rules"
```

---

## Task 5: 接入本地 API

**Files:**
- Modify: `app/server.py:1-40`（imports）
- Modify: `app/server.py:91-100`（payload models）
- Modify: `app/server.py:205-228`（`AppContext`）
- Modify: `app/server.py:325-500`（新增路由，放在 engine 路由之后）
- Test: `tests/test_api_spec.py`

- [ ] **Step 1: 写失败测试 `tests/test_api_spec.py`**

```python
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import server as server_module
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.server import AppContext, create_app
from app.services import EngineService
from tests.test_server import TOKEN, fake_hardware


@pytest.fixture()
def client_env(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    settings.update(
        {
            "paths": {
                "models": str(tmp_path / "models"),
                "output": str(tmp_path / "out"),
                "cache": str(tmp_path / "cache"),
            }
        }
    )
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=TOKEN,
        port=8793,
    )
    with TestClient(create_app(ctx)) as client:
        client.get("/")
        yield client, ctx, tmp_path


def test_spec_modes(client_env) -> None:
    client, _ctx, _tmp = client_env
    body = client.get("/api/spec/modes").json()
    ids = {mode["id"] for mode in body["modes"]}
    assert {"ref2va-swap", "i2v", "image-16mp"} <= ids


def test_spec_defaults(client_env) -> None:
    client, _ctx, _tmp = client_env
    body = client.get("/api/spec/defaults?mode=image-16mp").json()
    assert body["spec"]["output"]["frames"] == 1
    assert body["spec"]["output"]["size"] == "3552x4736"


def test_validate_endpoint_returns_block(client_env) -> None:
    client, _ctx, _tmp = client_env
    response = client.post(
        "/api/validate",
        json={"spec": {"mode": "i2v", "firstFrame": "a.png", "output": {"frames": 1}}},
    )
    assert response.status_code == 200
    body = response.json()
    assert "V07_FIRSTLAST_MIN_FRAMES" in {issue["code"] for issue in body["issues"]}
    assert body["summary"]["ok"] is False


def test_command_preview_endpoint(client_env) -> None:
    client, _ctx, _tmp = client_env
    response = client.post(
        "/api/command/preview",
        json={
            "spec": {
                "mode": "image-16mp",
                "model": {"checkpoint": "image_int4.safetensors"},
                "prompt": {"text": "cat"},
            }
        },
    )
    assert response.status_code == 200
    preview = response.json()["preview"]
    assert preview["argv"][0] == "tela.exe"
    assert preview["argv"][1] == "render"
    assert "--prompt" in preview["argv"]


def test_models_endpoint_scans_root(client_env) -> None:
    client, _ctx, tmp_path = client_env
    model = tmp_path / "models" / "diffusion_models" / "h3_int4.safetensors"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"x" * 16)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(tmp_path / "models")}}})
    response = client.post("/api/models/scan")
    assert response.status_code == 200
    roles = response.json()["models"]["roles"]
    assert roles["diffusion"][0]["name"] == "h3_int4.safetensors"
```

- [ ] **Step 2: 运行测试，确认失败**

Run: `python -m pytest tests/test_api_spec.py -q`
Expected: FAIL，`404` 或 `AssertionError`

- [ ] **Step 3: 修改 `app/server.py`**

在 imports 区域加入：

```python
from .command import preview_command
from .models import ModelCatalog
from .spec import MODE_META, SPEC_VERSION, SpecError, default_spec, prepare_spec
from .validate import ValidationContext, summarize, validate_spec
```

在 payload models 区域加入：

```python
class SpecPayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    mode: str | None = None


class PreviewPayload(SpecPayload):
    engineExe: str | None = None
```

在 `AppContext.__init__` 末尾加入：

```python
        self.models = ModelCatalog(settings.models_dir)
```

在 `EngineError` 异常处理器之后加入：

```python
    @app.exception_handler(SpecError)
    async def spec_error_handler(_request: Request, exc: SpecError):
        return JSONResponse(_error_payload(exc.code, exc.message, ""), status_code=400)
```

在 engine 路由块之后、settings 路由块之前加入：

```python
    # ------------------------------------------------------------------
    # spec / validation / command / models
    # ------------------------------------------------------------------
    async def _validation_context() -> ValidationContext:
        hardware = await run_in_threadpool(ctx.hardware.get)
        catalog = await run_in_threadpool(ctx.models.scan)
        capabilities = None
        version = ctx.engine.active_version()
        if version:
            capabilities = ctx.engine.cached_capabilities(version)
            if capabilities is None:
                try:
                    capabilities = await run_in_threadpool(ctx.engine.capabilities)
                except EngineError:
                    capabilities = None
        return ValidationContext(
            hardware=hardware,
            models=catalog,
            capabilities=capabilities,
            serve_running=False,
            output_dir=ctx.settings.output_dir(),
        )

    @app.get("/api/spec/modes")
    async def spec_modes() -> dict[str, Any]:
        return {
            "version": SPEC_VERSION,
            "modes": [{"id": key, **value} for key, value in MODE_META.items()],
        }

    @app.get("/api/spec/defaults")
    async def spec_defaults(mode: str = "ref2va-swap") -> dict[str, Any]:
        return {"spec": default_spec(mode)}

    @app.post("/api/spec/normalize")
    async def spec_normalize(payload: SpecPayload) -> dict[str, Any]:
        raw = payload.spec if payload.spec else {"mode": payload.mode or "ref2va-swap"}
        spec, issues = prepare_spec(raw)
        return {"spec": spec, "issues": issues, "summary": summarize(issues)}

    @app.post("/api/validate")
    async def validate_endpoint(payload: SpecPayload) -> dict[str, Any]:
        raw = payload.spec if payload.spec else {"mode": payload.mode or "ref2va-swap"}
        spec, issues = prepare_spec(raw)
        issues.extend(validate_spec(spec, await _validation_context()))
        return {"spec": spec, "issues": issues, "summary": summarize(issues)}

    @app.post("/api/command/preview")
    async def command_preview(payload: PreviewPayload) -> dict[str, Any]:
        raw = payload.spec if payload.spec else {"mode": payload.mode or "ref2va-swap"}
        spec, issues = prepare_spec(raw)
        issues.extend(validate_spec(spec, await _validation_context()))
        preview = preview_command(spec, engine_exe=payload.engineExe or "tela.exe")
        return {
            "spec": spec,
            "issues": issues,
            "summary": summarize(issues),
            "preview": preview,
        }

    @app.get("/api/models")
    async def models_get() -> dict[str, Any]:
        return {"models": await run_in_threadpool(ctx.models.scan)}

    @app.post("/api/models/scan")
    async def models_scan() -> dict[str, Any]:
        return {"models": await run_in_threadpool(ctx.models.scan, True)}
```

- [ ] **Step 4: 运行 API 测试**

Run: `python -m pytest tests/test_api_spec.py -q`
Expected: `5 passed`

- [ ] **Step 5: 回归全部后端测试**

Run: `python -m pytest -q`
Expected: 全绿（原 41 项 + 本阶段新增 44 项）

- [ ] **Step 6: 提交**

```powershell
git add app/server.py tests/test_api_spec.py
git commit -m "M1-A: expose spec validation and command preview APIs"
```

---

## Task 6: 同步文档与状态

**Files:**
- Modify: `README.md:151-173`
- Modify: `AGENTS.md`（“当前状态”与“已知缺口”）
- Modify: `docs/superpowers/plans/2026-12-07-m1-mvp-master.md`（只勾选 Phase A）

- [ ] **Step 1: 在 README API 表加入新行**

在 `/api/engine/capabilities` 行之后插入：

```markdown
| GET | `/api/spec/modes` | 生成模式元数据与默认输出类型 |
| GET | `/api/spec/defaults?mode=` | 指定模式的默认 Spec |
| POST | `/api/spec/normalize` | 归一化 Spec，返回自动吸附提示 |
| POST | `/api/validate` | 27 条硬约束校验（后端权威） |
| POST | `/api/command/preview` | 生成 argv、展示串、`.ps1` / `.bat` |
| GET | `/api/models` | 模型目录扫描（缓存 10 秒） |
| POST | `/api/models/scan` | 强制刷新模型扫描 |
```

- [ ] **Step 2: 更新 AGENTS.md 当前状态**

在“已完成”列表末尾加入：

```markdown
  - M1-A：Spec 归一化、模型扫描、命令构建、27 条校验与只读 API。
```

在“验证状态”中把测试数量改为实际值（本阶段完成后应为 85 项左右，以 `pytest` 输出为准）。

- [ ] **Step 3: 运行完整检查**

Run:

```powershell
python -m pytest -q
```

Expected: 全部通过。

- [ ] **Step 4: 提交**

```powershell
git add README.md AGENTS.md docs/superpowers/plans
git commit -m "M1-A: document spec API and validation layer"
```

---

## 自查

- [ ] Spec 覆盖：C01/C04/C09–C21 的后端部分（默认值、归一化、命令、校验）均有任务。
- [ ] 无占位符：每个代码步骤都给出可直接写入文件的实现。
- [ ] 类型一致：`prepare_spec` 返回 `(spec, issues)`；`validate_spec` 返回 `list[dict]`；`build_args` 参数名在调用处一致。
- [ ] 测试覆盖：帧数/尺寸吸附、模式默认值、LoRA/遮罩格式化、黄金 argv、16 个规则测试、API 形状与模型扫描。
- [ ] 不依赖 GPU / 网络 / 真实引擎；测试使用 `tmp_path` 与假 `tela.exe`。

## 后续

Phase A 完成后，按 `2026-12-07-m1-mvp-master.md` 进入 Phase B（生成工作台 UI）。Phase B 会消费本阶段新增的：
- `GET /api/spec/modes`
- `GET /api/spec/defaults`
- `POST /api/validate`
- `POST /api/command/preview`
- `GET /api/models`
