# M5 故事板编辑器实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付应用 `0.6.0` 的 `#/tools` 工具页与故事板编辑器：镜头以引擎 `--shots` 一次性渲染，镜头列表持久化，命令行可直接复用。

**Architecture:** 先修命令构建层（`--shots` 与 `--prompt` 互斥是现有缺陷），再补镜头归一化与 `V30` 校验，然后引入 `StoryboardStore` 与 6 个端点，最后做前端工具页与三栏编辑器。JobRunner 只按 mode 分流 argv，执行/取消/日志/中文路径别名全部复用现有管线。

**Tech Stack:** Python 3.12+ / FastAPI / pytest；React 18 + TypeScript strict / Vite 6 / TanStack Query / Zustand / Radix / lucide-react（不新增任何依赖）。

**设计文档:** [`docs/superpowers/specs/2026-12-12-m5-storyboard-design.md`](../specs/2026-12-12-m5-storyboard-design.md)

---

## 执行前置

1. 工作目录：`F:\Workspace\ai_playground\apps\tela-gui`，分支 `main`（工作区干净，HEAD = `629e445`）。
2. **跑 pytest 必须绕开沙箱临时目录 ACL**（见 `AGENTS.md` §8）：

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt
```

   基线：**682 passed**。单个用例可加 `tests/test_x.py::test_y -v`。
3. **前端 `pnpm build` 在沙箱里跑不了**（esbuild `spawn EPERM`）。本轮每个任务只要求 `tsc --noEmit`：

```powershell
cd web; pnpm exec tsc --noEmit; $LASTEXITCODE; cd ..
```

   `pnpm build` 统一放到 Task 13，需要完整权限环境；跑不了就在汇报里如实说明，**不要声称已通过**。
4. **真机引擎**（仅 Task 12 用）：`F:\Workspace\tela-windows-x86_64-cu134-0.5.18\bin\tela.exe`，
   模型根 `F:\Workspace\tela-models`。

### 真机实测结论（实现必须遵守，不要再猜）

| 事实 | 证据 |
| --- | --- |
| `--shots` 与 `--prompt` / `--prompt-neg` / `--guides` / `--request` 互斥 | 引擎原文 `--shots cannot be combined with --prompt` |
| 镜头对象必填且只有 `prompt` 是字符串必填项 | `--shots: shot <n> is missing a string 'prompt'` |
| `frames` / `seconds` / `seed` / `prompt_neg` 是合法可选标量 | dry-run 通过 |
| `prev` **不合法**（`true` 与 `1` 都报 `unknown option 'prev'`） | 实测 |
| `--shots` 下 dry-run 的 `frames`/`total` **不按镜头求和**，恒等于命令行 `--frames`（不给则 0） | 实测：2 镜各 9 帧 → `frames: 0` / `"shots_count": 2` |
| 镜头数组为空被拒 | `--shots: expected a non-empty JSON array of shots` |

---

## 文件结构

**后端**

| 文件 | 动作 | 职责 |
| --- | --- | --- |
| `app/command.py` | 修改 | `build_args` 支持无 prompt；新增 `normalize_shot` / `storyboard_payload` / `build_storyboard_args`；渲染/故事板共用 `_render_argv` |
| `app/spec.py` | 修改 | `storyboard.shots` 逐镜归一化；`MAX_STORYBOARD_SHOTS` / `MAX_SHOT_PROMPT` |
| `app/validate.py` | 修改 | `storyboard_supported()`、`storyboard_totals()`、`_rule_storyboard`（`V30`） |
| `app/tools.py` | **新建** | `StoryboardStore`：`config/storyboards/<id>.json` 的列表/读写/删除 |
| `app/jobs.py` | 修改 | storyboard 任务不写 `assets/prompt.txt` |
| `app/runner.py` | 修改 | `submit()` 按 mode 分流到 `build_storyboard_args`；`_run_one()` 的 `--preview` 只给 render |
| `app/server.py` | 修改 | `StoryboardPayload`、`ctx.storyboards`、6 个端点、`_status_for` 的 404/400 分支 |
| `app/diagnose.py` | 修改 | `--shots: shot N` → `JOB_STORYBOARD_SHOT_INVALID` |

**前端**

| 文件 | 动作 | 职责 |
| --- | --- | --- |
| `web/src/lib/types.ts` | 修改 | `Shot` / `Storyboard*` 类型；`Spec.storyboard` 收窄 |
| `web/src/lib/api.ts` | 修改 | 6 个故事板端点 |
| `web/src/lib/queries.ts` | 修改 | `useStoryboards` / `useStoryboard` |
| `web/src/lib/router.ts` | 修改 | `tools` / `storyboard` 路由；`#/soon/tools` 重定向；`Ctrl+7` |
| `web/src/pages/Tools.tsx` | **新建** | `#/tools` 工具页 |
| `web/src/pages/Storyboard.tsx` | **新建** | 三栏编辑器与保存编排 |
| `web/src/components/storyboard/ShotCard.tsx` | **新建** | 单镜编辑 |
| `web/src/components/storyboard/ShotList.tsx` | **新建** | 镜头列表与增删改排 |
| `web/src/components/storyboard/Timeline.tsx` | **新建** | 横向时间轴 |
| `web/src/components/storyboard/StoryboardBar.tsx` | **新建** | 校验摘要 / 统计 / 渲染 / 保存状态 |
| `web/src/components/Sidebar.tsx` | 修改 | 「工具」指向 `#/tools`，去掉 M5 徽标 |
| `web/src/App.tsx` | 修改 | 两个新路由 |
| `web/src/styles.css` | 修改 | 工具页、镜头卡片、时间轴的少量样式 |

**文档/版本**：`AGENTS.md`、`README.md`、`features.md`、`design.md`、`docs/api.md`、`docs/usage.md`、`docs/history.md`、
`app/__init__.py`、`web/package.json`、`build.ps1`、`installer/installer.nsi`。

---

## Task 1: 命令层 — `build_args` 允许无 prompt，故事板共用 `render` 组装

**Files:**
- Modify: `app/command.py:166-280`（`build_args` 函数体拆成 `_render_argv` + 两个薄包装）
- Test: `tests/test_command.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_command.py` 末尾追加（`build_storyboard_args` 尚不存在，导入会失败）：

```python
def test_storyboard_argv_drops_prompt_and_adds_shots() -> None:
    from app.command import build_storyboard_args

    spec, _ = prepare_spec(
        {
            "mode": "storyboard",
            "model": {"checkpoint": "minimax_h3_ref2va_int4.safetensors"},
            "output": {"dir": "D:/out", "frames": 73, "seed": 7},
            "audio": {"mode": "generate"},
            "quant": {"dit": "w4a8"},
        }
    )
    args = build_storyboard_args(
        spec,
        storyboard_path="D:/jobs/1/assets/storyboard.json",
        output_path="D:/out/story.mp4",
    )
    assert args[0] == "render"
    assert "--prompt" not in args
    assert "--prompt-neg" not in args
    assert args[args.index("--shots") + 1] == "@D:/jobs/1/assets/storyboard.json"
    assert args[-2:] == ["-o", "D:/out/story.mp4"]


def test_build_args_without_prompt_path_skips_prompt_flags() -> None:
    spec, _ = prepare_spec({"mode": "t2v", "prompt": {"text": "x", "negative": "y"}})
    args = build_args(spec, prompt_path=None, negative_path="n.txt")
    assert "--prompt" not in args
    assert "--prompt-neg" not in args
```

- [ ] **Step 2: 运行，确认失败**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_command.py -v
```

预期：`ImportError: cannot import name 'build_storyboard_args'`。

- [ ] **Step 3: 实现**

把 `app/command.py` 的 `build_args` 改名为 `_render_argv`，并把首行 `argv: list[str] = ["render"]` 之后到结尾当作共用主体，然后在 `_render_argv` 后面追加两个包装与 `--shots` 注入点。

具体编辑：

1. 把函数签名

```python
def build_args(
    spec: dict[str, Any],
    *,
    prompt_path: str,
    negative_path: str | None = None,
    output_path: str | None = None,
) -> list[str]:
    argv: list[str] = ["render"]
```

替换为：

```python
def _render_argv(
    spec: dict[str, Any],
    *,
    prompt_path: str | None,
    negative_path: str | None = None,
    output_path: str | None = None,
    storyboard_path: str | None = None,
) -> list[str]:
    """Shared ``render`` argv builder for a prompt render and a storyboard render.

    ``prompt_path is None`` means "no prompt file": tela rejects ``--shots``
    combined with ``--prompt`` (``--shots cannot be combined with --prompt``), so
    the storyboard path must not emit it either.
    """
    argv: list[str] = ["render"]
```

2. 把这段

```python
    argv.extend(["--prompt", f"@{prompt_path}"])
    negative = str((spec.get("prompt") or {}).get("negative") or "").strip()
    if negative and negative_path:
        argv.extend(["--prompt-neg", f"@{negative_path}"])
```

替换为：

```python
    if storyboard_path:
        argv.extend(["--shots", f"@{storyboard_path}"])
    elif prompt_path is not None:
        argv.extend(["--prompt", f"@{prompt_path}"])
        negative = str((spec.get("prompt") or {}).get("negative") or "").strip()
        if negative and negative_path:
            argv.extend(["--prompt-neg", f"@{negative_path}"])
```

3. 在 `_render_argv` 结尾 `return argv` 之后追加：

```python
def build_args(
    spec: dict[str, Any],
    *,
    prompt_path: str | None,
    negative_path: str | None = None,
    output_path: str | None = None,
) -> list[str]:
    """Render argv for a prompt-driven spec."""
    return _render_argv(
        spec,
        prompt_path=prompt_path,
        negative_path=negative_path,
        output_path=output_path,
    )


def build_storyboard_args(
    spec: dict[str, Any],
    *,
    storyboard_path: str,
    output_path: str | None = None,
) -> list[str]:
    """Render argv for a storyboard: one ``--shots @file``, never a prompt file."""
    return _render_argv(
        spec,
        prompt_path=None,
        negative_path=None,
        output_path=output_path,
        storyboard_path=storyboard_path,
    )
```

- [ ] **Step 4: 运行，确认通过**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_command.py
```

预期：全部 PASS，且原有黄金 argv 用例（`test_ref2va_golden_argv`）不变——`_render_argv` 在 `storyboard_path` 为空时与旧实现逐字节一致。

- [ ] **Step 5: 提交**

```powershell
git add app/command.py tests/test_command.py
git commit -m "fix(command): storyboard render must not emit --prompt alongside --shots"
```

---

## Task 2: 命令层 — 镜头白名单 `normalize_shot` / `storyboard_payload`

**Files:**
- Modify: `app/command.py`（新增函数，放在 `build_storyboard_args` 之后）
- Test: `tests/test_command.py`

- [ ] **Step 1: 写失败测试**

```python
def test_storyboard_payload_keeps_only_engine_fields() -> None:
    from app.command import storyboard_payload

    shots, issues = storyboard_payload(
        [
            {"prompt": "p1", "frames": 22, "seed": 3, "prev": True, "notes": "x"},
            {"prompt": "p2", "seconds": 2.5, "prompt_neg": "bad"},
        ]
    )
    assert shots == [
        {"prompt": "p1", "frames": 22, "seed": 3},
        {"prompt": "p2", "seconds": 2.5, "prompt_neg": "bad"},
    ]
    dropped = [item for item in issues if item["code"] == "SHOT_FIELD_DROPPED"]
    # 每镜只发一条 info，列出该镜被丢弃的全部键；第 2 镜没有多余键，所以只有 1 条。
    assert len(dropped) == 1
    assert dropped[0]["message"].startswith("第 1 镜")
    assert "prev" in dropped[0]["message"]
    assert "notes" in dropped[0]["message"]


def test_storyboard_payload_prefers_frames_over_seconds() -> None:
    from app.command import storyboard_payload

    shots, issues = storyboard_payload([{"prompt": "p", "frames": 39, "seconds": 3.0}])
    assert shots == [{"prompt": "p", "frames": 39}]
    assert any(item["code"] == "SHOT_FRAMES_AND_SECONDS" for item in issues)


def test_storyboard_payload_rejects_blank_prompt_and_bad_frames() -> None:
    from app.command import storyboard_payload

    shots, issues = storyboard_payload(
        [
            {"prompt": "   "},
            {"prompt": "p", "frames": 10},
            {"prompt": "p", "seconds": 0},
            "not-an-object",
        ]
    )
    # Blank prompt is kept verbatim so the user can still see and fix it in the UI.
    assert shots[0] == {"prompt": "   "}
    assert shots[1] == {"prompt": "p"}
    assert shots[2] == {"prompt": "p"}
    codes = {item["code"] for item in issues}
    assert "SHOT_PROMPT_MISSING" in codes
    assert "SHOT_FRAMES_OFF_GRID" in codes
    assert "SHOT_SECONDS_INVALID" in codes


def test_storyboard_payload_clamps_seed_and_prompt_length() -> None:
    from app.command import storyboard_payload
    from app.spec import MAX_SEED

    shots, _issues = storyboard_payload(
        [{"prompt": "x" * 9000, "seed": 10**12}, {"prompt": "p", "seed": -5}]
    )
    assert len(shots[0]["prompt"]) == 8000
    assert shots[0]["seed"] == MAX_SEED
    assert shots[1]["seed"] == 0
```

- [ ] **Step 2: 运行，确认失败**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_command.py -k storyboard_payload -v
```

预期：`ImportError: cannot import name 'storyboard_payload'`。

- [ ] **Step 3: 实现**

在 `app/command.py` 顶部的 `from .substitute import ...` 之后加入：

```python
from .spec import MAX_SEED, is_valid_frames, make_issue
```

> `app/spec.py` 不导入 `app/command.py`，这条导入不会成环。`app/validate.py` 已经反向导入 `command`，保持现状。

在 `build_storyboard_args` 之后追加：

```python
# Shot keys tela 0.5.18 actually reads. Anything else is dropped: `prev` in
# particular is rejected outright ("unknown option 'prev'"), and silently
# forwarding it turned a working storyboard into a failed render.
SHOT_KEYS = ("prompt", "frames", "seconds", "seed", "prompt_neg")
MAX_SHOT_PROMPT = 8000


def normalize_shot(raw: Any, index: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Coerce one shot onto the engine's allow-list and report what was dropped."""
    issues: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        raw = {}
    prompt = raw.get("prompt")
    prompt = prompt if isinstance(prompt, str) else ""
    shot: dict[str, Any] = {"prompt": prompt[:MAX_SHOT_PROMPT]}
    if len(prompt) > MAX_SHOT_PROMPT:
        issues.append(
            make_issue(
                "SHOT_PROMPT_TRUNCATED",
                30,
                "info",
                f"第 {index} 镜的提示词超过 {MAX_SHOT_PROMPT} 字，已截断",
                field=f"storyboard.shots.{index - 1}.prompt",
            )
        )
    if not shot["prompt"].strip():
        issues.append(
            make_issue(
                "SHOT_PROMPT_MISSING",
                30,
                "block",
                f"第 {index} 镜没有提示词",
                field=f"storyboard.shots.{index - 1}.prompt",
                hint="每一镜都必须写提示词；引擎对空提示词的镜头直接拒绝（--shots: shot N is missing a string 'prompt'）。",
            )
        )

    frames = _safe_int(raw.get("frames"))
    seconds = _safe_float(raw.get("seconds"))
    if frames is not None and seconds is not None:
        issues.append(
            make_issue(
                "SHOT_FRAMES_AND_SECONDS",
                30,
                "warn",
                f"第 {index} 镜同时给了 frames 与 seconds，将只使用 frames",
                field=f"storyboard.shots.{index - 1}.frames",
            )
        )
    if frames is not None:
        if is_valid_frames(frames) and frames >= 1:
            shot["frames"] = frames
        else:
            issues.append(
                make_issue(
                    "SHOT_FRAMES_OFF_GRID",
                    30,
                    "block",
                    f"第 {index} 镜的帧数 {frames} 不在 17k+5 网格上",
                    field=f"storyboard.shots.{index - 1}.frames",
                    hint="使用 1 或 5, 22, 39, 56, 73, 90, …（1 + 17k）。",
                )
            )
    elif seconds is not None:
        if seconds > 0:
            shot["seconds"] = seconds
        else:
            issues.append(
                make_issue(
                    "SHOT_SECONDS_INVALID",
                    30,
                    "block",
                    f"第 {index} 镜的时长必须大于 0",
                    field=f"storyboard.shots.{index - 1}.seconds",
                )
            )

    seed = _safe_int(raw.get("seed"))
    if seed is not None:
        shot["seed"] = min(max(seed, 0), MAX_SEED)

    negative = raw.get("prompt_neg")
    if isinstance(negative, str) and negative.strip():
        shot["prompt_neg"] = negative.strip()[:MAX_SHOT_PROMPT]

    dropped = sorted(
        str(key) for key, value in raw.items() if key not in SHOT_KEYS and value not in (None, "", [], {})
    )
    if dropped:
        issues.append(
            make_issue(
                "SHOT_FIELD_DROPPED",
                30,
                "info",
                f"第 {index} 镜的字段 {', '.join(dropped)} 不被当前引擎支持，已忽略",
                field=f"storyboard.shots.{index - 1}",
                hint="引擎只接受 prompt / frames / seconds / seed / prompt_neg；镜头之间当前不做首尾帧串接。",
            )
        )
    return shot, issues


def storyboard_payload(shots: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Sanitized shot array for ``--shots``, plus the issues produced on the way."""
    if not isinstance(shots, list):
        return [], []
    result: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for index, raw in enumerate(shots, start=1):
        shot, shot_issues = normalize_shot(raw, index)
        result.append(shot)
        issues.extend(shot_issues)
    return result, issues
```

- [ ] **Step 4: 运行，确认通过**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_command.py
```

预期：全 PASS。

- [ ] **Step 5: 提交**

```bash
git add app/command.py tests/test_command.py
git commit -m "feat(command): normalize storyboard shots to the engine allow-list"
```

---

## Task 3: Spec 归一化 — `storyboard.shots` 逐镜清洗

**Files:**
- Modify: `app/spec.py:860-866`（`storyboard` 段）与顶部常量
- Test: `tests/test_spec.py`

- [ ] **Step 1: 写失败测试**

```python
def test_prepare_normalizes_storyboard_shots() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "storyboard",
            "storyboard": {
                "shots": [
                    {"prompt": "a", "frames": 22, "prev": True},
                    {"prompt": "b", "seconds": 2.0, "seed": 3},
                ]
            },
        }
    )
    assert spec["storyboard"]["shots"] == [
        {"prompt": "a", "frames": 22},
        {"prompt": "b", "seconds": 2.0, "seed": 3},
    ]


def test_prepare_caps_storyboard_shot_count() -> None:
    from app.spec import MAX_STORYBOARD_SHOTS

    shots = [{"prompt": f"p{i}"} for i in range(MAX_STORYBOARD_SHOTS + 10)]
    spec, issues = prepare_spec({"mode": "storyboard", "storyboard": {"shots": shots}})
    assert len(spec["storyboard"]["shots"]) == MAX_STORYBOARD_SHOTS
    assert any(item["code"] == "SHOT_COUNT_TRUNCATED" for item in issues)


def test_prepare_tolerates_storyboard_shots_of_wrong_type() -> None:
    spec, _issues = prepare_spec({"mode": "storyboard", "storyboard": {"shots": ["x", 3, None]}})
    assert spec["storyboard"]["shots"] == [
        {"prompt": ""},
        {"prompt": ""},
        {"prompt": ""},
    ]
```

- [ ] **Step 2: 运行，确认失败**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_spec.py -k storyboard -v
```

预期：FAIL（当前 `shots` 原样透传 `prev`）。

- [ ] **Step 3: 实现**

1. 在 `app/spec.py` 的 `MAX_CRF = 51` 之后加常量：

```python
# A storyboard is one render; each shot costs a prompt encode, so the list is
# capped well below anything that would take days to finish.
MAX_STORYBOARD_SHOTS = 100
```

2. 在 `spec.py` 顶部的导入区，把

```python
from typing import Any
```

保持不动，并在 `prepare_spec` **函数内部**（`storyboard` 段之前不需要）就地使用局部导入，避免与 `command.py` 的循环导入。把

```python
    spec["inpaint"] = _as_dict(spec.get("inpaint"))
    default_storyboard = defaults["storyboard"]
    storyboard = _as_dict(spec.get("storyboard"))
    spec["storyboard"] = {
        "source": _as_str(storyboard.get("source"), _as_str(default_storyboard.get("source"), "inline")),
        "filePath": _as_str(storyboard.get("filePath"), ""),
        "shots": _as_list(storyboard.get("shots")),
    }
```

替换为：

```python
    spec["inpaint"] = _as_dict(spec.get("inpaint"))
    default_storyboard = defaults["storyboard"]
    storyboard = _as_dict(spec.get("storyboard"))
    shots, shot_issues = _normalize_storyboard_shots(storyboard.get("shots"))
    issues.extend(shot_issues)
    spec["storyboard"] = {
        "source": _as_str(storyboard.get("source"), _as_str(default_storyboard.get("source"), "inline")),
        "filePath": _as_str(storyboard.get("filePath"), ""),
        "shots": shots,
    }
```

3. 在 `prepare_spec` 之前新增：

```python
def _normalize_storyboard_shots(raw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Clean every shot with the same rules the argv builder applies.

    Imported lazily: ``app.command`` imports this module for the frame grid, so a
    module-level import back would be circular.
    """
    from .command import storyboard_payload

    if not isinstance(raw, list):
        return [], []
    issues: list[dict[str, Any]] = []
    if len(raw) > MAX_STORYBOARD_SHOTS:
        issues.append(
            make_issue(
                "SHOT_COUNT_TRUNCATED",
                30,
                "info",
                f"故事板最多 {MAX_STORYBOARD_SHOTS} 镜，多出的 {len(raw) - MAX_STORYBOARD_SHOTS} 镜已丢弃",
                field="storyboard.shots",
            )
        )
        raw = raw[:MAX_STORYBOARD_SHOTS]
    shots, shot_issues = storyboard_payload(raw)
    return shots, [*issues, *shot_issues]
```

- [ ] **Step 4: 运行，确认通过**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_spec.py
```

预期：全 PASS。原有的 `test_prepare_survives_non_list_storyboard_shots` 与超大整数用例仍应通过（`normalize_shot` 内部用 `_safe_int` 夹取）。

- [ ] **Step 5: 提交**

```bash
git add app/spec.py tests/test_spec.py
git commit -m "feat(spec): normalize storyboard shots during prepare_spec"
```

---

## Task 4: 校验 — `V30_STORYBOARD_SHOTS`（含引擎能力闸门与求和）

**Files:**
- Modify: `app/validate.py`（新增 `storyboard_supported` / `storyboard_totals` / `_rule_storyboard`，在 `validate_spec` 注册）
- Test: `tests/test_validate.py`

- [ ] **Step 1: 写失败测试**

```python
def _storyboard(**overrides):
    from app.spec import prepare_spec

    raw = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"frames": 73},
        "storyboard": {"shots": [{"prompt": "a"}, {"prompt": "b"}]},
    }
    raw.update(overrides)
    return prepare_spec(raw)[0]


def test_storyboard_without_shots_is_blocked() -> None:
    from app.validate import validate_spec

    spec = _storyboard(storyboard={"shots": []})
    issues = validate_spec(spec)
    assert any(i["code"] == "V30_STORYBOARD_SHOTS" and i["level"] == "block" for i in issues)


def test_storyboard_blank_shot_prompt_points_at_that_shot() -> None:
    from app.validate import validate_spec

    spec = _storyboard(storyboard={"shots": [{"prompt": "a"}, {"prompt": "  "}]})
    issues = validate_spec(spec)
    hit = [i for i in issues if i["code"] == "SHOT_PROMPT_MISSING"]
    assert hit and hit[0]["field"] == "storyboard.shots.1.prompt"


def test_storyboard_engine_without_shots_flag_blocks() -> None:
    from app.validate import ValidationContext, validate_spec

    ctx = ValidationContext(capabilities={"subcommands": ["render"], "flags": ["--ref"]})
    issues = validate_spec(_storyboard(), ctx)
    assert any(i["code"] == "V30_STORYBOARD_UNSUPPORTED" and i["level"] == "block" for i in issues)


def test_storyboard_unknown_capabilities_do_not_block() -> None:
    from app.validate import ValidationContext, validate_spec

    issues = validate_spec(_storyboard(), ValidationContext(capabilities=None))
    assert not any(i["code"] == "V30_STORYBOARD_UNSUPPORTED" for i in issues)


def test_storyboard_totals_sum_shot_lengths() -> None:
    from app.spec import prepare_spec
    from app.validate import storyboard_totals

    spec = prepare_spec(
        {
            "mode": "storyboard",
            "output": {"frames": 73},
            "storyboard": {"shots": [{"prompt": "a", "frames": 22}, {"prompt": "b", "seconds": 2.0}, {"prompt": "c"}]},
        }
    )[0]
    frames, seconds, per_shot = storyboard_totals(spec)
    assert per_shot == [22, 56, 73]   # 2.0 s -> 56 frames (17k+5), bare shot -> global 73
    assert frames == 151
    assert seconds == 151 / 24


def test_storyboard_rule_ignores_other_modes() -> None:
    from app.spec import prepare_spec
    from app.validate import validate_spec

    spec = prepare_spec({"mode": "t2v", "prompt": {"text": "x"}})[0]
    assert not any(i["code"].startswith("V30") for i in validate_spec(spec))
```

- [ ] **Step 2: 运行，确认失败**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_validate.py -k storyboard -v
```

预期：`ImportError: cannot import name 'storyboard_totals'`。

- [ ] **Step 3: 实现**

1. 在 `app/validate.py` 的 `from .spec import ...` 一行补充导入：

```python
from .spec import (
    FRAMES_PER_SECOND,
    MODE_META,
    frames_for_duration,
    make_issue,
    normalize_size_expr,
    snap_dimension,
)
```

2. 在 `_rule_window_prompt_beats` 之后追加：

```python
def storyboard_supported(capabilities: dict[str, Any] | None) -> bool | None:
    """Whether the engine takes ``--shots``; ``None`` when capabilities are unknown.

    ``V27`` only inspects ``advanced.extraArgs``, so it never sees the ``--shots``
    that the storyboard path adds. The runner reuses this same verdict, so the
    preflight and the enqueue gate cannot disagree.
    """
    if not capabilities:
        return None
    if "render" not in (capabilities.get("subcommands") or []):
        return False
    return "--shots" in (capabilities.get("flags") or [])


def storyboard_totals(spec: dict[str, Any]) -> tuple[int, float, list[int]]:
    """Frame count per shot, the summed total and the derived seconds.

    tela does not sum shots: its dry-run reports the global ``--frames`` (or 0).
    Everything the UI shows as a total must therefore come from here and be
    labelled as an estimate for the progress bar, not as the engine's own count.
    """
    out = spec.get("output") or {}
    default_frames = _safe_frames(out.get("frames"))
    per_shot: list[int] = []
    for shot in _as_shot_list(spec):
        frames = shot.get("frames")
        seconds = shot.get("seconds")
        if isinstance(frames, int) and not isinstance(frames, bool) and frames > 0:
            per_shot.append(frames)
        elif isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > 0:
            per_shot.append(frames_for_duration(seconds, max_seconds=300))
        else:
            per_shot.append(default_frames)
    total = sum(per_shot)
    return total, total / FRAMES_PER_SECOND, per_shot


def _safe_frames(value: Any) -> int:
    try:
        frames = int(value)
    except (TypeError, ValueError, OverflowError):
        return 1
    return frames if frames > 0 else 1


def _as_shot_list(spec: dict[str, Any]) -> list[dict[str, Any]]:
    shots = (spec.get("storyboard") or {}).get("shots")
    if not isinstance(shots, list):
        return []
    return [item for item in shots if isinstance(item, dict)]


def _rule_storyboard(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    """Rule 30: a storyboard needs renderable shots and an engine that takes them."""
    if str(spec.get("mode") or "") != "storyboard":
        return
    supported = storyboard_supported(ctx.capabilities)
    if supported is False:
        _add(
            issues,
            "V30_STORYBOARD_UNSUPPORTED",
            30,
            "block",
            "当前引擎不支持 --shots，无法整体渲染故事板",
            field="storyboard",
            hint="在「设置 → 引擎」更新或切换到支持 --shots 的版本；也可把镜头逐条加入队列分批渲染。",
            fix={"kind": "openSettings", "label": "打开引擎设置", "route": "#/settings/engine"},
        )
    shots = _as_shot_list(spec)
    if not shots:
        _add(
            issues,
            "V30_STORYBOARD_SHOTS",
            30,
            "block",
            "故事板还没有镜头",
            field="storyboard.shots",
            hint="至少添加一个镜头并写好提示词，才能整体渲染。",
        )
```

> 逐镜的 `SHOT_PROMPT_MISSING` / `SHOT_FRAMES_OFF_GRID` / `SHOT_FRAMES_AND_SECONDS` 已由
> `prepare_spec` → `storyboard_payload` 产出并挂在 `issues` 上，这里**不重复生成**，避免同一条错误出现两次。

3. 在 `validate_spec` 的规则注册处，把

```python
    _rule_window_prompt_beats(spec, ctx, issues)
```

改为

```python
    _rule_window_prompt_beats(spec, ctx, issues)
    _rule_storyboard(spec, ctx, issues)
```

- [ ] **Step 4: 运行，确认通过**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_validate.py
```

预期：全 PASS。若 `test_storyboard_totals_sum_shot_lengths` 的 `56` 不符，用 `python -c "from app.spec import frames_for_duration; print(frames_for_duration(2.0, max_seconds=300))"` 取出真值并改测试（公式是权威，不要改公式）。

- [ ] **Step 5: 提交**

```bash
git add app/validate.py tests/test_validate.py
git commit -m "feat(validate): rule 30 for storyboards (shots, engine --shots support)"
```

---

## Task 5: `StoryboardStore` — 落盘与损坏容忍

**Files:**
- Create: `app/tools.py`
- Test: `tests/test_tools.py`

- [ ] **Step 1: 写失败测试**

```python
from __future__ import annotations

from pathlib import Path

import pytest

from app.tools import StoryboardError, StoryboardStore


def _store(tmp_path: Path) -> StoryboardStore:
    return StoryboardStore(tmp_path / "storyboards")


def _shots(*prompts: str) -> list[dict]:
    return [{"prompt": text} for text in prompts]


def test_save_list_load_delete_round_trip(tmp_path: Path) -> None:
    store = _store(tmp_path)
    saved = store.save(None, "第一块板", _shots("a", "b"), {"model": {"checkpoint": "x.safetensors"}})
    assert saved["id"].startswith("sb-")
    assert saved["shotCount"] == 2
    listed = store.list()
    assert [item["id"] for item in listed] == [saved["id"]]
    loaded = store.load(saved["id"])
    assert loaded["shots"] == _shots("a", "b")
    assert loaded["spec"]["mode"] == "storyboard"
    assert store.delete(saved["id"]) is True
    with pytest.raises(StoryboardError) as excinfo:
        store.load(saved["id"])
    assert excinfo.value.code == "STORYBOARD_NOT_FOUND"


def test_save_keeps_created_at_and_updates_title(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.save(None, "one", _shots("a"), {})
    second = store.save(first["id"], "two", _shots("a", "b"), {})
    assert second["createdAt"] == first["createdAt"]
    assert second["title"] == "two"
    assert second["shotCount"] == 2


@pytest.mark.parametrize("bad", ["../evil", "Upper", "", "x" * 80])
def test_rejects_bad_id(tmp_path: Path, bad: str) -> None:
    store = _store(tmp_path)
    with pytest.raises(StoryboardError) as excinfo:
        store.load(bad)
    assert excinfo.value.code == "STORYBOARD_ID_INVALID"


def test_corrupt_file_is_skipped_and_save_overwrites_it(tmp_path: Path) -> None:
    root = tmp_path / "storyboards"
    root.mkdir()
    (root / "sb-broken.json").write_text("{not json", encoding="utf-8")
    store = StoryboardStore(root)
    assert store.list() == []
    store.save("sb-broken", "ok", _shots("a"), {})
    assert store.load("sb-broken")["shots"] == _shots("a")


def test_oversized_storyboard_is_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)
    huge = [{"prompt": "x" * 7000} for _ in range(400)]
    with pytest.raises(StoryboardError) as excinfo:
        store.save(None, "big", huge, {})
    assert excinfo.value.code == "STORYBOARD_TOO_LARGE"


def test_save_forces_storyboard_mode(tmp_path: Path) -> None:
    store = _store(tmp_path)
    saved = store.save(None, "t", _shots("a"), {"mode": "t2v"})
    assert store.load(saved["id"])["spec"]["mode"] == "storyboard"


def test_list_is_newest_first(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.save("sb-a", "a", _shots("a"), {})
    store.save("sb-b", "b", _shots("b"), {})
    assert [item["id"] for item in store.list()] == ["sb-b", "sb-a"]
```

- [ ] **Step 2: 运行，确认失败**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_tools.py -v
```

预期：`ModuleNotFoundError: No module named 'app.tools'`。

- [ ] **Step 3: 实现 `app/tools.py`**

```python
"""Storyboards persisted as one JSON file per board under ``config/storyboards``.

The same layout and tolerance as :mod:`app.drafts`: ids validated, atomic
writes, a size ceiling, and corrupt files skipped by ``list()`` instead of
breaking the page.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .spec import MAX_STORYBOARD_SHOTS, SpecError, prepare_spec
from .util import atomic_write_json, now_iso, read_json

STORYBOARD_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
RESERVED = {"con", "prn", "aux", "nul", "com1", "com2", "com3", "com4", "lpt1", "lpt2", "lpt3"}
MAX_STORYBOARD_BYTES = 2 * 1024 * 1024


class StoryboardError(ValueError):
    """A user-correctable storyboard problem."""

    def __init__(self, message: str, code: str = "STORYBOARD_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def valid_storyboard_id(value: Any) -> bool:
    text = str(value or "")
    if not STORYBOARD_ID_RE.match(text):
        return False
    return text.split(".")[0].lower() not in RESERVED


def _sanitize_id(value: Any) -> str:
    if not valid_storyboard_id(value):
        raise StoryboardError(f"故事板标识不合法：{value}", "STORYBOARD_ID_INVALID")
    return str(value)


def new_storyboard_id() -> str:
    return f"sb-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}"


def _sort_key(entry: dict[str, Any], path: Path) -> tuple[float, str]:
    raw = entry.get("savedAtEpoch")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw), path.stem
    try:
        return path.stat().st_mtime, path.stem
    except OSError:
        return 0.0, path.stem


def _shot_count(entry: dict[str, Any]) -> int:
    spec = entry.get("spec") if isinstance(entry.get("spec"), dict) else {}
    shots = (spec.get("storyboard") or {}).get("shots")
    return len(shots) if isinstance(shots, list) else 0


class StoryboardStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _path(self, storyboard_id: str) -> Path:
        return self.root / f"{_sanitize_id(storyboard_id)}.json"

    def list(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in self.root.glob("*.json"):
            if not valid_storyboard_id(path.stem):
                continue
            raw = read_json(path, None)
            if not isinstance(raw, dict):
                continue
            items.append(
                {
                    "id": path.stem,
                    "title": str(raw.get("title") or path.stem),
                    "shotCount": _shot_count(raw),
                    "createdAt": str(raw.get("createdAt") or ""),
                    "updatedAt": str(raw.get("updatedAt") or ""),
                    "_sort": _sort_key(raw, path),
                }
            )
        items.sort(key=lambda item: item["_sort"], reverse=True)
        for item in items:
            item.pop("_sort", None)
        return items

    def load(self, storyboard_id: str) -> dict[str, Any]:
        path = self._path(storyboard_id)
        raw = read_json(path, None)
        if not isinstance(raw, dict) or not isinstance(raw.get("spec"), dict):
            raise StoryboardError(f"故事板不存在或已损坏：{storyboard_id}", "STORYBOARD_NOT_FOUND")
        spec = raw["spec"]
        shots = (spec.get("storyboard") or {}).get("shots")
        return {
            "id": path.stem,
            "title": str(raw.get("title") or path.stem),
            "shots": shots if isinstance(shots, list) else [],
            "spec": spec,
            "shotCount": len(shots) if isinstance(shots, list) else 0,
            "createdAt": str(raw.get("createdAt") or ""),
            "updatedAt": str(raw.get("updatedAt") or ""),
        }

    def save(
        self,
        storyboard_id: str | None,
        title: str,
        shots: Any,
        spec: Any,
    ) -> dict[str, Any]:
        """Normalize before writing, so everything on disk is renderable."""
        if not isinstance(shots, list):
            raise StoryboardError("shots 必须是数组", "STORYBOARD_SPEC_INVALID")
        if len(shots) > MAX_STORYBOARD_SHOTS:
            shots = shots[:MAX_STORYBOARD_SHOTS]
        base: dict[str, Any] = spec if isinstance(spec, dict) else {}
        base = {**base, "mode": "storyboard"}
        storyboard = base.get("storyboard")
        base["storyboard"] = {
            **(storyboard if isinstance(storyboard, dict) else {}),
            "source": "inline",
            "filePath": "",
            "shots": shots,
        }
        try:
            normalized, _issues = prepare_spec(base)
        except SpecError as exc:
            raise StoryboardError(exc.message, "STORYBOARD_SPEC_INVALID") from exc

        clean_id = _sanitize_id(storyboard_id) if storyboard_id else new_storyboard_id()
        path = self._path(clean_id)
        if not storyboard_id and path.exists():
            clean_id = new_storyboard_id()
            path = self._path(clean_id)

        encoded = json.dumps(normalized, ensure_ascii=False).encode("utf-8")
        if len(encoded) > MAX_STORYBOARD_BYTES:
            raise StoryboardError("故事板内容过大（上限 2 MB）", "STORYBOARD_TOO_LARGE")

        existing = read_json(path, None) if path.is_file() else None
        if not isinstance(existing, dict):
            existing = {}
        stamp = now_iso()
        payload = {
            "schema": 1,
            "id": clean_id,
            "title": (title or "").strip() or str(existing.get("title") or "") or clean_id,
            "spec": normalized,
            "createdAt": str(existing.get("createdAt") or "") or stamp,
            "updatedAt": stamp,
            "savedAtEpoch": time.time(),
        }
        atomic_write_json(path, payload)
        return self.load(clean_id)

    def delete(self, storyboard_id: str) -> bool:
        path = self._path(storyboard_id)
        if not path.is_file():
            raise StoryboardError(f"故事板不存在：{storyboard_id}", "STORYBOARD_NOT_FOUND")
        path.unlink()
        return True
```

- [ ] **Step 4: 运行，确认通过**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_tools.py -v
```

预期：全 PASS。`test_list_is_newest_first` 若因同毫秒排序不稳，说明 `savedAtEpoch` 精度不够——在测试里两次 `save` 之间加 `time.sleep(0.01)`，**不要**改排序把 id 当主键。

- [ ] **Step 5: 提交**

```bash
git add app/tools.py tests/test_tools.py
git commit -m "feat(tools): StoryboardStore for config/storyboards"
```

---

## Task 6: JobStore — 故事板任务不写 `prompt.txt`

**Files:**
- Modify: `app/jobs.py:188-192`
- Test: `tests/test_jobs.py`（若无此文件则新建，见步骤 1）

- [ ] **Step 1: 写失败测试**

```python
def test_storyboard_job_writes_shots_not_prompt(tmp_path: Path) -> None:
    from app.jobs import JobStore

    store = JobStore(tmp_path / "jobs")
    spec = {
        "mode": "storyboard",
        "prompt": {"text": "", "negative": ""},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    job = store.create(spec, title="板", argv=["tela.exe", "render"], display="", output_path=None)
    assets = store.job_dir(job["id"]) / "assets"
    assert not (assets / "prompt.txt").exists()
```

- [ ] **Step 2: 运行，确认失败**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_jobs.py -v -k storyboard
```

预期：FAIL（当前总是写 `prompt.txt`）。

- [ ] **Step 3: 实现**

把 `app/jobs.py` 的

```python
        prompt = str((spec.get("prompt") or {}).get("text") or "")
        (assets / "prompt.txt").write_text(prompt, encoding="utf-8")
        negative = str((spec.get("prompt") or {}).get("negative") or "").strip()
        if negative:
            (assets / "prompt-neg.txt").write_text(negative, encoding="utf-8")
```

替换为：

```python
        # A storyboard render passes ``--shots`` and tela rejects it combined with
        # ``--prompt``; writing the file anyway would leave a stale prompt.txt next
        # to the shots and invite exactly that mistake when the job is re-exported.
        if str(spec.get("mode") or "") != "storyboard":
            prompt = str((spec.get("prompt") or {}).get("text") or "")
            (assets / "prompt.txt").write_text(prompt, encoding="utf-8")
            negative = str((spec.get("prompt") or {}).get("negative") or "").strip()
            if negative:
                (assets / "prompt-neg.txt").write_text(negative, encoding="utf-8")
```

- [ ] **Step 4: 运行，确认通过**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_jobs.py
```

预期：全 PASS（含既有任务用例）。

- [ ] **Step 5: 提交**

```bash
git add app/jobs.py tests/test_jobs.py
git commit -m "feat(jobs): storyboard jobs carry --shots instead of a prompt file"
```

---

## Task 7: JobRunner — 按 mode 分流 argv，`--preview` 只给 render

**Files:**
- Modify: `app/runner.py:34`（导入）、`app/runner.py:269-287`（argv 组装）、`app/runner.py:583-586`（previewArgs）
- Test: `tests/test_runner.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_runner.py` 末尾追加：

```python
def test_storyboard_job_runs_with_shots_and_writes_the_json(tmp_path: Path, fake_engine: Path) -> None:
    import json

    from app.validate import ValidationContext

    caps = {"subcommands": ["render"], "flags": ["--shots"]}
    runner, store, _events, out_dir = _runner(
        tmp_path, fake_engine, validation_context=ValidationContext(capabilities=caps)
    )
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "name": "board.mp4", "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}, {"prompt": "b", "frames": 22}]},
    }
    job = runner.submit(spec, title="板")
    argv = job["argv"]
    assert "--prompt" not in argv
    assert argv[argv.index("--shots") + 1].endswith("assets\\storyboard.json")
    payload = json.loads(
        (store.job_dir(job["id"]) / "assets" / "storyboard.json").read_text(encoding="utf-8")
    )
    assert payload == [{"prompt": "a"}, {"prompt": "b", "frames": 22}]
    _wait(store, job["id"])


def test_storyboard_submit_is_refused_when_the_engine_lacks_shots(
    tmp_path: Path, fake_engine: Path
) -> None:
    from app.jobs import JobError
    from app.validate import ValidationContext

    caps = {"subcommands": ["render"], "flags": ["--ref"]}
    runner, _store, _events, out_dir = _runner(
        tmp_path, fake_engine, validation_context=ValidationContext(capabilities=caps)
    )
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    with pytest.raises(JobError) as excinfo:
        runner.submit(spec)
    assert excinfo.value.code in {"JOB_SPEC_BLOCKED", "JOB_STORYBOARD_UNSUPPORTED"}
    assert "V30_STORYBOARD_UNSUPPORTED" in excinfo.value.detail


def test_storyboard_never_gets_preview_flags_on_a_direct_engine_path(
    tmp_path: Path, fake_engine: Path
) -> None:
    """``--preview`` is only advertised by ``tela render --help``.

    The fake engine here ignores argv, so the assertion is on the built argv: a
    storyboard body must still be a ``render`` invocation (it is), which is why
    the runner only appends ``previewArgs`` when the body starts with render.
    """
    from app.validate import ValidationContext

    caps = {"subcommands": ["render"], "flags": ["--shots", "--preview"]}
    store = JobStore(tmp_path / "jobs")
    events: list[tuple[str, dict]] = []
    bus = EventBus()
    bus.publish = lambda event_type, data=None: (events.append((event_type, dict(data or {}))), _DummyEvent())[1]
    out_dir = tmp_path / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    runner = JobRunner(
        store=store,
        bus=bus,
        engine_provider=lambda: {
            "exePath": sys.executable,
            "version": "0.5.18",
            "prefixArgs": [str(fake_engine)],
            "previewArgs": ["--preview", "on"],
        },
        env_provider=lambda: {},
        output_dir_provider=lambda: out_dir,
        validation_context_provider=lambda: ValidationContext(capabilities=caps),
    )
    _LIVE_RUNNERS.append(runner)
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"dir": str(out_dir), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    job = runner.submit(spec)
    assert job["argv"][1] == "render"


def test_refmod_mode_gets_no_preview_args(tmp_path: Path, fake_engine: Path) -> None:
    """A subcommand that is not ``render`` has no ``--preview``; appending it fails."""
    runner, _store, _events, _out = _runner(tmp_path, fake_engine)
    assert runner._preview_body(["refmod", "--ref", "a.png"]) == ["refmod", "--ref", "a.png"]
    assert runner._preview_body(["render", "--ref", "a.png"]) == ["render", "--ref", "a.png"]
```

- [ ] **Step 2: 运行，确认失败**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_runner.py -k storyboard -v
```

预期：第一个用例 FAIL（argv 里仍带 `--prompt`、没有 `storyboard.json`）；`test_refmod_mode_gets_no_preview_args` 因 `_preview_body` 不存在而 FAIL。

- [ ] **Step 3: 实现**

1. 导入行 `app/runner.py:34`：

```python
from .command import build_args, default_output_path, format_command_line
```

改为：

```python
from .command import (
    build_args,
    build_storyboard_args,
    default_output_path,
    format_command_line,
    storyboard_payload,
)
```

2. 在 `submit()` 里，把

```python
        runtime_spec = aliases.spec if aliases else prepared
        run_output = aliases.output if aliases else output_path
        argv = ["tela.exe", *build_args(
            runtime_spec,
            prompt_path=prompt_path,
            negative_path=negative_path,
            output_path=run_output,
        )]
        if extra_args:
            argv.extend(extra_args)
```

替换为：

```python
        runtime_spec = aliases.spec if aliases else prepared
        run_output = aliases.output if aliases else output_path
        is_storyboard = str(runtime_spec.get("mode") or "") == "storyboard"
        if is_storyboard:
            shots, shot_issues = storyboard_payload((runtime_spec.get("storyboard") or {}).get("shots"))
            blockers = [item for item in shot_issues if item.get("level") == "block"]
            if not shots or blockers:
                detail = "；".join(f"{item['code']}: {item['message']}" for item in blockers[:3])
                self._policies.pop(job_id, None)
                try:
                    self.store.delete(job_id)
                except JobError:  # pragma: no cover - record was just created
                    pass
                raise JobError(
                    "故事板没有可渲染的镜头" if not shots else "故事板有镜头未写好",
                    "STORYBOARD_EMPTY",
                    detail,
                )
            shots_path = root / "assets" / "storyboard.json"
            atomic_write_json(shots_path, shots)
            argv = ["tela.exe", *build_storyboard_args(
                runtime_spec,
                storyboard_path=str(shots_path),
                output_path=run_output,
            )]
        else:
            argv = ["tela.exe", *build_args(
                runtime_spec,
                prompt_path=prompt_path,
                negative_path=negative_path,
                output_path=run_output,
            )]
        if extra_args:
            argv.extend(extra_args)
```

3. 同样把 `shown` 的组装改为分流：

```python
        shown = ["tela.exe", *build_args(
            prepared,
            prompt_path=prompt_path,
            negative_path=negative_path,
            output_path=output_path,
        )]
```

替换为：

```python
        if is_storyboard:
            shown = ["tela.exe", *build_storyboard_args(
                prepared,
                storyboard_path=str(root / "assets" / "storyboard.json"),
                output_path=output_path,
            )]
        else:
            shown = ["tela.exe", *build_args(
                prepared,
                prompt_path=prompt_path,
                negative_path=negative_path,
                output_path=output_path,
            )]
```

4. 在 `_run_one()` 里，把**这两段连续代码**

```python
        argv = [str(engine.get("exePath")), *list(engine.get("prefixArgs") or []), *body]
        # Force the HUD on: with a pipe (no TTY) ``auto`` prints no progress at
        # all, while ``on`` yields ``step n/m`` frames that jobprobe can read.
        # runner.handle_line strips the ANSI/block frames before logging.
        argv.extend(engine.get("previewArgs") or [])
```

整体替换为：

```python
        body = self._preview_body(body)
        extra = list(engine.get("previewArgs") or []) if body[:1] == ["render"] else []
        # Force the HUD on: with a pipe (no TTY) ``auto`` prints no progress at
        # all, while ``on`` yields ``step n/m`` frames that jobprobe can read.
        # runner.handle_line strips the ANSI/block frames before logging.
        # ``--preview`` is advertised only by the render subcommand, so a future
        # ``refmod`` body must not get it.
        argv = [str(engine.get("exePath")), *list(engine.get("prefixArgs") or []), *body, *extra]
```

5. 在 `JobRunner` 类内（`_run_one` 之前）新增静态方法，**只有这一版**：

```python
    @staticmethod
    def _preview_body(body: list[str]) -> list[str]:
        """Hook for subcommand-specific argv shaping; body passes through today.

        Kept separate from the call site so the render-only ``previewArgs``
        decision lives next to ``_run_one`` and cannot drift into ``submit``.
        """
        return body
```

- [ ] **Step 4: 运行，确认通过**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_runner.py
```

预期：全 PASS（既有的渲染用例也必须全绿——`previewArgs` 在 render 下照旧追加）。

- [ ] **Step 5: 提交**

```bash
git add app/runner.py tests/test_runner.py
git commit -m "feat(runner): storyboard jobs run tela render --shots; --preview stays render-only"
```

---

## Task 8: 服务端 — 6 个故事板端点

**Files:**
- Modify: `app/server.py`（imports、`StoryboardPayload`、`AppContext.__init__`、端点、`_status_for`）
- Test: `tests/test_server.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_server.py` 追加（`app_env` fixture 已存在）：

```python
SHOTS_SPEC = {
    "mode": "storyboard",
    "model": {"checkpoint": "h3.safetensors"},
    "output": {"dir": "D:/out", "frames": 73},
    "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}, {"prompt": "b"}]},
}


def test_storyboard_crud_round_trip(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    assert client.get("/api/storyboards").json() == {"storyboards": []}
    created = client.post(
        "/api/storyboards", json={"title": "第一块", "shots": [{"prompt": "a"}, {"prompt": "b"}], "spec": SHOTS_SPEC}
    )
    assert created.status_code == 200
    board = created.json()["storyboard"]
    assert board["title"] == "第一块"
    assert board["shotCount"] == 2
    looked_up = client.get(f"/api/storyboards/{board['id']}").json()["storyboard"]
    assert looked_up["shots"] == [{"prompt": "a"}, {"prompt": "b"}]
    assert client.get("/api/storyboards").json()["storyboards"][0]["id"] == board["id"]
    assert client.delete(f"/api/storyboards/{board['id']}").json() == {"ok": True, "id": board["id"]}
    assert client.get(f"/api/storyboards/{board['id']}").status_code == 404


def test_storyboard_unknown_id_is_404_with_code(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.get("/api/storyboards/sb-missing")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "STORYBOARD_NOT_FOUND"


def test_storyboard_bad_id_is_400(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.get("/api/storyboards/Upper")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "STORYBOARD_ID_INVALID"


def test_storyboard_preflight_sums_frames_and_reports_issues(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    payload = client.post("/api/storyboards/preflight", json={"spec": SHOTS_SPEC}).json()
    assert payload["frameMode"] == "sum"
    assert payload["totalFrames"] == 146
    assert payload["shots"] == [{"prompt": "a"}, {"prompt": "b"}]
    assert "issues" in payload and "estimate" in payload


def test_storyboard_preflight_flags_an_empty_board(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    spec = {**SHOTS_SPEC, "storyboard": {"source": "inline", "filePath": "", "shots": []}}
    payload = client.post("/api/storyboards/preflight", json={"spec": spec}).json()
    assert payload["summary"]["ok"] is False
    assert any(item["code"] == "V30_STORYBOARD_SHOTS" for item in payload["issues"])


def test_storyboard_submit_requires_a_saved_board(app_env) -> None:
    client, _ctx, _tmp = app_env
    client.get("/")
    response = client.post("/api/storyboards/sb-missing/submit")
    assert response.status_code == 404
```

- [ ] **Step 2: 运行，确认失败**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_server.py -k storyboard -v
```

预期：`404 Not Found`（端点不存在）。

- [ ] **Step 3: 实现**

1. 在 `app/server.py` 的 `from .spec import ...` 之后新增导入：

```python
from .tools import StoryboardError, StoryboardStore
from .validate import storyboard_totals
```

   并把已有的 `from .validate import ValidationContext, summarize, validate_spec, window_plan` 保持不动。

2. 在 `PresetPayload` 之后新增：

```python
class StoryboardPayload(BaseModel):
    id: str = ""
    title: str = ""
    shots: list[Any] = Field(default_factory=list)
    spec: dict[str, Any] = Field(default_factory=dict)
```

3. 在 `AppContext.__init__` 的 `self.presets = ...` 之后新增：

```python
        self.storyboards = StoryboardStore(paths.config_dir() / "storyboards")
```

4. 在 `# presets` 区块**之后**、`# drafts / media` 区块**之前**插入：

```python
    # ------------------------------------------------------------------
    # storyboards（M5）
    # ------------------------------------------------------------------
    @app.get("/api/storyboards")
    async def storyboards_list() -> dict[str, Any]:
        return {"storyboards": await run_in_threadpool(ctx.storyboards.list)}

    @app.get("/api/storyboards/{storyboard_id}")
    async def storyboards_get(storyboard_id: str) -> dict[str, Any]:
        return {"storyboard": await run_in_threadpool(ctx.storyboards.load, storyboard_id)}

    @app.post("/api/storyboards")
    async def storyboards_save(payload: StoryboardPayload) -> dict[str, Any]:
        # Same contract as a draft or preset: normalized before it is written, so
        # everything on disk is renderable.
        board = await run_in_threadpool(
            ctx.storyboards.save,
            payload.id or None,
            payload.title,
            payload.shots,
            payload.spec,
        )
        return {"storyboard": board}

    @app.delete("/api/storyboards/{storyboard_id}")
    async def storyboards_delete(storyboard_id: str) -> dict[str, Any]:
        await run_in_threadpool(ctx.storyboards.delete, storyboard_id)
        return {"ok": True, "id": storyboard_id}

    @app.post("/api/storyboards/preflight")
    async def storyboards_preflight(payload: SpecPayload) -> dict[str, Any]:
        """Validate without enqueueing.

        ``totalFrames`` is a *sum over shots*, not something tela reports: its
        dry-run echoes the global ``--frames`` (or 0) for a ``--shots`` render,
        so the progress total has to be estimated here and labelled as such.
        """
        raw = payload.spec if payload.spec else {"mode": "storyboard"}
        spec, issues = prepare_spec({**raw, "mode": "storyboard"})
        context = await _validation_context(spec)
        issues.extend(validate_spec(spec, context))
        total_frames, total_seconds, per_shot = storyboard_totals(spec)
        estimate_input = json.loads(json.dumps(spec))
        estimate_input["output"]["frames"] = max(1, total_frames)
        return {
            "spec": spec,
            "shots": (spec.get("storyboard") or {}).get("shots") or [],
            "shotFrames": per_shot,
            "totalFrames": total_frames,
            "totalSeconds": round(total_seconds, 3),
            "frameMode": "sum",
            "issues": issues,
            "summary": summarize(issues),
            "estimate": estimate_job(
                estimate_input,
                vram_limit_mb=_vram_limit_mb(ctx),
                gpu_supported=_gpu_supported(ctx),
            ),
        }

    @app.post("/api/storyboards/{storyboard_id}/submit")
    async def storyboards_submit(storyboard_id: str) -> dict[str, Any]:
        board = await run_in_threadpool(ctx.storyboards.load, storyboard_id)
        shots = board.get("shots") or []
        if not shots:
            raise StoryboardError("故事板还没有镜头", "STORYBOARD_EMPTY")
        spec = await run_in_threadpool(prepare_spec, board["spec"])
        job = await run_in_threadpool(
            lambda: ctx.runner.submit(spec[0], title=board["title"], extra_args=None)
        )
        return {"job": job}
```

5. 错误处理：`StoryboardError` 与 `PresetError` / `DraftError` 同为 `ValueError` 子类。先确认现有 handler 的注册位置：

```powershell
Select-String -Path app\server.py -Pattern 'exception_handler' -Context 0,8
```

   在已有的 `PresetError` handler（若无则以 `DraftError` handler）**紧后面**新增，形状与它保持一致：

```python
    @app.exception_handler(StoryboardError)
    async def _storyboard_error_handler(request: Request, exc: StoryboardError) -> JSONResponse:
        return JSONResponse(
            status_code=_status_for(exc.code),
            content={"error": {"code": exc.code, "message": exc.message, "detail": ""}},
        )
```

   > 若现有 handler 不是 `_status_for(exc.code)` 而是显式状态码，就跟着它写；**测试断言的是
   > `response.json()["error"]["code"]` 与 HTTP 状态**（404 / 400），以测试为准。

6. 在 `_status_for` 里加入状态映射（与现有 `DRAFT_NOT_FOUND` 分支同处）：

```python
    if code in {"STORYBOARD_NOT_FOUND"}:
        return 404
    if code in {"STORYBOARD_ID_INVALID", "STORYBOARD_TOO_LARGE", "STORYBOARD_SPEC_INVALID", "STORYBOARD_EMPTY", "JOB_STORYBOARD_UNSUPPORTED"}:
        return 400
```

- [ ] **Step 4: 运行，确认通过**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_server.py
```

预期：全 PASS。`test_storyboard_preflight_sums_frames_and_reports_issues` 若 `totalFrames` 不是 146，先确认两个镜头都吃到全局 73——不是的话说明 `storyboard_totals` 没读到全局帧数，修实现而不是改断言。

- [ ] **Step 5: 提交**

```bash
git add app/server.py tests/test_server.py
git commit -m "feat(api): storyboard CRUD, preflight and submit endpoints"
```

---

## Task 9: 诊断 — 镜头 JSON 错误的中文映射

**Files:**
- Modify: `app/diagnose.py`
- Test: `tests/test_diagnose.py`

- [ ] **Step 1: 写失败测试**

```python
def test_shots_missing_prompt_is_diagnosed() -> None:
    from app.diagnose import diagnose

    error = diagnose(1, "tela: --shots: shot 3 is missing a string 'prompt'", "0.5.18")
    assert error["code"] == "JOB_STORYBOARD_SHOT_INVALID"
    assert "3" in error["message"]


def test_plain_prompt_error_is_not_a_storyboard_error() -> None:
    from app.diagnose import diagnose

    error = diagnose(1, "tela: --prompt is missing", "0.5.18")
    assert error["code"] != "JOB_STORYBOARD_SHOT_INVALID"
```

- [ ] **Step 2: 运行，确认失败**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_diagnose.py -v -k shots
```

预期：FAIL。

- [ ] **Step 3: 实现**

`app/diagnose.py` 是 `RULES` 元组表驱动：`diagnose()` 先做取消码与 1113 分流，再 `for code, message, hint, patterns in RULES`
按**顺序**做大小写不敏感的**子串**匹配，第一条命中即返回 `{code, message, detail, hint}`。所以新规则要插在
`JOB_MODEL_MISSING`（含 `no such file`）**之前**，否则会被它吞掉。

在 `RULES` 里 `_rule("JOB_MODEL_MISSING", ...)` **之前**插入：

```python
    # tela quotes the number of the shot it rejected and nothing else useful
    # ("--shots: shot 3 is missing a string 'prompt'"). It has to run before
    # JOB_MODEL_MISSING: that rule matches "no such file", which a malformed
    # shot list can also produce on the next line.
    _rule(
        "JOB_STORYBOARD_SHOT_INVALID",
        "故事板里有镜头数据不完整",
        "引擎要求每个镜头都有非空 prompt。在故事板编辑器（#/tools/storyboard）里补齐提示词后重新渲染；"
        "镜头只支持 prompt / frames / seconds / seed / prompt_neg，其它字段会被丢弃。",
        ("--shots: shot ", "missing a string 'prompt'"),
    ),
```

- [ ] **Step 4: 运行，确认通过**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_diagnose.py
```

预期：全 PASS（含既有的 9 类映射、1113 两条分流、取消码用例）。若 `test_plain_prompt_error_is_not_a_storyboard_error`
仍命中新规则，说明匹配模式写得太宽（例如误用了 `'prompt'`），把模式收紧回 `--shots: shot ` 与 `missing a string 'prompt'`。

- [ ] **Step 5: 提交**

```bash
git add app/diagnose.py tests/test_diagnose.py
git commit -m "feat(diagnose): map --shots shot errors to a shot-specific diagnosis"
```

---

## Task 10: 前端基础 — 类型、API、查询、路由

**Files:**
- Modify: `web/src/lib/types.ts`、`web/src/lib/api.ts`、`web/src/lib/queries.ts`、`web/src/lib/router.ts`
- Modify: `web/src/components/Sidebar.tsx`、`web/src/App.tsx`、`web/src/pages/Soon.tsx`（去掉 tools 键）

- [ ] **Step 1: 类型**

在 `web/src/lib/types.ts` 的 `Spec` 定义前新增：

```ts
export interface StoryboardShot {
  prompt: string;
  /** 1 or ≥5 on the 17k+5 grid; mutually exclusive with `seconds`. */
  frames?: number;
  seconds?: number;
  seed?: number;
  prompt_neg?: string;
}

export interface StoryboardSummary {
  id: string;
  title: string;
  shotCount: number;
  createdAt: string;
  updatedAt: string;
}

export interface Storyboard extends StoryboardSummary {
  shots: StoryboardShot[];
  spec: Spec;
}

export interface StoryboardPreflight extends SpecValidation {
  shots: StoryboardShot[];
  shotFrames: number[];
  totalFrames: number;
  totalSeconds: number;
  /** `"sum"`: 总帧数是按镜头求和估出来的，不是引擎自报。 */
  frameMode: "sum";
}
```

把 `Spec` 里的

```ts
  storyboard: { source: string; filePath: string; shots: unknown[] };
```

改为

```ts
  storyboard: { source: string; filePath: string; shots: StoryboardShot[] };
```

- [ ] **Step 2: API**

在 `web/src/lib/api.ts` 的 import 里加入 `Storyboard`, `StoryboardPreflight`, `StoryboardSummary`，并在 `api` 对象末尾（`librarySpec` 之后）新增：

```ts
  // -- storyboards (M5) ------------------------------------------------
  storyboards: () => request<{ storyboards: StoryboardSummary[] }>("/api/storyboards"),
  storyboard: (id: string) =>
    request<{ storyboard: Storyboard }>(`/api/storyboards/${encodeURIComponent(id)}`),
  saveStoryboard: (payload: { id?: string; title: string; shots: StoryboardShot[]; spec: Spec }) =>
    request<{ storyboard: Storyboard }>("/api/storyboards", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteStoryboard: (id: string) =>
    request<{ ok: boolean; id: string }>(`/api/storyboards/${encodeURIComponent(id)}`, { method: "DELETE" }),
  storyboardPreflight: (spec: Spec) =>
    request<StoryboardPreflight>("/api/storyboards/preflight", {
      method: "POST",
      body: JSON.stringify({ spec }),
    }),
  submitStoryboard: (id: string) =>
    request<{ job: Job }>(`/api/storyboards/${encodeURIComponent(id)}/submit`, { method: "POST" }),
```

- [ ] **Step 3: 查询**

在 `web/src/lib/queries.ts` 末尾新增：

```ts
/* ------------------------------------------------------------------ */
/* storyboards (M5)                                                   */
/* ------------------------------------------------------------------ */
export function useStoryboards() {
  return useQuery({
    queryKey: ["storyboards"],
    queryFn: () => api.storyboards().then((data) => data.storyboards),
    staleTime: 5_000,
  });
}

export function useStoryboard(id: string | null) {
  return useQuery({
    queryKey: ["storyboard", id],
    queryFn: () => api.storyboard(id as string).then((data) => data.storyboard),
    enabled: Boolean(id),
    retry: 0,
  });
}

export function useStoryboardPreflight(spec: Spec | null) {
  return useQuery({
    queryKey: ["storyboard-preflight", specKey(spec)],
    queryFn: () => api.storyboardPreflight(spec as Spec),
    enabled: Boolean(spec),
    staleTime: 10_000,
    retry: 0,
  });
}
```

- [ ] **Step 4: 路由**

把 `web/src/lib/router.ts` 的 `Route` 联合类型里

```ts
  | { name: "settings"; tab: string }
```

改为

```ts
  | { name: "settings"; tab: string }
  /** 工具页：RefMod（下一阶段）与故事板入口。 */
  | { name: "tools" }
  | { name: "storyboard"; id: string }
```

`parseHash` 里，在 `if (parts[0] === "settings") ...` 之前插入：

```ts
  if (parts[0] === "tools") {
    if (parts[1] === "storyboard") return { name: "storyboard", id: parts[2] || "" };
    return { name: "tools" };
  }
```

`NUMBERED_PAGES` 里

```ts
  { key: "tools", label: "工具", hash: "#/soon/tools" },
```

改为

```ts
  { key: "tools", label: "工具", hash: "#/tools" },
```

`rememberableHash` 的 `switch` 里、`case "presets":` 之前插入：

```ts
    case "tools":
      return "#/tools";
```

并新增导出：

```ts
/** Storyboard editor hash; `id` empty opens the most recent board. */
export function storyboardHash(id = ""): string {
  return id ? `#/tools/storyboard/${id}` : "#/tools/storyboard";
}
```

- [ ] **Step 5: 侧边栏与 App 接线（先占位，页面在 Task 11/12）**

`web/src/components/Sidebar.tsx`：

```ts
  { key: "tools", label: "工具", icon: <Wrench size={17} />, href: "#/tools", badge: "M5" },
```

改为

```ts
  { key: "tools", label: "工具", icon: <Wrench size={17} />, href: "#/tools" },
```

并把 `renderItem` 的 `active` 判定里 `(route.name === "soon" && route.key === item.key)` 之前补一条：

```ts
      (item.key === "tools" && (route.name === "tools" || route.name === "storyboard")) ||
```

`web/src/App.tsx`：

```ts
import { SoonPage } from "./pages/Soon";
```

之后加

```ts
import { ToolsPage } from "./pages/Tools";
import { StoryboardPage } from "./pages/Storyboard";
```

并在 `case "soon":` 之前插入：

```ts
      case "tools":
        return <ToolsPage onNavigate={navigate} />;
      case "storyboard":
        return <StoryboardPage key={route.id} initialId={route.id} onNavigate={navigate} />;
```

`case "soon"` 保留（`serve` 还在用），但把 `#/soon/tools` 统一重定向——在 `parseHash` 的 soon 分支后加：

```ts
  // The tools placeholder was replaced by the real page; old links must not 404.
  if (parts[0] === "soon" && parts[1] === "tools") return { name: "tools" };
```

并把 `if (parts[0] === "soon") return ...` 放在它前面。`web/src/pages/Soon.tsx` 的 `SoonKey` 收窄为 `"serve"`，`CONTENT` 删掉 `tools` 项，默认回退改成 `"serve"`。

- [ ] **Step 6: 创建两个最小页面，让 `tsc` 通过**

`web/src/pages/Tools.tsx`（Task 11 会补全内容，这里先给出能编译的骨架）：

```tsx
import { Wrench } from "lucide-react";
import { Card, CardBody, usePageMeta } from "../components/ui";

export function ToolsPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("创作工具", "故事板与 RefMod");
  return (
    <div className="page">
      <Card>
        <CardBody>
          <h2>
            <Wrench size={18} /> 创作工具
          </h2>
          <button type="button" onClick={() => onNavigate("#/tools/storyboard")}>
            打开故事板
          </button>
        </CardBody>
      </Card>
    </div>
  );
}
```

`web/src/pages/Storyboard.tsx`：

```tsx
import { Card, CardBody, usePageMeta } from "../components/ui";

export function StoryboardPage({
  initialId,
  onNavigate,
}: {
  initialId: string;
  onNavigate: (hash: string) => void;
}) {
  usePageMeta("故事板", "多镜头编辑器");
  return (
    <div className="page">
      <Card>
        <CardBody>
          <p className="muted">故事板 {initialId || "（新建）"}</p>
          <button type="button" onClick={() => onNavigate("#/tools")}>
            返回工具
          </button>
        </CardBody>
      </Card>
    </div>
  );
}
```

- [ ] **Step 7: 类型检查**

```powershell
cd web; pnpm exec tsc --noEmit; $LASTEXITCODE; cd ..
```

预期：`0`。若报 `Spec.storyboard.shots` 与某处 `unknown[]` 不兼容，按报错位置改为 `StoryboardShot[]`（例如 `Generate.tsx` 里若有默认值构造，用 `shots: []` 即可）。

- [ ] **Step 8: 提交**

```bash
git add web/src/lib/types.ts web/src/lib/api.ts web/src/lib/queries.ts web/src/lib/router.ts web/src/components/Sidebar.tsx web/src/App.tsx web/src/pages/Soon.tsx web/src/pages/Tools.tsx web/src/pages/Storyboard.tsx
git commit -m "feat(web): storyboard types, API client, queries and #/tools routes"
```

---

## Task 11: 前端 — 工具页

**Files:**
- Modify: `web/src/pages/Tools.tsx`（整体替换骨架）
- Modify: `web/src/styles.css`（新增 `.tools-grid` / `.tool-card`）

- [ ] **Step 1: 实现工具页**

```tsx
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Clapperboard, Layers, Lock, Paintbrush, Trash2, Wrench } from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "../lib/api";
import { storyboardHash } from "../lib/router";
import { useStoryboards } from "../lib/queries";
import type { StoryboardSummary } from "../lib/types";
import { toast } from "../stores/toasts";
import {
  Badge,
  Button,
  Card,
  CardBody,
  ConfirmDialog,
  EmptyState,
  IconButton,
  Spinner,
  Tooltip,
  usePageMeta,
} from "../components/ui";

/**
 * `#/tools` — the creative toolbox. Only the storyboard editor is live in this
 * milestone; RefMod and 局部重绘 are listed but disabled, so the page does not
 * pretend a planned tool is available.
 */
export function ToolsPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("创作工具", "故事板编辑器；RefMod 与局部重绘在下一阶段");
  const queryClient = useQueryClient();
  const boardsQuery = useStoryboards();
  const [pendingDelete, setPendingDelete] = useState<StoryboardSummary | null>(null);

  const remove = useMutation({
    mutationFn: (board: StoryboardSummary) => api.deleteStoryboard(board.id),
    onSuccess: (_result, board) => {
      setPendingDelete(null);
      toast.success("故事板已删除", board.title);
      void queryClient.invalidateQueries({ queryKey: ["storyboards"] });
    },
    onError: (error) => toast.error("删除失败", error instanceof ApiError ? error.message : String(error)),
  });

  const boards = boardsQuery.data ?? [];

  return (
    <div className="page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <div>
              <h2>
                <Wrench size={18} /> 创作工具
              </h2>
              <p className="muted small">围绕创作流程的增强工具，复用同一套任务与资产管线。</p>
            </div>
            <Button variant="primary" icon={<Clapperboard size={15} />} onClick={() => onNavigate(storyboardHash())}>
              新建故事板
            </Button>
          </div>
        </CardBody>
      </Card>

      <div className="tools-grid">
        <Card className="tool-card">
          <CardBody>
            <div className="row gap-2">
              <Clapperboard size={18} />
              <h3>故事板</h3>
              <Badge tone="success">可用</Badge>
            </div>
            <p className="muted small">
              把多镜头写成镜头卡片，一次 <code className="mono">tela render --shots</code> 出片。当前引擎各镜独立生成，不做首尾帧串接。
            </p>
            <Button variant="secondary" size="sm" onClick={() => onNavigate(storyboardHash())}>
              打开编辑器
            </Button>
          </CardBody>
        </Card>

        <Card className="tool-card is-disabled">
          <CardBody>
            <div className="row gap-2">
              <Layers size={18} />
              <h3>RefMod 构建</h3>
              <Badge tone="neutral">下一阶段</Badge>
            </div>
            <p className="muted small">从参考素材构建可复用的参考潜变量（.safetensors）。</p>
            <Tooltip content="下一阶段交付；命令行可用 tela refmod">
              <span>
                <Button variant="ghost" size="sm" disabled icon={<Lock size={13} />}>
                  尚未开放
                </Button>
              </span>
            </Tooltip>
          </CardBody>
        </Card>

        <Card className="tool-card is-disabled">
          <CardBody>
            <div className="row gap-2">
              <Paintbrush size={18} />
              <h3>局部重绘 · FaceFix</h3>
              <Badge tone="neutral">后续</Badge>
            </div>
            <p className="muted small">遮罩画布与面部修复；当前只有参数，没有画布。</p>
            <Tooltip content="M5 后续交付">
              <span>
                <Button variant="ghost" size="sm" disabled icon={<Lock size={13} />}>
                  尚未开放
                </Button>
              </span>
            </Tooltip>
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardBody>
          <div className="form-block">
            <div className="form-block-head">
              <h4>最近的故事板</h4>
              <span className="muted small">{boards.length}</span>
            </div>
            {boardsQuery.isLoading && (
              <p className="muted row gap-1">
                <Spinner size={14} /> 正在读取…
              </p>
            )}
            {boardsQuery.isError && (
              <EmptyState
                compact
                icon={<Clapperboard size={22} />}
                title="故事板读取失败"
                description={
                  boardsQuery.error instanceof ApiError ? boardsQuery.error.message : String(boardsQuery.error)
                }
                actions={
                  <Button variant="secondary" size="sm" onClick={() => void boardsQuery.refetch()}>
                    重试
                  </Button>
                }
              />
            )}
            {boardsQuery.isSuccess && boards.length === 0 && (
              <EmptyState
                compact
                icon={<Clapperboard size={22} />}
                title="还没有故事板"
                description="故事板保存在本地 config/storyboards/。"
                actions={
                  <Button variant="secondary" size="sm" onClick={() => onNavigate(storyboardHash())}>
                    新建故事板
                  </Button>
                }
              />
            )}
            {boards.length > 0 && (
              <ul className="checklist">
                {boards.map((board) => (
                  <li key={board.id} className="checklist-item">
                    <Clapperboard size={14} className="checklist-mark" aria-hidden />
                    <span className="checklist-text">
                      <span className="checklist-title">{board.title}</span>
                      <span className="checklist-desc">
                        {board.shotCount} 镜 · 更新于 {board.updatedAt || "—"}
                      </span>
                    </span>
                    <span className="row gap-1 checklist-action">
                      <Button variant="secondary" size="sm" onClick={() => onNavigate(storyboardHash(board.id))}>
                        打开
                      </Button>
                      <IconButton
                        label={`删除故事板 ${board.title}`}
                        tone="danger"
                        onClick={() => setPendingDelete(board)}
                      >
                        <Trash2 size={13} />
                      </IconButton>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </CardBody>
      </Card>

      <ConfirmDialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null);
        }}
        title="删除故事板"
        description={`将删除「${pendingDelete?.title ?? ""}」。已入队的任务与产物不受影响。`}
        confirmLabel="删除"
        tone="danger"
        loading={remove.isPending}
        onConfirm={() => {
          if (pendingDelete) remove.mutate(pendingDelete);
        }}
      />
    </div>
  );
}
```

- [ ] **Step 2: 样式**

在 `web/src/styles.css` 的 `.wb-card-body` 规则之后追加：

```css
/* tools page (M5) */
.tools-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
}

.tool-card h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.tool-card.is-disabled {
  opacity: 0.7;
}
```

- [ ] **Step 3: 类型检查**

```powershell
cd web; pnpm exec tsc --noEmit; $LASTEXITCODE; cd ..
```

预期：`0`。

- [ ] **Step 4: 提交**

```bash
git add web/src/pages/Tools.tsx web/src/styles.css
git commit -m "feat(web): #/tools creative toolbox page with storyboard list"
```

---

## Task 12: 前端 — 故事板编辑器（镜头卡片 / 列表 / 时间轴 / 底部条）

**Files:**
- Create: `web/src/components/storyboard/ShotCard.tsx`
- Create: `web/src/components/storyboard/ShotList.tsx`
- Create: `web/src/components/storyboard/Timeline.tsx`
- Create: `web/src/components/storyboard/StoryboardBar.tsx`
- Modify: `web/src/pages/Storyboard.tsx`（整体替换骨架）
- Modify: `web/src/styles.css`（镜头卡片与时间轴样式）

- [ ] **Step 1: `ShotCard.tsx`**

```tsx
import { ChevronDown, ChevronUp, Copy, Trash2 } from "lucide-react";
import type { StoryboardShot } from "../../lib/types";
import { formatFrames, framesForDuration, isFrameGridValid, nearestGrid } from "../../lib/spec";
import { Badge, IconButton, Input, Select } from "../ui";

export function shotFrames(shot: StoryboardShot, globalFrames: number): number {
  if (typeof shot.frames === "number" && shot.frames > 0) return shot.frames;
  if (typeof shot.seconds === "number" && shot.seconds > 0) return framesForDuration(shot.seconds, 300);
  return globalFrames;
}

/**
 * One shot. Only the keys tela reads are editable (`prompt` / `frames` /
 * `seconds` / `seed` / `prompt_neg`); anything else would be dropped by
 * `storyboard_payload` on the way to the engine, so it is not offered here.
 */
export function ShotCard({
  shot,
  index,
  total,
  globalFrames,
  onChange,
  onMove,
  onDuplicate,
  onRemove,
  disabled = false,
}: {
  shot: StoryboardShot;
  index: number;
  total: number;
  globalFrames: number;
  onChange: (next: StoryboardShot) => void;
  onMove: (delta: number) => void;
  onDuplicate: () => void;
  onRemove: () => void;
  disabled?: boolean;
}) {
  const lengthMode: "inherit" | "frames" | "seconds" =
    typeof shot.frames === "number" ? "frames" : typeof shot.seconds === "number" ? "seconds" : "inherit";
  const resolved = shotFrames(shot, globalFrames);
  const gridOk = isFrameGridValid(resolved);

  return (
    <article className="shot-card" data-shot={index + 1}>
      <header className="shot-head">
        <span className="shot-index">{index + 1}</span>
        <Badge tone={gridOk ? "neutral" : "warn"}>{formatFrames(resolved)}</Badge>
        <span className="spacer" />
        <IconButton label="上移镜头" onClick={() => onMove(-1)} disabled={disabled || index === 0}>
          <ChevronUp size={13} />
        </IconButton>
        <IconButton label="下移镜头" onClick={() => onMove(1)} disabled={disabled || index === total - 1}>
          <ChevronDown size={13} />
        </IconButton>
        <IconButton label="复制镜头" onClick={onDuplicate} disabled={disabled}>
          <Copy size={13} />
        </IconButton>
        <IconButton label="删除镜头" tone="danger" onClick={onRemove} disabled={disabled || total <= 1}>
          <Trash2 size={13} />
        </IconButton>
      </header>

      <textarea
        className="input shot-prompt"
        rows={4}
        value={shot.prompt}
        placeholder="这一镜要发生什么：主体、动作、镜头、光线、声音…"
        onChange={(event) => onChange({ ...shot, prompt: event.target.value })}
        aria-label={`第 ${index + 1} 镜提示词`}
        spellCheck={false}
      />

      <div className="shot-fields">
        <label className="field">
          <span className="field-label">时长</span>
          <Select
            value={lengthMode}
            onChange={(event) => {
              const mode = event.target.value as "inherit" | "frames" | "seconds";
              const next: StoryboardShot = { ...shot };
              delete next.frames;
              delete next.seconds;
              if (mode === "frames") next.frames = resolved;
              if (mode === "seconds") next.seconds = Math.round((resolved / 24) * 10) / 10;
              onChange(next);
            }}
            aria-label={`第 ${index + 1} 镜时长来源`}
          >
            <option value="inherit">跟随全局（{formatFrames(globalFrames)}）</option>
            <option value="frames">指定帧数</option>
            <option value="seconds">指定秒数</option>
          </Select>
        </label>

        {lengthMode === "frames" && (
          <label className="field">
            <span className="field-label">帧数（17k+5）</span>
            <Input
              type="number"
              min={1}
              value={shot.frames ?? resolved}
              onChange={(event) => {
                const value = Number(event.target.value);
                onChange({ ...shot, frames: Number.isFinite(value) ? Math.max(1, Math.round(value)) : 1 });
              }}
            />
            {!gridOk && (
              <button type="button" className="link-btn" onClick={() => onChange({ ...shot, frames: nearestGrid(resolved) })}>
                吸附到 {nearestGrid(resolved)}
              </button>
            )}
          </label>
        )}

        {lengthMode === "seconds" && (
          <label className="field">
            <span className="field-label">秒数</span>
            <Input
              type="number"
              step="0.1"
              min={0.1}
              value={shot.seconds ?? 1}
              onChange={(event) => {
                const value = Number(event.target.value);
                onChange({ ...shot, seconds: Number.isFinite(value) && value > 0 ? value : 0.1 });
              }}
            />
          </label>
        )}

        <label className="field">
          <span className="field-label">seed（可空）</span>
          <Input
            type="number"
            min={0}
            value={shot.seed ?? ""}
            placeholder="跟随全局"
            onChange={(event) => {
              const next: StoryboardShot = { ...shot };
              const raw = event.target.value.trim();
              if (!raw) delete next.seed;
              else next.seed = Math.max(0, Math.round(Number(raw) || 0));
              onChange(next);
            }}
          />
        </label>
      </div>

      {!shot.prompt.trim() && <p className="field-error" role="alert">这一镜还没有提示词，引擎会拒绝整块故事板。</p>}
    </article>
  );
}
```

- [ ] **Step 2: `ShotList.tsx`**

```tsx
import { Plus } from "lucide-react";
import type { StoryboardShot } from "../../lib/types";
import { Button, EmptyState } from "../ui";
import { ShotCard } from "./ShotCard";

export function ShotList({
  shots,
  globalFrames,
  onChange,
  disabled = false,
}: {
  shots: StoryboardShot[];
  globalFrames: number;
  onChange: (next: StoryboardShot[]) => void;
  disabled?: boolean;
}) {
  const replace = (index: number, next: StoryboardShot) => {
    const copy = shots.slice();
    copy[index] = next;
    onChange(copy);
  };
  const move = (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= shots.length) return;
    const copy = shots.slice();
    const [item] = copy.splice(index, 1);
    copy.splice(target, 0, item);
    onChange(copy);
  };
  const duplicate = (index: number) => {
    const copy = shots.slice();
    copy.splice(index + 1, 0, { ...shots[index] });
    onChange(copy);
  };
  const remove = (index: number) => {
    onChange(shots.filter((_item, at) => at !== index));
  };
  const append = () => onChange([...shots, { prompt: "" }]);

  return (
    <div className="shot-list">
      {shots.length === 0 ? (
        <EmptyState
          icon={<Plus size={24} />}
          title="还没有镜头"
          description="每个镜头写一段提示词，按顺序拼成整块故事板。"
          actions={
            <Button variant="primary" size="sm" icon={<Plus size={13} />} onClick={append} disabled={disabled}>
              添加第一个镜头
            </Button>
          }
        />
      ) : (
        shots.map((shot, index) => (
          <ShotCard
            key={index}
            shot={shot}
            index={index}
            total={shots.length}
            globalFrames={globalFrames}
            onChange={(next) => replace(index, next)}
            onMove={(delta) => move(index, delta)}
            onDuplicate={() => duplicate(index)}
            onRemove={() => remove(index)}
            disabled={disabled}
          />
        ))
      )}
      {shots.length > 0 && (
        <Button variant="secondary" size="sm" icon={<Plus size={13} />} onClick={append} disabled={disabled}>
          添加镜头
        </Button>
      )}
    </div>
  );
}
```

- [ ] **Step 3: `Timeline.tsx`**

```tsx
import type { StoryboardShot } from "../../lib/types";
import { formatFrames } from "../../lib/spec";
import { shotFrames } from "./ShotCard";

/**
 * Horizontal duration bar. Widths come from the resolved per-shot frame counts
 * (server-normalized values, mirrored locally), so the strip matches the shots
 * the engine will actually draw rather than the text the user typed.
 */
export function Timeline({ shots, globalFrames }: { shots: StoryboardShot[]; globalFrames: number }) {
  const frames = shots.map((shot) => shotFrames(shot, globalFrames));
  const total = frames.reduce((sum, value) => sum + value, 0) || 1;
  let elapsed = 0;
  return (
    <div className="shot-timeline" role="list" aria-label="镜头时间轴">
      {shots.map((_shot, index) => {
        const start = elapsed;
        elapsed += frames[index];
        return (
          <span
            key={index}
            role="listitem"
            className="shot-timeline-seg"
            style={{ flexGrow: frames[index] }}
            title={`第 ${index + 1} 镜 · ${formatFrames(frames[index])} · ${(start / 24).toFixed(2)}s – ${(elapsed / 24).toFixed(2)}s`}
          >
            {index + 1}
          </span>
        );
      })}
      {shots.length === 0 && <span className="muted small">还没有镜头</span>}
      <span className="shot-timeline-total muted small">{formatFrames(total)}</span>
    </div>
  );
}
```

- [ ] **Step 4: `StoryboardBar.tsx`**

```tsx
import { AlertTriangle, Clapperboard, Save } from "lucide-react";
import type { StoryboardPreflight } from "../../lib/types";
import { Badge, Button, Spinner } from "../ui";

export function StoryboardBar({
  preflight,
  loading,
  saving,
  dirty,
  shotCount,
  onRender,
  rendering,
  onOpenQueue,
}: {
  preflight: StoryboardPreflight | null;
  loading: boolean;
  saving: boolean;
  dirty: boolean;
  shotCount: number;
  onRender: () => void;
  rendering: boolean;
  onOpenQueue: () => void;
}) {
  const block = preflight?.summary.block ?? 0;
  const warn = preflight?.summary.warn ?? 0;
  return (
    <footer className="storyboard-bar">
      <span className="row gap-2 wrap">
        <Badge tone="neutral">{shotCount} 镜</Badge>
        {preflight && <Badge tone="neutral">{preflight.totalFrames} 帧 ≈ {(preflight.totalSeconds).toFixed(1)}s</Badge>}
        {block > 0 && <Badge tone="danger">{block} 个阻断</Badge>}
        {warn > 0 && <Badge tone="warn">{warn} 个提示</Badge>}
        {!loading && block === 0 && preflight && <Badge tone="success">可渲染</Badge>}
      </span>
      <span className="row gap-2 muted small">
        {saving ? (
          <>
            <Spinner size={12} /> 保存中…
          </>
        ) : dirty ? (
          <>
            <Save size={12} /> 未保存的修改
          </>
        ) : (
          "已保存"
        )}
      </span>
      <span className="spacer" />
      <Button variant="ghost" size="sm" onClick={onOpenQueue}>
        查看队列
      </Button>
      <Button
        variant="primary"
        size="sm"
        icon={block > 0 ? <AlertTriangle size={13} /> : <Clapperboard size={13} />}
        onClick={onRender}
        loading={rendering}
        disabled={loading || block > 0 || shotCount === 0}
      >
        渲染整板
      </Button>
    </footer>
  );
}
```

- [ ] **Step 5: `web/src/pages/Storyboard.tsx`**

```tsx
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Download, FolderOpen, Upload } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import { useStoryboard, useStoryboardPreflight, useStoryboards } from "../lib/queries";
import { storyboardHash } from "../lib/router";
import { framesForDuration } from "../lib/spec";
import type { Spec, Storyboard, StoryboardShot } from "../lib/types";
import { toast } from "../stores/toasts";
import {
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  IconButton,
  Input,
  Spinner,
  usePageMeta,
} from "../components/ui";
import { ShotList } from "../components/storyboard/ShotList";
import { StoryboardBar } from "../components/storyboard/StoryboardBar";
import { Timeline } from "../components/storyboard/Timeline";

const AUTOSAVE_MS = 800;

function defaultSpec(): Spec {
  return { mode: "storyboard" } as unknown as Spec;
}

/**
 * `#/tools/storyboard/<id>` — the storyboard editor.
 *
 * `shots` is the edit buffer: every keystroke updates it locally, an 800 ms
 * debounce persists it, and the normalized copy that comes back is adopted.
 * The server owns normalization (`storyboard_payload`), so this page never
 * re-implements the frame grid or the shot allow-list.
 */
export function StoryboardPage({
  initialId,
  onNavigate,
}: {
  initialId: string;
  onNavigate: (hash: string) => void;
}) {
  usePageMeta("故事板", "多镜头卡片与时间轴，一次 --shots 渲染");
  const queryClient = useQueryClient();
  const boardsQuery = useStoryboards();
  const boardQuery = useStoryboard(initialId || null);

  const [boardId, setBoardId] = useState(initialId);
  const [title, setTitle] = useState("新故事板");
  const [shots, setShots] = useState<StoryboardShot[]>([]);
  const [spec, setSpec] = useState<Spec>(defaultSpec());
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const lastSaved = useRef("");

  // Adopt the server copy once, then never overwrite local edits with a refetch.
  useEffect(() => {
    if (loaded || !boardQuery.data) return;
    const board: Storyboard = boardQuery.data;
    setBoardId(board.id);
    setTitle(board.title);
    setShots(board.shots);
    setSpec(board.spec);
    lastSaved.current = JSON.stringify({ title: board.title, shots: board.shots });
    setLoaded(true);
  }, [boardQuery.data, loaded]);

  const globalFrames = useMemo(() => {
    const frames = Number(spec?.output?.frames ?? 73);
    return Number.isFinite(frames) && frames > 0 ? frames : 73;
  }, [spec]);

  const current = useMemo(() => ({ ...spec, mode: "storyboard", storyboard: { source: "inline", filePath: "", shots } }), [spec, shots]);
  const preflightQuery = useStoryboardPreflight(loaded ? current : null);

  const save = useMutation({
    mutationFn: () => api.saveStoryboard({ id: boardId, title, shots, spec }),
    onMutate: () => setSaving(true),
    onSuccess: (result) => {
      setSaving(false);
      setDirty(false);
      setBoardId(result.storyboard.id);
      lastSaved.current = JSON.stringify({ title: result.storyboard.title, shots: result.storyboard.shots });
      setSpec(result.storyboard.spec);
      void queryClient.invalidateQueries({ queryKey: ["storyboards"] });
      if (!boardId) {
        // First save assigns the id; reflect it in the URL without remounting.
        window.history.replaceState(null, "", storyboardHash(result.storyboard.id));
        setBoardId(result.storyboard.id);
      }
    },
    onError: (error) => {
      setSaving(false);
      toast.error("保存失败", error instanceof ApiError ? error.message : String(error));
    },
  });

  // Debounced autosave. A no-op when nothing changed since the last write.
  useEffect(() => {
    if (!loaded) return;
    const payload = JSON.stringify({ title, shots });
    if (payload === lastSaved.current) return;
    setDirty(true);
    const timer = window.setTimeout(() => save.mutate(), AUTOSAVE_MS);
    return () => window.clearTimeout(timer);
    // `save` is stable enough for this effect; re-running on every render would
    // reset the timer and starve the save.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [title, shots, loaded]);

  const render = async () => {
    if (!boardId) {
      toast.info("先保存故事板", "保存成功后即可渲染");
      return;
    }
    setRendering(true);
    try {
      const result = await api.submitStoryboard(boardId);
      toast.success("已加入队列", `任务 ${result.job.id}`);
      onNavigate(`#/queue/${result.job.id}`);
    } catch (error) {
      toast.error("入队失败", error instanceof ApiError ? error.message : String(error));
    } finally {
      setRendering(false);
    }
  };

  const exportJson = () => {
    const blob = new Blob([JSON.stringify(shots, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${boardId || "storyboard"}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const importJson = async () => {
    const picked = await api.pick({ kind: "file", title: "导入 storyboard.json", filters: [{ label: "故事板 JSON", pattern: "*.json" }] });
    const path = picked.paths[0];
    if (!path) return;
    try {
      const response = await fetch(api.mediaUrl(path));
      const text = await response.text();
      const parsed = JSON.parse(text) as unknown;
      if (!Array.isArray(parsed)) {
        toast.error("导入失败", "只接受镜头数组（storyboard.json）");
        return;
      }
      setShots(
        parsed.map((item) => {
          const shot = (item ?? {}) as Partial<StoryboardShot>;
          const next: StoryboardShot = { prompt: typeof shot.prompt === "string" ? shot.prompt : "" };
          if (typeof shot.frames === "number") next.frames = shot.frames;
          if (typeof shot.seconds === "number") next.seconds = shot.seconds;
          if (typeof shot.seed === "number") next.seed = shot.seed;
          if (typeof shot.prompt_neg === "string") next.prompt_neg = shot.prompt_neg;
          return next;
        }),
      );
      toast.success("已导入镜头", `${Array.isArray(parsed) ? parsed.length : 0} 镜`);
    } catch (error) {
      toast.error("导入失败", error instanceof Error ? error.message : String(error));
    }
  };

  if (initialId && boardQuery.isLoading) {
    return (
      <div className="page">
        <p className="muted row gap-1">
          <Spinner size={14} /> 正在读取故事板…
        </p>
      </div>
    );
  }

  if (initialId && boardQuery.isError) {
    return (
      <div className="page">
        <Card>
          <CardBody>
            <EmptyState
              icon={<FolderOpen size={24} />}
              title="故事板读取失败"
              description={boardQuery.error instanceof ApiError ? boardQuery.error.message : String(boardQuery.error)}
              actions={<Button onClick={() => onNavigate("#/tools")}>返回工具页</Button>}
            />
          </CardBody>
        </Card>
      </div>
    );
  }

  const preflight = preflightQuery.data ?? null;

  return (
    <div className="page storyboard-page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <span className="row gap-2">
              <IconButton label="返回工具页" onClick={() => onNavigate("#/tools")}>
                <ArrowLeft size={15} />
              </IconButton>
              <Input
                className="storyboard-title"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                aria-label="故事板标题"
              />
              <Badge tone="accent">故事板</Badge>
            </span>
            <span className="row gap-1 wrap">
              <Button variant="ghost" size="sm" icon={<Upload size={13} />} onClick={() => void importJson()}>
                导入
              </Button>
              <Button
                variant="ghost"
                size="sm"
                icon={<Download size={13} />}
                onClick={exportJson}
                disabled={shots.length === 0}
              >
                导出 storyboard.json
              </Button>
            </span>
          </div>
          <Timeline shots={shots} globalFrames={globalFrames} />
          <p className="muted small">
            当前引擎（tela 0.5.18）对每个镜头独立生成，<strong>不做首尾帧串接</strong>；未指定时长的镜头使用全局{" "}
            {globalFrames} 帧。导出的 storyboard.json 可直接用于{" "}
            <code className="mono">tela render --shots @storyboard.json</code>。
          </p>
        </CardBody>
      </Card>

      <div className="storyboard-body">
        <Card className="storyboard-main">
          <CardBody>
            <ShotList shots={shots} globalFrames={globalFrames} onChange={setShots} />
          </CardBody>
        </Card>

        <Card className="storyboard-side">
          <CardBody>
            <div className="form-block">
              <div className="form-block-head">
                <h4>全局帧数</h4>
              </div>
              <label className="field">
                <span className="field-label">每个镜头的默认帧数</span>
                <Input
                  type="number"
                  min={1}
                  value={globalFrames}
                  onChange={(event) => {
                    const value = Number(event.target.value);
                    const next = Number.isFinite(value) && value > 0 ? Math.round(value) : 1;
                    setSpec((prev) => ({ ...prev, output: { ...prev.output, frames: next } }));
                  }}
                />
                <span className="field-hint">
                  引擎在 --shots 下不按镜头求和，这里的值只是「没写自己的时长的镜头」的默认帧数；底部总帧数是求和估算。
                </span>
              </label>
            </div>

            <div className="form-block">
              <div className="form-block-head">
                <h4>其他故事板</h4>
              </div>
              <ul className="checklist">
                {(boardsQuery.data ?? []).map((item) => (
                  <li key={item.id} className={item.id === boardId ? "checklist-item is-done" : "checklist-item"}>
                    <button type="button" className="link-btn" onClick={() => onNavigate(storyboardHash(item.id))}>
                      {item.title}
                    </button>
                    <span className="muted small">{item.shotCount} 镜</span>
                  </li>
                ))}
              </ul>
            </div>
          </CardBody>
        </Card>
      </div>

      <StoryboardBar
        preflight={preflight}
        loading={preflightQuery.isLoading}
        saving={saving}
        dirty={dirty}
        shotCount={shots.length}
        onRender={() => void render()}
        rendering={rendering}
        onOpenQueue={() => onNavigate("#/queue")}
      />
    </div>
  );
}
```

- [ ] **Step 6: 样式**

在 `web/src/styles.css` 末尾追加：

```css
/* storyboard editor (M5) */
.storyboard-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.storyboard-title {
  font-size: 16px;
  font-weight: 600;
  min-width: 220px;
}

.storyboard-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 12px;
  align-items: start;
}

.shot-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.shot-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: var(--panel);
}

.shot-head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.shot-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 12px;
  font-weight: 600;
}

.shot-prompt {
  width: 100%;
  resize: vertical;
  font-family: inherit;
  line-height: 1.5;
}

.shot-fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
}

.shot-timeline {
  display: flex;
  align-items: center;
  gap: 2px;
  height: 26px;
  margin: 8px 0;
}

.shot-timeline-seg {
  display: flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 100%;
  border-radius: 4px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 11px;
}

.shot-timeline-total {
  margin-left: 6px;
}

.storyboard-bar {
  position: sticky;
  bottom: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-top: 1px solid var(--border);
  background: var(--bg-elevated, var(--panel));
}

.link-btn {
  background: none;
  border: none;
  padding: 0;
  color: var(--accent);
  cursor: pointer;
  text-align: left;
  font-size: 13px;
}
```

> `var(--border)` / `var(--accent-soft)` / `var(--panel)` 若在 `styles.css` 里叫别的名字，用文件里已有的令牌名替换（`Select-String -Path web\src\styles.css -Pattern '--accent|--border|--panel' | Select-Object -First 10`）。不要引入新的颜色字面量。

- [ ] **Step 7: 类型检查**

```powershell
cd web; pnpm exec tsc --noEmit; $LASTEXITCODE; cd ..
```

预期：`0`。

- [ ] **Step 8: 提交**

```bash
git add web/src/pages/Storyboard.tsx web/src/components/storyboard web/src/styles.css
git commit -m "feat(web): storyboard editor with shot cards, timeline and render bar"
```

---

## Task 13: 版本号、文档与打包验证

**Files:**
- Modify: `app/__init__.py`、`web/package.json`、`build.ps1`、`installer/installer.nsi`
- Modify: `docs/api.md`、`docs/usage.md`、`README.md`、`features.md`、`design.md`、`AGENTS.md`、`docs/history.md`

- [ ] **Step 1: 版本号四处**

```powershell
Select-String -Path app\__init__.py -Pattern '__version__'
Select-String -Path web\package.json -Pattern '"version"'
Select-String -Path build.ps1 -Pattern '\$Version = '
Select-String -Path installer\installer.nsi -Pattern 'APP_VERSION'
```

把 `0.5.0` 全部改成 `0.6.0`（NSIS 的 `APP_VERSION4` 同步为 `0.6.0.0`）。

- [ ] **Step 2: 检查 BOM（`AGENTS.md` §5.5 硬要求）**

```powershell
foreach ($f in @("build.ps1","installer\installer.nsi")) {
  $b = [System.IO.File]::ReadAllBytes($f)[0..2]
  "{0}: {1:X2} {2:X2} {3:X2}" -f $f, $b[0], $b[1], $b[2]
}
```

预期：两个都是 `EF BB BF`。不是的话按 `docs/history.md` §1.4 的方法补回（`installer\` 目录对 pwsh 只读，用 `edit` 在首行前插入 U+FEFF）。

- [ ] **Step 3: `docs/api.md`**

- §1.3 错误码表新增行：`STORYBOARD_NOT_FOUND` (404)、`STORYBOARD_ID_INVALID` / `STORYBOARD_TOO_LARGE` / `STORYBOARD_SPEC_INVALID` / `STORYBOARD_EMPTY` (400)、
  `JOB_STORYBOARD_UNSUPPORTED` (400)、`JOB_STORYBOARD_SHOT_INVALID`（—，引擎侧诊断码）。
- §1.4 返回信封表新增：`{ "storyboards": … }` / `{ "storyboard": … }`、`{ "spec", "shots", "shotFrames", "totalFrames", "totalSeconds", "frameMode", "issues", "summary", "estimate" }`。
- 新增 §5.2 故事板（M5）小节，列出 6 个端点与 `totalFrames` 是求和估算的说明。

- [ ] **Step 4: `docs/usage.md`**

新增「故事板」一节：怎么加镜头、时长来源三选一、`V30` 的两种阻断、渲染整板只生成一条任务、
导出 `storyboard.json` 在应用外可直接用、**当前不做首尾帧串接**。

- [ ] **Step 5: `README.md` / `features.md` / `design.md` / `AGENTS.md`**

- `README.md`：功能列表加「故事板编辑器（`#/tools`）」；路由列表加 `#/tools`、`#/tools/storyboard/<id>`；规则数 29 → 30。
- `features.md`：§6 规则表加第 30 行；§11 的 M3（创作增强）条目里把「故事板可视化编辑」标为**已交付（应用 `0.6.0`）**，RefMod 与局部重绘仍标未开始。
- `design.md`：§7.4.6 工具表里故事板行改为「已交付（`0.6.0`，`#/tools/storyboard`），`prev` 串接未实现（引擎 0.5.18 不支持）」；§12 的 M5 段落同步。
- `AGENTS.md`：§1 状态（版本 `0.6.0`、新增 `app/tools.py`、`pytest` 计数按实测填）；§3 目录地图与路由表加 `#/tools`、`#/tools/storyboard/<id>`、`app/tools.py`、`web/src/pages/Storyboard.tsx`、`web/src/components/storyboard/`；§9 新增两条坑：
  ① `build_args` 的 `--prompt` 与 `--shots` 互斥，故事板必须走 `build_storyboard_args`；
  ② `--shots` 下 dry-run 不求和，总帧数只能用 `validate.storyboard_totals()` 估算并标注。

- [ ] **Step 6: `docs/history.md`**

文首加 `## 0. 0.6.0（2026-12-12）· M5 故事板编辑器`，写明：起因（design.md M5）、真机实测的 6 条事实、改动文件清单、
规则 29 → 30、新增端点与错误码、验证结果（pytest / tsc / build 实测数字）、产物路径。

- [ ] **Step 7: 全量后端测试**

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt
```

预期：全 PASS（682 + 新增）。把通过的计数填进 `docs/history.md` 与 `AGENTS.md` §1。

- [ ] **Step 8: 前端类型检查与构建**

```powershell
cd web; pnpm exec tsc --noEmit; $LASTEXITCODE
cmd /c pnpm build; $LASTEXITCODE
cd ..
```

`tsc` 必须 `0`。`pnpm build` 在沙箱里会 `spawn EPERM`：**跑不通就如实记录，不要声称通过**；需要完整权限环境补跑。

- [ ] **Step 9: 打包（完整权限环境）**

```powershell
# 本机直接 .\build.ps1 会被策略拦截，按 AGENTS.md §5.5 用 scriptblock 跑，并先替换 $Root 行为绝对路径
```

跑 `build.ps1 -SkipWeb` 后检查：
- `dist\TelaDesktop\TelaDesktop.exe` 的 `FileVersion` 是 `0.6.0`；
- `dist\TelaDesktop-Setup-0.6.0.exe` 存在；
- headless `--smoke-test` 的 `/api/bootstrap` 返回 `0.6.0`；
- 免安装版能打开 `#/tools` 与 `#/tools/storyboard`。

- [ ] **Step 10: 提交**

```bash
git add app/__init__.py web/package.json build.ps1 installer/installer.nsi docs README.md features.md design.md AGENTS.md
git commit -m "chore: release 0.6.0 with the M5 storyboard editor"
```

---

## Task 14（可选，不阻塞交付）：真机故事板渲染

**Files:** 无源码改动；证据写入 `docs/history.md`。

- [ ] **Step 1: 用小尺寸跑一次 2 镜 `--shots`**

```powershell
$exe = "F:\Workspace\tela-windows-x86_64-cu134-0.5.18\bin\tela.exe"
$dir = "F:\Workspace\ai_playground\apps\tela-gui\.tmp\sb-live"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
'{ "shots": [ {"prompt":"近景：一只猫在窗台打哈欠，阳光斜射","frames":22}, {"prompt":"同一只猫跳下窗台，镜头跟随","frames":22} ] }' |
  Set-Content -Path "$dir\storyboard.json" -Encoding utf8
$env:TELA_MODELS = "F:\Workspace\tela-models"
& $exe render --checkpoint "F:\Workspace\tela-models\diffusion_models\minimax_h3_hybrid_fl2va_ref2va_b25-49-int4.safetensors" `
  --shots "@$dir\storyboard.json" --size 320x320 --steps 4 --preview off -o "$dir\out.mp4"
```

预期：`exit 0`，`$dir\out.mp4` 存在。若因显存不足失败，记录真实报错，**这不算实现失败**——
引擎层问题记进 `docs/history.md`，不要改测试去迁就。

- [ ] **Step 2: 把结果（成功/失败、耗时、产物路径、实际声道与时长）写进 `docs/history.md`。**

---

## 计划自检

**规格覆盖**

| 设计文档章节 | 对应任务 |
| --- | --- |
| 真机事实：`--prompt`/`--shots` 互斥 | Task 1 |
| 镜头白名单（丢弃 `prev`） | Task 2 |
| `SPEC_VERSION=1`、镜头归一化、100 镜上限 | Task 3 |
| `V30_STORYBOARD_SHOTS` + `V30_STORYBOARD_UNSUPPORTED` | Task 4 |
| `StoryboardStore`（原子写 / 2 MB / 损坏容忍 / id 校验） | Task 5 |
| 故事板任务不写 `prompt.txt` | Task 6 |
| Runner 分流 argv、`--preview` 只给 render | Task 7 |
| 6 个端点 + 求和估算 + 错误码 | Task 8 |
| `JOB_STORYBOARD_SHOT_INVALID` 诊断 | Task 9 |
| 路由 `#/tools`、`#/tools/storyboard/<id>`、`#/soon/tools` 重定向、`Ctrl+7`、`rememberableHash` | Task 10 |
| 工具页（可用 / 下一阶段 / 后续 三张卡 + 最近故事板） | Task 11 |
| 编辑器（镜头卡片、列表、时间轴、底部条、导入导出、防抖保存、渲染） | Task 12 |
| 全局帧数说明（不声称精确） | Task 12 Step 5 + Step 1 的 `field-hint` |
| 版本四处 + 文档 + 打包 | Task 13 |
| 真机验证（可选） | Task 14 |

**明确不做**（与设计文档 §11 一致）：`prev` 串接、RefMod 向导、局部重绘、拖拽排序、每镜独立采样参数、
`--shots` 下的 dry-run 进度预览。

**已知风险**

1. Task 7 第 4 步里 `body` 变量会被使用两次——替换时务必删掉重复的 `argv = [...]` 赋值，否则 `tsc` 不报但 Python 会 NameError 之前的值被覆盖；跑 `tests/test_runner.py` 全量即可发现。
2. Task 9 的插入位置取决于 `diagnose.py` 是表驱动还是 if 链——按文件实际结构插入，并保持既有 9 类映射测试全绿。
3. Task 12 的 `eslint-disable` 注释只是习惯性防御；项目没有 ESLint，删除也可以。
4. `styles.css` 的令牌名以文件实际内容为准，不要新增颜色字面量。
