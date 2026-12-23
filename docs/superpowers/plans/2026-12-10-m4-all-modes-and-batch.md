# M4 · 全模式与批量 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 补齐 design.md §12 M4 的缺口——批量矩阵、命名模板、失败策略、队列导入导出、配方库与示例，并给各模式补上专用引导，版本升到 `0.4.0`。

**Architecture:** 新增 `app/substitute.py`（模板占位符替换，纯函数）、`app/batchplan.py`（矩阵展开 → 候选 Spec 列表，每行仍过 `prepare_spec` + `validate_spec`）、`app/queueio.py`（队列导出/导入的纯数据转换）、`app/presets.py`（配方库 + 只读内置示例）。`server.py` 加 6 个端点，`runner.py` 加逐 job 失败策略。前端把现有的 seed 单维批量弹窗换成 `BatchModal`（矩阵 / 命名 / 失败策略三标签），新增工作台 `PresetMenu` 与 `#/presets` 页。

**Tech Stack:** Python 3.14 + FastAPI + pytest；React 18 + TypeScript strict + TanStack Query + Zustand。无新增依赖。

---

## 判定基线（2026-12-10 代码核对）

| 条目 | 计划前状态 | 本计划后 |
|---|---|---|
| 显存/耗时预估 | ✅ 已交付（M2-D） | 不动 |
| 14 模式的 argv | ✅ 已交付 | 不动 |
| 14 模式的 Spec 字段 | ✅ 已交付 | 不动 |
| 各模式的专用引导 / 示例 | ❌ | Task 10 |
| 批量矩阵（多维组合） | ❌ 只有 seed 单维 | Task 4 |
| 命名模板 | ❌ 硬编码 `{mode}_{seed}` | Task 2 / Task 4 |
| 失败策略 | ❌ 隐式"失败继续" | Task 3 |
| 队列导入导出 | ❌ | Task 5 |
| 配方库 | ❌ | Task 6 |
| 示例工程 | ❌ | Task 6 / Task 10 |

**不在本计划范围**：serve / quantize（design.md 的 M6）；局部重绘画布、故事板编辑器、RefMod 三步向导（M5）。

---

## 文件结构

| 文件 | 动作 | 职责 |
|---|---|---|
| `app/substitute.py` | 新建 | `substitute()` 占位符替换、`safe_output_name()` 文件名安全校验、`DEFAULT_NAME_TEMPLATE` |
| `app/batchplan.py` | 新建 | `expand_matrix()` 笛卡尔展开 + 上限；`batch_title()` |
| `app/queueio.py` | 新建 | `export_jobs()` / `plan_import()` 纯数据转换 |
| `app/presets.py` | 新建 | `PresetStore` CRUD + `BUILTIN_EXAMPLES` 只读示例 |
| `app/runner.py` | 修改 | `submit(..., failure_policy=)`、`_worker` 失败时 `stop` 停批 |
| `app/server.py` | 修改 | `BatchPayload` 扩字段；`/api/queue/*`、`/api/presets*` |
| `app/command.py` | 修改 | `default_output_path` 走模板 |
| `app/spec.py` | 修改 | `output.nameTemplate` 默认值与归一化 |
| `app/validate.py` | 修改 | 新增规则 29 `V29_OUTPUT_NAME_INVALID` |
| `web/src/lib/types.ts` / `api.ts` / `queries.ts` / `spec.ts` | 修改 | 类型、客户端、`usePresets`、模板常量 |
| `web/src/components/workbench/BatchModal.tsx` | 新建 | 三标签批量弹窗 |
| `web/src/components/workbench/PresetMenu.tsx` | 新建 | 工作台「配方」入口 |
| `web/src/pages/Presets.tsx` | 新建 | `#/presets` 管理页 |
| `web/src/pages/Generate.tsx` | 修改 | 接入 `BatchModal` / `PresetMenu` / 模式示例 |
| `web/src/components/workbench/AssetSlots.tsx` | 修改 | 按模式的空素材引导 |
| `web/src/lib/router.ts`、`Sidebar.tsx`、`App.tsx` | 修改 | `#/presets` 路由 |
| `docs/api.md`、`design.md`、`features.md`、`README.md`、`docs/usage.md`、`AGENTS.md` | 修改 | M4 口径对齐 |

---

### Task 1: 模板替换核心（`app/substitute.py`）

**Files:**
- Create: `app/substitute.py`
- Test: `tests/test_substitute.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_substitute.py
import pytest

from app.substitute import DEFAULT_NAME_TEMPLATE, safe_output_name, substitute


def test_default_template_renders_mode_and_seed() -> None:
    assert substitute(DEFAULT_NAME_TEMPLATE, {"mode": "i2v", "seed": 42}) == "i2v_42"


def test_unknown_placeholder_is_left_untouched() -> None:
    # Silently blanking an unknown key produces "t2v_.mp4" files nobody asked for.
    assert substitute("{mode}_{lora}", {"mode": "t2v"}) == "t2v_{lora}"


def test_repeated_placeholder_is_replaced_everywhere() -> None:
    assert substitute("{seed}-{seed}", {"seed": 7}) == "7-7"


def test_values_are_stringified() -> None:
    assert substitute("{seed}", {"seed": -1}) == "-1"
    assert substitute("{steps}", {"steps": 25}) == "25"


def test_empty_template_falls_back_to_default() -> None:
    assert substitute("", {"mode": "i2v", "seed": 1}, default=DEFAULT_NAME_TEMPLATE) == "i2v_1"


def test_non_scalar_values_are_left_as_tokens() -> None:
    assert substitute("{loras}", {"loras": ["a"]}) == "{loras}"


@pytest.mark.parametrize("bad", ["../x", "a/b", "a\\b", "con", "x:y", "..", ""])
def test_unsafe_names_are_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        safe_output_name(bad)


def test_safe_output_name_appends_suffix() -> None:
    assert safe_output_name("shot_42") == "shot_42.mp4"
    assert safe_output_name("shot_42.png") == "shot_42.png"
    assert safe_output_name("still", ".png") == "still.png"
```

- [ ] **Step 2: 运行，确认失败**

Run: `python -m pytest tests/test_substitute.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.substitute'`

- [ ] **Step 3: 实现**

```python
# app/substitute.py
"""Placeholder substitution for output file names.

Deliberately dumb: ``{name}`` tokens are replaced from a flat dict of scalars,
unknown tokens are left verbatim, and nothing is ever evaluated. The same module
backs ``app.command.default_output_path`` so the workbench preview and the runner
always agree on the final file name.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

#: Used when ``output.nameTemplate`` is empty. Must stay in sync with
#: ``DEFAULT_NAME_TEMPLATE`` in ``web/src/lib/spec.ts``.
DEFAULT_NAME_TEMPLATE = "{mode}_{seed}"

_TOKEN_RE = re.compile(r"\{([a-z_][a-z0-9_]*)\}")

# Windows reserves these device names regardless of extension.
_RESERVED = {
    "con", "prn", "aux", "nul",
    "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
    "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
}

_INVALID_CHARS = set('<>:"/\\|?*')


def substitute(template: str, values: Mapping[str, Any], *, default: str = "") -> str:
    """Replace ``{token}`` occurrences; unknown or non-scalar values stay as-is."""
    text = str(template or "").strip() or default
    if not text:
        return ""

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            return match.group(0)
        value = values[key]
        if value is None or isinstance(value, (dict, list, tuple)):
            return match.group(0)
        return str(value)

    return _TOKEN_RE.sub(_replace, text)


def safe_output_name(name: str, suffix: str = ".mp4") -> str:
    """Validate a rendered file name and append ``suffix`` when it lacks one.

    Raises ``ValueError`` for anything that could escape the output directory or
    hit a reserved Windows device name; ``default_output_path`` turns that into a
    ``None`` path and rule 29 names the offending template.
    """
    text = str(name or "").strip()
    if not text:
        raise ValueError("文件名模板渲染为空")
    if any(char in _INVALID_CHARS for char in text):
        raise ValueError(f"文件名含非法字符：{text}")
    if any(ord(char) < 32 for char in text):
        raise ValueError("文件名含控制字符")
    if ".." in text:
        raise ValueError("文件名不允许包含 ..")
    if Path(text).stem.lower() in _RESERVED:
        raise ValueError(f"文件名与 Windows 保留设备名冲突：{text}")
    if not Path(text).suffix:
        text += suffix
    return text
```

- [ ] **Step 4: 运行，确认通过**

Run: `python -m pytest tests/test_substitute.py -q`
Expected: `15 passed`（7 条普通 + 8 个参数化用例）

- [ ] **Step 5: 提交**

```bash
git add app/substitute.py tests/test_substitute.py
git commit -m "Add output name template substitution with Windows-safe file names"
```

---

### Task 2: 命名模板接进命令构建与 Spec 校验（规则 29）

**Files:**
- Modify: `app/command.py:122-134`（`default_output_path`）
- Modify: `app/spec.py:465-475`（`_base_spec` 的 `output`）、`app/spec.py:812-819`（`prepare_spec` 的 output 收尾）
- Modify: `app/validate.py:102-130`（`validate_spec` 注册）、文件末尾（新规则）
- Modify: `web/src/lib/types.ts`、`web/src/lib/spec.ts`
- Test: `tests/test_command.py`、`tests/test_validate.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_command.py` 末尾追加：

```python
def test_default_output_path_uses_name_template(tmp_path) -> None:
    from app.command import default_output_path

    spec = {
        "mode": "i2v",
        "output": {
            "dir": str(tmp_path),
            "seed": 42,
            "frames": 73,
            "nameTemplate": "{mode}_{seed}_s{steps}",
        },
        "sampling": {"steps": 25},
    }
    assert default_output_path(spec) == str(tmp_path / "i2v_42_s25.mp4")


def test_default_output_path_explicit_name_wins_over_template(tmp_path) -> None:
    from app.command import default_output_path

    spec = {
        "mode": "i2v",
        "output": {"dir": str(tmp_path), "seed": 1, "name": "custom", "nameTemplate": "{seed}"},
    }
    assert default_output_path(spec) == str(tmp_path / "custom.mp4")


def test_default_output_path_returns_none_for_unsafe_template(tmp_path) -> None:
    from app.command import default_output_path

    spec = {"mode": "i2v", "output": {"dir": str(tmp_path), "nameTemplate": "../escape"}}
    assert default_output_path(spec) is None
```

在 `tests/test_validate.py` 末尾追加（沿用该文件已有的 spec/context 构造 helper；若 helper 名字不同，用文件里现成的那个）：

```python
def test_invalid_name_template_blocks(make_context) -> None:
    spec, context = make_context()
    spec["output"]["nameTemplate"] = "../escape"
    issues = validate_spec(spec, context)
    found = [issue for issue in issues if issue["code"] == "V29_OUTPUT_NAME_INVALID"]
    assert found, [issue["code"] for issue in issues]
    assert found[0]["level"] == "block"
    assert found[0]["field"] == "output.nameTemplate"


def test_safe_name_template_is_accepted(make_context) -> None:
    spec, context = make_context()
    spec["output"]["nameTemplate"] = "{mode}_{seed}_s{steps}"
    issues = validate_spec(spec, context)
    assert not [issue for issue in issues if issue["code"] == "V29_OUTPUT_NAME_INVALID"]
```

- [ ] **Step 2: 运行，确认失败**

Run: `python -m pytest tests/test_command.py tests/test_validate.py -q -k "name_template or invalid_template"`
Expected: 4 failed（模板未生效、`V29_OUTPUT_NAME_INVALID` 不存在）

- [ ] **Step 3: 实现**

替换 `app/command.py` 的 `default_output_path`：

```python
def default_output_path(spec: dict[str, Any]) -> str | None:
    from .substitute import DEFAULT_NAME_TEMPLATE, safe_output_name, substitute

    out = spec.get("output") or {}
    directory = str(out.get("dir") or "").strip()
    if not directory:
        return None
    suffix = ".png" if int(out.get("frames") or 1) == 1 else ".mp4"
    explicit = str(out.get("name") or "").strip()
    if explicit:
        try:
            return str(Path(directory) / safe_output_name(explicit, suffix))
        except ValueError:
            return None
    sampling = spec.get("sampling") or {}
    values = {
        "mode": str(spec.get("mode") or "render"),
        "seed": out.get("seed", -1),
        "steps": sampling.get("steps", ""),
        "frames": out.get("frames", ""),
        "size": out.get("size", ""),
        "sampler": sampling.get("sampler", ""),
    }
    rendered = substitute(str(out.get("nameTemplate") or ""), values, default=DEFAULT_NAME_TEMPLATE)
    try:
        return str(Path(directory) / safe_output_name(rendered, suffix))
    except ValueError:
        return None
```

`app/spec.py` `_base_spec()` 的 `output` 加一行（放在 `"name": ""` 之后）：

```python
            "nameTemplate": "",
```

`app/spec.py` `prepare_spec` 的 output 收尾（当前 `:812-813`）改成：

```python
    out["dir"] = _as_str(out.get("dir"), _as_str(default_out.get("dir"), ""))
    out["name"] = _as_str(out.get("name"), _as_str(default_out.get("name"), ""))
    out["nameTemplate"] = _as_str(out.get("nameTemplate"), "")[:120]
```

新增规则 29。注意 `_add` 的真实签名是 `_add(issues, code, rule, level, message, *, field="", hint="", fix=None)`，并且**新规则必须加进 `validate_spec` 的调用列表**（该文件没有 `RULES` 表）：

```python
def _rule_output_name(spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]) -> None:
    from .command import default_output_path

    out = spec.get("output") or {}
    template = str(out.get("nameTemplate") or "").strip()
    explicit = str(out.get("name") or "").strip()
    if not template and not explicit:
        return
    if not str(out.get("dir") or "").strip():
        return
    if default_output_path(spec) is not None:
        return
    source = explicit or template
    _add(
        issues,
        "V29_OUTPUT_NAME_INVALID",
        29,
        "block",
        f"文件名模板渲染结果不可用：{source}",
        field="output.nameTemplate",
        hint="模板可用 {mode} / {seed} / {steps} / {frames} / {size} / {sampler}；不能含路径分隔符、.. 或 Windows 保留设备名。",
    )
```

在 `validate_spec` 里 `_rule_output_dir(...)` 之后加：

```python
    _rule_output_name(spec, ctx, issues)
```

`web/src/lib/types.ts`：`SpecOutput` 加 `nameTemplate?: string;`、`axes?: Record<string, string | number>;`
`web/src/lib/spec.ts` 顶部加：

```ts
/** Must match DEFAULT_NAME_TEMPLATE in app/substitute.py. */
export const DEFAULT_NAME_TEMPLATE = "{mode}_{seed}";

/** Available <Field> values for the output name template (labels are UI only). */
export const NAME_TEMPLATE_FIELDS = ["mode", "seed", "steps", "frames", "size", "sampler"] as const;
```

- [ ] **Step 4: 运行，确认通过**

Run: `python -m pytest tests/test_command.py tests/test_validate.py -q`
Expected: 全部 passed

- [ ] **Step 5: 提交**

```bash
git add app/command.py app/spec.py app/validate.py web/src/lib tests/test_command.py tests/test_validate.py
git commit -m "Render output names from a template and block unsafe results with rule 29"
```

---

### Task 3: 失败策略（`app/runner.py`）

**Files:**
- Modify: `app/runner.py:149-165`（`__init__`）、`:205-237`（`submit`）、`:399-408`（`_worker` 的 `finally`）
- Test: `tests/test_runner.py`

- [ ] **Step 1: 写失败测试**

沿用 `tests/test_runner.py` 已有的 runner fixture 与假引擎 helper（该文件已有成功/失败两类用例，`fail=True` 指假 `tela.exe` 以非 0 退出）：

```python
def test_stop_policy_cancels_remaining_jobs(runner_env) -> None:
    runner, spec, make_spec = runner_env
    failing = make_spec(fail=True)
    first = runner.submit(failing, title="a", failure_policy="stop")
    second = runner.submit(failing, title="b", failure_policy="stop")
    third = runner.submit(failing, title="c", failure_policy="stop")

    _wait_status(runner, {first["id"], second["id"], third["id"]})

    assert runner.store.get(first["id"])["status"] == "failed"
    assert runner.store.get(second["id"])["status"] == "cancelled"
    assert runner.store.get(third["id"])["status"] == "cancelled"


def test_stop_policy_leaves_manual_jobs_alone(runner_env) -> None:
    runner, spec, make_spec = runner_env
    failing = make_spec(fail=True)
    batch_job = runner.submit(failing, failure_policy="stop")
    manual = runner.submit(make_spec(), title="manual")

    _wait_status(runner, {batch_job["id"], manual["id"]})

    assert runner.store.get(batch_job["id"])["status"] == "failed"
    assert runner.store.get(manual["id"])["status"] == "succeeded"


def test_continue_policy_keeps_running_after_failure(runner_env) -> None:
    runner, spec, make_spec = runner_env
    failing = runner.submit(make_spec(fail=True), failure_policy="continue")
    after = runner.submit(make_spec(), failure_policy="continue")

    _wait_status(runner, {failing["id"], after["id"]})

    assert runner.store.get(failing["id"])["status"] == "failed"
    assert runner.store.get(after["id"])["status"] == "succeeded"


def test_submit_rejects_unknown_failure_policy(runner_env) -> None:
    runner, spec, make_spec = runner_env
    with pytest.raises(JobError) as excinfo:
        runner.submit(make_spec(), failure_policy="explode")
    assert excinfo.value.code == "JOB_POLICY_INVALID"


def _wait_status(runner, job_ids: set[str], timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if all(runner.store.get(job_id)["status"] in {"succeeded", "failed", "cancelled"} for job_id in job_ids):
            return
        time.sleep(0.1)
    raise AssertionError([(job_id, runner.store.get(job_id)["status"]) for job_id in job_ids])
```

> fixture 的具体名字以文件里现成的为准；若没有叫 `runner_env` 的 fixture，用文件里已有的 runner 构造方式，**不要**新增第二套基建。

- [ ] **Step 2: 运行，确认失败**

Run: `python -m pytest tests/test_runner.py -q -k "policy"`
Expected: FAIL — `TypeError: submit() got an unexpected keyword argument 'failure_policy'`

- [ ] **Step 3: 实现**

`__init__` 里紧跟 `self._queue = queue.Queue()` 加：

```python
        # Per-job failure policy ("continue" | "stop"). ``stop`` is opt-in from the
        # batch dialog; per-job (not per-batch) so one batch's failure can never
        # cancel a render the user started by hand.
        self._policies: dict[str, str] = {}
```

`submit` 改成：

```python
    FAILURE_POLICIES = frozenset({"continue", "stop"})

    def submit(
        self,
        spec: dict[str, Any],
        *,
        title: str = "",
        extra_args: list[str] | None = None,
        failure_policy: str = "continue",
    ) -> dict[str, Any]:
        if failure_policy not in self.FAILURE_POLICIES:
            raise JobError(f"未知的失败策略：{failure_policy}", "JOB_POLICY_INVALID")
        prepared, _notices = prepare_spec(spec)
        self._assert_runnable(prepared)

        output_path = default_output_path(prepared)
        ...  # 以下保持原样，直到 update_plan
        job = self.store.update_plan(job_id, argv=argv, display=format_command_line(argv))
        self._policies[job_id] = failure_policy
        self.bus.publish(
            "job.created",
            {"jobId": job_id, "status": "queued", "mode": job["mode"], "createdAt": job["createdAt"]},
        )
        self.start()
        self._queue.put(job_id)
        return job
```

新增方法（放在 `submit` 之后）：

```python
    def _fail_batch(self) -> None:
        """Cancel every still-queued job that is also under the ``stop`` policy."""
        for item in self.store.list("queued", 500):
            if self._policies.get(item["id"], "continue") != "stop":
                continue
            try:
                cancelled = self.store.cancel(item["id"])
            except JobError:
                continue
            self.bus.publish("job.cancelled", {"jobId": item["id"], "durationS": cancelled.get("durationS")})
```

`_worker` 的 `finally` 块改为（原 399-408 行）：

```python
            finally:
                self._taskbar_finish()
                self._current = None
                self._process = None
                if self._sleep_guard is not None:
                    self._sleep_guard.release()
                    self._sleep_guard = None
                if self._job_object is not None:
                    self._job_object.close()
                    self._job_object = None
                policy = self._policies.pop(job_id, "continue")
                try:
                    status = self.store.get(job_id)["status"]
                except JobError:
                    status = ""
                if status == "failed" and policy == "stop":
                    self._fail_batch()
```

- [ ] **Step 4: 运行，确认通过**

Run: `python -m pytest tests/test_runner.py -q`
Expected: 全部 passed（含新增 4 条）

- [ ] **Step 5: 提交**

```bash
git add app/runner.py tests/test_runner.py
git commit -m "Add per-job failure policy so a batch can stop on the first error"
```

---

### Task 4: 批量矩阵（`app/batchplan.py` + `/api/jobs/batch`）

**Files:**
- Create: `app/batchplan.py`
- Modify: `app/server.py:152-157`（`BatchPayload`）、`:1366-1393`（`jobs_batch`）
- Test: `tests/test_batchplan.py`、`tests/test_api_jobs.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_batchplan.py
import pytest

from app.batchplan import MAX_BATCH_JOBS, batch_title, expand_matrix


def _spec() -> dict:
    return {
        "mode": "t2v",
        "output": {"seed": 10, "frames": 73, "size": "0.32mp"},
        "sampling": {"steps": 25, "sampler": "euler", "cfg": 1.0, "shift": "6/3"},
    }


def test_empty_axes_are_the_single_seed_sweep() -> None:
    rows = expand_matrix(_spec(), seed_count=3, seed_step=5)
    assert [row["output"]["seed"] for row in rows] == [10, 15, 20]


def test_matrix_crosses_seeds_and_steps() -> None:
    rows = expand_matrix(_spec(), seed_count=2, seed_step=1, steps=[10, 25, 40])
    assert len(rows) == 6
    assert [(r["output"]["seed"], r["sampling"]["steps"]) for r in rows] == [
        (10, 10), (10, 25), (10, 40), (11, 10), (11, 25), (11, 40),
    ]


def test_sampler_and_size_axes_apply() -> None:
    rows = expand_matrix(_spec(), seed_count=1, seed_step=1, samplers=["euler", "lcm"], sizes=["0.32mp", "0.92mp"])
    assert len(rows) == 4
    assert {row["sampling"]["sampler"] for row in rows} == {"euler", "lcm"}
    assert {row["output"]["size"] for row in rows} == {"0.32mp", "0.92mp"}


def test_rows_are_independent_copies() -> None:
    rows = expand_matrix(_spec(), seed_count=2, seed_step=1, steps=[10, 40])
    rows[0]["sampling"]["steps"] = 99
    rows[0]["output"]["size"] = "x"
    assert rows[1]["sampling"]["steps"] == 10
    assert rows[1]["output"]["size"] == "0.32mp"


def test_each_row_records_its_axes() -> None:
    rows = expand_matrix(_spec(), seed_count=1, seed_step=1, steps=[25], cfgs=[2.5])
    assert rows[0]["output"]["axes"] == {"seed": 10, "steps": 25, "cfg": 2.5}


def test_cfg_is_clamped() -> None:
    rows = expand_matrix(_spec(), seed_count=1, seed_step=1, cfgs=[-5, 999])
    assert [row["sampling"]["cfg"] for row in rows] == [0.0, 20.0]


def test_matrix_cap_is_enforced() -> None:
    with pytest.raises(ValueError) as excinfo:
        expand_matrix(
            _spec(),
            seed_count=50,
            seed_step=1,
            steps=[1, 2, 3, 4],
            samplers=["euler", "lcm"],
            sizes=["a", "b", "c", "d"],
        )
    assert str(MAX_BATCH_JOBS) in str(excinfo.value)


def test_negative_seed_starts_from_zero() -> None:
    spec = _spec()
    spec["output"]["seed"] = -1
    rows = expand_matrix(spec, seed_count=2, seed_step=1)
    assert [row["output"]["seed"] for row in rows] == [0, 1]


def test_batch_title_lists_non_seed_axes() -> None:
    assert batch_title("批量", 0, {"seed": 10, "steps": 25}) == "批量 · #1 · steps=25"
    assert batch_title("批量", 2, {"seed": 12}) == "批量 · #3"
```

在 `tests/test_api_jobs.py` 末尾追加：

```python
def test_batch_matrix_enqueues_cross_product(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    spec["output"]["seed"] = 10
    response = client.post(
        "/api/jobs/batch",
        json={"spec": spec, "count": 2, "seedStep": 1, "steps": [10, 25], "failurePolicy": "stop"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 4
    assert body["policy"] == "stop"
    assert [(job["spec"]["output"]["seed"], job["spec"]["sampling"]["steps"]) for job in body["jobs"]] == [
        (10, 10), (10, 25), (11, 10), (11, 25),
    ]


def test_batch_matrix_rejects_oversized_plan(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    response = client.post(
        "/api/jobs/batch",
        json={
            "spec": spec,
            "count": 50,
            "steps": [1, 2, 3, 4],
            "samplers": ["euler", "lcm"],
            "sizes": ["0.32mp", "0.92mp"],
        },
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "JOB_BATCH_TOO_LARGE"


def test_batch_rejects_unknown_failure_policy(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    response = client.post("/api/jobs/batch", json={"spec": spec, "count": 1, "failurePolicy": "nope"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "JOB_POLICY_INVALID"
```

- [ ] **Step 2: 运行，确认失败**

Run: `python -m pytest tests/test_batchplan.py tests/test_api_jobs.py -q`
Expected: FAIL — `ModuleNotFoundError: app.batchplan`；`test_batch_matrix_enqueues_cross_product` 得到 2 而不是 4

- [ ] **Step 3: 实现 `app/batchplan.py`**

```python
# app/batchplan.py
"""Expand a batch request into concrete specs.

A batch is the cartesian product of the request's axes; an absent axis is a single
value, so the M2-D seed sweep falls out as the degenerate case. Expansion is pure
— every row still goes through ``prepare_spec``/``validate_spec`` inside
``JobRunner.submit``, so grid snapping happens per row and not here.
"""

from __future__ import annotations

import copy
from typing import Any, Iterable

#: Hard ceiling on jobs per request. 50 was the seed-sweep cap; a matrix makes it
#: far easier to ask for thousands, so the cap stays.
MAX_BATCH_JOBS = 50

STEPS_RANGE = (1, 100)
CFG_RANGE = (0.0, 20.0)


def _clean(values: Iterable[Any] | None) -> list[Any]:
    return [value for value in (values or []) if value is not None and value != ""]


def _clone(spec: dict[str, Any]) -> dict[str, Any]:
    # Deep copy: rows are mutated independently, and a shallow copy would leak the
    # output/sampling axes across the whole batch.
    clone = copy.deepcopy(spec)
    clone.setdefault("output", {})
    clone.setdefault("sampling", {})
    return clone


def expand_matrix(
    spec: dict[str, Any],
    *,
    seed_count: int = 1,
    seed_step: int = 1,
    steps: Iterable[int] | None = None,
    samplers: Iterable[str] | None = None,
    sizes: Iterable[str] | None = None,
    cfgs: Iterable[float] | None = None,
) -> list[dict[str, Any]]:
    """Return one spec per matrix cell, in seed-major order."""
    count = max(1, min(int(seed_count or 1), MAX_BATCH_JOBS))
    step = int(seed_step or 1) or 1

    base_seed = (spec.get("output") or {}).get("seed", -1)
    base_seed = 0 if base_seed is None or int(base_seed) < 0 else int(base_seed)

    step_axis: list[int | None] = [int(value) for value in _clean(steps)] or [None]
    sampler_axis: list[str | None] = [str(value) for value in _clean(samplers)] or [None]
    size_axis: list[str | None] = [str(value) for value in _clean(sizes)] or [None]
    cfg_axis: list[float | None] = [float(value) for value in _clean(cfgs)] or [None]

    total = count * len(step_axis) * len(sampler_axis) * len(size_axis) * len(cfg_axis)
    if total > MAX_BATCH_JOBS:
        raise ValueError(f"批量组合超过上限 {MAX_BATCH_JOBS} 个任务（当前 {total} 个）")

    rows: list[dict[str, Any]] = []
    for index in range(count):
        seed = base_seed + index * step
        for step_value in step_axis:
            for sampler in sampler_axis:
                for size in size_axis:
                    for cfg in cfg_axis:
                        row = _clone(spec)
                        axes: dict[str, Any] = {"seed": seed}
                        row["output"]["seed"] = seed
                        if step_value is not None:
                            axes["steps"] = max(STEPS_RANGE[0], min(STEPS_RANGE[1], int(step_value)))
                            row["sampling"]["steps"] = axes["steps"]
                        if sampler is not None:
                            axes["sampler"] = sampler
                            row["sampling"]["sampler"] = sampler
                        if size is not None:
                            axes["size"] = size
                            row["output"]["size"] = size
                        if cfg is not None:
                            axes["cfg"] = max(CFG_RANGE[0], min(CFG_RANGE[1], float(cfg)))
                            row["sampling"]["cfg"] = axes["cfg"]
                        row["output"]["axes"] = axes
                        rows.append(row)
    return rows


def batch_title(base: str, index: int, axes: dict[str, Any]) -> str:
    """Human title for one matrix cell, e.g. ``批量 · #3 · steps=25``."""
    parts = [str(base or "批量"), f"#{index + 1}"]
    extras = [f"{key}={value}" for key, value in axes.items() if key != "seed"]
    if extras:
        parts.append(" · ".join(extras))
    return " · ".join(parts)
```

- [ ] **Step 4: 改 `server.py`**

`BatchPayload` 换成：

```python
class BatchPayload(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    title: str = ""
    count: int = 1
    seed: int | None = None
    seedStep: int = 1
    steps: list[int] | None = None
    samplers: list[str] | None = None
    sizes: list[str] | None = None
    cfgs: list[float] | None = None
    failurePolicy: str = "continue"
    nameTemplate: str = ""
```

`jobs_batch` 换成：

```python
    @app.post("/api/jobs/batch")
    async def jobs_batch(payload: BatchPayload) -> dict[str, Any]:
        """Enqueue a seed sweep, or the cartesian product of the request's axes."""
        if not payload.spec:
            raise HTTPException(status_code=400, detail="缺少 spec")
        if payload.failurePolicy not in JobRunner.FAILURE_POLICIES:
            raise JobError(f"未知的失败策略：{payload.failurePolicy}", "JOB_POLICY_INVALID")
        spec = dict(payload.spec)
        out = dict(spec.get("output") or {})
        if payload.seed is not None:
            out["seed"] = int(payload.seed)
        if payload.nameTemplate.strip():
            out["nameTemplate"] = payload.nameTemplate.strip()
        spec["output"] = out
        try:
            rows = await run_in_threadpool(
                lambda: expand_matrix(
                    spec,
                    seed_count=payload.count,
                    seed_step=payload.seedStep,
                    steps=payload.steps,
                    samplers=payload.samplers,
                    sizes=payload.sizes,
                    cfgs=payload.cfgs,
                )
            )
        except ValueError as exc:
            raise JobError(str(exc), "JOB_BATCH_TOO_LARGE") from exc
        base_title = payload.title or "批量"
        jobs: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            axes = row["output"].get("axes") or {}
            name = batch_title(base_title, index, axes) if len(rows) > 1 else base_title
            jobs.append(
                await run_in_threadpool(
                    lambda spec=row, name=name: ctx.runner.submit(
                        spec, title=name, extra_args=None, failure_policy=payload.failurePolicy
                    )
                )
            )
        return {"jobs": jobs, "count": len(jobs), "policy": payload.failurePolicy}
```

顶部 import 加：

```python
from .batchplan import batch_title, expand_matrix
```

- [ ] **Step 5: 运行，确认通过**

Run: `python -m pytest tests/test_batchplan.py tests/test_api_jobs.py -q`
Expected: 全部 passed

- [ ] **Step 6: 提交**

```bash
git add app/batchplan.py app/server.py tests/test_batchplan.py tests/test_api_jobs.py
git commit -m "Expand batch requests along seed/steps/sampler/size/cfg axes"
```

---

### Task 5: 队列导入导出（`app/queueio.py` + 两个端点）

**Files:**
- Create: `app/queueio.py`
- Modify: `app/server.py`（`jobs_batch` 之后加端点）
- Test: `tests/test_queueio.py`、`tests/test_api_jobs.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_queueio.py
import pytest

from app.queueio import MAX_IMPORT_JOBS, QUEUE_SCHEMA, export_jobs, plan_import


def test_export_keeps_only_portable_fields() -> None:
    jobs = [
        {
            "id": "2026-12-10-120000-abcd1234",
            "status": "succeeded",
            "mode": "t2v",
            "title": "shot",
            "spec": {"mode": "t2v", "output": {"seed": 1}},
            "argv": ["tela.exe", "render"],
            "artifacts": [{"path": "C:/out/a.mp4"}],
            "progress": {"phase": "saving"},
        }
    ]
    payload = export_jobs(jobs)
    assert payload["schema"] == QUEUE_SCHEMA
    assert len(payload["jobs"]) == 1
    assert set(payload["jobs"][0]) == {"title", "mode", "spec"}


def test_export_skips_entries_without_spec() -> None:
    payload = export_jobs([{"title": "a"}, {"title": "b", "spec": {"mode": "t2v"}}])
    assert [entry["title"] for entry in payload["jobs"]] == ["b"]


def test_export_rejects_empty_queue() -> None:
    with pytest.raises(ValueError):
        export_jobs([])


def test_export_rejects_queue_without_any_spec() -> None:
    with pytest.raises(ValueError):
        export_jobs([{"title": "a"}])


def test_plan_import_accepts_a_round_trip() -> None:
    payload = export_jobs([{"title": "a", "mode": "t2v", "spec": {"mode": "t2v"}}])
    assert plan_import(payload) == [{"title": "a", "spec": {"mode": "t2v"}}]


@pytest.mark.parametrize("bad", [None, [], "x", {"schema": 99, "jobs": [{"spec": {"mode": "t2v"}}]}])
def test_plan_import_rejects_bad_envelope(bad) -> None:
    with pytest.raises(ValueError):
        plan_import(bad)


def test_plan_import_rejects_entry_without_spec() -> None:
    with pytest.raises(ValueError):
        plan_import({"schema": QUEUE_SCHEMA, "jobs": [{"title": "a"}]})


def test_plan_import_caps_entry_count() -> None:
    jobs = [{"spec": {"mode": "t2v"}}] * (MAX_IMPORT_JOBS + 1)
    with pytest.raises(ValueError):
        plan_import({"schema": QUEUE_SCHEMA, "jobs": jobs})
```

在 `tests/test_api_jobs.py` 末尾追加：

```python
def test_queue_export_then_import(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec = _runnable_spec(tmp_path)
    client.post("/api/jobs", json={"spec": spec, "title": "one"})

    exported = client.get("/api/queue/export", params={"includeFinished": "true"})
    assert exported.status_code == 200
    payload = exported.json()["queue"]
    assert payload["schema"] == 1
    assert exported.json()["count"] == len(payload["jobs"])

    before = len(client.get("/api/jobs").json()["jobs"])
    imported = client.post("/api/queue/import", json={"queue": payload})
    assert imported.status_code == 200
    assert imported.json()["count"] == len(payload["jobs"])
    assert imported.json()["skipped"] == []
    assert len(client.get("/api/jobs").json()["jobs"]) == before + len(payload["jobs"])


def test_queue_import_skips_a_bad_spec(client_env) -> None:
    client, ctx, tmp_path = client_env
    good = _runnable_spec(tmp_path)
    queue = {"schema": 1, "jobs": [{"title": "ok", "spec": good}, {"title": "bad", "spec": {"mode": "nope"}}]}
    response = client.post("/api/queue/import", json={"queue": queue})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert len(body["skipped"]) == 1


def test_queue_import_rejects_garbage(client_env) -> None:
    client, ctx, _ = client_env
    response = client.post("/api/queue/import", json={"queue": {"schema": 1, "jobs": "nope"}})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "QUEUE_IMPORT_INVALID"
```

> `{"mode": "nope"}` 会在 `prepare_spec` 回落到 `DEFAULT_MODE` 而不是报错——若该用例因此得到 `count == 2`，把坏 spec 换成 `{"mode": "t2v", "model": {"checkpoint": "/definitely/missing.safetensors"}}`，它必然被规则 22 阻断。

- [ ] **Step 2: 运行，确认失败**

Run: `python -m pytest tests/test_queueio.py tests/test_api_jobs.py -q -k "queue or export or import"`
Expected: FAIL — `ModuleNotFoundError: app.queueio`；`/api/queue/export` 返回 404

- [ ] **Step 3: 实现 `app/queueio.py`**

```python
# app/queueio.py
"""Queue import/export as plain JSON.

Exported entries carry only what is needed to re-enqueue a render: the title and
the spec. Job ids, argv, artifacts and progress are dropped on purpose — they are
machine-specific and would make an export look re-runnable when the files behind
it are gone.
"""

from __future__ import annotations

from typing import Any

QUEUE_SCHEMA = 1
MAX_IMPORT_JOBS = 50


def export_jobs(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    if not jobs:
        raise ValueError("队列为空，没有可导出的任务")
    entries: list[dict[str, Any]] = []
    for job in jobs:
        spec = job.get("spec")
        if not isinstance(spec, dict) or not spec:
            continue
        entries.append(
            {
                "title": str(job.get("title") or ""),
                "mode": str(job.get("mode") or spec.get("mode") or ""),
                "spec": spec,
            }
        )
    if not entries:
        raise ValueError("没有包含 spec 的任务可导出")
    return {"schema": QUEUE_SCHEMA, "jobs": entries}


def plan_import(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ValueError("导入文件必须是 JSON 对象")
    if payload.get("schema") != QUEUE_SCHEMA:
        raise ValueError(f"不支持的队列 schema：{payload.get('schema')!r}（需要 {QUEUE_SCHEMA}）")
    jobs = payload.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("jobs 必须是非空数组")
    if len(jobs) > MAX_IMPORT_JOBS:
        raise ValueError(f"一次最多导入 {MAX_IMPORT_JOBS} 个任务（当前 {len(jobs)} 个）")
    planned: list[dict[str, Any]] = []
    for index, entry in enumerate(jobs, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"第 {index} 项不是对象")
        spec = entry.get("spec")
        if not isinstance(spec, dict) or not spec:
            raise ValueError(f"第 {index} 项缺少 spec")
        planned.append({"title": str(entry.get("title") or ""), "spec": spec})
    return planned
```

- [ ] **Step 4: 加端点**

`server.py`，`jobs_batch` 之后：

```python
    @app.get("/api/queue/export")
    async def queue_export(includeFinished: bool = True, limit: int = 200) -> dict[str, Any]:
        status = None if includeFinished else "queued"
        jobs = await run_in_threadpool(ctx.jobs.list, status, max(1, min(int(limit), 500)))
        try:
            queue = await run_in_threadpool(export_jobs, jobs)
        except ValueError as exc:
            raise JobError(str(exc), "QUEUE_EMPTY") from exc
        return {"queue": queue, "count": len(queue["jobs"])}

    @app.post("/api/queue/import")
    async def queue_import(payload: dict[str, Any]) -> dict[str, Any]:
        """Enqueue every spec in an exported queue. One bad spec is skipped, not fatal."""
        try:
            planned = await run_in_threadpool(plan_import, payload.get("queue"))
        except ValueError as exc:
            raise JobError(str(exc), "QUEUE_IMPORT_INVALID") from exc
        policy = str(payload.get("failurePolicy") or "continue")
        if policy not in JobRunner.FAILURE_POLICIES:
            raise JobError(f"未知的失败策略：{policy}", "JOB_POLICY_INVALID")
        jobs: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for index, entry in enumerate(planned, start=1):
            name = entry["title"] or f"导入 · #{index}"
            try:
                job = await run_in_threadpool(
                    lambda entry=entry, name=name: ctx.runner.submit(
                        entry["spec"], title=name, extra_args=None, failure_policy=policy
                    )
                )
            except JobError as exc:
                # One bad spec must not throw away the rest of the file.
                skipped.append({"index": index, "title": name, "code": exc.code, "message": exc.message})
                continue
            jobs.append(job)
        return {"jobs": jobs, "count": len(jobs), "skipped": skipped}
```

`server.py` 顶部加 `from .queueio import export_jobs, plan_import`。

在统一异常处理器里补 `_status_for` 映射：`QUEUE_EMPTY` → 404；`QUEUE_IMPORT_INVALID`、`JOB_POLICY_INVALID`、`JOB_BATCH_TOO_LARGE` → 400。

- [ ] **Step 5: 运行，确认通过**

Run: `python -m pytest tests/test_queueio.py tests/test_api_jobs.py -q`
Expected: 全部 passed

- [ ] **Step 6: 提交**

```bash
git add app/queueio.py app/server.py tests/test_queueio.py tests/test_api_jobs.py
git commit -m "Add queue export and import endpoints"
```

---

### Task 6: 配方库与内置示例（`app/presets.py`）

**Files:**
- Create: `app/presets.py`
- Modify: `app/server.py`（4 个端点 + `AppContext`）
- Test: `tests/test_presets.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_presets.py
import pytest

from app.presets import BUILTIN_EXAMPLES, PresetError, PresetStore, builtin_presets


def test_builtin_examples_are_valid_modes() -> None:
    from app.spec import MODE_IDS, prepare_spec

    for preset in builtin_presets():
        assert preset["mode"] in MODE_IDS
        assert preset["builtin"] is True
        # Built-ins must survive prepare_spec untouched in their mode: if a mode
        # id is renamed later, loading the example silently changes the mode.
        assert prepare_spec(preset["spec"])[0]["mode"] == preset["mode"]


def test_builtin_example_ids_are_stable() -> None:
    assert {preset["id"] for preset in BUILTIN_EXAMPLES} == {
        "example:t2v",
        "example:i2v",
        "example:fl2va",
        "example:long-video",
        "example:image",
    }


def test_save_and_list_user_preset(tmp_path) -> None:
    store = PresetStore(tmp_path / "presets")
    store.save("my-look", {"mode": "t2v"}, title="我的配方")
    listed = store.list()
    assert [item["id"] for item in listed if not item["builtin"]] == ["my-look"]
    saved = next(item for item in listed if item["id"] == "my-look")
    assert saved["title"] == "我的配方"
    assert saved["builtin"] is False


def test_list_puts_builtins_first(tmp_path) -> None:
    store = PresetStore(tmp_path / "presets")
    store.save("aaa", {"mode": "t2v"}, title="a")
    assert store.list()[0]["builtin"] is True


@pytest.mark.parametrize("bad", ["../evil", "A-upper", "", "x" * 100])
def test_save_rejects_bad_id(tmp_path, bad: str) -> None:
    store = PresetStore(tmp_path / "presets")
    with pytest.raises(PresetError):
        store.save(bad, {"mode": "t2v"})


def test_builtin_id_is_read_only(tmp_path) -> None:
    store = PresetStore(tmp_path / "presets")
    with pytest.raises(PresetError) as excinfo:
        store.save("example:t2v", {"mode": "t2v"})
    assert excinfo.value.code == "PRESET_BUILTIN_READONLY"
    with pytest.raises(PresetError):
        store.delete("example:t2v")
    assert store.get("example:t2v")["mode"] == "t2v"


def test_get_and_delete_round_trip(tmp_path) -> None:
    store = PresetStore(tmp_path / "presets")
    store.save("a", {"mode": "t2v", "output": {"seed": 3}}, title="a")
    assert store.get("a")["spec"]["output"]["seed"] == 3
    store.delete("a")
    with pytest.raises(PresetError) as excinfo:
        store.get("a")
    assert excinfo.value.code == "PRESET_NOT_FOUND"


def test_save_rejects_non_dict_spec(tmp_path) -> None:
    store = PresetStore(tmp_path / "presets")
    with pytest.raises(PresetError):
        store.save("a", ["not", "a", "spec"])


def test_corrupt_preset_file_is_skipped(tmp_path) -> None:
    root = tmp_path / "presets"
    root.mkdir()
    (root / "broken.json").write_text("{not json", encoding="utf-8")
    store = PresetStore(root)
    assert all(preset["id"] != "broken" for preset in store.list())
```

- [ ] **Step 2: 运行，确认失败**

Run: `python -m pytest tests/test_presets.py -q`
Expected: FAIL — `ModuleNotFoundError: app.presets`

- [ ] **Step 3: 实现 `app/presets.py`**

```python
# app/presets.py
"""Reusable specs: user presets on disk plus read-only built-in examples.

A preset is *just a spec*, so loading one is the same operation as loading a
draft and both go through ``prepare_spec`` afterwards. Built-ins live in code
(not in ``config/``) so they cannot be edited away and always match the current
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
        spec[section].update(values)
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
        output={"size": "0.32mp", "frames": 73},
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
)


def builtin_presets() -> list[dict[str, Any]]:
    return [dict(preset) for preset in BUILTIN_EXAMPLES]


class PresetStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _path(self, preset_id: str) -> Path:
        if str(preset_id or "").startswith("example:"):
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
```

- [ ] **Step 4: 加端点与上下文**

`server.py`，`DraftPayload` 附近加：

```python
class PresetPayload(BaseModel):
    id: str = ""
    title: str = ""
    spec: dict[str, Any] = Field(default_factory=dict)
```

`AppContext` 加字段（紧随 `drafts`）：

```python
    presets: PresetStore = PresetStore(Path("")) if False else None  # 占位，见下方工厂
```

> `AppContext` 若用 dataclass 的 `default_factory`，写成
> `presets: PresetStore = field(default_factory=lambda: PresetStore(paths.data_root() / "config" / "presets"))`；
> 若它是在 `create_app` 里显式构造的，就在构造处加 `presets=PresetStore(paths.data_root() / "config" / "presets")`。
> **按该文件现有的做法二选一，不要新增第三种。**

端点（放在 `# library` 区块之前）：

```python
    # ------------------------------------------------------------------
    # presets（用户配方 + 只读内置示例）
    # ------------------------------------------------------------------
    @app.get("/api/presets")
    async def presets_list() -> dict[str, Any]:
        return {"presets": await run_in_threadpool(ctx.presets.list)}

    @app.get("/api/presets/{preset_id}")
    async def presets_get(preset_id: str) -> dict[str, Any]:
        return {"preset": await run_in_threadpool(ctx.presets.get, preset_id)}

    @app.post("/api/presets")
    async def presets_save(payload: PresetPayload) -> dict[str, Any]:
        return {
            "preset": await run_in_threadpool(
                ctx.presets.save, payload.id, payload.spec, title=payload.title
            )
        }

    @app.delete("/api/presets/{preset_id}")
    async def presets_delete(preset_id: str) -> dict[str, Any]:
        await run_in_threadpool(ctx.presets.delete, preset_id)
        return {"ok": True, "id": preset_id}
```

`PresetError` 与 `DraftError` 并列进统一异常处理器；`_status_for` 映射：`PRESET_NOT_FOUND` → 404、`PRESET_BUILTIN_READONLY` → 409、其余 → 400。

- [ ] **Step 5: 运行，确认通过**

Run: `python -m pytest tests/test_presets.py -q`
Expected: 全部 passed

- [ ] **Step 6: 提交**

```bash
git add app/presets.py app/server.py tests/test_presets.py
git commit -m "Add preset store with read-only built-in examples"
```

---

### Task 7: 前端类型与 API 客户端

**Files:**
- Modify: `web/src/lib/types.ts`、`web/src/lib/api.ts`、`web/src/lib/queries.ts`
- Test: 无（`tsc --noEmit`）

- [ ] **Step 1: 加类型**

`types.ts`：

```ts
export type FailurePolicy = "continue" | "stop";

export interface BatchRequest {
  spec: Spec;
  title?: string;
  count: number;
  seed?: number;
  seedStep?: number;
  steps?: number[];
  samplers?: string[];
  sizes?: string[];
  cfgs?: number[];
  failurePolicy?: FailurePolicy;
  nameTemplate?: string;
}

export interface BatchResult {
  jobs: Job[];
  count: number;
  policy: FailurePolicy;
}

export interface QueueExport {
  schema: number;
  jobs: { title: string; mode: string; spec: Spec }[];
}

export interface QueueImportResult {
  jobs: Job[];
  count: number;
  skipped: { index: number; title: string; code: string; message: string }[];
}

export interface Preset {
  id: string;
  title: string;
  description: string;
  mode: string;
  spec: Spec;
  builtin: boolean;
  createdAt: string;
  updatedAt: string;
}
```

- [ ] **Step 2: 加 API 方法**

`api.ts`，替换现有的 `batchJobs`（原 141-143 行）：

```ts
  batchJobs: (payload: BatchRequest) =>
    request<BatchResult>("/api/jobs/batch", { method: "POST", body: payload }),

  exportQueue: (includeFinished = true) =>
    request<{ queue: QueueExport; count: number }>(
      `/api/queue/export?includeFinished=${includeFinished ? "true" : "false"}`,
    ),

  importQueue: (queue: QueueExport, failurePolicy: FailurePolicy = "continue") =>
    request<QueueImportResult>("/api/queue/import", {
      method: "POST",
      body: { queue, failurePolicy },
    }),

  presets: () => request<{ presets: Preset[] }>("/api/presets"),

  savePreset: (payload: { id: string; title: string; spec: Spec }) =>
    request<{ preset: Preset }>("/api/presets", { method: "POST", body: payload }),

  deletePreset: (id: string) =>
    request<{ ok: boolean; id: string }>(`/api/presets/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
```

> 先读 `api.ts` 里的 `request()` 与 `saveDraft`，保持 `body` 的序列化方式一致（现有代码已在 `request` 内做 `JSON.stringify`，这里不要重复）。

`queries.ts` 末尾：

```ts
export function usePresets() {
  return useQuery({
    queryKey: ["presets"],
    queryFn: () => api.presets().then((data) => data.presets),
  });
}
```

- [ ] **Step 3: 类型检查**

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 通过（`Generate.tsx` 的旧 `batchJobs` 调用若报错属预期，Task 8 会修）

- [ ] **Step 4: 提交**

```bash
git add web/src/lib
git commit -m "Add types and API client for batch matrix, queue IO and presets"
```

---

### Task 8: 批量弹窗（`BatchModal.tsx`）

**Files:**
- Create: `web/src/components/workbench/BatchModal.tsx`
- Modify: `web/src/pages/Generate.tsx:271-303`（`runBatch`）、`:470-511`（内联弹窗）
- Test: 无（`tsc` + 手工）

- [ ] **Step 1: 新建组件**

注意仓库里的 `Button` 用 `variant`/`size`（`lib/ui.tsx:35-44`），`Switch` 用 `checked` + `onCheckedChange`，`Modal` 的 `size` 支持 `"sm" | "md" | "lg" | "xl"`。

```tsx
// web/src/components/workbench/BatchModal.tsx
import { useState } from "react";
import { DEFAULT_NAME_TEMPLATE } from "../../lib/spec";
import type { BatchRequest, FailurePolicy, Spec } from "../../lib/types";
import { Button, Input, Modal, Switch } from "../ui";

/** Comma-separated text -> numbers, dropping blanks; "" means "no axis". */
function parseNumbers(text: string): number[] | undefined {
  const values = text
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .map(Number)
    .filter((item) => Number.isFinite(item));
  return values.length ? values : undefined;
}

function parseList(text: string): string[] | undefined {
  const values = text
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean);
  return values.length ? values : undefined;
}

export function BatchModal({
  open,
  onOpenChange,
  spec,
  onRun,
  pending,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  spec: Spec;
  onRun: (payload: Omit<BatchRequest, "spec">) => void;
  pending: boolean;
}) {
  const [tab, setTab] = useState<"matrix" | "naming" | "policy">("matrix");
  const [count, setCount] = useState(4);
  const [seedStep, setSeedStep] = useState(1);
  const [stepsText, setStepsText] = useState("");
  const [samplersText, setSamplersText] = useState("");
  const [sizesText, setSizesText] = useState("");
  const [cfgsText, setCfgsText] = useState("");
  const [template, setTemplate] = useState(spec.output.nameTemplate || DEFAULT_NAME_TEMPLATE);
  const [stopOnFailure, setStopOnFailure] = useState(false);

  const steps = parseNumbers(stepsText);
  const samplers = parseList(samplersText);
  const sizes = parseList(sizesText);
  const cfgs = parseNumbers(cfgsText);
  const total =
    count *
    (steps?.length ?? 1) *
    (samplers?.length ?? 1) *
    (sizes?.length ?? 1) *
    (cfgs?.length ?? 1);
  const tooLarge = total > 50;
  const policy: FailurePolicy = stopOnFailure ? "stop" : "continue";

  const numberField = (
    label: string,
    value: number,
    onChange: (next: number) => void,
    min: number,
    max?: number,
  ) => (
    <label className="field">
      <span className="field-label">{label}</span>
      <Input
        type="number"
        min={min}
        max={max}
        value={value}
        onChange={(event) => {
          const next = Number(event.target.value) || min;
          onChange(Math.max(min, max ? Math.min(max, next) : next));
        }}
      />
    </label>
  );

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="批量生成"
      description="同一个 Spec 在 seed / 步数 / 采样器 / 尺寸 / CFG 上展开；串行执行，不会并发占显存。"
      size="md"
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            variant="primary"
            disabled={tooLarge}
            loading={pending}
            onClick={() =>
              onRun({
                count,
                seedStep,
                steps,
                samplers,
                sizes,
                cfgs,
                failurePolicy: policy,
                nameTemplate: template,
              })
            }
          >
            入队 {tooLarge ? "—" : total} 个
          </Button>
        </>
      }
    >
      <div className="row gap-1" role="tablist">
        {(
          [
            ["matrix", "矩阵"],
            ["naming", "命名"],
            ["policy", "失败策略"],
          ] as const
        ).map(([key, label]) => (
          <Button
            key={key}
            size="sm"
            variant={tab === key ? "primary" : "ghost"}
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
          >
            {label}
          </Button>
        ))}
      </div>

      {tab === "matrix" && (
        <div className="form-grid-2">
          {numberField("seed 数量", count, setCount, 1, 50)}
          {numberField("seed 步进", seedStep, setSeedStep, 1)}
          <label className="field">
            <span className="field-label">步数（逗号分隔）</span>
            <Input value={stepsText} onChange={(e) => setStepsText(e.target.value)} placeholder="留空 = 当前值" spellCheck={false} />
          </label>
          <label className="field">
            <span className="field-label">采样器</span>
            <Input value={samplersText} onChange={(e) => setSamplersText(e.target.value)} placeholder="euler,lcm" spellCheck={false} />
          </label>
          <label className="field">
            <span className="field-label">尺寸</span>
            <Input value={sizesText} onChange={(e) => setSizesText(e.target.value)} placeholder="0.32mp,0.92mp" spellCheck={false} />
          </label>
          <label className="field">
            <span className="field-label">CFG</span>
            <Input value={cfgsText} onChange={(e) => setCfgsText(e.target.value)} placeholder="1.0,2.5" spellCheck={false} />
          </label>
        </div>
      )}

      {tab === "naming" && (
        <label className="field">
          <span className="field-label">文件名模板</span>
          <Input value={template} onChange={(e) => setTemplate(e.target.value)} spellCheck={false} className="mono" />
          <span className="muted small">
            可用 {"{mode} {seed} {steps} {frames} {size} {sampler}"}；不能含路径分隔符或 ..，不可用的模板会被 V29 阻断。
          </span>
        </label>
      )}

      {tab === "policy" && (
        <Switch
          checked={stopOnFailure}
          onCheckedChange={setStopOnFailure}
          label="任一任务失败就取消其余排队任务"
          description="关闭时失败任务被跳过，其余继续执行。只影响本批任务，不影响你手动开始的任务。"
        />
      )}

      <p className={tooLarge ? "error-text small" : "muted small"}>
        共 {total} 个任务，上限 50。起始 seed：
        {spec.output.seed >= 0 ? spec.output.seed : "随机（-1）时从 0 起算"}
      </p>
    </Modal>
  );
}
```

- [ ] **Step 2: 接进 `Generate.tsx`**

删掉 470-511 行的内联 `<Modal>`、`batchCount` / `batchStep` 两个 state；`runBatch` 改为接收组件回传的 payload：

```tsx
  const runBatch = useCallback(
    async (payload: Omit<BatchRequest, "spec">) => {
      if (!spec || batchPending.current) return;
      if ((effectiveSummary?.block ?? 0) > 0) {
        setIssueOpen(true);
        toast.warn("还有阻断项", "修掉阻断项后才能批量生成");
        return;
      }
      batchPending.current = true;
      try {
        const seed = spec.output.seed;
        const result = await api.batchJobs({
          spec,
          title: title || "批量",
          ...payload,
          seed: seed >= 0 ? seed : undefined,
        });
        setBatchOpen(false);
        toast.success(
          `已入队 ${result.count} 个任务`,
          payload.failurePolicy === "stop" ? "失败即停" : "失败继续",
        );
        void queryClient.invalidateQueries({ queryKey: ["jobs"] });
        onNavigate(queueHash(result.jobs[0]?.id ?? ""));
      } catch (error) {
        toast.error("批量入队失败", error instanceof ApiError ? error.message : String(error));
      } finally {
        batchPending.current = false;
      }
    },
    [effectiveSummary, onNavigate, queryClient, spec, title],
  );
```

原弹窗位置改为：

```tsx
      <BatchModal
        open={batchOpen}
        onOpenChange={setBatchOpen}
        spec={spec}
        onRun={runBatch}
        pending={batchPending.current}
      />
```

顶部 import 加 `import { BatchModal } from "../components/workbench/BatchModal";` 与 `import type { BatchRequest } from "../lib/types";`。

- [ ] **Step 3: 类型检查**

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 通过

- [ ] **Step 4: 提交**

```bash
git add web/src/components/workbench/BatchModal.tsx web/src/pages/Generate.tsx
git commit -m "Replace the seed-only batch dialog with a matrix/naming/policy dialog"
```

---

### Task 9: 配方与示例 UI（`PresetMenu` + `#/presets`）

**Files:**
- Create: `web/src/components/workbench/PresetMenu.tsx`、`web/src/pages/Presets.tsx`
- Modify: `web/src/lib/router.ts`、`web/src/components/Sidebar.tsx`、`web/src/App.tsx`、`web/src/pages/Generate.tsx`、`web/src/components/settings/BasicSettings.tsx:199`
- Test: `tests/test_route_targets.py`（已有，自动覆盖新路由）

- [ ] **Step 1: 加路由**

`router.ts`（在 `parts[0] === "soon"` 之前）：

```ts
  if (parts[0] === "presets") return { name: "presets" };
```

`NAV_ITEMS` 的「资产」之后加：

```ts
  { key: "presets", label: "配方", hash: "#/presets" },
```

若 `Ctrl+1…7` 的编号表是硬编码数组，追加 `#/presets` 并把标题改为 `Ctrl+1…8`，同步 `BasicSettings.tsx:199` 的说明文案（总览 / 生成 / 队列 / 作品库 / 资产 / 配方 / 工具 / 设置）。

- [ ] **Step 2: PresetMenu**

```tsx
// web/src/components/workbench/PresetMenu.tsx
import { Bookmark } from "lucide-react";
import { useState } from "react";
import { usePresets } from "../../lib/queries";
import type { Preset } from "../../lib/types";
import { Button, Modal } from "../ui";

export function PresetMenu({ onLoad }: { onLoad: (preset: Preset) => void }) {
  const presetsQuery = usePresets();
  const [open, setOpen] = useState(false);
  const presets = presetsQuery.data ?? [];
  const groups = [
    { title: "内置示例", items: presets.filter((preset) => preset.builtin) },
    { title: "我的配方", items: presets.filter((preset) => !preset.builtin) },
  ];

  return (
    <>
      <Button variant="ghost" size="sm" icon={<Bookmark size={13} />} onClick={() => setOpen(true)}>
        配方
      </Button>
      <Modal
        open={open}
        onOpenChange={setOpen}
        title="配方与示例"
        description="加载后会覆盖当前工作台参数；先保存草稿可以随时切回。"
        size="md"
      >
        {presetsQuery.isLoading && <p className="muted">读取中…</p>}
        {presetsQuery.isError && <p className="error-text">配方读取失败</p>}
        {groups.map((group) => (
          <section key={group.title}>
            <h4>{group.title}</h4>
            {group.items.length === 0 && <p className="muted small">暂无</p>}
            {group.items.map((preset) => (
              <button
                key={preset.id}
                type="button"
                className="preset-row"
                onClick={() => {
                  onLoad(preset);
                  setOpen(false);
                }}
              >
                <span>{preset.title}</span>
                <span className="muted small">{preset.description || preset.mode}</span>
              </button>
            ))}
          </section>
        ))}
      </Modal>
    </>
  );
}
```

> `Modal` 的 `footer` 若为必填 prop，传空 fragment `footer={<></>}`。

- [ ] **Step 3: `#/presets` 页**

`Presets.tsx` 用 `usePresets()` 列出配方：内置项带「只读」徽标，用户项带删除按钮（`ConfirmDialog` + `api.deletePreset`，成功后 `invalidateQueries({ queryKey: ["presets"] })`）。两项都有「加载到工作台」按钮，回调 `onLoad` + `onNavigate("#/generate")`。空态与加载态按 `EmptyState` / `Spinner` 现有组件写。

- [ ] **Step 4: 工作台接入**

`Generate.tsx` 的 `<DraftBar … />` 之后加：

```tsx
      <PresetMenu
        onLoad={(preset) => {
          void switchMode(preset.mode);
          setSpec(preset.spec);
        }}
      />
```

> `switchMode` 会重载该模式的默认 spec；**必须先切模式再 setSpec**，否则示例参数会被模式默认值覆盖（顺序反了就是"加载了但没效果"）。

- [ ] **Step 5: 检查**

Run: `cd web; pnpm exec tsc --noEmit`
Run: `python -m pytest tests/test_route_targets.py -q`
Expected: 均通过

- [ ] **Step 6: 提交**

```bash
git add web/src
git commit -m "Add preset menu and #/presets page"
```

---

### Task 10: 模式专用引导

**Files:**
- Modify: `web/src/components/workbench/AssetSlots.tsx`、`web/src/pages/Generate.tsx`、`web/src/lib/spec.ts`
- Test: 无（人工验证）

- [ ] **Step 1: 空素材引导**

`AssetSlots.tsx` 在素材为空时渲染一行提示，文案来自映射：

```tsx
const MODE_EMPTY_HINT: Record<string, string> = {
  "ref2va-swap": "放入 guide 视频与被替换人物的参考图；动作与音频取自视频。",
  "ref2va-multi": "人物、道具、场景各一张，顺序即 <Picture N> 的编号顺序。",
  i2v: "只需要一张首帧图；尾帧留空即自由生成。",
  "fl2va-keyframes": "首帧与尾帧都要给；中间过程由引擎插值。",
  "viggle-remake": "放入源视频与 sheet / RefMod，重制时保留动作节奏。",
  "long-video": "参考图可选；长视频的分镜靠提示词按窗口分段。",
  "image-16mp": "参考图可选；高分辨率静图渲染更久、更容易 OOM。",
  "image-4-8mp": "参考图可选；适合快速迭代构图。",
};
```

在 refs / frames 区块的空态中插入 `{MODE_EMPTY_HINT[spec.mode] && <p className="muted small">{MODE_EMPTY_HINT[spec.mode]}</p>}`。

- [ ] **Step 2: 示例入口**

`web/src/lib/spec.ts` 加：

```ts
/** mode -> built-in example preset id (ids also defined in app/presets.py). */
export const MODE_EXAMPLE_ID: Record<string, string> = {
  t2v: "example:t2v",
  i2v: "example:i2v",
  "fl2va-keyframes": "example:fl2va",
  "long-video": "example:long-video",
  "image-4-8mp": "example:image",
};
```

`Generate.tsx` 的模式标题旁，当 `MODE_EXAMPLE_ID[spec.mode]` 存在时显示「载入该模式示例」按钮，点击从 `usePresets()` 的缓存里按 id 找到预设，执行 `setSpec(preset.spec)`（不切模式，当前模式已匹配）。

- [ ] **Step 3: 检查**

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 通过

- [ ] **Step 4: 提交**

```bash
git add web/src
git commit -m "Add per-mode empty-state hints and one-click mode examples"
```

---

### Task 11: 文档对齐

**Files:**
- Modify: `docs/api.md`、`design.md`（`:109`、`:111`、`:2014`、`:2060-2064`）、`features.md`（`:485-488`、`:520-522`）、`README.md`、`docs/usage.md`、`AGENTS.md`

- [ ] **Step 1: `docs/api.md`**

端点表加 6 行：`GET /api/queue/export`、`POST /api/queue/import`、`GET /api/presets`、`GET /api/presets/{id}`、`POST /api/presets`、`DELETE /api/presets/{id}`。`POST /api/jobs/batch` 行补字段：`steps` / `samplers` / `sizes` / `cfgs` / `failurePolicy` / `nameTemplate`，上限 50，返回多了 `policy`。

- [ ] **Step 2: `design.md`**

- `:109`、`:2014` 的「M4 / M5 / M6 未开始」→ M4 已交付（`0.4.0`），M5 / M6 仍未开始。
- `:2060` 标题 `⏳ 未开始` → `✅ 已交付`。
- `:2062` 改为「FL2VA / T2V / 首尾帧 / pi-H3 / Viggle Remake / 长视频窗口 —— Spec 与 argv 早已支持；**专用引导已补**（按模式的空素材提示 + 一键载入该模式示例）。仍共用一套工作台，不另建 14 个页面。」
- `:2063` 改为「批量矩阵（seed × 步数 × 采样器 × 尺寸 × CFG，上限 50）、命名模板（`{mode}/{seed}/{steps}/{frames}/{size}/{sampler}`，规则 29 阻断不可用结果）、逐 job 失败策略（`continue` / `stop`）、队列导入导出（schema 1，单条坏 spec 跳过）—— ✅ 已交付」。
- `:2064` 改为「显存/耗时预估 ✅、配方库 ✅（5 个只读内置示例 + `config/presets/` 用户配方）、示例 ✅」。
- 全文件「28 条」→「29 条」。

- [ ] **Step 3: `features.md`**

- `:488` 的「本文 M3 / M4 未开始」→ 说明 `0.4.0` 已交付批量矩阵与配方/示例，仍缺 serve / quantize。
- `:521` 「界面是同一套工作台表单」→ 补「专用引导与示例已交付」。
- `:522` 批量 seed → 改为「批量矩阵 / 命名模板 / 失败策略 / 队列导入导出 —— 已交付」。
- §6 规则清单若逐条列出，补第 29 条。

- [ ] **Step 4: `README.md` / `docs/usage.md`**

README 功能列表加「批量矩阵」「配方与示例」「队列导入导出」。`docs/usage.md` 新增「批量生成」与「配方与示例」两节，写明：失败策略**逐 job**（不影响手动任务）、模板可用字段、导入会跳过坏 spec 并在结果里列出。

- [ ] **Step 5: `AGENTS.md`**

- 顶部「当前仓库处于 M2 完结 + M3 下载中心」→「M0–M4 已交付」，版本 `0.4.0`。
- §1 新增条目，写清三个坑：`_policies` 逐 job、`safe_output_name` 拒保留设备名、`plan_import` 跳坏 spec 而非整批失败。
- 目录地图补 `app/substitute.py`、`app/batchplan.py`、`app/queueio.py`、`app/presets.py`、`BatchModal.tsx`、`PresetMenu.tsx`、`pages/Presets.tsx`。
- 路由表补 `#/presets`；全文「28 条」→「29 条」、「0.3.4」→「0.4.0」。

- [ ] **Step 6: 提交**

```bash
git add docs design.md features.md README.md AGENTS.md
git commit -m "Align M4 status across docs: batch matrix, naming, policy, queue IO, presets"
```

---

### Task 12: 版本号与构建验证

**Files:**
- Modify: `app/__init__.py`、`web/package.json`、`build.ps1`（`-Version` 默认值）、`installer/installer.nsi:26,29`

- [ ] **Step 1: 四处版本号统一为 `0.4.0`**

`installer.nsi` 的 `APP_VERSION4` 为 `0.4.0.0`。确认两个脚本 BOM 仍是 `EF BB BF`：

```powershell
Get-Content -Path build.ps1,installer\installer.nsi -AsByteStream -TotalCount 3 | Format-Hex
```

Expected: 两个文件都是 `EF BB BF`。

- [ ] **Step 2: 后端测试**

Run: `python -m pytest -q`
Expected: 全绿（计划基线 510 passed，本计划新增约 45 条）

> 沙箱内若报 `PermissionError: [WinError 5]`，用 AGENTS.md §1 的 `aclfix` 方式：
> `$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt --junitxml .tmp\r.xml`

- [ ] **Step 3: 前端构建**

Run: `cd web; pnpm build; $LASTEXITCODE`
Expected: `0`，Vite 产出新 `index-*.js` / `index-*.css`

> 沙箱内 Vite 会 `spawn EPERM`，需完整权限环境。

- [ ] **Step 4: 打包**

完整权限下：

```powershell
$sb = [scriptblock]::Create((Get-Content .\build.ps1 -Raw)); & $sb -SkipWeb
```

Expected: `dist\TelaDesktop` 构建成功、冒烟通过、`dist\TelaDesktop-Setup-0.4.0.exe` 生成、发布副本同步。

- [ ] **Step 5: 产物抽检**

headless 起 `dist\TelaDesktop\TelaDesktop.exe`：`GET /api/presets` 返回 5 个内置示例；`GET /api/queue/export` 可用；`/api/bootstrap` 版本 `0.4.0`；bundle 里能搜到「文件名模板」「内置示例」「失败即停」。

- [ ] **Step 6: 提交**

```bash
git add app/__init__.py web/package.json build.ps1 installer/installer.nsi
git commit -m "Bump version to 0.4.0"
```

---

## 验证清单

- [ ] `python -m pytest -q` 全绿
- [ ] `pnpm exec tsc --noEmit` 通过
- [ ] `pnpm build` 通过
- [ ] `build.ps1 -SkipWeb` 通过，产物版本号 `0.4.0`
- [ ] 手工：批量矩阵 2×2 = 4 个任务入队，顺序为 seed-major
- [ ] 手工：`stop` 策略下首个失败后其余排队任务变 `cancelled`，手动任务照常完成
- [ ] 手工：模板 `{mode}_{seed}_s{steps}` 落盘文件名正确；`../x` 模板被 V29 阻断
- [ ] 手工：导出队列 → 重新导入，任务数一致，坏 spec 出现在 `skipped`
- [ ] 手工：加载内置示例后工作台参数被覆盖，可另存为新草稿
