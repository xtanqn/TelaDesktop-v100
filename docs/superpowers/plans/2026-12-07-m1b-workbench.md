# M1-B · 生成工作台、素材槽、六段式编辑器与命令预览 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在没有 JobRunner 的前提下，让用户完成“选模式 → 选素材 → 写六段式提示词 → 调参数 → 看到后端权威校验结果与真实 tela argv → 存/读草稿”的完整前端闭环。

**Architecture:** 后端只补两块薄能力——`app/drafts.py`（`config/specs/<id>.json` 草稿读写）与 `app/media.py`（素材探测 + 受白名单约束的本地媒体预览），全部经 `app/server.py` 暴露为 JSON 信封；校验与命令仍复用 M1-A 的 `prepare_spec` / `validate_spec` / `preview_command`，前端不复制规则。前端新增 `#/generate` 路由与 `pages/Generate.tsx`，把 Spec 当唯一事实来源：所有控件只改 Spec，校验与命令预览由 `/api/validate`、`/api/command/preview` 防抖回填。

**Tech Stack:** Python 3.12+ / FastAPI（本阶段不引入 SQLite、不做 subprocess 运行）、React 18 + TypeScript strict + Vite 6 + TanStack Query + Zustand。

---

## 1. 范围与口径

### 1.1 本阶段交付

| 分层 | 内容 |
|---|---|
| 草稿 | `config/specs/<id>.json`；列表 / 读取 / 保存 / 删除；原子写；id 与体积校验 |
| 素材 | 原生多选对话框接入；图片/视频/音频探测（格式、尺寸、时长、可读性）；白名单内媒体流 |
| 工作台 UI | 模式选择器、素材槽（含排序与每槽尺寸修饰）、六段式提示词编辑器、参数面板、底部校验条 |
| 命令 | 实时命令预览（argv / 展示串 / `.ps1` / `.bat`）、复制与导出 |
| 校验 UX | 分级列表、点击定位到字段、一键修复（`fix.kind = set / clear / openSettings / switchMode`） |

### 1.2 明确不做（留给 M1-C / D）

- 开始生成、取消、日志、进度、GPU 独占锁（C 阶段）。
- 结果预览、作品库、`/api/library*`、缩略图缓存（D 阶段）。
- 前端单元测试框架：不引入 Vitest，不声明“前端测试通过”；双端一致性靠后端 pytest + `tsc` + 构建期人工核对。
- 拖放导入素材：WebView2 下 HTML5 drop 拿不到真实路径，本阶段统一走原生选择对话框（L02 全局拖放在 M1-D 之后再评估）。

### 1.3 版本与提交

- 版本保持 `0.1.0`（M1-E 才升 `0.2.0`）。
- 每个 Task 一次提交，前缀 `M1-B:`。
- 提交前跑 `python -m pytest -q`；前端改动跑 `cd web; pnpm exec tsc --noEmit`。**注意：本机沙箱下 pytest 的临时目录会因 0700 权限被拒，需以完全权限运行测试（见 §4）。**

---

## 2. 文件结构

| 文件 | 责任 |
|---|---|
| `app/drafts.py` | 草稿 id 校验、列表、读取、原子保存、删除 |
| `app/media.py` | 媒体类型判定、图片尺寸解析、ffprobe 时长、白名单预览守卫 |
| `app/server.py` | 新增 `/api/specs*`、`/api/media/*`；`/api/fs/pick` 记录已选路径进白名单 |
| `tests/test_drafts.py` | 草稿读写、id 拒绝、体积上限、列表排序 |
| `tests/test_media.py` | 类型判定、PNG/JPEG/WebP 尺寸、白名单拒绝/放行 |
| `tests/test_api_workbench.py` | 新端点形状、鉴权、草稿往返、媒体越权 |
| `web/src/lib/specTypes.ts` | `Spec`、`SpecModeMeta`、`Issue`、`ValidationResult`、`CommandPreview`、`Draft*` |
| `web/src/lib/spec.ts` | `getPath/setPath/applyFix`、六段式解析与序列化、帧数↔秒、字段标签 |
| `web/src/lib/api.ts` | 新增 `modes/defaults/validate/preview/models/specs/media` 调用 |
| `web/src/lib/queries.ts` | `useModes`、`useModels`、`useDrafts`、`useValidate`、`usePreview` |
| `web/src/stores/workbench.ts` | 当前草稿状态：spec、draftId、dirty、最近修复提示 |
| `web/src/pages/Generate.tsx` | 三栏工作台骨架 + 底部校验/命令条 |
| `web/src/components/workbench/ModePicker.tsx` | 模式卡片（P0 高亮） |
| `web/src/components/workbench/AssetSlots.tsx` | 素材槽：添加/移除/排序/尺寸修饰/类型校验 |
| `web/src/components/workbench/PromptEditor.tsx` | 纯文本与六段式双向同步、字数、台词标签提示 |
| `web/src/components/workbench/ParamsPanel.tsx` | 模型/采样/精度/加速/显存/输出 |
| `web/src/components/workbench/IssueList.tsx` | 分级问题列表 + 修复按钮 + 字段定位 |
| `web/src/components/workbench/CommandPreview.tsx` | argv 高亮、复制、`.ps1`/`.bat` 导出、保存配方 |
| `web/src/components/workbench/DraftBar.tsx` | 草稿选择、另存、删除、自动保存状态 |
| `web/src/styles.css` | 追加工作台样式段（沿用设计令牌） |
| `README.md` / `AGENTS.md` | API 表与当前状态同步 |

---

## 3. 关键契约（前后端共用）

```ts
type Issue = {
  code: string;
  ruleId: number;
  level: "block" | "warn" | "info";
  field?: string;          // spec 点路径；DOM 上写作 data-field="<field>"
  message: string;
  hint?: string;
  fix?: { kind: "set" | "clear" | "download" | "openSettings" | "switchMode"; label: string; value?: unknown; route?: string };
};
```

- 校验与预览都以 `spec` 为唯一输入，后端返回归一化后的 `spec` 时必须**整体替换**前端状态（自动吸附事实上发生在后端）。
- 防抖：输入 350ms 后触发 `/api/validate`；命令预览只在校验结果到达后按同一 spec 请求，避免两套结果错位。
- 前端不做规则判断；只做“必填高亮”这类纯展示提示。

新增 API：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/specs` | 草稿列表 `{ drafts: [{ id, title, mode, updatedAt, createdAt, sizeBytes }] }` |
| GET | `/api/specs/{id}` | `{ draft: { id, title, spec, createdAt, updatedAt } }` |
| PUT | `/api/specs/{id}` | body `{ spec, title? }` → `{ draft }`，服务端归一化后落盘 |
| DELETE | `/api/specs/{id}` | `{ ok: true }` |
| POST | `/api/media/probe` | body `{ paths: string[] }` → `{ assets: [{ path, exists, kind, sizeBytes, width, height, durationS, error }] }` |
| GET | `/api/media/preview?path=` | 图片/视频/音频字节流（白名单内），支持 `Range` |

---

## 4. 环境注意

本机 DSH 沙箱会把 `TEMP` 指向一个受限目录，pytest 默认 `tmp_path` 会在其中创建 0700 目录，随后被沙箱令牌拒绝（`PermissionError: [WinError 5]`），表现为大量 setup error。**这不是代码问题。** 只有在完全权限下 `python -m pytest -q` 才能得到真实结果（基线 147 passed）。

---

## Task 1: 草稿存储

**Files:**
- Create: `app/drafts.py`
- Test: `tests/test_drafts.py`

- [ ] **Step 1: 写失败测试**

```python
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.drafts import DraftError, DraftStore, valid_draft_id


def test_valid_ids() -> None:
    assert valid_draft_id("draft")
    assert valid_draft_id("img-16mp_2")
    assert not valid_draft_id("")
    assert not valid_draft_id("../evil")
    assert not valid_draft_id("a/b")
    assert not valid_draft_id("CON")
    assert not valid_draft_id("x" * 65)


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    saved = store.save("draft", {"mode": "i2v", "prompt": {"text": "hi"}}, title="测试")
    assert saved["id"] == "draft"
    assert saved["title"] == "测试"
    loaded = store.load("draft")
    assert loaded["spec"]["prompt"]["text"] == "hi"


def test_list_orders_by_updated_at_desc(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    store.save("a", {"mode": "i2v"})
    store.save("b", {"mode": "t2v"})
    store.save("a", {"mode": "image-16mp"})
    listed = store.list()
    assert [item["id"] for item in listed] == ["a", "b"]


def test_rejects_traversal_and_missing(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    with pytest.raises(DraftError):
        store.load("../settings")
    with pytest.raises(DraftError):
        store.load("nope")


def test_rejects_oversized_spec(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    with pytest.raises(DraftError):
        store.save("big", {"mode": "i2v", "prompt": {"text": "x" * (3 * 1024 * 1024)}})


def test_tolerates_corrupt_file(tmp_path: Path) -> None:
    root = tmp_path / "specs"
    root.mkdir(parents=True)
    (root / "broken.json").write_text("{not json", encoding="utf-8")
    store = DraftStore(root)
    assert store.list() == []
    with pytest.raises(DraftError):
        store.load("broken")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_drafts.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'app.drafts'`

- [ ] **Step 3: 实现 `app/drafts.py`**

```python
"""Spec drafts persisted as one JSON file per draft under config/specs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .util import atomic_write_json, now_iso, read_json, remove_tree_safe  # noqa: F401

DRAFT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
RESERVED = {"con", "prn", "aux", "nul", "com1", "com2", "lpt1", "lpt2"}
MAX_SPEC_BYTES = 2 * 1024 * 1024


class DraftError(ValueError):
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
                }
            )
        items.sort(key=lambda item: item["updatedAt"], reverse=True)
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
        encoded = json.dumps(spec, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > MAX_SPEC_BYTES:
            raise DraftError("草稿内容过大（上限 2 MB）", "DRAFT_TOO_LARGE")
        existing = read_json(path, None) if path.is_file() else None
        created = ""
        if isinstance(existing, dict):
            created = str(existing.get("createdAt") or "")
        stamp = now_iso()
        payload = {
            "schema": 1,
            "id": path.stem,
            "title": (title or "").strip() or (existing or {}).get("title") or path.stem,
            "spec": spec,
            "createdAt": created or stamp,
            "updatedAt": stamp,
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
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/test_drafts.py -q`
Expected: 6 passed

- [ ] **Step 5: 提交**

```
git add app/drafts.py tests/test_drafts.py
git commit -m "M1-B: add spec draft store"
```

---

## Task 2: 素材探测与预览白名单

**Files:**
- Create: `app/media.py`
- Test: `tests/test_media.py`

- [ ] **Step 1: 写失败测试**

```python
from __future__ import annotations

from pathlib import Path

from app.media import MediaGuard, media_kind, probe_asset, read_image_size

PNG_1x1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000000020001e221bc330000000049454e44ae426082"
)


def _write_png(path: Path, size: tuple[int, int] = (1, 1)) -> Path:
    # header only is enough for size parsing
    width, height = size
    header = PNG_1x1[:16] + width.to_bytes(4, "big") + height.to_bytes(4, "big")
    path.write_bytes(header + PNG_1x1[24:])
    return path


def test_media_kind_by_extension(tmp_path: Path) -> None:
    assert media_kind(tmp_path / "a.png") == "image"
    assert media_kind(tmp_path / "a.MP4") == "video"
    assert media_kind(tmp_path / "a.wav") == "audio"
    assert media_kind(tmp_path / "a.txt") == ""


def test_reads_png_dimensions(tmp_path: Path) -> None:
    path = _write_png(tmp_path / "a.png", (3552, 4736))
    assert read_image_size(path) == (3552, 4736)


def test_probe_reports_missing(tmp_path: Path) -> None:
    asset = probe_asset(tmp_path / "nope.png")
    assert asset["exists"] is False
    assert asset["error"]


def test_guard_allows_roots_and_rejects_outside(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    inside = _write_png(out / "a.png")
    outside = _write_png(tmp_path / "b.png")
    guard = MediaGuard()
    assert guard.allows(inside, [out])
    assert not guard.allows(outside, [out])
    guard.remember(str(outside))
    assert guard.allows(outside, [out])
    assert not guard.allows(out / ".." / "out" / ".." / "b.png", [out])


def test_guard_rejects_non_media(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    text = out / "a.txt"
    text.write_text("x")
    assert not MediaGuard().allows(text, [out])
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_media.py -q`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `app/media.py`**

```python
"""Asset probing plus a whitelist guard for local media streaming."""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable

from .util import run_capture

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS

CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
}

MAX_REMEMBERED = 512


def media_kind(path: Path | str) -> str:
    suffix = Path(str(path)).suffix.lower()
    if suffix in IMAGE_EXTS:
        return "image"
    if suffix in VIDEO_EXTS:
        return "video"
    if suffix in AUDIO_EXTS:
        return "audio"
    return ""


def content_type(path: Path | str) -> str:
    return CONTENT_TYPES.get(Path(str(path)).suffix.lower(), "application/octet-stream")


def read_image_size(path: Path) -> tuple[int, int] | None:
    """Read pixel size from PNG/JPEG/GIF/BMP/WebP headers (no Pillow)."""
    try:
        with Path(path).open("rb") as fh:
            head = fh.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
            if head[:6] in {b"GIF87a", b"GIF89a"}:
                return int.from_bytes(head[6:8], "little"), int.from_bytes(head[8:10], "little")
            if head[:2] == b"BM" and len(head) >= 26:
                return abs(int.from_bytes(head[18:22], "little", signed=True)), abs(
                    int.from_bytes(head[22:26], "little", signed=True)
                )
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                fh.seek(12)
                chunk = fh.read(18)
                if chunk[:4] == b"VP8X":
                    width = int.from_bytes(chunk[8:11], "little") + 1
                    height = int.from_bytes(chunk[11:14], "little") + 1
                    return width, height
                if chunk[:3] == b"\x2f" and chunk[3:4]:
                    pass
                return None
            if head[:2] == b"\xff\xd8":
                fh.seek(2)
                while True:
                    marker = fh.read(2)
                    if len(marker) < 2 or marker[0] != 0xFF:
                        return None
                    code = marker[1]
                    if code in {0xD8, 0xD9}:
                        continue
                    length = int.from_bytes(fh.read(2), "big")
                    if code in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                        data = fh.read(5)
                        return int.from_bytes(data[3:5], "big"), int.from_bytes(data[1:3], "big")
                    fh.seek(max(0, length - 2), os.SEEK_CUR)
    except (OSError, ValueError):
        return None
    return None


def probe_video(path: Path) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {}
    code, out = run_capture(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,duration:format=duration",
            "-of",
            "json",
            str(path),
        ],
        timeout=20.0,
    )
    if code != 0:
        return {}
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return {}
    stream = (data.get("streams") or [{}])[0]
    result: dict[str, Any] = {}
    if stream.get("width") and stream.get("height"):
        result["width"] = int(stream["width"])
        result["height"] = int(stream["height"])
    duration = stream.get("duration") or (data.get("format") or {}).get("duration")
    try:
        if duration is not None:
            result["durationS"] = round(float(duration), 3)
    except (TypeError, ValueError):
        pass
    return result


def probe_asset(raw: str) -> dict[str, Any]:
    path = Path(os.path.expandvars(os.path.expanduser(str(raw or "")))).resolve()
    kind = media_kind(path)
    base: dict[str, Any] = {
        "path": str(path),
        "exists": path.is_file(),
        "kind": kind,
        "name": path.name,
        "sizeBytes": 0,
        "width": None,
        "height": None,
        "durationS": None,
        "error": "" if kind else "不支持的素材类型",
    }
    if not base["exists"]:
        base["error"] = "文件不存在"
        return base
    try:
        base["sizeBytes"] = path.stat().st_size
    except OSError as exc:
        base["error"] = f"无法读取文件：{exc}"
        return base
    if kind == "image":
        size = read_image_size(path)
        if size:
            base["width"], base["height"] = size
        else:
            base["error"] = "无法识别图片尺寸"
    elif kind == "video":
        base.update(probe_video(path))
    elif kind == "audio":
        base["durationS"] = None
    return base


class MediaGuard:
    """Allow local media only under approved roots or explicitly picked paths."""

    def __init__(self, limit: int = MAX_REMEMBERED) -> None:
        self._lock = threading.Lock()
        self._limit = limit
        self._seen: OrderedDict[str, None] = OrderedDict()

    def remember(self, raw: str) -> None:
        text = _norm(raw)
        if not text:
            return
        with self._lock:
            self._seen[text] = None
            self._seen.move_to_end(text)
            while len(self._seen) > self._limit:
                self._seen.popitem(last=False)

    def remember_many(self, paths: Iterable[str]) -> None:
        for item in paths or []:
            self.remember(item)

    def allows(self, raw: str | Path, roots: Iterable[Path | str]) -> bool:
        target = _norm(raw)
        if not target:
            return False
        path = Path(target)
        if not path.is_file() or not media_kind(path):
            return False
        with self._lock:
            remembered = target in self._seen
        if remembered:
            return True
        for root in roots or []:
            try:
                base = Path(os.path.expanduser(str(root))).resolve()
            except (OSError, RuntimeError, ValueError):
                continue
            try:
                if path == base or base in path.parents:
                    return True
            except OSError:
                continue
        return False


def _norm(raw: str | Path) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        return str(Path(os.path.expandvars(os.path.expanduser(text))).resolve())
    except (OSError, RuntimeError, ValueError):
        return ""
```

> 实现提示：`read_image_size` 的 WebP 分支只处理 `VP8X`（含 alpha/动画的常见导出）；`VP8 `/`VP8L` 返回 `None`，探测结果 `error` 非空时前端显示“无法识别尺寸”，不阻断加入素材槽。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/test_media.py -q`
Expected: 5 passed

- [ ] **Step 5: 提交**

```
git add app/media.py tests/test_media.py
git commit -m "M1-B: add media probe and preview guard"
```

---

## Task 3: 接入 API、前端契约与 README

**Files:**
- Modify: `app/server.py`
- Modify: `web/src/lib/types.ts`、`web/src/lib/api.ts`
- Modify: `README.md`
- Test: `tests/test_api_workbench.py`

- [ ] **Step 1: 写失败测试**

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

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000000020001e221bc330000000049454e44ae426082"
)


@pytest.fixture()
def client_env(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    settings.update(
        {"paths": {"models": str(tmp_path / "models"), "output": str(tmp_path / "out"), "cache": str(tmp_path / "cache")}}
    )
    ctx = AppContext(
        settings=settings,
        engine=EngineManager(root=tmp_path / "engines" / "tela"),
        bus=EventBus(),
        service=EngineService(EngineManager(root=tmp_path / "engines" / "tela"), EventBus()),
        token=TOKEN,
        port=8794,
    )
    with TestClient(create_app(ctx)) as client:
        client.get("/")
        yield client, ctx, tmp_path


def test_draft_roundtrip(client_env) -> None:
    client, _ctx, _tmp = client_env
    assert client.get("/api/specs").json() == {"drafts": []}
    put = client.put("/api/specs/main", json={"spec": {"mode": "i2v", "prompt": {"text": "hi"}}, "title": "主草稿"})
    assert put.status_code == 200
    body = put.json()["draft"]
    assert body["title"] == "主草稿"
    assert body["spec"]["mode"] == "i2v"
    assert client.get("/api/specs/main").json()["draft"]["spec"]["prompt"]["text"] == "hi"
    listed = client.get("/api/specs").json()["drafts"]
    assert listed[0]["id"] == "main"
    assert client.delete("/api/specs/main").json()["ok"] is True
    assert client.get("/api/specs/main").status_code == 404


def test_draft_rejects_bad_id(client_env) -> None:
    client, _ctx, _tmp = client_env
    response = client.put("/api/specs/..%2Fevil", json={"spec": {"mode": "i2v"}})
    assert response.status_code in {400, 404}


def test_media_probe_and_preview(client_env) -> None:
    client, ctx, tmp_path = client_env
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    picked = out / "ref.png"
    picked.write_bytes(PNG)
    assets = client.post("/api/media/probe", json={"paths": [str(picked)]}).json()["assets"]
    assert assets[0]["kind"] == "image" and assets[0]["width"] == 1
    response = client.get("/api/media/preview", params={"path": str(picked)})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")


def test_media_preview_blocks_outside_roots(client_env) -> None:
    client, _ctx, tmp_path = client_env
    secret = tmp_path / "secret.png"
    secret.write_bytes(PNG)
    assert client.get("/api/media/preview", params={"path": str(secret)}).status_code == 403


def test_pick_remembers_paths(client_env, monkeypatch) -> None:
    client, ctx, tmp_path = client_env
    picked = tmp_path / "picked.png"
    picked.write_bytes(PNG)
    monkeypatch.setattr(server_module, "pick_dialog", lambda *a, **k: [str(picked)])
    assert client.post("/api/fs/pick", json={"kind": "file"}).json()["paths"] == [str(picked)]
    assert client.get("/api/media/preview", params={"path": str(picked)}).status_code == 200
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_api_workbench.py -q`
Expected: FAIL（404 / 不存在的端点）

- [ ] **Step 3: 修改 `app/server.py`**

3a. 导入与上下文：

```python
from .drafts import DraftError, DraftStore
from .media import MediaGuard, content_type, probe_asset
```

`AppContext.__init__` 末尾增加：

```python
        self.drafts = DraftStore(paths.config_dir() / "specs")
        self.media = MediaGuard()
```

3b. 错误码映射（`_status_for`）：

```python
    if code in {"DRAFT_NOT_FOUND"}:
        return 404
    if code in {"DRAFT_ID_INVALID", "DRAFT_TOO_LARGE", "DRAFT_SPEC_INVALID"}:
        return 400
```

3c. 异常处理器（与 `SpecError` 并列）：

```python
    @app.exception_handler(DraftError)
    async def draft_error_handler(_request: Request, exc: DraftError):
        return JSONResponse(_error_payload(exc.code, exc.message, ""), status_code=_status_for(exc.code))
```

3d. payload 模型：

```python
class DraftPayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    title: str = ""


class MediaProbePayload(BaseModel):
    paths: list[str] = Field(default_factory=list)
```

3e. `/api/fs/pick` 末尾记录白名单：

```python
        ctx.media.remember_many(paths_out)
        return {"paths": paths_out}
```

3f. 新增端点（放在 spec 区块之后）：

```python
    # ------------------------------------------------------------------
    # drafts / media
    # ------------------------------------------------------------------
    @app.get("/api/specs")
    async def specs_list() -> dict[str, Any]:
        return {"drafts": await run_in_threadpool(ctx.drafts.list)}

    @app.get("/api/specs/{draft_id}")
    async def specs_get(draft_id: str) -> dict[str, Any]:
        return {"draft": await run_in_threadpool(ctx.drafts.load, draft_id)}

    @app.put("/api/specs/{draft_id}")
    async def specs_put(draft_id: str, payload: DraftPayload) -> dict[str, Any]:
        base = payload.spec if payload.spec else {"mode": "ref2va-swap"}
        spec, _issues = prepare_spec(base)
        draft = await run_in_threadpool(ctx.drafts.save, draft_id, spec, payload.title)
        return {"draft": draft}

    @app.delete("/api/specs/{draft_id}")
    async def specs_delete(draft_id: str) -> dict[str, Any]:
        await run_in_threadpool(ctx.drafts.delete, draft_id)
        return {"ok": True}

    @app.post("/api/media/probe")
    async def media_probe(payload: MediaProbePayload) -> dict[str, Any]:
        paths_in = [str(item) for item in payload.paths][:64]
        assets = await run_in_threadpool(lambda: [probe_asset(item) for item in paths_in])
        return {"assets": assets}

    @app.get("/api/media/preview")
    async def media_preview(path: str, request: Request):
        roots = [ctx.settings.output_dir(), ctx.settings.models_dir(), paths.data_root()]
        extra = _draft_media_paths(ctx)
        allowed = ctx.media.allows(path, roots) or any(
            _same_path(path, item) for item in extra
        )
        if not allowed:
            raise HTTPException(status_code=403, detail="该路径不在允许的素材范围内")
        target = Path(path)
        return FileResponse(target, media_type=content_type(target))
```

3g. 草稿引用路径补全（放在 `_probe_path` 之前）：

```python
def _draft_media_paths(ctx: AppContext) -> set[str]:
    """Paths referenced by saved drafts, so reopening a draft keeps previews."""
    found: set[str] = set()
    for item in ctx.drafts.list():
        try:
            draft = ctx.drafts.load(item["id"])
        except DraftError:
            continue
        spec = draft.get("spec") or {}
        model = spec.get("model") or {}
        candidates = [model.get("checkpoint"), model.get("dwdAdapter"), spec.get("firstFrame"), spec.get("lastFrame")]
        candidates += [ref.get("path") for ref in spec.get("refs") or [] if isinstance(ref, dict)]
        audio = spec.get("audio") or {}
        if str(audio.get("mode") or "") == "file":
            candidates.append(audio.get("path"))
        for value in candidates:
            text = str(value or "").strip()
            if text:
                found.add(os.path.normcase(os.path.abspath(os.path.expanduser(text))))
    return found


def _same_path(raw: str, normalized: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(os.path.expandvars(os.path.expanduser(raw)))) == normalized
    except (OSError, ValueError):
        return False
```

3h. `bootstrap.features` 更新：

```python
            "features": {
                "generation": True,
                "workbench": True,
                "library": False,
                "models": False,
                "serve": False,
                "engineManagement": not ctx.external_engine,
            },
```

- [ ] **Step 4: 更新 `web/src/lib/types.ts` 与 `web/src/lib/api.ts`**

`types.ts` 追加：

```ts
export interface SpecIssue {
  code: string;
  ruleId: number;
  level: "block" | "warn" | "info";
  field?: string;
  message: string;
  hint?: string;
  fix?: { kind: "set" | "clear" | "download" | "openSettings" | "switchMode"; label: string; value?: unknown; route?: string };
}

export interface SpecSummary {
  block: number;
  warn: number;
  info: number;
  ok: boolean;
  total: number;
}

export interface SpecModeMeta {
  id: string;
  label: string;
  description: string;
  output: string;
  p0: boolean;
  requires: string[];
}

export interface SpecValidation {
  spec: Spec;
  issues: SpecIssue[];
  summary: SpecSummary;
}

export interface CommandPreview {
  argv: string[];
  display: string;
  ps1: string;
  bat: string;
  promptPath: string;
  outputPath: string | null;
}

export interface PreviewResult extends SpecValidation {
  preview: CommandPreview;
}

export interface ModelEntry {
  name: string;
  relPath: string;
  path: string;
  role: string;
  sizeBytes: number;
  precision: string;
  quant: string;
  modifiedAt: string;
}

export interface ModelCatalog {
  root: string;
  exists: boolean;
  scannedAt: string;
  roles: Record<string, ModelEntry[]>;
  roleLabels: Record<string, string>;
  count: number;
  totalBytes: number;
}

export interface DraftSummary {
  id: string;
  title: string;
  mode: string;
  updatedAt: string;
  createdAt: string;
  sizeBytes: number;
}

export interface Draft {
  id: string;
  title: string;
  spec: Spec;
  createdAt: string;
  updatedAt: string;
}

export interface AssetProbe {
  path: string;
  exists: boolean;
  kind: "image" | "video" | "audio" | "";
  name: string;
  sizeBytes: number;
  width: number | null;
  height: number | null;
  durationS: number | null;
  error: string;
}
```

并在同文件导出 `Spec`（见 Task 4，把 `specTypes.ts` 内容并入 `types.ts` 之后，这里写 `export interface Spec { ... }`；为避免循环依赖，**Spec 类型定义放在 `types.ts`**）。

`api.ts` 追加：

```ts
  modes: () => request<{ version: number; modes: SpecModeMeta[] }>("/api/spec/modes"),
  defaults: (mode: string) => request<{ spec: Spec }>(`/api/spec/defaults?mode=${encodeURIComponent(mode)}`),
  validate: (spec: Spec) => request<SpecValidation>("/api/validate", { method: "POST", body: JSON.stringify({ spec }) }),
  preview: (spec: Spec, engineExe = "tela.exe") =>
    request<PreviewResult>("/api/command/preview", { method: "POST", body: JSON.stringify({ spec, engineExe }) }),
  models: () => request<{ models: ModelCatalog }>("/api/models"),
  drafts: () => request<{ drafts: DraftSummary[] }>("/api/specs"),
  draft: (id: string) => request<{ draft: Draft }>(`/api/specs/${encodeURIComponent(id)}`),
  saveDraft: (id: string, spec: Spec, title = "") =>
    request<{ draft: Draft }>(`/api/specs/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify({ spec, title }) }),
  deleteDraft: (id: string) => request<{ ok: boolean }>(`/api/specs/${encodeURIComponent(id)}`, { method: "DELETE" }),
  probeAssets: (paths: string[]) => request<{ assets: AssetProbe[] }>("/api/media/probe", { method: "POST", body: JSON.stringify({ paths }) }),
  mediaUrl: (path: string) => `/api/media/preview?path=${encodeURIComponent(path)}`,
```

- [ ] **Step 5: 更新 README API 表**

在 `/api/models/scan` 行后插入：

```
| GET | `/api/specs` | 草稿列表 |
| GET/PUT/DELETE | `/api/specs/{id}` | 草稿读取 / 归一化保存 / 删除 |
| POST | `/api/media/probe` | 素材探测（类型、尺寸、时长） |
| GET | `/api/media/preview?path=` | 白名单内媒体流（图片/视频/音频） |
```

- [ ] **Step 6: 运行测试**

Run: `python -m pytest -q`
Expected: 全部通过（147 + 新增）

- [ ] **Step 7: 提交**

```
git add app/server.py web/src/lib/types.ts web/src/lib/api.ts README.md tests/test_api_workbench.py
git commit -m "M1-B: expose draft and media APIs"
```

---

## Task 4: 前端 Spec 类型、工具与状态

**Files:**
- Create: `web/src/lib/spec.ts`
- Create: `web/src/stores/workbench.ts`
- Modify: `web/src/lib/types.ts`（Spec 定义）

- [ ] **Step 1: 在 `types.ts` 定义 Spec**

```ts
export type AudioMode = "forced" | "generate" | "none" | "file";
export type LoraMode = "fold" | "branch" | "ref" | "none";

export interface SpecRef {
  id: string;
  kind: "image" | "video" | "audio";
  path: string;
  sizeExpr?: string;
  pinnedIndex?: number;
}

export interface SpecLora {
  path: string;
  strength?: number;
  mode?: LoraMode;
}

export interface Spec {
  specVersion: number;
  mode: string;
  engine: { version: string };
  model: { checkpoint: string; preset: string; loras: SpecLora[]; dwdAdapter: string; imageVae: string };
  refs: SpecRef[];
  firstFrame: string;
  lastFrame: string;
  refmods: { ref: string; strength?: number; copies?: number }[];
  prompt: { text: string; negative: string; fileMode: boolean };
  output: {
    dir: string;
    name: string;
    size?: string;
    width?: number;
    height?: number;
    frames: number;
    seed: number;
    crf: number;
    pixFmt: string;
  };
  sampling: { sampler: string; steps: number; cfg: number; shift: string; knots: string };
  quant: Record<string, string>;
  accel: Record<string, unknown>;
  memory: Record<string, unknown>;
  audio: { mode: AudioMode; path: string };
  inpaint: Record<string, unknown>;
  storyboard: { source: string; filePath: string; shots: unknown[] };
  viggle: { pins: string; keyframeUntil: number | null; remake: boolean };
  advanced: { extraArgs: string[] };
}
```

- [ ] **Step 2: 实现 `web/src/lib/spec.ts`**

```ts
import type { Spec, SpecIssue } from "./types";

export const SIX_SECTIONS = [
  "subject_definitions",
  "summary",
  "retention_analysis",
  "detailed_description",
  "overall_soundscape",
  "non_diegetic_music",
] as const;

export type SixSection = (typeof SIX_SECTIONS)[number];

export const SECTION_LABELS: Record<SixSection, string> = {
  subject_definitions: "主体定义",
  summary: "一句话概述",
  retention_analysis: "保持分析",
  detailed_description: "详细描述",
  overall_soundscape: "整体声景",
  non_diegetic_music: "画外音乐",
};

const SECTION_HEAD_RE = new RegExp(`^\\s*(${SIX_SECTIONS.join("|")})\\s*[:：]`, "i");

export function getPath(source: unknown, path: string): unknown {
  if (!path) return source;
  let current: unknown = source;
  for (const key of path.split(".")) {
    if (current === null || current === undefined) return undefined;
    if (Array.isArray(current)) {
      const index = Number(key);
      if (!Number.isInteger(index)) return undefined;
      current = current[index];
    } else if (typeof current === "object") {
      current = (current as Record<string, unknown>)[key];
    } else {
      return undefined;
    }
  }
  return current;
}

export function setPath<T>(source: T, path: string, value: unknown): T {
  const keys = path.split(".").filter(Boolean);
  if (keys.length === 0) return source;
  const clone = structuredClone(source) as unknown as Record<string, unknown>;
  let cursor: Record<string, unknown> = clone;
  for (let index = 0; index < keys.length - 1; index += 1) {
    const key = keys[index];
    const next = cursor[key];
    if (next === null || typeof next !== "object") {
      cursor[key] = /^\d+$/.test(keys[index + 1]) ? [] : {};
    }
    cursor = cursor[key] as Record<string, unknown>;
  }
  cursor[keys[keys.length - 1]] = value;
  return clone as unknown as T;
}

export function applyFix(spec: Spec, issue: SpecIssue): Spec {
  const fix = issue.fix;
  if (!fix) return spec;
  if (fix.kind === "set" && issue.field) return setPath(spec, issue.field, fix.value);
  if (fix.kind === "clear" && issue.field) {
    const current = getPath(spec, issue.field);
    return setPath(spec, issue.field, Array.isArray(current) ? [] : "");
  }
  return spec;
}

export function framesToSeconds(frames: number): number {
  return Math.max(1, frames) / 24;
}

export function formatFrames(frames: number): string {
  if (frames <= 1) return "1 帧（静图）";
  const seconds = framesToSeconds(frames);
  return `${frames} 帧 · ${seconds.toFixed(2)}s @24fps`;
}

export function nearestGrid(frames: number): number {
  if (frames <= 1) return 1;
  const steps = Math.round((frames - 5) / 17);
  return Math.max(5, 17 * Math.max(0, steps) + 5);
}

export function nearest32(value: number): number {
  return Math.max(32, Math.round(value / 32) * 32);
}

export function parseSections(text: string): Record<SixSection, string> {
  const result = {} as Record<SixSection, string>;
  for (const section of SIX_SECTIONS) result[section] = "";
  let current: SixSection | null = null;
  const buffer: Record<string, string[]> = {};
  for (const line of (text || "").split(/\r?\n/)) {
    const match = SECTION_HEAD_RE.exec(line);
    if (match) {
      current = match[1].toLowerCase() as SixSection;
      buffer[current] = [line.slice(match[0].length).trim()];
      continue;
    }
    if (current) buffer[current].push(line);
  }
  for (const section of SIX_SECTIONS) {
    if (buffer[section]) result[section] = buffer[section].join("\n").trim();
  }
  return result;
}

export function serializeSections(sections: Record<SixSection, string>): string {
  return SIX_SECTIONS.map((section) => `${section}: ${sections[section] ?? ""}`.trimEnd()).join("\n\n");
}

export function sectionSkeleton(): string {
  return serializeSections(Object.fromEntries(SIX_SECTIONS.map((s) => [s, ""])) as Record<SixSection, string>);
}

export function parseAdvancedArgs(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

export function specKey(spec: Spec): string {
  return JSON.stringify(spec);
}
```

- [ ] **Step 3: 实现 `web/src/stores/workbench.ts`**

```ts
import { create } from "zustand";
import type { Draft, Spec, SpecIssue } from "../lib/types";

interface WorkbenchState {
  draftId: string;
  title: string;
  spec: Spec | null;
  baseline: string;
  dirty: boolean;
  savedAt: string | null;
  saving: boolean;
  lastIssues: SpecIssue[];
  setSpec: (spec: Spec, options?: { markDirty?: boolean }) => void;
  loadDraft: (draft: Draft) => void;
  startNew: (spec: Spec) => void;
  markSaved: (draft: Draft) => void;
  setSaving: (value: boolean) => void;
  setTitle: (value: string) => void;
  setIssues: (issues: SpecIssue[]) => void;
}

function fingerprint(spec: Spec | null): string {
  return spec ? JSON.stringify(spec) : "";
}

export const useWorkbench = create<WorkbenchState>((set) => ({
  draftId: "main",
  title: "主草稿",
  spec: null,
  baseline: "",
  dirty: false,
  savedAt: null,
  saving: false,
  lastIssues: [],
  setSpec: (spec, options) =>
    set((state) => ({
      spec,
      dirty: options?.markDirty === false ? state.dirty : fingerprint(spec) !== state.baseline,
    })),
  loadDraft: (draft) =>
    set({
      draftId: draft.id,
      title: draft.title,
      spec: draft.spec,
      baseline: fingerprint(draft.spec),
      dirty: false,
      savedAt: draft.updatedAt || null,
    }),
  startNew: (spec) =>
    set({ draftId: "main", title: "主草稿", spec, baseline: fingerprint(spec), dirty: false, savedAt: null }),
  markSaved: (draft) =>
    set({ baseline: fingerprint(draft.spec), dirty: false, savedAt: draft.updatedAt, saving: false, title: draft.title }),
  setSaving: (value) => set({ saving: value }),
  setTitle: (value) => set({ title: value }),
  setIssues: (issues) => set({ lastIssues: issues }),
}));
```

- [ ] **Step 4: 类型检查**

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 通过（新文件未被引用也应通过）

- [ ] **Step 5: 提交**

```
git add web/src/lib/spec.ts web/src/lib/types.ts web/src/stores/workbench.ts
git commit -m "M1-B: add spec types, helpers and workbench store"
```

---

## Task 5: 路由、侧栏与工作台骨架

**Files:**
- Modify: `web/src/lib/router.ts`
- Modify: `web/src/components/Sidebar.tsx`
- Modify: `web/src/App.tsx`
- Create: `web/src/pages/Generate.tsx`
- Create: `web/src/components/workbench/ModePicker.tsx`

- [ ] **Step 1: 路由新增 `generate`**

```ts
export type Route =
  | { name: "overview" }
  | { name: "generate" }
  | { name: "settings"; tab: string }
  | { name: "soon"; key: string }
  | { name: "notfound"; hash: string };

export function parseHash(hash: string): Route {
  const clean = hash.replace(/^#/, "") || "/";
  const parts = clean.split("/").filter(Boolean);
  if (parts.length === 0) return { name: "overview" };
  if (parts[0] === "generate") return { name: "generate" };
  if (parts[0] === "settings") return { name: "settings", tab: parts[1] || "general" };
  if (parts[0] === "soon") return { name: "soon", key: parts[1] || "generate" };
  return { name: "notfound", hash: clean };
}
```

- [ ] **Step 2: 侧栏“生成”指向 `#/generate`，去掉 M1 徽标**

```tsx
const workspaceNav: NavEntry[] = [
  { key: "generate", label: "生成", icon: <Sparkles size={17} />, href: "#/generate" },
  ...
```

`renderItem` 的 active 判定补一条：

```tsx
      (item.key === "generate" && route.name === "generate") ||
```

- [ ] **Step 3: App 接线**

```tsx
import { GeneratePage } from "./pages/Generate";
...
      case "generate":
        return <GeneratePage bootstrap={bootstrap} onNavigate={navigate} />;
```

- [ ] **Step 4: `pages/Generate.tsx` 骨架**

组件职责：加载模式元数据与默认 Spec；没有草稿时用默认 Spec；三栏布局；底部条。完整实现见 Task 9 的接线，此处先落地可编译骨架：

```tsx
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Command, ListChecks, Play, Save } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { Bootstrap, Spec } from "../lib/types";
import { useWorkbench } from "../stores/workbench";
import { toast } from "../stores/toasts";
import { Badge, Button, Card, CardBody, Spinner, Tooltip, usePageMeta } from "../components/ui";
import { ModePicker } from "../components/workbench/ModePicker";

export function GeneratePage({ bootstrap }: { bootstrap: Bootstrap; onNavigate: (hash: string) => void }) {
  usePageMeta("生成工作台", "选素材 · 写提示词 · 校验 · 命令预览");
  const modesQuery = useQuery({ queryKey: ["modes"], queryFn: api.modes, staleTime: Infinity });
  const spec = useWorkbench((state) => state.spec);
  const startNew = useWorkbench((state) => state.startNew);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    if (spec || !modesQuery.data) return;
    let cancelled = false;
    api
      .draft("main")
      .then((result) => !cancelled && useWorkbench.getState().loadDraft(result.draft))
      .catch(() => {
        api
          .defaults("ref2va-swap")
          .then((result) => !cancelled && startNew(result.spec))
          .catch((error) => setLoadError(error instanceof ApiError ? error.message : "无法创建草稿"));
      });
    return () => {
      cancelled = true;
    };
  }, [modesQuery.data, spec, startNew]);

  if (loadError) {
    return (
      <div className="page">
        <Card>
          <CardBody>
            <h2>工作台无法初始化</h2>
            <p className="muted">{loadError}</p>
            <Button onClick={() => window.location.reload()}>重新加载</Button>
          </CardBody>
        </Card>
      </div>
    );
  }

  if (!spec || !modesQuery.data) {
    return (
      <div className="page workbench-loading">
        <Spinner size={18} /> 正在读取模式与草稿…
      </div>
    );
  }

  const modeMeta = modesQuery.data.modes.find((mode) => mode.id === spec.mode);

  return (
    <div className="page workbench-page">
      <div className="workbench-head">
        <div>
          <h2>{modeMeta?.label ?? spec.mode}</h2>
          <p className="muted small">{modeMeta?.description ?? "未识别的模式"}</p>
        </div>
        <div className="row gap-2">
          <Badge tone="accent">{spec.mode}</Badge>
          <Badge tone="neutral">{modeMeta?.output ?? "mp4"}</Badge>
          {bootstrap.app.dev && <Badge tone="warn">DEV</Badge>}
        </div>
      </div>

      <div className="workbench-grid">
        <div className="workbench-col">
          <ModePicker modes={modesQuery.data.modes} current={spec.mode} />
          <div className="workbench-placeholder">
            <ListChecks size={16} /> 素材槽与提示词将在后续步骤接入
          </div>
        </div>
        <div className="workbench-col is-side">
          <div className="workbench-placeholder">
            <Command size={16} /> 参数与命令预览将在后续步骤接入
          </div>
        </div>
      </div>

      <div className="workbench-footer">
        <span className="muted small">
          <AlertTriangle size={13} /> 任务执行（开始/取消/日志）在 M1-C 提供，本页不会启动推理。
        </span>
        <span className="spacer" />
        <Tooltip content="M1-C 提供出片能力">
          <span>
            <Button variant="primary" icon={<Play size={15} />} disabled>
              开始生成
            </Button>
          </span>
        </Tooltip>
        <Button variant="secondary" icon={<Save size={15} />} disabled>
          保存配方
        </Button>
      </div>
    </div>
  );
}
```

- [ ] **Step 5: `components/workbench/ModePicker.tsx`**

```tsx
import clsx from "clsx";
import { Check, Image, Layers, Sparkles, Video } from "lucide-react";
import type { SpecModeMeta } from "../../lib/types";
import { Badge } from "../ui";

const GROUPS: { title: string; ids: string[] }[] = [
  { title: "核心模式", ids: ["ref2va-swap", "i2v", "image-16mp"] },
  { title: "扩展视频", ids: ["t2v", "fl2va-keyframes", "ref2va-multi", "long-video", "pih3-fast"] },
  { title: "专业工具", ids: ["storyboard", "inpaint", "viggle-remake", "image-4-8mp", "refmod", "quantize"] },
];

export function ModePicker({
  modes,
  current,
  onSelect,
  disabled = false,
}: {
  modes: SpecModeMeta[];
  current: string;
  onSelect?: (mode: string) => void;
  disabled?: boolean;
}) {
  const byId = new Map(modes.map((mode) => [mode.id, mode]));
  return (
    <section className="wb-card">
      <header className="wb-card-head">
        <Layers size={15} />
        <h3>生成模式</h3>
        <span className="muted small">P0 模式已完整接线</span>
      </header>
      {GROUPS.map((group) => (
        <div key={group.title} className="mode-group">
          <div className="mode-group-title">{group.title}</div>
          <div className="mode-grid">
            {group.ids.map((id) => {
              const meta = byId.get(id);
              if (!meta) return null;
              return (
                <button
                  key={id}
                  type="button"
                  className={clsx("mode-card", current === id && "is-active")}
                  onClick={() => onSelect?.(id)}
                  disabled={disabled}
                  aria-pressed={current === id}
                >
                  <span className="mode-card-top">
                    {meta.output === "png" ? <Image size={14} /> : <Video size={14} />}
                    <span className="mode-card-label">{meta.label}</span>
                    {meta.p0 && <Badge tone="accent">P0</Badge>}
                    {current === id && <Check size={14} className="mode-card-check" />}
                  </span>
                  <span className="mode-card-desc">{meta.description}</span>
                </button>
              );
            })}
          </div>
        </div>
      ))}
      <div className="mode-hint">
        <Sparkles size={13} />
        切换模式会套用该模式的推荐采样与输出默认值，已填写的素材与提示词保留。
      </div>
    </section>
  );
}
```

- [ ] **Step 6: 追加样式到 `web/src/styles.css`**

```css
/* ------------------------------------------------------------------ */
/* workbench (M1-B)                                                    */
/* ------------------------------------------------------------------ */
.workbench-page { gap: 12px; }
.workbench-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.workbench-head h2 { font-size: 17px; margin: 0; }
.workbench-grid { display: grid; grid-template-columns: minmax(0, 1fr) 380px; gap: 12px; align-items: start; }
.workbench-col { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.wb-card { background: var(--surface-1); border: 1px solid var(--border-soft); border-radius: var(--radius); }
.wb-card-head { display: flex; align-items: center; gap: 8px; padding: 10px 12px; border-bottom: 1px solid var(--border-soft); }
.wb-card-head h3 { font-size: 13px; margin: 0; font-weight: 600; }
.wb-card-body { padding: 12px; display: flex; flex-direction: column; gap: 10px; }
.mode-group { padding: 10px 12px 0; }
.mode-group-title { font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-faint); margin-bottom: 6px; }
.mode-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(196px, 1fr)); gap: 8px; }
.mode-card { text-align: left; background: var(--surface-2); border: 1px solid var(--border-soft); border-radius: var(--radius-sm); padding: 9px 10px; cursor: pointer; color: var(--text); display: flex; flex-direction: column; gap: 4px; }
.mode-card:hover:not(:disabled) { background: var(--surface-hover); border-color: var(--border-strong); }
.mode-card.is-active { border-color: var(--accent-border); background: var(--accent-dim); }
.mode-card:disabled { opacity: 0.55; cursor: not-allowed; }
.mode-card-top { display: flex; align-items: center; gap: 6px; }
.mode-card-label { font-size: 13px; font-weight: 600; }
.mode-card-check { margin-left: auto; color: var(--accent); }
.mode-card-desc { font-size: 11.5px; color: var(--muted); line-height: 1.5; }
.mode-hint { display: flex; gap: 6px; align-items: flex-start; padding: 10px 12px; font-size: 11.5px; color: var(--text-faint); }
.workbench-placeholder { display: flex; align-items: center; gap: 8px; padding: 18px; border: 1px dashed var(--border); border-radius: var(--radius); color: var(--text-faint); font-size: 12px; }
.workbench-loading { display: flex; align-items: center; gap: 8px; color: var(--muted); padding: 24px; }
.workbench-footer { position: sticky; bottom: -18px; display: flex; align-items: center; gap: 8px; padding: 10px 12px; background: var(--surface-2); border: 1px solid var(--border-soft); border-radius: var(--radius); }
@media (max-width: 1180px) { .workbench-grid { grid-template-columns: minmax(0, 1fr); } }
```

- [ ] **Step 7: 构建**

Run: `cd web; pnpm exec tsc --noEmit; pnpm build`
Expected: 通过

- [ ] **Step 8: 提交**

```
git add web/src/lib/router.ts web/src/components/Sidebar.tsx web/src/App.tsx web/src/pages/Generate.tsx web/src/components/workbench/ModePicker.tsx web/src/styles.css
git commit -m "M1-B: add generate route and workbench shell"
```

---

## Task 6: 素材槽

**Files:**
- Create: `web/src/components/workbench/AssetSlots.tsx`
- Modify: `web/src/pages/Generate.tsx`

- [ ] **Step 1: 实现 `AssetSlots.tsx`**

要点：
1. 两个按钮：`添加素材`（多选，图片/视频/音频）与 `添加首帧` / `添加尾帧`（单文件）。
2. 添加时调用 `api.pick({ kind: "file", filters })`，随后 `api.probeAssets(paths)` 展示尺寸/时长；不支持的扩展名直接 toast 拒绝并**不写入** spec。
3. 顺序即 `<Picture 1..N>` / `<Video 1>` / `<Audio 1>`；用上/下按钮 + HTML5 draggable 排序，排序后重排 `refs` 并保留其他字段。
4. 每张图片/视频可填 `sizeExpr`（如 `0.92mp`、`512x512`），空值走默认。
5. 每项显示缩略图：`<img src={api.mediaUrl(path)} loading="lazy" />`；视频/音频显示图标 + 时长。
6. 删除按钮；图片槽旁边的引用计数提示（提示词里 `<Picture N>` 出现次数）。

```tsx
export function AssetSlots({ spec, onChange, disabled }: { spec: Spec; onChange: (spec: Spec) => void; disabled?: boolean }) { ... }
```

- [ ] **Step 2: 接进 `Generate.tsx`**

在左栏 `ModePicker` 之后渲染 `<AssetSlots spec={spec} onChange={(next) => setSpec(next)} />`。

- [ ] **Step 3: 构建**

Run: `cd web; pnpm exec tsc --noEmit; pnpm build`

- [ ] **Step 4: 提交**

```
git add web/src/components/workbench/AssetSlots.tsx web/src/pages/Generate.tsx web/src/styles.css
git commit -m "M1-B: add asset slots"
```

---

## Task 7: 六段式提示词编辑器

**Files:**
- Create: `web/src/components/workbench/PromptEditor.tsx`
- Modify: `web/src/pages/Generate.tsx`

- [ ] **Step 1: 实现编辑器**

要点：
1. 顶部切换：`纯文本` / `六段式`（分段编辑）。
2. 纯文本模式：`<textarea>` 绑 `spec.prompt.text`，等宽字体、字数统计、行数、CSP 内联高亮不做（避免引入额外依赖）。
3. 六段模式：六个 `<textarea>`，用 `parseSections(spec.prompt.text)` 初始化；任一改动用 `serializeSections` 回写整段文本，保证纯文本与分段始终一致。
4. “插入六段骨架”按钮：把缺失的小节标题补进文本；已存在则只补缺失项。
5. 负面提示词：独立折叠区，`cfg <= 1` 时禁用并注明“cfg ≤ 1.0 时负面提示词不生效”。
6. 底部提示：`<d>[English] …</d>` 台词标签与 `<Picture N>` 引用计数。

- [ ] **Step 2: 接进 `Generate.tsx`**，放在素材槽之后。

- [ ] **Step 3: 构建**：`cd web; pnpm exec tsc --noEmit; pnpm build`

- [ ] **Step 4: 提交**：`M1-B: add six-section prompt editor`

---

## Task 8: 参数面板

**Files:**
- Create: `web/src/components/workbench/ParamsPanel.tsx`
- Modify: `web/src/pages/Generate.tsx`

- [ ] **Step 1: 实现分区**

1. **模型**：checkpoint（从 `/api/models` 的 `roles.diffusion` 下拉 + 手填）、preset 文本、LoRA 列表（path/strength/mode 三列，可增删）、`dwdAdapter`、`imageVae`。
2. **采样**：sampler（lcm/euler/piflow）、steps、cfg、shift、knots；“恢复推荐”按钮回到 `default_spec(mode)` 的采样段。
3. **输出**：`size` 预设下拉（`0.92mp`、`1.2mp`、`512x512`、`3552x4736`、自定义 `宽x高`）、`frames`（数字 + 吸附提示 + 秒数）、`seed`（-1 随机 / 0 仅图片 / 自定义 + 掷骰）、`crf`、`pixFmt`、输出目录（复用 `PathPicker`）、文件名、扩展名联动提示。
4. **精度**：`quant` 下拉的七个部件（dit / attn / attn-dense / attn-sparse / vae-video-enc / vae-video-dec / text），选项受模式与 checkpoint 精度过滤。
5. **加速与显存**（折叠）：`cudaGraph`、`refCache`、`refTokens`、`refMask`、`refVlmDrop`、`qkvChunk`、`preloadCodecs`、`encodeCache`、`vramBudget`、`windowFrames`、`windowOverlap`、`windowBlend`、`windowRope`、`audio.mode`。
6. **专家**（折叠）：`advanced.extraArgs` 每行一个 flag，解析回 `string[]`。

每个控件必须带 `data-field="<spec 路径>"`，供校验定位。

- [ ] **Step 2: 接进 `Generate.tsx`** 右栏（`is-side`）。

- [ ] **Step 3: 构建**：`cd web; pnpm exec tsc --noEmit; pnpm build`

- [ ] **Step 4: 提交**：`M1-B: add parameter panel`

---

## Task 9: 校验条、命令预览与草稿自动保存

**Files:**
- Create: `web/src/components/workbench/IssueList.tsx`
- Create: `web/src/components/workbench/CommandPreview.tsx`
- Create: `web/src/components/workbench/DraftBar.tsx`
- Modify: `web/src/lib/queries.ts`
- Modify: `web/src/pages/Generate.tsx`

- [ ] **Step 1: `queries.ts` 新增**

```ts
export function useModes() {
  return useQuery({ queryKey: ["modes"], queryFn: api.modes, staleTime: Infinity });
}

export function useModels() {
  return useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: 10_000 });
}

export function useDrafts() {
  return useQuery({ queryKey: ["drafts"], queryFn: api.drafts, staleTime: 5_000 });
}

export function useValidation(spec: Spec | null) {
  return useQuery({
    queryKey: ["validate", spec ? specKey(spec) : "none"],
    queryFn: () => api.validate(spec as Spec),
    enabled: Boolean(spec),
    staleTime: 5_000,
    placeholderData: (previous) => previous,
  });
}

export function useCommandPreview(spec: Spec | null) {
  return useQuery({
    queryKey: ["preview", spec ? specKey(spec) : "none"],
    queryFn: () => api.preview(spec as Spec),
    enabled: Boolean(spec),
    staleTime: 5_000,
    placeholderData: (previous) => previous,
  });
}
```

> 防抖：`Generate.tsx` 维护 `debouncedSpec`（350ms `useEffect` + `setTimeout`），把 `debouncedSpec` 传给上面两个 hook；控件改的是 `spec`，避免每个按键都打后端。

- [ ] **Step 2: `IssueList.tsx`**

要点：按 `block → warn → info` 排序；每条显示规则号、消息、`hint`；有 `fix` 时渲染按钮：

```tsx
<Button size="sm" variant="ghost" onClick={() => onFix(issue)}>{issue.fix.label}</Button>
```

点击整条 → `scrollIntoView` 到 `document.querySelector('[data-field="' + issue.field + '"]')` 并加 `is-flash` 类 1.6s。`openSettings` 的修复调用 `onNavigate(issue.fix.route)`。

- [ ] **Step 3: `CommandPreview.tsx`**

要点：
1. 以 `<pre>` 展示 `preview.display`，按 argv 分片着色：`argv[0]` 引擎、`--flag` 强调色、值默认色。
2. Tab 切换 `命令行 / PowerShell / 批处理`，分别用 `display`、`ps1`、`bat`。
3. `复制` 用 `CopyButton`；`导出` 调 `api.pick({ kind: "save", defaultName: "tela-render.ps1" })` 后……**注意**：本阶段没有写文件端点，导出改为“复制到剪贴板 + toast 说明”，不要伪造已保存。
4. 若 `outputPath` 为空，提示“未设置输出目录，命令将不带 `-o`”。

- [ ] **Step 4: `DraftBar.tsx`**

要点：草稿下拉（`useDrafts`）+ `新建` + `另存为`（`window.prompt` 输入 id，校验 `^[a-z0-9][a-z0-9._-]{0,63}$`）+ `删除`（`ConfirmDialog`）+ 保存状态（`未保存 / 保存中… / 已保存 hh:mm`）。

- [ ] **Step 5: `Generate.tsx` 完成接线**

```tsx
const debouncedSpec = useDebounced(spec, 350);
const validation = useValidation(debouncedSpec);
const preview = useCommandPreview(debouncedSpec);
```

- spec 变化后把 `validation.data.spec` 与本地 spec 比对：若后端发生了吸附（`JSON.stringify` 不等且差异仅为已知自动字段），直接用后端结果 `setSpec(..., { markDirty: false })` 回填，避免用户输入被反复改写；实现方式：`useEffect` 监听 `validation.data`，仅在 `specKey(validation.data.spec) !== specKey(spec)` 且 `validation.isFetchedAfterMount` 时回填一次。
- 自动保存：`dirty && spec` 时 1200ms 防抖 `PUT /api/specs/{draftId}`。
- 底部条显示 `✔ n / ⚠ n / ⛔ n`，点击展开 `IssueList`；右侧 `命令预览` 打开 `Modal`。
- `Ctrl+Enter` → toast “出片将在 M1-C 提供”，不静默失败。

- [ ] **Step 6: 构建**：`cd web; pnpm exec tsc --noEmit; pnpm build`

- [ ] **Step 7: 提交**：`M1-B: wire validation, command preview and autosave`

---

## Task 10: 文档同步与验收

**Files:**
- Modify: `README.md`、`AGENTS.md`、`docs/superpowers/plans/2026-12-07-m1-mvp-master.md`

- [ ] **Step 1: 文档**

- README：新增“生成工作台”小节（模式、素材、提示词、校验、命令预览、草稿），API 表已在上一步更新。
- AGENTS.md §1 当前状态：把“生成工作台仍为占位页”改为“M1-B 已交付工作台（不含出片）”，并写明缺口（JobRunner/SQLite/作品库仍在 C/D）。
- 主计划 Phase B 状态行：`已完成（日期）` + 测试计数 + 与计划的偏差。

- [ ] **Step 2: 全量验证**

```powershell
python -m pytest -q          # 完全权限下运行
cd web; pnpm exec tsc --noEmit
pnpm build
```

Expected：pytest 全绿（147 + 新增 ~16），tsc/build 通过。

- [ ] **Step 3: 手动核对清单**

- `#/generate` 可进入，13 个模式卡片按 P0/扩展/专业分组。
- 选 `i2v` → 加一张图 → 提示词写 `<Picture 1>` → 校验条无 `V19`。
- 把 frames 改 `72` → 显示吸附提示 73，底部校验显示 info 计数。
- 命令预览包含 `--checkpoint`、`--ref`、`--prompt @...`、`--frames 73`。
- 刷新页面后草稿恢复（自动保存生效）。
- 删除草稿后回到默认 Spec。

- [ ] **Step 4: 提交**

```
git add README.md AGENTS.md docs/superpowers/plans/2026-12-07-m1-mvp-master.md
git commit -m "M1-B: sync docs and status"
```

---

## 5. 风险与已知取舍

| 风险 | 影响 | 处理 |
|---|---|---|
| 后端自动吸附回填与用户输入“打架” | 输入被改写 | 只在 `validate` 结果与本地 Spec 差异非空且用户已停止输入 350ms 后回填一次 |
| 素材预览越权读取 | 本地文件泄露 | 仅三种来源：允许根、`/api/fs/pick` 记录的近期选择、已保存草稿引用的路径 |
| WebView2 无法从拖放拿真实路径 | 拖放不可用 | 本阶段用原生对话框；拖放在 M1-D 之后评估 |
| 后端无 `tela` 时命令预览仍是“模板 argv” | 与真实引擎可能有偏差 | 预览基于与引擎一致的 argv 构建器；真实差异由 M1-C 的 smoke 与 V27 能力校验兜底 |
| 前端无单测 | 回归靠人工 | 后端 pytest 覆盖规则与 API；前端只承诺 `tsc` + 构建通过 |
