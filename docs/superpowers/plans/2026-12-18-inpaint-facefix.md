# 局部重绘 / FaceFix 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让“局部重绘 / FaceFix”成为可用的前后端工具：`#/tools/inpaint` 里选画布与遮罩、调遮罩参数 / FaceFix / 原音轨、预览命令、入队并从任务结果做原画 / 结果对比。

**Architecture:** 不新增渲染旁路。`spec.inpaint` 仍是唯一事实来源，新增 `followCanvas`；`app/inpaint.py` 收敛共享常量与安全写文件；后端补类型化归一化、命令构建、规则 34 和 `POST /api/inpaint/mask`。前端新增独立工具页，复用草稿、校验、命令预览、`PromptEditor`、`AssetSlots`、`IssueList` 和 `useJob`，图片遮罩在浏览器按引擎契约归一成不可变灰度 PNG。

**Tech Stack:** Python 3.12+/3.14、FastAPI、pytest；React 18、TypeScript strict、Vite 6、TanStack Query、Tailwind v4；tela 0.5.22（cu134/abi v5）。设计依据：`docs/superpowers/specs/2026-12-18-inpaint-facefix-design.md`。

---

## 0. 背景与硬约束

- 上游契约（`tela render --help` 0.5.22 与 [docs/cli.md](https://github.com/sfumato-ai/tela/blob/main/docs/cli.md) 的 “Localized Inpainting & FaceFix”）：
  - `--canvas <image|video|latent.safetensors>`，`--mask <path>[:invert|:grow=<px>|:feather=<px>]`；遮罩 PNG/MP4，按 RGB 亮度计算、忽略 alpha，白=编辑、黑=保留、灰=羽化。
  - `--denoise` 默认 1.0，`< 1.0` 必须有 `--canvas`；`--diff-diffusion auto|on|off` 默认 auto；`--facefix` 需要 canvas + mask，按所有帧遮罩并集 bbox 裁剪放大后贴回，`--size` 或至少 0.26 MP。
  - 视频编辑传 `--audio <canvas.mp4>` 保留原音轨；`--facefix` 与 `--remake` / 首尾帧 / `--pins` 互斥；`--controlnet` / `--spectral` 拒绝 canvas / mask / facefix。
- 仓库不变量：单 GPU 由 `JobRunner` 独占；路径一律 argv 列表；非 ASCII 路径走 `app/pathalias.py`（已覆盖 `inpaint.canvas` / `inpaint.mask` 与 `audio.path`）；业务错误走既有信封 / HTTPException 风格；版本号四处同步；`installer.nsi` 与 `build.ps1` 保持 UTF-8 BOM。若执行环境的沙箱禁止写 `.git`，不要绕过沙箱强行提交，留作未提交改动并在汇报里说明。
- 本次交付 `features.md` H01 / H02 / H03 / H05 / H06 / H07；H04 画刷绘制按 P2 留到 Phase B（Task 11）。
- 当前工作树里 `docs/superpowers/specs/2026-12-18-inpaint-facefix-design.md` 还是未提交状态；与本计划一起提交时不要丢掉它。
- 沙箱里 pytest 需要 ACL 插件（见 `AGENTS.md` §8）；前端 `pnpm build` 需完整权限环境：

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_inpaint.py
cd web; pnpm exec tsc --noEmit
```

---

## 1. 文件结构（先锁定边界）

| 文件 | 责任 | 本计划改动 |
| --- | --- | --- |
| `app/inpaint.py` | 局部重绘共享常量、画布类型、遮罩 PNG 校验与保存 | **新建** |
| `app/spec.py` | Spec 默认值、归一化 | `inpaint` 默认段、`_normalize_inpaint`、`followCanvas`、图片画布单帧 |
| `app/command.py` | Spec → argv、输出名 | `format_mask` 零值；inpaint 块有效值；`followCanvas`；输出后缀 |
| `app/validate.py` | 硬约束规则 | 规则 34：`V34_INPAINT_*` |
| `app/server.py` | 本地 API | `POST /api/inpaint/mask` |
| `web/src/lib/types.ts` | 前端 Spec 类型 | `InpaintSpec` + `inpaint` 字段 |
| `web/src/lib/spec.ts` | 前端 Spec 帮助函数 | `INPAINT_DEFAULTS`、`inpaintOf` |
| `web/src/lib/api.ts` | API 封装 | `saveInpaintMask` |
| `web/src/lib/router.ts` / `web/src/App.tsx` | 路由 | `#/tools/inpaint` |
| `web/src/lib/mask.ts` | 遮罩像素工具 | **新建**：灰度 PNG、近似预览、base64 |
| `web/src/components/inpaint/InpaintCanvas.tsx` | 画布 + 遮罩叠层 | **新建** |
| `web/src/components/inpaint/MaskControls.tsx` | 遮罩 / denoise / diffusion 控件 | **新建** |
| `web/src/components/inpaint/BeforeAfterCompare.tsx` | 原画 / 结果对比 | **新建** |
| `web/src/pages/Inpaint.tsx` | 工具页编排 | **新建** |
| `web/src/pages/Tools.tsx` | 工具卡片 | 启用“局部重绘 · FaceFix” |
| `web/src/components/workbench/ModePicker.tsx` / `DraftBar.tsx` / `pages/Generate.tsx` | 隐藏旧入口 | 移除 `inpaint` 模式卡片；过滤草稿；旧草稿迁移提示 |
| `web/src/pages/Overview.tsx` | 总览 | 从“后续里程碑”移除局部重绘 |
| `tests/test_inpaint.py` | 新模块单测 | **新建** |
| `tests/test_spec.py` / `test_command.py` / `test_validate.py` / `test_server.py` | 回归 | 每层正反例 |
| `docs/api.md` / `docs/usage.md` / `features.md` / `design.md` / `README.md` / `AGENTS.md` / `docs/history.md` | 文档 | 规则数 33→34、用法、限制、历史 |
| `installer/installer.nsi` / `app/__init__.py` / `web/package.json` / `build.ps1` | 版本 | `0.13.0` 四处同步 |

**不碰：** `app/runner.py` 的取消 / Job Object、`app/pathalias.py`（已覆盖）、`app/jobs.py`、`app/library.py`、故事板 / RefMod / Serve 的控制台；不新增 Python 运行时依赖；不改 `TelaDesktop.spec`。

---

## 2. 任务

### Task 0: 引擎校准（先做，硬门）

**Files:**
- Modify: `docs/superpowers/specs/2026-12-18-inpaint-facefix-design.md`（追加“校准结果”一节）

- [ ] **Step 1: 准备最小素材**

用依赖安装目录里的 ffmpeg（PATH 里没有时先 `python -m app.main` 设置页安装，或用 `app/deps.py` 探测到的路径）：

```powershell
ffmpeg -f lavfi -i testsrc=size=320x240:rate=24 -f lavfi -i sine=frequency=440 -t 3.1 -frames:v 73 -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest .tmp\clip73.mp4
ffmpeg -f lavfi -i testsrc=size=320x240:rate=24 -frames:v 73 -c:v libx264 -pix_fmt yuv420p .tmp\silent73.mp4
ffmpeg -f lavfi -i color=c=black:s=320x240 -vf "drawbox=x=100:y=60:w=120:h=120:color=white:t=fill" -frames:v 1 .tmp\mask.png
ffmpeg -loop 1 -i .tmp\mask.png -frames:v 73 -r 24 -c:v libx264 -pix_fmt yuv420p .tmp\mask.mp4
ffmpeg -i .tmp\clip73.mp4 -frames:v 1 .tmp\still.png
```

再准备一张带 alpha 的遮罩（半透明白）和一个 JPG 遮罩，验证“忽略 alpha / JPG 归一”的假定：

```powershell
ffmpeg -f lavfi -i color=c=black:s=320x240 -vf "format=rgba,geq=r='255':g='255':b='255':a='if(gt(X,100)*lt(X,220)*gt(Y,60)*lt(Y,180),128,0)'" -frames:v 1 .tmp\mask-alpha.png
ffmpeg -i .tmp\mask.png -q:v 2 .tmp\mask.jpg
```

- [ ] **Step 2: 找到引擎与 checkpoint**

```powershell
$eng = "F:\Workspace\tela-windows-x86_64-cu134-0.5.22\bin\tela.exe"
$models = "F:\Workspace\tela-models"
& $eng --version
& $eng doctor --json --models $models
$ckpt = (Get-ChildItem "$models\diffusion_models\*.safetensors" | Select-Object -First 1 -ExpandProperty Name)
```

- [ ] **Step 3: 跑校准矩阵并记结果**

逐条运行、记录退出码、输出文件尺寸 / 帧数、日志中与 `canvas` / `mask` / `audio` 有关的行：

```powershell
# C1 视频画布继承几何与帧数（不带 --size / --frames）
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\clip73.mp4 --mask .tmp\mask.png --denoise 0.65 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c1.mp4
# C2 带显式 --size / --frames 的对照
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\clip73.mp4 --mask .tmp\mask.png --size 320x240 --frames 73 --denoise 0.65 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c2.mp4
# C3 静态 PNG 遮罩 + 视频画布是否全帧生效（对比首帧 / 末帧遮罩区域与保留区域）
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\clip73.mp4 --mask .tmp\mask.png --denoise 0.65 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c3.mp4
# C3b MP4 遮罩 + 视频画布
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\clip73.mp4 --mask .tmp\mask.mp4 --denoise 0.65 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c3b.mp4
# C4 FaceFix + 并集 bbox
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\clip73.mp4 --mask .tmp\mask.mp4 --denoise 0.65 --facefix --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c4.mp4
# C5 静态图 canvas（--frames 1）
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\still.png --mask .tmp\mask.png --frames 1 --denoise 0.65 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c5.png
# C6 原音轨 / 无音轨
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\clip73.mp4 --mask .tmp\mask.png --denoise 0.65 --audio .tmp\clip73.mp4 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c6.mp4
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\silent73.mp4 --mask .tmp\mask.png --denoise 0.65 --audio .tmp\silent73.mp4 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c7.mp4
# C8 JPG / alpha 遮罩直接传引擎
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\clip73.mp4 --mask .tmp\mask.jpg --denoise 0.65 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c8a.mp4
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\clip73.mp4 --mask .tmp\mask-alpha.png --denoise 0.65 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\c8b.mp4
# C9 中文路径（复制到含中文目录）
New-Item -ItemType Directory -Force .tmp\中文 | Out-Null
Copy-Item .tmp\clip73.mp4, .tmp\mask.png .tmp\中文\
& $eng render --checkpoint $ckpt --models $models --canvas .tmp\中文\clip73.mp4 --mask .tmp\中文\mask.png --denoise 0.65 --prompt "keep the scene, sharp face" --seed 1 -o .tmp\中文\out.mp4
```

需要 `still.png` 时用 `ffmpeg -i .tmp\clip73.mp4 -frames:v 1 .tmp\still.png` 生成；验证输出可用 `ffprobe` 看 `nb_frames` / `width` / `height`，并抽取首尾帧目视比较。用 `ffprobe -show_streams` 确认 `c6` / `c7` 的音轨。

- [ ] **Step 4: 记录并设决策门**

把每条结果写到设计文档末尾的“校准结果（YYYY-MM-DD，tela 0.5.22）”，并按下表判定；**不通过就停在 Task 0 并先改设计与本计划**：

| 校准项 | 预期 | 不成立时的处理 |
| --- | --- | --- |
| C1 / C2 | 省略 `--size` / `--frames` 时视频输出继承画布几何与长度 | 把 `followCanvas` 默认改为假；页面用探测到的宽高 / 帧数填 `output` 并显式发 flags |
| C5 | 图片画布用 `--frames 1` 输出单帧 PNG | 调整 Task 2 / 3 的图片分支和输出后缀 |
| C3 | PNG 遮罩对视频所有帧生效，或 MP4 遮罩可逐帧 | 若 PNG 只作用首帧：规则 34 对视频画布要求 `.mp4` 遮罩，按设计 §9 更新 |
| C4 | FaceFix 正常裁剪回贴，0.26 MP / `--size` 下限生效 | 若 bbox 行为不同，记录实际限制，页面提示与校验随之调整 |
| C6 / C7 | `--audio` 保留原音轨，包括无音轨视频 | 若失败：扩展 `media.probe_video` 报 `hasAudio`，无音轨时默认关闭并写 `audio.mode=none` |
| C8 | JPG / alpha 显示与“忽略 alpha”契约一致或明确拒绝 | 若直接拒绝 JPG：保持本计划的浏览器归一化（唯一允许进入 Spec 的遮罩是 PNG/MP4） |
| C9 | 中文路径在应用别名层之外会失败 | 记录为引擎限制；不声称 `.ps1` / `.bat` 也能跑 |

- [ ] **Step 5: 提交校准记录**

```powershell
git add docs/superpowers/specs/2026-12-18-inpaint-facefix-design.md
git commit -m "docs: record tela 0.5.22 inpaint calibration"
```

---

### Task 1: `app/inpaint.py` 共享模块

**Files:**
- Create: `app/inpaint.py`
- Test: `tests/test_inpaint.py`

- [ ] **Step 1: 写失败测试**

`tests/test_inpaint.py`：

```python
from __future__ import annotations

from pathlib import Path

import pytest

from app.inpaint import (
    InpaintError,
    InpaintTooLarge,
    canvas_is_image,
    canvas_is_video,
    follows_canvas,
    png_size,
    save_mask_png,
)


def _png(width: int = 2, height: int = 2) -> bytes:
    # Only the signature and IHDR are needed for the server-side validation.
    return (
        b"\x89PNG\r\n\x1a\n"
        + (13).to_bytes(4, "big")
        + b"IHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
        + b"\x08\x02\x00\x00\x00"
        + b"\x00" * 4
    )


def test_follows_canvas_requires_mode_flag_and_canvas() -> None:
    assert follows_canvas({"mode": "inpaint", "inpaint": {"canvas": "a.mp4", "followCanvas": True}})
    assert not follows_canvas({"mode": "t2v", "inpaint": {"canvas": "a.mp4", "followCanvas": True}})
    assert not follows_canvas({"mode": "inpaint", "inpaint": {"canvas": "a.mp4", "followCanvas": False}})
    assert not follows_canvas({"mode": "inpaint", "inpaint": {"canvas": "", "followCanvas": True}})


def test_canvas_kind_is_suffix_only() -> None:
    assert canvas_is_image("a.PNG")
    assert canvas_is_image("a.webp")
    assert not canvas_is_image("a.mp4")
    assert canvas_is_video("a.MP4")
    assert not canvas_is_video("a.png")


def test_save_mask_png_writes_unique_immutable_files(tmp_path: Path) -> None:
    first = save_mask_png(_png(), session="inpaint", root=tmp_path)
    second = save_mask_png(_png(), session="inpaint", root=tmp_path)
    assert first["path"] != second["path"]
    assert Path(first["path"]).is_file() and Path(second["path"]).is_file()
    assert (first["width"], first["height"]) == (2, 2)
    assert Path(first["path"]).parent == tmp_path / "inpaint" / "inpaint"


def test_save_mask_png_rejects_bad_input(tmp_path: Path) -> None:
    with pytest.raises(InpaintError):
        save_mask_png(b"not a png", session="inpaint", root=tmp_path)
    with pytest.raises(InpaintError):
        save_mask_png(_png(), session="../escape", root=tmp_path)
    with pytest.raises(InpaintError):
        save_mask_png(_png(20000, 2), session="inpaint", root=tmp_path)
    assert not (tmp_path / "inpaint" / "inpaint").exists() or not any(
        (tmp_path / "inpaint" / "inpaint").glob("*.png")
    )


def test_save_mask_png_rejects_oversize(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.inpaint.MAX_MASK_BYTES", 16)
    with pytest.raises(InpaintTooLarge):
        save_mask_png(_png(), session="inpaint", root=tmp_path)


def test_png_size_reads_ihdr() -> None:
    assert png_size(_png(4, 3)) == (4, 3)
    assert png_size(b"nope") is None
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_inpaint.py`
Expected: `ModuleNotFoundError: No module named 'app.inpaint'`。

- [ ] **Step 3: 实现 `app/inpaint.py`**

```python
"""Shared helpers for localized inpainting / FaceFix (``--canvas`` / ``--mask``)."""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .util import atomic_write_bytes

INPAINT_DEFAULTS: dict[str, Any] = {
    "canvas": "",
    "mask": "",
    "invert": False,
    "grow": 0,
    "feather": 0,
    "denoise": 1.0,
    "diffDiffusion": "auto",
    "facefix": False,
    "followCanvas": True,
}
MASK_SUFFIXES = frozenset({".png", ".mp4"})
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".mkv", ".webm"})
LATENT_SUFFIXES = frozenset({".safetensors"})
CANVAS_SUFFIXES = IMAGE_SUFFIXES | VIDEO_SUFFIXES | LATENT_SUFFIXES
MAX_MASK_BYTES = 32 * 1024 * 1024
MAX_MASK_SIDE = 16384
SESSION_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
_PNG_SIG = b"\x89PNG\r\n\x1a\n"


class InpaintError(ValueError):
    """Invalid mask upload (bad session, not a PNG, dimensions out of range)."""


class InpaintTooLarge(InpaintError):
    """Mask PNG exceeds MAX_MASK_BYTES."""


def _suffix(path: str) -> str:
    return Path(str(path or "")).suffix.lower()


def canvas_is_image(path: str) -> bool:
    return _suffix(path) in IMAGE_SUFFIXES


def canvas_is_video(path: str) -> bool:
    return _suffix(path) in VIDEO_SUFFIXES


def follows_canvas(spec: dict[str, Any]) -> bool:
    inpaint = spec.get("inpaint") or {}
    return (
        str(spec.get("mode") or "") == "inpaint"
        and inpaint.get("followCanvas", True) is True
        and bool(str(inpaint.get("canvas") or "").strip())
    )


def png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[:8] != _PNG_SIG or data[12:16] != b"IHDR":
        return None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if width <= 0 or height <= 0 or width > MAX_MASK_SIDE or height > MAX_MASK_SIDE:
        return None
    return width, height


def save_mask_png(png: bytes, *, session: str, root: Path) -> dict[str, Any]:
    """Validate and store an immutable mask PNG under ``root/inpaint/<session>/``."""
    if not SESSION_RE.fullmatch(str(session or "")):
        raise InpaintError("session 名称只能包含小写字母、数字、点、下划线和连字符")
    if len(png) > MAX_MASK_BYTES:
        raise InpaintTooLarge("遮罩 PNG 超过 32 MiB 上限")
    size = png_size(png)
    if size is None:
        raise InpaintError("遮罩必须是有效 PNG，且宽高不超过 16384")
    directory = Path(root) / "inpaint" / session
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    target = directory / f"mask-{stamp}-{secrets.token_hex(3)}.png"
    atomic_write_bytes(target, png)
    return {"path": str(target), "width": size[0], "height": size[1], "bytes": len(png)}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest -q tests/test_inpaint.py`
Expected: `6 passed`。

- [ ] **Step 5: 提交**

```powershell
git add app/inpaint.py tests/test_inpaint.py
git commit -m "feat(inpaint): add mask storage and canvas helpers"
```

---

### Task 2: Spec 默认值与归一化

**Files:**
- Modify: `app/spec.py`（imports；`_as_float` 之后加 `_as_bool` / `_normalize_inpaint`；`default_spec()` 的 `refmod` 分支之前；`prepare_spec()` 的 `spec["inpaint"] = ...`）
- Test: `tests/test_spec.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_spec.py` 末尾追加（需要 `from app.spec import default_spec` 若尚未导入）：

```python
def test_inpaint_defaults_are_full_shape() -> None:
    spec = default_spec("inpaint")
    assert spec["inpaint"] == {
        "canvas": "",
        "mask": "",
        "invert": False,
        "grow": 0,
        "feather": 0,
        "denoise": 1.0,
        "diffDiffusion": "auto",
        "facefix": False,
        "followCanvas": True,
    }
    assert spec["sampling"]["sampler"] == "euler"
    assert spec["sampling"]["steps"] == 25
    assert spec["audio"] == {"mode": "none", "path": ""}


def test_inpaint_normalizes_types_and_clamps() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "inpaint",
            "inpaint": {
                "canvas": " c.mp4 ",
                "mask": "m.png",
                "invert": 1,
                "grow": 10**6,
                "feather": "bad",
                "denoise": 5,
                "diffDiffusion": "weird",
                "facefix": "yes",
                "followCanvas": False,
            },
        }
    )
    assert spec["inpaint"] == {
        "canvas": "c.mp4",
        "mask": "m.png",
        "invert": False,
        "grow": 4096,
        "feather": 0,
        "denoise": 1.0,
        "diffDiffusion": "auto",
        "facefix": False,
        "followCanvas": False,
    }


def test_inpaint_image_canvas_forces_single_frame_when_following() -> None:
    still, _ = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "C:/still.png"}, "output": {"frames": 73}}
    )
    assert still["inpaint"]["followCanvas"] is True
    assert still["output"]["frames"] == 1

    clip, _ = prepare_spec({"mode": "inpaint", "inpaint": {"canvas": "C:/clip.mp4"}})
    assert clip["output"]["frames"] == 73


def test_non_inpaint_mode_keeps_inpaint_passthrough() -> None:
    spec, _ = prepare_spec({"mode": "t2v", "inpaint": {"grow": 10**5000}})
    assert spec["inpaint"]["grow"] == 2**53 - 1
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_spec.py -k inpaint`
Expected: FAIL（`default_spec("inpaint")` 的 `inpaint` 仍为 `{}`）。

- [ ] **Step 3: 加 import、`_as_bool` 与 `_normalize_inpaint`**

`app/spec.py` 顶部导入区加：

```python
from .inpaint import INPAINT_DEFAULTS, canvas_is_image
```

在 `_as_float` 之后加：

```python
def _as_bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _normalize_inpaint(raw: Any) -> dict[str, Any]:
    data = _as_dict(raw)
    denoise = min(1.0, max(0.01, _as_float(data.get("denoise"), 1.0)))
    diffusion = _as_str(data.get("diffDiffusion"), "auto").strip().lower()
    if diffusion not in {"auto", "on", "off"}:
        diffusion = "auto"
    grow = max(0, min(_as_int(data.get("grow"), 0), 4096))
    feather = max(0, min(_as_int(data.get("feather"), 0), 4096))
    return {
        "canvas": _as_str(data.get("canvas"), "").strip(),
        "mask": _as_str(data.get("mask"), "").strip(),
        "invert": _as_bool(data.get("invert"), False),
        "grow": grow,
        "feather": feather,
        "denoise": denoise,
        "diffDiffusion": diffusion,
        "facefix": _as_bool(data.get("facefix"), False),
        "followCanvas": _as_bool(data.get("followCanvas"), True),
    }
```

- [ ] **Step 4: 给 `default_spec()` 加 inpaint 分支**

在 `elif mode == "refmod":` 之前插入：

```python
    elif mode == "inpaint":
        spec["output"].update({"frames": 73, "durationS": 3})
        spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
        spec["audio"] = {"mode": "none", "path": ""}
        spec["quant"] = {"dit": "w4a8"}
        spec["inpaint"] = dict(INPAINT_DEFAULTS)
```

- [ ] **Step 5: 替换 `prepare_spec()` 里的 inpaint 透传**

把 `spec["inpaint"] = _as_dict(spec.get("inpaint"))` 替换为：

```python
    if mode == "inpaint":
        spec["inpaint"] = _normalize_inpaint(spec.get("inpaint"))
        if spec["inpaint"]["followCanvas"] and canvas_is_image(spec["inpaint"]["canvas"]):
            spec["output"]["frames"] = 1
            spec["output"].pop("durationS", None)
    else:
        spec["inpaint"] = _as_dict(spec.get("inpaint"))
```

- [ ] **Step 6: 跑测试**

Run: `python -m pytest -q tests/test_spec.py`
Expected: 全绿；既有 `test_prepare_sanitizes_adversarial_passthrough_values` 里的 `grow == 2**53 - 1` 仍然成立。

- [ ] **Step 7: 前端类型（先落地，供后续任务引用）**

在 `web/src/lib/types.ts` 的 `Spec` 之前加：

```ts
export interface InpaintSpec {
  canvas: string;
  mask: string;
  invert: boolean;
  grow: number;
  feather: number;
  denoise: number;
  diffDiffusion: "auto" | "on" | "off";
  facefix: boolean;
  followCanvas: boolean;
}
```

把 `Spec.inpaint` 从 `Record<string, unknown>` 改为：

```ts
  /** 非 inpaint 模式后端仍返回 `{}`，因此是 Partial。 */
  inpaint: Partial<InpaintSpec>;
```

在 `web/src/lib/spec.ts` 导入 `InpaintSpec` 并加：

```ts
export const INPAINT_DEFAULTS: InpaintSpec = {
  canvas: "",
  mask: "",
  invert: false,
  grow: 0,
  feather: 0,
  denoise: 1,
  diffDiffusion: "auto",
  facefix: false,
  followCanvas: true,
};

export function inpaintOf(spec: Spec): InpaintSpec {
  return { ...INPAINT_DEFAULTS, ...(spec.inpaint ?? {}) };
}
```

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 通过（此时还未被新代码引用，但要求现有引用不报错）。

- [ ] **Step 8: 提交**

```powershell
git add app/spec.py tests/test_spec.py web/src/lib/types.ts web/src/lib/spec.ts
git commit -m "feat(spec): type and normalize inpaint settings"
```

---

### Task 3: argv、`followCanvas` 与输出路径

**Files:**
- Modify: `app/command.py`（`format_mask()`；`_render_argv()` 的 inpaint 块与输出段；`default_output_path()`）
- Test: `tests/test_command.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_command.py` 末尾追加：

```python
def _inpaint(**inpaint):
    raw = {
        "mode": "inpaint",
        "model": {"checkpoint": "dit.safetensors"},
        "prompt": {"text": "fix the face"},
        "inpaint": {"canvas": "C:/clip.mp4", "mask": "C:/mask.png", **inpaint},
    }
    spec, _ = prepare_spec(raw)
    return spec


def test_format_mask_skips_zero_and_negative_modifiers() -> None:
    assert format_mask({"mask": "m.png", "grow": 0, "feather": -2}) == "m.png"
    assert format_mask({"mask": "m.png", "invert": True, "grow": 8, "feather": 12}) == "m.png:invert:grow=8:feather=12"


def test_inpaint_video_canvas_follows_source() -> None:
    spec = _inpaint(
        invert=True,
        grow=8,
        feather=12,
        denoise=0.65,
        diffDiffusion="on",
        facefix=True,
        followCanvas=True,
    )
    spec["audio"] = {"mode": "file", "path": "C:/clip.mp4"}
    args = build_args(spec, prompt_path="p.txt")
    for flag in ("--size", "--width", "--height", "--frames"):
        assert flag not in args
    assert args[args.index("--canvas") + 1] == "C:/clip.mp4"
    assert args[args.index("--mask") + 1] == "C:/mask.png:invert:grow=8:feather=12"
    assert args[args.index("--denoise") + 1] == "0.65"
    assert args[args.index("--diff-diffusion") + 1] == "on"
    assert "--facefix" in args
    assert args[args.index("--audio") + 1] == "C:/clip.mp4"


def test_inpaint_image_canvas_emits_single_frame() -> None:
    spec, _ = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "C:/still.png"}, "output": {"frames": 73}}
    )
    args = build_args(spec, prompt_path="p.txt")
    assert args[args.index("--frames") + 1] == "1"
    for flag in ("--size", "--width", "--height"):
        assert flag not in args


def test_inpaint_without_follow_canvas_keeps_explicit_geometry() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": "C:/clip.mp4", "followCanvas": False},
            "output": {"width": 960, "height": 544, "frames": 73},
        }
    )
    args = build_args(spec, prompt_path="p.txt")
    assert args[args.index("--width") + 1] == "960"
    assert args[args.index("--height") + 1] == "544"
    assert args[args.index("--frames") + 1] == "73"


def test_inpaint_default_flags_are_omitted() -> None:
    spec = _inpaint()
    args = build_args(spec, prompt_path="p.txt")
    for flag in ("--denoise", "--diff-diffusion", "--facefix"):
        assert flag not in args


def test_default_output_path_uses_canvas_kind() -> None:
    still, _ = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "C:/still.png"}, "output": {"dir": "D:/out"}}
    )
    clip, _ = prepare_spec(
        {"mode": "inpaint", "inpaint": {"canvas": "C:/clip.mp4"}, "output": {"dir": "D:/out"}}
    )
    assert default_output_path(still).lower().endswith(".png")
    assert default_output_path(clip).lower().endswith(".mp4")
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_command.py -k "inpaint or format_mask"`
Expected: 新增断言失败（`--frames` / `--denoise` / 输出后缀）。

- [ ] **Step 3: 改 `format_mask()`**

把 grow / feather 的分支改为只在正数时输出：

```python
    if inpaint.get("grow") is not None:
        grow = _safe_int(inpaint.get("grow"))
        if grow is not None and grow > 0:
            modifiers.append(f"grow={grow}")
    if inpaint.get("feather") is not None:
        feather = _safe_int(inpaint.get("feather"))
        if feather is not None and feather > 0:
            modifiers.append(f"feather={feather}")
```

- [ ] **Step 4: 改 inpaint 块与输出段**

`app/command.py` 顶部加：

```python
from .inpaint import canvas_is_video, follows_canvas, canvas_is_image
```

把 `_render_argv()` 里的 inpaint 块改为：

```python
        inpaint = spec.get("inpaint") or {}
        _add(argv, "--canvas", inpaint.get("canvas"))
        _add(argv, "--mask", format_mask(inpaint))
        denoise = _safe_float(inpaint.get("denoise"))
        if denoise is not None and 0 < denoise < 1.0:
            _add(argv, "--denoise", denoise)
        diffusion = str(inpaint.get("diffDiffusion") or "auto").strip().lower()
        if diffusion in {"on", "off"}:
            _add(argv, "--diff-diffusion", diffusion)
        if inpaint.get("facefix"):
            argv.append("--facefix")
```

把输出段里现有的 `follow_source` 判断改为（保留 `--frames` 对非 inpaint 的旧行为）：

```python
    follow_source = spec.get("extendFollowSource") is True and bool(spec.get("extend"))
    follow_canvas = follows_canvas(spec)
    if not follow_source and not follow_canvas:
        width = int(out.get("width") or 0)
        height = int(out.get("height") or 0)
        if width > 0 and height > 0:
            argv.extend(["--width", str(width), "--height", str(height)])
        else:
            _add(argv, "--size", out.get("size"))
    if follow_canvas:
        canvas = str((spec.get("inpaint") or {}).get("canvas") or "")
        if canvas_is_image(canvas):
            _add(argv, "--frames", 1)
    else:
        _add(argv, "--frames", out.get("frames"))
```

`canvas_is_video` 若在 `_render_argv` 没用到就不要导入（TS 无对应限制；Python 不需要 lint，但保持干净）。

- [ ] **Step 5: 改 `default_output_path()` 的后缀**

在 `suffix = ...` 之后加：

```python
    if str(spec.get("mode") or "") == "inpaint" and follows_canvas(spec):
        canvas = str((spec.get("inpaint") or {}).get("canvas") or "")
        if canvas_is_image(canvas):
            suffix = ".png"
        elif canvas_is_video(canvas):
            suffix = ".mp4"
```

- [ ] **Step 6: 跑测试与路径别名回归**

Run: `python -m pytest -q tests/test_command.py tests/test_pathalias.py`
Expected: 全绿。

- [ ] **Step 7: 提交**

```powershell
git add app/command.py tests/test_command.py
git commit -m "feat(command): emit inpaint flags and follow-canvas geometry"
```

---

### Task 4: 规则 34（`V34_INPAINT_*`）

**Files:**
- Modify: `app/validate.py`（import；`validate_spec()` 注册；`_rule_mask_canvas()` 之后新增 `_rule_inpaint()`）
- Test: `tests/test_validate.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_validate.py` 末尾追加：

```python
def test_inpaint_requires_existing_canvas_and_mask(tmp_path: Path) -> None:
    canvas = tmp_path / "c.mp4"
    mask = tmp_path / "m.png"
    canvas.write_bytes(b"x")
    mask.write_bytes(b"x")
    spec = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(canvas), "mask": str(mask)},
        }
    )
    codes = _codes(validate_spec(spec))
    assert not any(code.startswith("V34_") for code in codes)


def test_inpaint_missing_and_kind_rules(tmp_path: Path) -> None:
    empty = _spec({"mode": "inpaint"})
    codes = _codes(validate_spec(empty))
    assert {"V34_INPAINT_CANVAS_REQUIRED", "V34_INPAINT_MASK_REQUIRED"} <= codes

    missing = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(tmp_path / "missing.mp4"), "mask": str(tmp_path / "missing.png")},
        }
    )
    codes = _codes(validate_spec(missing))
    assert {"V34_INPAINT_CANVAS_MISSING", "V34_INPAINT_MASK_MISSING"} <= codes

    wrong = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(tmp_path / "a.txt"), "mask": str(tmp_path / "m.jpg")},
        }
    )
    issues = validate_spec(wrong)
    assert _issue(issues, "V34_INPAINT_CANVAS_KIND")["field"] == "inpaint.canvas"
    assert _issue(issues, "V34_INPAINT_MASK_KIND")["field"] == "inpaint.mask"
    assert "PNG" in _issue(issues, "V34_INPAINT_MASK_KIND")["hint"]


def test_facefix_conflicts_with_remake_and_keyframes(tmp_path: Path) -> None:
    canvas = tmp_path / "c.mp4"
    mask = tmp_path / "m.png"
    canvas.write_bytes(b"x")
    mask.write_bytes(b"x")
    spec = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(canvas), "mask": str(mask), "facefix": True},
            "viggle": {"remake": True, "pins": "0"},
            "firstFrame": str(canvas),
        }
    )
    issues = [item for item in validate_spec(spec) if item["code"] == "V34_INPAINT_CONFLICT"]
    assert len(issues) == 3
    assert all(item["field"] == "inpaint.facefix" for item in issues)


def test_inpaint_conflicts_with_controlnet_and_spectral(tmp_path: Path) -> None:
    canvas = tmp_path / "c.mp4"
    mask = tmp_path / "m.png"
    canvas.write_bytes(b"x")
    mask.write_bytes(b"x")
    spec = _spec(
        {
            "mode": "inpaint",
            "inpaint": {"canvas": str(canvas), "mask": str(mask)},
            "advanced": {"extraArgs": ["--controlnet", "x.safetensors", "--spectral=on"]},
        }
    )
    issues = [item for item in validate_spec(spec) if item["code"] == "V34_INPAINT_CONFLICT"]
    assert len(issues) == 2
    assert all(item["field"] == "advanced.extraArgs" for item in issues)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_validate.py -k inpaint`
Expected: FAIL（规则不存在）。

- [ ] **Step 3: 实现规则并注册**

`app/validate.py` 顶部加：

```python
from .inpaint import CANVAS_SUFFIXES, MASK_SUFFIXES
```

在 `validate_spec()` 的 `_rule_mask_canvas(spec, ctx, issues)` 之后加：

```python
    _rule_inpaint(spec, ctx, issues)
```

在 `_rule_mask_canvas()` 之后新增：

```python
def _rule_inpaint(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    mode = str(spec.get("mode") or "")
    inpaint = spec.get("inpaint") or {}
    canvas = str(inpaint.get("canvas") or "").strip()
    mask = str(inpaint.get("mask") or "").strip()

    if mode == "inpaint" and not canvas:
        _add(
            issues,
            "V34_INPAINT_CANVAS_REQUIRED",
            34,
            "block",
            "局部重绘需要画布",
            field="inpaint.canvas",
            hint="请选择图片或视频画布；白色遮罩区域会被重绘。",
        )
    if canvas:
        if Path(canvas).suffix.lower() not in CANVAS_SUFFIXES:
            _add(
                issues,
                "V34_INPAINT_CANVAS_KIND",
                34,
                "block",
                "画布仅支持图片、视频或 latent 文件",
                field="inpaint.canvas",
                hint="支持 png / jpg / webp / mp4 / mov / mkv / webm / safetensors。",
            )
        elif not Path(canvas).is_file():
            _add(
                issues,
                "V34_INPAINT_CANVAS_MISSING",
                34,
                "block",
                f"画布不存在：{canvas}",
                field="inpaint.canvas",
            )

    if mode == "inpaint" and not mask:
        _add(
            issues,
            "V34_INPAINT_MASK_REQUIRED",
            34,
            "block",
            "局部重绘需要遮罩",
            field="inpaint.mask",
            hint="白色编辑、黑色保留、灰色羽化。",
        )
    if mask:
        if Path(mask).suffix.lower() not in MASK_SUFFIXES:
            _add(
                issues,
                "V34_INPAINT_MASK_KIND",
                34,
                "block",
                "遮罩仅支持 PNG 或 MP4",
                field="inpaint.mask",
                hint="JPG / WebP 请在工具页导入，会自动转成灰度 PNG。",
            )
        elif not Path(mask).is_file():
            _add(
                issues,
                "V34_INPAINT_MASK_MISSING",
                34,
                "block",
                f"遮罩不存在：{mask}",
                field="inpaint.mask",
            )

    if inpaint.get("facefix") and (canvas or mask):
        for label, present in (
            ("--remake", bool((spec.get("viggle") or {}).get("remake"))),
            ("--pins", bool(str((spec.get("viggle") or {}).get("pins") or "").strip())),
            ("--first-frame", bool(spec.get("firstFrame"))),
            ("--last-frame", bool(spec.get("lastFrame"))),
        ):
            if present:
                _add(
                    issues,
                    "V34_INPAINT_CONFLICT",
                    34,
                    "block",
                    f"FaceFix 不能与 {label} 同时使用",
                    field="inpaint.facefix",
                    hint="移除 FaceFix，或去掉关键帧 / Remake / pins 设置。",
                )

    if canvas or mask or inpaint.get("facefix"):
        for token in (spec.get("advanced") or {}).get("extraArgs") or []:
            text = str(token)
            for flag in ("--controlnet", "--spectral"):
                if text == flag or text.startswith(flag + "="):
                    _add(
                        issues,
                        "V34_INPAINT_CONFLICT",
                        34,
                        "block",
                        f"局部重绘不能与 {flag} 同时使用",
                        field="advanced.extraArgs",
                        hint="移除专家模式里的该参数，或关闭局部重绘。",
                    )
```

- [ ] **Step 4: 跑测试**

Run: `python -m pytest -q tests/test_validate.py`
Expected: 全绿。注意原有 V08 / V09 / V10 用例仍通过；`_rule_inpaint` 与它们并存是预期行为。

- [ ] **Step 5: 提交**

```powershell
git add app/validate.py tests/test_validate.py
git commit -m "feat(validate): add inpaint rules (rule 34)"
```

---

### Task 5: 遮罩上传端点

**Files:**
- Modify: `app/server.py`（import；Pydantic 模型；`@app.post("/api/inpaint/mask")`）
- Test: `tests/test_server.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_server.py` 末尾追加（顶部已有 `Path`；补 `import base64`）：

```python
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_inpaint_mask_endpoint_requires_session_and_roundtrips(app_env) -> None:
    client, _ctx, _tmp = app_env
    body = {"session": "inpaint", "png": base64.b64encode(_PNG_1X1).decode()}
    assert client.post("/api/inpaint/mask", json=body).status_code == 403

    client.get("/")
    response = client.post("/api/inpaint/mask", json=body)
    assert response.status_code == 200
    data = response.json()
    assert Path(data["path"]).is_file()
    assert (data["width"], data["height"]) == (1, 1)
    assert client.get("/api/media/preview", params={"path": data["path"]}).status_code == 200

    bad_b64 = client.post("/api/inpaint/mask", json={"session": "inpaint", "png": "not base64!"})
    assert bad_b64.status_code == 400
    bad_png = client.post(
        "/api/inpaint/mask",
        json={"session": "inpaint", "png": base64.b64encode(b"not a png").decode()},
    )
    assert bad_png.status_code == 400
    bad_session = client.post(
        "/api/inpaint/mask",
        json={"session": "../x", "png": base64.b64encode(_PNG_1X1).decode()},
    )
    assert bad_session.status_code == 400


def test_inpaint_mask_endpoint_rejects_large_png(app_env, monkeypatch) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    monkeypatch.setattr("app.inpaint.MAX_MASK_BYTES", 16)
    response = client.post(
        "/api/inpaint/mask",
        json={"session": "inpaint", "png": base64.b64encode(_PNG_1X1).decode()},
    )
    assert response.status_code == 413
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_server.py -k inpaint_mask`
Expected: FAIL（404 / 405）。

- [ ] **Step 3: 实现端点**

`app/server.py` 顶部加 `import base64`、`import binascii`，并加：

```python
from .inpaint import InpaintError, InpaintTooLarge, save_mask_png
```

在 `MediaProbePayload` 附近加：

```python
class InpaintMaskPayload(BaseModel):
    session: str = "inpaint"
    png: str
```

在 `media_preview` 之前插入：

```python
    @app.post("/api/inpaint/mask")
    async def inpaint_mask(payload: InpaintMaskPayload) -> dict[str, Any]:
        try:
            data = base64.b64decode(payload.png, validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise HTTPException(status_code=400, detail="遮罩数据不是合法的 base64") from None
        try:
            return await run_in_threadpool(
                lambda: save_mask_png(data, session=payload.session, root=paths.data_root())
            )
        except InpaintTooLarge as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from None
        except InpaintError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
```

- [ ] **Step 4: 跑测试**

Run: `python -m pytest -q tests/test_server.py -k "inpaint_mask or requires_session"`
Expected: 全绿。

- [ ] **Step 5: 提交**

```powershell
git add app/server.py tests/test_server.py
git commit -m "feat(api): add inpaint mask upload endpoint"
```

---

### Task 5b: 音轨探测（Task 0 校准新增的必需项）

**Files:**
- Modify: `app/media.py`（`probe_video`）
- Test: `tests/test_media.py`

Task 0 实测：无音轨视频 + `--audio <canvas>` 会失败（`tela: media: … has no audio`），而省略 `--audio` 会**生成**新音频。因此页面必须知道画布有没有音轨。

- [ ] **Step 1: 写失败测试**

在 `tests/test_media.py` 追加（该用例用 fake ffprobe 的输出夹具，参考文件里已有的 monkeypatch 方式；若没有 fake，则 monkeypatch `app.media.run_capture` 返回含 `codec_type` 的 JSON）：

```python
def test_probe_video_reports_audio_presence(monkeypatch) -> None:
    import json

    payload = {
        "streams": [
            {"codec_type": "video", "width": 320, "height": 256, "duration": "3.04"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "3.04"},
    }

    def fake_run(argv, timeout=0.0):
        return 0, json.dumps(payload)

    monkeypatch.setattr("app.media.run_capture", fake_run)
    probe = probe_video(Path("clip.mp4"), ffprobe="ffprobe")
    assert probe["hasAudio"] is True

    payload["streams"] = [payload["streams"][0]]
    probe = probe_video(Path("silent.mp4"), ffprobe="ffprobe")
    assert probe["hasAudio"] is False
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_media.py -k has_audio`
Expected: FAIL（`KeyError: 'hasAudio'`）。

- [ ] **Step 3: 改 `probe_video`**

- ffprobe 参数改为同时列出音频流：`-show_entries stream=codec_type,width,height,duration:format=duration`（已有 `-select_streams v:0` 时改成不加 `-select_streams`，或额外跑一次 `-select_streams a:0`；推荐一次调用、不选流）。
- 找到第一个 `codec_type == "video"` 的流取宽高 / 时长（保持现有行为），并新增 `result["hasAudio"] = any(stream.get("codec_type") == "audio" for stream in streams)`。ffprobe 不可用或解析失败时不要编造：`hasAudio` 缺省为 `False`，页面据此走保守分支。
- `/api/media/probe` 返回的 `AssetProbe` 类型同步加 `hasAudio?: boolean`（`web/src/lib/types.ts`）。

- [ ] **Step 4: 跑测试**

Run: `python -m pytest -q tests/test_media.py`
Expected: 全绿（含既有用例）。

- [ ] **Step 5: 提交**

```powershell
git add app/media.py web/src/lib/types.ts tests/test_media.py
git commit -m "feat(media): report whether a video has an audio track"
```

---

### Task 6: 前端外壳（类型、API、路由、入口清理）

**Files:**
- Modify: `web/src/lib/api.ts`、`web/src/lib/router.ts`、`web/src/App.tsx`、`web/src/pages/Tools.tsx`、`web/src/components/workbench/ModePicker.tsx`、`web/src/components/workbench/DraftBar.tsx`、`web/src/pages/Generate.tsx`、`web/src/pages/Overview.tsx`
- Test: `cd web; pnpm exec tsc --noEmit`

- [ ] **Step 1: API 方法**

`web/src/lib/api.ts` 的 `probeAssets` 之后加：

```ts
  saveInpaintMask: (png: string, session = "inpaint") =>
    request<{ path: string; width: number; height: number; bytes: number }>("/api/inpaint/mask", {
      method: "POST",
      body: JSON.stringify({ session, png }),
    }),
```

- [ ] **Step 2: 路由**

`web/src/lib/router.ts`：

```ts
  | { name: "inpaint" }
```

`parseHash()` 的 `if (parts[0] === "tools")` 块里加：

```ts
    if (parts[1] === "inpaint") return { name: "inpaint" };
```

导出：

```ts
export function inpaintHash(): string {
  return "#/tools/inpaint";
}
```

- [ ] **Step 3: App 路由**

`web/src/App.tsx` 加：

```tsx
import { InpaintPage } from "./pages/Inpaint";
```

及 `switch (route.name)` 中：

```tsx
      case "inpaint":
        return <InpaintPage onNavigate={navigate} />;
```

- [ ] **Step 4: 工具卡片启用**

`web/src/pages/Tools.tsx`：把局部重绘的禁用卡片替换为：

```tsx
        <Card className="tool-card">
          <CardBody>
            <div className="row gap-2">
              <Paintbrush size={18} />
              <h3>局部重绘 · FaceFix</h3>
              <Badge tone="success">可用</Badge>
            </div>
            <p className="muted small">
              用遮罩指定重绘区域；可配合 FaceFix 裁剪放大、保留原音轨，并在完成后对比原画与结果。
            </p>
            <Button variant="secondary" size="sm" onClick={() => onNavigate("#/tools/inpaint")}>
              打开工具
            </Button>
          </CardBody>
        </Card>
```

删除不再使用的 `Lock` import；更新页头文案与顶部注释（不再说局部重绘是禁用占位）。

- [ ] **Step 5: 工作台与草稿入口**

`ModePicker.tsx`：

```ts
  { title: "专业工具", ids: ["viggle-remake", "quantize"] },
```

并在文件顶部注释里加一段与 storyboard / refmod 相同意思的说明：`inpaint` 需要独立画布页，入口是 `#/tools/inpaint`。

`DraftBar.tsx`：

```ts
  const drafts = (draftsQuery.data?.drafts ?? []).filter((item) => item.mode !== "inpaint");
```

`Generate.tsx`：在 `if (!spec || !modesQuery.data)` 之后、正式 `return` 之前插入迁移提示：

```tsx
  if (spec.mode === "inpaint") {
    return (
      <div className="page">
        <Card>
          <CardBody>
            <div className="workbench-head">
              <div>
                <h2>局部重绘已迁移到工具页</h2>
                <p className="muted small">
                  局部重绘 / FaceFix 现在使用带画布、遮罩预览与结果对比的独立页面。
                </p>
              </div>
              <Button variant="primary" onClick={() => onNavigate("#/tools/inpaint")}>
                打开局部重绘
              </Button>
            </div>
          </CardBody>
        </Card>
      </div>
    );
  }
```

（按钮图标可选；需要时从 lucide 加 `Paintbrush`。）

`Overview.tsx`：从“后续里程碑”文案中删除“局部重绘 · FaceFix”。

- [ ] **Step 6: 创建可编译的页面骨架**

新建 `web/src/pages/Inpaint.tsx`，先只保证路由可进入（Task 9 会整体替换）：

```tsx
import { Button, Card, CardBody, usePageMeta } from "../components/ui";

export function InpaintPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("局部重绘", "遮罩重绘与 FaceFix");
  return (
    <div className="page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <div>
              <h2>局部重绘 · FaceFix</h2>
              <p className="muted small">正在准备画布与遮罩控件…</p>
            </div>
            <Button variant="ghost" onClick={() => onNavigate("#/tools")}>
              返回工具
            </Button>
          </div>
        </CardBody>
      </Card>
    </div>
  );
}
```

- [ ] **Step 7: 校验类型**

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 通过。

- [ ] **Step 8: 提交**

```powershell
git add web/src/lib web/src/App.tsx web/src/pages/Tools.tsx web/src/pages/Inpaint.tsx web/src/components/workbench web/src/pages/Generate.tsx web/src/pages/Overview.tsx
git commit -m "feat(ui): route and enable the inpaint tool"
```

---

### Task 7: 遮罩像素工具与画布组件

**Files:**
- Create: `web/src/lib/mask.ts`、`web/src/components/inpaint/InpaintCanvas.tsx`
- Test: `cd web; pnpm exec tsc --noEmit` + 手工验证

- [ ] **Step 1: `web/src/lib/mask.ts` 的接口与实现**

至少导出：

```ts
export type MaskKind = "image" | "video" | "";
export interface MaskModifiers { invert: boolean; grow: number; feather: number; }

export function kindFromPath(path: string): MaskKind;
export async function imageToLuminancePng(src: string): Promise<{ png: string; width: number; height: number }>;
export async function maskPreviewDataUrl(src: string, mods: MaskModifiers, maxSide?: number): Promise<string>;
```

核心实现要点（逐字保留常量，避免和引擎契约漂移）：

```ts
const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "webp", "bmp"]);
const VIDEO_EXTS = new Set(["mp4", "mov", "mkv", "webm"]);

export function kindFromPath(path: string): MaskKind {
  const suffix = path.split(/[\\/]/).pop()?.split(".").pop()?.toLowerCase() ?? "";
  if (IMAGE_EXTS.has(suffix)) return "image";
  if (VIDEO_EXTS.has(suffix)) return "video";
  return "";
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.decoding = "async";
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("无法读取图片"));
    img.src = src;
  });
}

function context(width: number, height: number): CanvasRenderingContext2D {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) throw new Error("当前浏览器不支持 Canvas 2D");
  return ctx;
}

async function canvasToBase64(canvas: HTMLCanvasElement): Promise<string> {
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"));
  if (!blob) throw new Error("无法编码遮罩 PNG");
  const url = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("无法读取遮罩数据"));
    reader.readAsDataURL(blob);
  });
  return url.slice(url.indexOf(",") + 1);
}

export async function imageToLuminancePng(src: string) {
  const img = await loadImage(src);
  const ctx = context(img.naturalWidth, img.naturalHeight);
  ctx.drawImage(img, 0, 0);
  const data = ctx.getImageData(0, 0, ctx.canvas.width, ctx.canvas.height);
  const px = data.data;
  for (let i = 0; i < px.length; i += 4) {
    const y = Math.round(0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2]);
    px[i] = px[i + 1] = px[i + 2] = y;
    px[i + 3] = 255;
  }
  ctx.putImageData(data, 0, 0);
  return { png: await canvasToBase64(ctx.canvas), width: ctx.canvas.width, height: ctx.canvas.height };
}
```

`maskPreviewDataUrl` 在降采样（长边 ≤ 512）后：灰度 → `invert` 取反 → 对值数组做可分离 max filter（膨胀，半径 = `grow * scale`）→ 可分离 box blur（羽化，半径 = `feather * scale`）→ 写回 8 位灰度 + alpha=255，再 `canvas.toDataURL("image/png")`。两套卷积函数必须是纯函数，便于复查；注意防除零、边缘夹取。

说明：
- 遮罩归一化用默认透明画布，不额外铺黑底；透明像素没有可靠 RGB，会按 0（保留）处理，页面文案仍提示“透明通道忽略”。
- `PNG` 上传前先由 `imageToLuminancePng` 转为不透明灰度；`MP4` 不走这里。
- 上传 base64 时调用 `api.saveInpaintMask(png)`，把返回的 `path` 写入 `inpaint.mask`。

- [ ] **Step 2: 新建 `InpaintCanvas.tsx`**

接口：

```ts
export function InpaintCanvas({
  canvasPath,
  canvasKind,
  maskPath,
  maskKind,
  modifiers,
}: {
  canvasPath: string;
  canvasKind: "image" | "video" | "";
  maskPath: string;
  maskKind: "image" | "video" | "";
  modifiers: MaskModifiers;
})
```

要求：
- 无画布时渲染 `EmptyState`（提示选择图片/视频或从作品库选）。
- 图片画布：`<img src={api.mediaUrl(canvasPath)}>` + 遮罩预览 `<img>` 叠层；预览 URL 由 `maskPreviewDataUrl(api.mediaUrl(maskPath), modifiers)` 放进 `useEffect` 计算，依赖只用 `maskPath` 与三个标量，卸载时取消旧 promise。
- 视频画布：`<video controls muted playsInline src={api.mediaUrl(canvasPath)}>`（原生控件，可 seek / 播放以取帧）。
- 遮罩为图片：绝对定位的 `<img className="inpaint-mask-overlay" src={preview} alt="" />`。
- 遮罩为 MP4 且画布为视频：第二层 `<video muted playsInline className="inpaint-mask-overlay">`，监听底层视频的 `play` / `pause` / `seeked` / `timeupdate` 来同步 `currentTime` 并跟随播放；不支持近似 `invert/grow/feather` 预览（底层 MP4 已固定）。
- 外层用一个 shrink-wrap 的 `.inpaint-frame` 包住 base 与 overlay，保证叠层与画布同框；遮罩 `pointer-events: none`。

- [ ] **Step 3: 跑类型检查**

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 通过。

---

### Task 8: 参数控件与滑动对比

**Files:**
- Create: `web/src/components/inpaint/MaskControls.tsx`、`web/src/components/inpaint/BeforeAfterCompare.tsx`
- Test: `cd web; pnpm exec tsc --noEmit`

- [ ] **Step 1: `MaskControls.tsx`**

接口：

```ts
export function MaskControls({
  value,
  onChange,
}: {
  value: InpaintSpec;
  onChange: (patch: Partial<InpaintSpec>) => void;
})
```

控件：
- `Switch` 的 `invert`（反相遮罩）；两个数字输入 `grow` / `feather`（整数，0–4096，step 1；页面侧限制常用范围）。
- `denoise`：`<input type="range" min={0.01} max={1} step={0.01}>` 加数值显示；旁边提示“FaceFix 建议 0.55–0.75”。
- `diffDiffusion`：`Select`（`auto` / `on` / `off`）。
- 文案说明白 / 黑 / 灰与 alpha 忽略；遮罩 MP4 不提供近似修饰预览的说明由 `InpaintCanvas` 或本卡片给出。

- [ ] **Step 2: `BeforeAfterCompare.tsx`**

接口：

```ts
export function BeforeAfterCompare({
  before,
  after,
  kind,
}: {
  before: string;
  after: string;
  kind: "image" | "video";
})
```

要求：
- 图片：两层 `<img>`，结果层用 `clipPath: inset(0 0 0 ${position}%)`；一个 `<input type="range">` 控制 0–100；标签“原画 / 结果”。
- 视频：两层 `<video muted playsInline>` 叠放；一个共享的播放/暂停按钮、一个时间滑块；`play()` / `pause()` 同时作用于两层，`timeupdate` 时若漂移 > 0.05 s 就对齐；时长取较短的；滑块同时控制擦除位置。默认静音。
- 两边都用 `api.mediaUrl()` 包装；`aria-label` 标注“对比位置”，滑块可键盘操作。

- [ ] **Step 3: 类型检查**

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 通过。

---

### Task 9: `Inpaint.tsx` 页面、提交与结果

**Files:**
- Modify: `web/src/pages/Inpaint.tsx`（替换 Task 6 的骨架）；按需在 `web/src/styles.css` 加 `.inpaint-frame` / `.inpaint-mask-overlay` 等少量样式
- Test: `cd web; pnpm exec tsc --noEmit`、`pnpm build`、真机手工验证

- [ ] **Step 1: 页面加载与自动保存**

- 组件签名 `export function InpaintPage({ onNavigate }: { onNavigate: (hash: string) => void })`；`usePageMeta("局部重绘", "遮罩重绘与 FaceFix")`。
- 页面内公共修改函数（所有控件都经它改 Spec）：

```ts
const patch = (fn: (draft: Spec) => void) => {
  setSpec((current) => {
    if (!current) return current;
    const draft = structuredClone(current);
    fn(draft);
    return draft;
  });
};
```

- 挂载：`api.draft("inpaint")`；`ApiError.status === 404` 时 `api.defaults("inpaint")`；失败显示错误卡片。
- 把 `next` 包一层 `{ ...next, inpaint: inpaintOf(next) }`，并设 `draftLoaded=true`。
- 防抖 700 ms：`api.saveDraft("inpaint", spec, "局部重绘")`；状态“保存中 / 已保存 / 保存失败”。把 `spec` 与 `draftLoaded` 作为依赖；首次加载不要立刻回写。

- [ ] **Step 2: 画布与遮罩选择**

画布（原生 `api.pick({kind:"file", filters:[{label:"图片/视频", pattern:"*.png;*.jpg;*.jpeg;*.webp;*.mp4;*.mov;*.mkv;*.webm"}]})` 或 `LibraryPickerDialog` 单选）：
```ts
const probe = (await api.probeAssets([path])).assets[0];
if (!probe?.exists) throw new Error(probe?.error || "画布不存在");
if (probe.kind !== "image" && probe.kind !== "video") {
  toast.error("画布类型不支持", "请选择图片或视频");
  return;
}
patch((draft) => {
  const kind = probe.kind; // "image" | "video"
  draft.inpaint = { ...inpaintOf(draft), canvas: path, followCanvas: true };
  if (kind === "image") {
    draft.output.frames = 1;
    delete draft.output.durationS;
    draft.audio = { mode: "none", path: "" };
  } else if (probe.hasAudio) {
    draft.audio = { mode: "file", path };
  } else {
    // A silent canvas cannot use --audio <canvas> (engine rejects it), and
    // omitting --audio generates new audio, so "keep the original" is off.
    draft.audio = { mode: "none", path: "" };
    toast.info?.("该视频没有音轨", "无法保留原音频；不会生成新音轨");
  }
});
```
保留 `grow` / `feather` / `invert`；切画布时动画头会在同一次 `patch` 里改完。

遮罩：
- 图片扩展名（png/jpg/jpeg/webp）→ `imageToLuminancePng(api.mediaUrl(path))` → `api.saveInpaintMask(png)` → 写入返回的 `path`；
- `.mp4` → 直接写入；
- 其他 → toast 不支持。
- 保存 `maskProbe`（上传响应宽高或 `api.probeAssets`）用于与画布尺寸的提示。
- 遮罩选择过程中的错误 toast 显示 `ApiError.message/detail`，不把旧 `inpaint.mask` 清空。

- [ ] **Step 3: 页面表单与校验**

- 头部：标题、健康状态、`返回工具`、`打开队列`、`开始生成`（`blocks > 0` 或没有 canvas/mask 或正在提交时禁用）。
- 左列：`<InpaintCanvas ... modifiers={inpaintOf(spec)} />`；画布卡（更换 / 清除 / 尺寸与时长 / 从作品库选）；遮罩卡（选择 / 从作品库选 / 清除 / 契约提示 / 尺寸不一致提示）；`MaskControls`；FaceFix 卡（`Switch` + 说明 + denoise 提示 + 与 Remake/首尾帧/pins 冲突提示）。FaceFix 开关检查 `capabilities.flags.includes("--facefix")`；`--canvas` 缺失时禁用相关入口。
- 右列：checkpoint `Select`（`diffusionOptions(modelsQuery.data?.models)`，与 Dub 页一致）；`PromptEditor`；`AssetSlots`（`inputs={["refs"]}`, `modeLabel="局部重绘 / FaceFix"`）；音轨卡（仅视频画布出现“保留原音轨”，由 `audio.mode === "file" && audio.path === canvas` 派生；关掉时 `audio={mode:"none",path:""}`）；输出折叠：`followCanvas` 开关、`steps`、`seed`、`output.dir`（`PathPicker`）/`output.name`。`followCanvas` 关掉时再显示宽高 / 帧数输入。
- 防抖 300 ms 后调用 `useValidation` / `useCommandPreview`（`keepPrevious: true`）；用 `IssueSummary` + `IssueModal` 展示 `validation.data.issues`，`applyFix(spec, issue)` / `isAutoFixable` 处理可自动修复项。命令预览用 `CommandPreviewPanel`。
- 提交：`api.createJob(spec, \`局部重绘 · ${basename(spec.inpaint.canvas)}\`)`；成功后 `setActiveJobId(result.job.id)`、`setSubmittedCanvas(inpaintOf(spec).canvas)`；出错 toast。

- [ ] **Step 4: 结果卡**

- `const jobQuery = useJob(activeJobId);` 状态为运行中 / 完成 / 失败时显示不同内容；“在队列中打开”链接到 `queueHash(activeJobId)`。
- 成功时取第一个 `kind` 为 `video` 或 `image` 的 artifact；用 `BeforeAfterCompare before={api.mediaUrl(submittedCanvas)} after={api.mediaUrl(artifact.path)} kind={artifact.kind === "video" ? "video" : "image"} />`。
- 对比的前图必须来自 `submittedCanvas`（提交快照），不是当前表单的 canvas；失败时显示 `job.error.message` 和日志入口。
- 组件卸载时清理未完成的 job 轮询由 TanStack Query 自动处理，不额外写定时器。

- [ ] **Step 5: 样式**

在 `styles.css` 加：
```css
.inpaint-frame { position: relative; display: inline-block; max-width: 100%; line-height: 0; }
.inpaint-frame > img, .inpaint-frame > video { display: block; max-width: 100%; max-height: 60vh; }
.inpaint-mask-overlay { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; opacity: 0.45; mix-blend-mode: screen; pointer-events: none; }
```
对比滑块可用类似现有 `.range` / `.slider` 的样式；不要引入新 UI 库。

- [ ] **Step 6: 运行类型检查与构建**

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 通过。
Run: `cd web; pnpm build`
Expected: 通过（当前沙箱若报 `spawn EPERM`，在完整权限环境重跑，不得声称通过）。

- [ ] **Step 7: 提交**

```powershell
git add web/src/pages/Inpaint.tsx web/src/components/inpaint web/src/lib/mask.ts web/src/styles.css
git commit -m "feat(ui): add localized inpaint and FaceFix tool"
```

---

### Task 10: 文档、版本与打包验证

**Files:**
- Modify: `docs/api.md`、`docs/usage.md`、`features.md`、`design.md`、`README.md`、`AGENTS.md`、`docs/history.md`
- Modify: `app/__init__.py`、`web/package.json`、`build.ps1`、`installer/installer.nsi`
- Test: 全量 pytest、tsc、build、真机验收矩阵

- [ ] **Step 1: 文档**

- `docs/api.md`：端点表加 `POST /api/inpaint/mask`，给出请求 / 成功响应 / 400 / 413；说明 `inpaint` 模式与 `followCanvas` 不新增渲染端点；如果需要列校验码，把 `V34_INPAINT_*` 放进校验码说明。
- `docs/usage.md`：新增“局部重绘 / FaceFix”章节：画布与遮罩、白黑灰契约与 alpha、denoise 0.55–0.75、FaceFix 的 bbox / 0.26 MP、保留原音轨、结果对比、H04 尚未支持、中文路径限制；删除/改写“只有参数，没有画布”和“工具页置灰”的旧描述。
- `features.md`：H 节 H01/H02/H03/H05/H06/H07 标“已交付”，H04 标 P2/未做；C01 从工作台模式列表删除 `inpaint`；规则表加第 34 行；§6 里“只有参数输入”行更新；§8 待办移除局部重绘。
- `design.md`：§6.6.1 的 `inpaint` 段加 `followCanvas` 与 typed 说明；里程碑 / 工具页注记（第 116、1618、2136 行附近）改为“仍在后续：H04 画刷绘制”；工具页卡片描述不再说禁用。
- `README.md`：路由表 / 功能列表 / 已知限制同步；`#/tools/inpaint` 入口与“局部重绘工具已可用”。
- `AGENTS.md`：§1 当前状态、§3 目录地图（`app/inpaint.py`、`web/src/pages/Inpaint.tsx`、`web/src/components/inpaint/`、`web/src/lib/mask.ts`）、路由表、规则数 33→34、测试数量按实测更新；§9 把“局部重绘是禁用占位”改为 H04 之后的范围。
- `docs/history.md`：在顶部或下一节记录本次交付（含 Task 0 校准结论与验证命令 / 数量）。不要编造未执行的验证。

- [ ] **Step 2: 版本**

四处一致到 `0.13.0`：

```powershell
# app/__init__.py: __version__ = "0.13.0"
# web/package.json: "version": "0.13.0"
# build.ps1: 默认 -Version "0.13.0"
# installer/installer.nsi: APP_VERSION / APP_VERSION4 -> 0.13.0
```

改完 `installer/installer.nsi` 与 `build.ps1` 后检查前三个字节是否为 `EF BB BF`（UTF-8 BOM）；不是就恢复。`build.ps1` 只自动校验 `app/__init__.py` 与 `web/package.json` 与传入版本一致。

- [ ] **Step 3: 全量检查**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt
cd web; pnpm exec tsc --noEmit; pnpm build
```

记录实际通过数量；若沙箱限制，写明在完整权限环境执行的步骤。

- [ ] **Step 4: 真机验收**

按设计 §10.2 / 附录 A 的矩阵执行，并至少覆盖：

- 图片画布 + PNG 遮罩，`denoise 0.65`，FaceFix 开，输出 PNG；
- 视频画布 + PNG / MP4 遮罩，`--audio <canvas>` 保留原音轨；
- FaceFix 的 bbox 裁剪在小脸 / 大脸 / 多帧移动上的观感；
- 无音轨视频、无遮罩、遮罩文件缺失、JPG 遮罩（应被页面归一为 PNG）、`--controlnet` 冲突；
- 中文路径画布 / 遮罩 / 输出目录；
- 结果对比：图片滑块、视频同步播放、任务失败时的消息和队列链接；
- 旧引擎回滚（能力缺失）时的页面提示与规则 27 阻断。

- [ ] **Step 5: 打包**

```powershell
.\build.ps1 -SkipWeb
```

或完整 `.\build.ps1`（完整环境）。按仓库惯例验证免安装版启动、安装包安装/卸载（静默卸载保留用户数据）、产物版本资源与 `0.13.0` 一致。

- [ ] **Step 6: 提交**

```powershell
git add docs app/__init__.py web/package.json build.ps1 installer/installer.nsi AGENTS.md README.md features.md design.md
git commit -m "docs(release): document inpaint / FaceFix and bump 0.13.0"
```

---

### Task 11: Phase B · H04 画刷（后续，不随本次提交）

**Files:**
- Modify: `web/src/components/inpaint/InpaintCanvas.tsx`、`web/src/pages/Inpaint.tsx`、`web/src/lib/mask.ts`
- Test: 手工验证 + `tsc --noEmit` + `pnpm build`

- [ ] 在遮罩层上加画刷 / 橡皮 / 矩形 / 填充，撤销重做，清空；绘制只在离屏 canvas 上进行。
- [ ] “保存遮罩”才把当前 canvas 灰度导出为 PNG，经 `api.saveInpaintMask` 上传为新的不可变文件，并把 `inpaint.mask` 指到新路径；不覆盖旧遮罩。
- [ ] 视频先做“对当前帧绘制并应用到所有帧”的静态 PNG 遮罩；逐帧 / 关键帧与 MP4 导出单列为下一阶段（需 ffmpeg 转码与引擎校准）。
- [ ] 更新 `features.md` H04、`docs/usage.md` 与真机验收记录；不把 H04 标成已完成直到手工验证通过。

---

## 3. 验收清单

- [ ] Task 0 校准结果已写入设计文档；任何与设计假定冲突的项都有明确处理。
- [ ] `python -m pytest -q tests/test_inpaint.py tests/test_spec.py tests/test_command.py tests/test_validate.py tests/test_server.py` 全绿；全量 pytest 记录实际数量。
- [ ] `app/command.py` 对非 inpaint 模式的既有 argv 黄金用例逐字节不变。
- [ ] `inpaint` 模式的视频画布不发 `--size` / `--frames`；图片画布发 `--frames 1`；`followCanvas=False` 恢复显式几何；输出后缀正确。
- [ ] 规则 34 的 7 个 code 各有测试；V08 / V09 / V10 仍工作。
- [ ] `POST /api/inpaint/mask` 需要会话、拒绝坏 base64 / 坏 PNG / 越权 session / 过大文件；返回路径能被媒体预览读取。
- [ ] `#/tools` 卡片可用；`#/tools/inpaint` 能加载、自动保存、校验、命令预览、入队；旧 inpaint 草稿有迁移提示。
- [ ] 画布选择后音轨默认 `file/canvas`；图片画布无音轨选项。
- [ ] JPG / WebP 遮罩被归一为 PNG 并写入 `data_root()/inpaint/inpaint/`；令牌唯一、旧文件不被覆盖。
- [ ] 结果卡能显示原画 / 结果对比；视频同步播放；失败有日志入口。
- [ ] `tsc --noEmit`、`pnpm build`、打包、冒烟检查通过；版本号四处一致。
- [ ] 文档（API、usage、features、design、README、AGENTS、history）与实际行为一致；不声称未执行的验证。

## 4. 风险与回滚

- **Task 0 不通过**：优先改设计而不是硬写前端；`followCanvas` 默认降级为假即可退回显式几何。
- **图片遮罩对视频只作用首帧**：规则 34 对视频画布只允许 `.mp4` 遮罩，页面在选到 PNG 时给出明确阻断提示。
- **无音轨视频配合 `--audio` 被拒**：扩展 `probe_video` 的 `hasAudio`（单独一个小任务），默认关闭保留音轨；不要把失败静默吞掉。
- **规则 34 误伤旧模式**：仅 `mode == "inpaint"` 时要求 canvas / mask；canvas / mask 存在时做类型与存在性检查；出问题时先加豁免测试再改规则。
- **遮罩上传体积 / 内存**：32 MiB 原始 PNG 上限、413 明确文案；前端遮罩预览降采样到 ≤ 512 像素长边。
- **中文路径**：只能依赖 `pathalias`；验收时真跑；失败不要声称已解决。
- **回滚**：后端改动可单独 revert；`inpaint` 模式原本就无 UI，回滚前端不会破坏旧 Spec。不要把 `inpaint` 从 `MODE_IDS` 删除。

## 5. 参考

- 设计文档：`docs/superpowers/specs/2026-12-18-inpaint-facefix-design.md`
- 上游：<https://github.com/sfumato-ai/tela/blob/main/docs/cli.md>（Localized Inpainting & FaceFix、Incompatible Flags Matrix）
- 既有范式：`web/src/pages/Dub.tsx`（专用工具页 + 防抖校验 / 预览 / 提交）、`web/src/pages/RefMod.tsx`（路径选择与预检）、`web/src/components/workbench/AssetSlots.tsx`、`web/src/components/workbench/PromptEditor.tsx`、`web/src/components/workbench/IssueList.tsx`。
- 仓库约定：`AGENTS.md` §5–§8；`design.md` §6.6；`features.md` §H；`docs/api.md`。
