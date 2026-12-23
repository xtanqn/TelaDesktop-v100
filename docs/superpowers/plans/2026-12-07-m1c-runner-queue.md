# M1-C · JobRunner、任务队列与失败诊断 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让工作台真正能出片：把校验通过的 Spec 落成一个可取消、可追溯、可重跑的任务，用假引擎跑通「成功 / 取消 / 失败」三条路径，重启后把中断任务标记为 `interrupted`。

**Architecture:** `app/jobs.py` 用标准库 `sqlite3` 建 `jobs` 表做索引、`jobs/<id>/job.json` 做事实快照、`run.log` 落完整日志；`app/runner.py` 是单 worker 串行调度器（GPU 独占），用 `subprocess.Popen` + Windows Job Object 管理进程树，读 stdout/stderr 合并流做进度解析与 SSE 推送；`app/diagnose.py` 把退出码与日志特征映射成中文可行动建议。前端新增 `#/queue` 队列页，工作台「开始生成」真正入队。

**Tech Stack:** Python 3.12+ 标准库 `sqlite3` / `subprocess` / `ctypes`（Job Object）、FastAPI、SSE；React 18 + TypeScript strict + TanStack Query + Zustand。

---

## 1. 范围与口径

### 1.1 本阶段交付（features.md C23–C27、C30）

| 分层 | 内容 |
|---|---|
| 任务索引 | SQLite `jobs` 表；`jobs/<id>/job.json` 快照；`run.log` 完整日志 |
| 调度 | 全局单 GPU 锁、串行队列、入队即返回、后台线程执行 |
| 运行 | 开始 / 取消（Job Object → taskkill 兜底）/ 重试（复制为新任务） |
| 观测 | stdout+stderr 合并流式日志、进度解析（不伪造百分比）、耗时、退出码 |
| 诊断 | OOM / 模型缺失 / GPU 不支持 / 驱动过旧 / ffmpeg 缺失 / 权重损坏 / 参数非法 / 权限 / 磁盘满 → 中文建议 |
| 恢复 | 启动时 `running` 且 PID 已消失 → `interrupted`，不自动重跑 |
| 前端 | `#/queue` 队列页（列表 / 过滤 / 详情 / 日志 / 取消 / 重试）；工作台「开始生成」入队 |

### 1.2 明确不做（留给 M1-D）

- 结果预览、缩略图、作品库、`/api/files`、`/api/library*`。
- 批量矩阵、任务依赖、定时开始（M2+）。
- tela serve 控制台（M6）。

### 1.3 版本与提交

- 版本保持 `0.1.0`（M1-E 才升 `0.2.0`）。
- 每个 Task 一次提交，前缀 `M1-C:`。

---

## 2. 文件结构

| 文件 | 责任 |
|---|---|
| `app/jobs.py` | JobStore：SQLite 索引、job.json 快照、提示词落盘、状态迁移、启动恢复 |
| `app/runner.py` | JobRunner：串行队列、GPU 锁、子进程 + Job Object、日志流、进度解析、取消 |
| `app/diagnose.py` | 退出码 / 日志特征 → 中文诊断（code / message / detail / hint） |
| `app/jobprobe.py` | 进度行解析（`step n/m`、`frame n/m`、百分比）与纯函数格式化 |
| `app/server.py` | `/api/jobs*` 六个端点；bootstrap `features.generation = true` |
| `tests/test_jobs.py` | 索引往返、状态迁移、恢复、日志追加、越界 id |
| `tests/test_diagnose.py` | 各类错误映射与未知回退 |
| `tests/test_jobprobe.py` | 进度行识别、不伪造、窗口段 |
| `tests/test_runner.py` | 假引擎成功 / 取消 / 失败 / 中断恢复 / 并发保护 |
| `tests/test_api_jobs.py` | 端点形状、鉴权、入队校验、取消、重试 |
| `web/src/lib/types.ts` | `Job`、`JobStatus`、`JobProgress`、`JobLogLine`、`JobError` |
| `web/src/lib/api.ts` | jobs 相关调用 |
| `web/src/lib/queries.ts` | `useJobs`、`useJob`、`useJobLogs` |
| `web/src/stores/live.ts` | 追加 job 事件到运行态 |
| `web/src/lib/useEvents.ts` | 订阅 `job.*` 事件并失效对应 query |
| `web/src/pages/Queue.tsx` | 队列页 |
| `web/src/components/queue/JobList.tsx` | 列表、状态过滤、耗时 |
| `web/src/components/queue/JobDetail.tsx` | 详情、诊断卡片、产物、命令 |
| `web/src/components/queue/LogPanel.tsx` | 日志（分级、过滤、暂停滚动、复制） |
| `web/src/pages/Generate.tsx` | 「开始生成」改为真实入队 |
| `web/src/styles.css` | 队列页样式 |
| `README.md` / `AGENTS.md` / 主计划 | API 表与状态同步 |

---

## 3. 契约

### 3.1 任务对象

```ts
type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled" | "interrupted";

type Job = {
  id: string;
  status: JobStatus;
  mode: string;
  title: string;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
  durationS: number | null;
  exitCode: number | null;
  pid: number | null;
  engineVersion: string | null;
  spec: Spec;
  argv: string[];
  display: string;
  outputPath: string | null;
  artifacts: { path: string; sizeBytes: number; kind: string }[];
  error: { code: string; message: string; detail: string; hint: string } | null;
  progress: { phase: string; step: number | null; total: number | null; pct: number | null; activityAt: string | null } | null;
};
```

### 3.2 状态机

```text
queued → running → succeeded
                 ├→ failed
                 └→ cancelled
queued → cancelled
running → interrupted（应用崩溃/被杀，重启后识别）
```

### 3.3 新增 API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/jobs` | body `{ spec, title? }`；校验失败返回 400 + issues；成功 `{ job }` |
| GET | `/api/jobs?status=&limit=` | `{ jobs: Job[] }`（不含 spec 大字段与日志） |
| GET | `/api/jobs/{id}` | `{ job }`（含 spec / argv / error） |
| GET | `/api/jobs/{id}/logs?after=&limit=` | `{ lines: {seq, stream, level, line, ts}[], nextSeq, total }` |
| POST | `/api/jobs/{id}/cancel` | `{ job }`；非 queued/running → 409 `JOB_NOT_CANCELLABLE` |
| POST | `/api/jobs/{id}/retry` | `{ job }`（新 id，复制 spec） |
| POST | `/api/jobs/{id}/reveal` | `{ ok }`（产物在资源管理器中定位） |

### 3.4 SSE 事件

```text
job.created   { jobId, status, mode, createdAt }
job.started   { jobId, startedAt, engineVersion, pid }
job.log       { jobId, seq, stream, level, line, ts }
job.progress  { jobId, phase, step, total, pct, activityAt }
job.finished  { jobId, status, durationS, artifacts }
job.failed    { jobId, error: { code, message, detail, hint } }
job.cancelled { jobId, durationS }
```

节流：日志行按 100ms 批量合并（一次最多 40 行）；进度 250ms 或百分点变化 ≥1 才推。

---

## 4. 关键技术决策

1. **SQLite 只做索引，job.json 是事实快照。** 索引丢失可从 job.json 重建；反过来不行。两者都原子写。
2. **单 worker 串行。** 一个 daemon 线程 + `queue.Queue`；`GPU` 独占锁是 worker 本身，不做额外多线程渲染。
3. **取消顺序：Job Object → 3s → `taskkill /T /F` → 2s → 放弃。** Job Object 能保证子进程树一起死；taskkill 兜底处理 Job Object 创建失败（非 Windows / 权限）。
4. **进度不伪造。** 解析不到 `step n/m` 或 `frame n/m` 时 `pct = null`，前端只显示已运行时长与最近活动时间。
5. **日志双写：`run.log` 全量落盘，SSE 只推增量。** 前端环形缓冲上限 5000 行。
6. **重启恢复在 `JobStore.recover()`，由 `create_app` 启动时调用一次。** 只处理 `running`，`queued` 保留（worker 会继续跑）。

---

## Task 1: 进度解析（纯函数）

**Files:**
- Create: `app/jobprobe.py`
- Test: `tests/test_jobprobe.py`

- [ ] **Step 1: 写失败测试**

```python
from __future__ import annotations

from app.jobprobe import parse_progress, classify_line


def test_parses_step_fraction() -> None:
    result = parse_progress("step 12/25  1.8it/s")
    assert result == {"step": 12, "total": 25, "pct": 48.0, "phase": "sampling"}


def test_parses_frame_fraction() -> None:
    result = parse_progress("[frame 30/73] 0.42s/frame")
    assert result == {"step": 30, "total": 73, "pct": 41.1, "phase": "rendering"}


def test_parses_percent_line() -> None:
    result = parse_progress("decoding 65%")
    assert result is not None
    assert result["pct"] == 65.0


def test_returns_none_when_unknown() -> None:
    assert parse_progress("loading checkpoint…") is None
    assert parse_progress("") is None


def test_never_exceeds_full() -> None:
    result = parse_progress("step 30/25")
    assert result["pct"] == 100.0


def test_zero_total_is_ignored() -> None:
    assert parse_progress("step 1/0") is None


def test_classify_line_levels() -> None:
    assert classify_line("error: CUDA out of memory") == "error"
    assert classify_line("WARN: falling back to fp16") == "warn"
    assert classify_line("step 3/25") == "info"


def test_classify_debug() -> None:
    assert classify_line("debug: tensor shape [1, 3, 512, 512]") == "debug"
```

- [ ] **Step 2: 运行确认失败** → `python -m pytest tests/test_jobprobe.py -q` 报 `ModuleNotFoundError`

- [ ] **Step 3: 实现**

正则要点：`step\s+(\d+)\s*/\s*(\d+)`、`frame\s+(\d+)\s*/\s*(\d+)`、`(\d+(?:\.\d+)?)\s*%`；
`pct` 截断到 `100.0` 并保留一位小数；`total <= 0` 视为无进度；`step > total` 时 `pct = 100.0`。
`classify_line` 用大小写不敏感关键词：`error|traceback|exception|failed|oom` → error；
`warn|warning` → warn；`debug|trace` → debug；其余 info。

- [ ] **Step 4: 运行确认通过** → 8 passed

- [ ] **Step 5: 提交** → `M1-C: add job progress parser`

---

## Task 2: 失败诊断

**Files:**
- Create: `app/diagnose.py`
- Test: `tests/test_diagnose.py`

- [ ] **Step 1: 写失败测试**

```python
from __future__ import annotations

from app.diagnose import diagnose


def test_oom_is_detected() -> None:
    result = diagnose(1, "CUDA out of memory. Tried to allocate 2.00 GiB")
    assert result["code"] == "JOB_OOM"
    assert "显存" in result["message"]
    assert result["hint"]


def test_missing_model() -> None:
    result = diagnose(2, "checkpoint not found: h3-image-int4.safetensors")
    assert result["code"] == "JOB_MODEL_MISSING"


def test_unsupported_gpu() -> None:
    result = diagnose(3, "GPU compute capability 7.5 is not supported")
    assert result["code"] == "JOB_GPU_UNSUPPORTED"


def test_old_driver() -> None:
    result = diagnose(4, "CUDA driver version is insufficient for CUDA runtime version")
    assert result["code"] == "JOB_DRIVER_OLD"


def test_ffmpeg_missing() -> None:
    result = diagnose(5, "ffmpeg not found in PATH")
    assert result["code"] == "JOB_FFMPEG_MISSING"


def test_corrupt_weights() -> None:
    result = diagnose(6, "safetensors: invalid header length")
    assert result["code"] == "JOB_WEIGHTS_CORRUPT"


def test_bad_argument() -> None:
    result = diagnose(2, "error: unexpected argument '--bogus' found")
    assert result["code"] == "JOB_BAD_ARGUMENT"


def test_permission_denied() -> None:
    result = diagnose(1, "PermissionError: [WinError 5] Access is denied")
    assert result["code"] == "JOB_PERMISSION"


def test_disk_full() -> None:
    result = diagnose(1, "OSError: [Errno 28] No space left on device")
    assert result["code"] == "JOB_DISK_FULL"


def test_unknown_falls_back_with_exit_code() -> None:
    result = diagnose(9, "weird failure")
    assert result["code"] == "JOB_FAILED"
    assert "9" in result["message"]
    assert result["detail"].endswith("weird failure")


def test_cancelled_exit_code() -> None:
    assert diagnose(130, "")["code"] == "JOB_CANCELLED"
```

- [ ] **Step 2: 运行确认失败**

- [ ] **Step 3: 实现**

规则表按顺序匹配（具体 → 泛化），每条返回
`{"code", "message", "detail", "hint"}`；`detail` 保留原始日志尾部（≤4000 字符）。
退出码 `130`/`3221225786`(`0xC000013A`) 视为取消。空日志时 `detail` 为 `""`。

- [ ] **Step 4: 运行确认通过** → 11 passed

- [ ] **Step 5: 提交** → `M1-C: add failure diagnosis`

---

## Task 3: 任务存储

**Files:**
- Create: `app/jobs.py`
- Modify: `app/paths.py`（新增 `jobs_dir()`、`jobs_index_path()`，并加入 `ensure_runtime_dirs`）
- Test: `tests/test_jobs.py`

- [ ] **Step 1: 写失败测试**

覆盖：创建（写 job.json + assets/prompt.txt + 索引行）、读取、列表过滤与排序、
状态迁移（started / finished）、日志序号单调、`recover()` 只改 `running` 且 PID 已死、
非法 id 拒绝、索引缺失时从 job.json 重建 `list()`。

- [ ] **Step 2: 运行确认失败**

- [ ] **Step 3: 实现 `app/jobs.py`**

要点：
- 表结构：`jobs(id TEXT PRIMARY KEY, status TEXT, mode TEXT, title TEXT, created_at TEXT, started_at TEXT, finished_at TEXT, duration_s REAL, exit_code INTEGER, pid INTEGER, engine_version TEXT, output_path TEXT, error_json TEXT, spec_json TEXT, argv_json TEXT)`。
- 连接用 `sqlite3.connect(path, timeout=5)`，`check_same_thread=False` + 每操作建连接，避免跨线程问题；写操作 `commit()`。
- `job.json` 与 `assets/prompt.txt`（UTF-8 无 BOM）、`assets/prompt-neg.txt`（有负面提示词时）写入 `jobs/<id>/`。
- 日志用 `append_log(id, stream, level, line)` 追加到 `run.log` 并返回递增 `seq`（按行数计）。
- `read_logs(id, after, limit)` 流式读取，不整文件加载。
- `recover()`：`running` 且 `pid` 不属于存活进程 → `interrupted`。

- [ ] **Step 4: 运行确认通过**

- [ ] **Step 5: 提交** → `M1-C: add job store`

---

## Task 4: JobRunner

**Files:**
- Create: `app/runner.py`
- Test: `tests/test_runner.py`

- [ ] **Step 1: 写失败测试**

用假 tela（`tests/conftest.py` 的 fake_probe 思路，或直接造一个 .exe 替身脚本）覆盖：
1. 成功：退出 0，`status == "succeeded"`，`run.log` 有输出，`artifacts` 非空（假引擎写一个文件）。
2. 失败：退出 1 + OOM 日志 → `status == "failed"` 且 `error.code == "JOB_OOM"`。
3. 取消：运行中 cancel → `status == "cancelled"`，进程已退出。
4. 并发保护：第二个 submit 在第一个 running 时排在 `queued`，不并行。
5. 进度：假引擎输出 `step 1/4`…`step 4/4`，进度事件里出现 `pct`。
6. 引擎缺失：没有 active 版本 → 入队后 `failed`，`error.code == "JOB_ENGINE_MISSING"`。

- [ ] **Step 2: 运行确认失败**

- [ ] **Step 3: 实现**

要点：
- `JobRunner(store, bus, engine_provider, env_provider)`；`submit(spec, title)` 先 `prepare_spec`，
  用 `build_args` 生成 argv（`prompt_path` 指向 `jobs/<id>/assets/prompt.txt`），
  由 `store.create()` 注册为 `queued`，再 `_queue.put(job_id)`，立刻返回。
- worker 线程 `while True: job_id = queue.get()`；取到后置 `running`，取引擎 exe（`public_state()["active"]["exePath"]`），
  缺失则直接 `failed`。
- `subprocess.Popen(argv, stdout=PIPE, stderr=STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW, env=...)`。
- Job Object 通过 `ctypes` 建，`AssignProcessToJobObject`；关闭句柄时先 `TerminateJobObject`。
- 读行循环 `for line in proc.stdout:`；写 `run.log`、累计进度、按节流 publish `job.log` / `job.progress`。
- 结束：`proc.wait()` → 诊断 → 收集产物（输出目录里 mtime ≥ startedAt 且扩展名匹配的文件）→ `store.finish()`。
- `cancel(id)`：`queued` 直接置 `cancelled`；`running` 走 Job Object → 3s → taskkill → 2s。
- `retry(id)`：读原 job 的 spec，`submit` 一个新任务。

- [ ] **Step 4: 运行确认通过**

- [ ] **Step 5: 提交** → `M1-C: add job runner`

---

## Task 5: API 与 bootstrap

**Files:**
- Modify: `app/server.py`
- Test: `tests/test_api_jobs.py`

- [ ] **Step 1: 写失败测试**：6 个端点的形状、鉴权、校验失败 400、取消 409、重试生成新 id。

- [ ] **Step 2: 运行确认失败**

- [ ] **Step 3: 实现**：`JobError`（继承 `ValueError`）+ 异常处理器 + `_status_for` 映射；
`AppContext` 增加 `jobs: JobStore` 与 `runner: JobRunner`；启动时 `recover()`；
`bootstrap.features.generation = True`。

- [ ] **Step 4: 运行确认通过**

- [ ] **Step 5: 提交** → `M1-C: expose job APIs`

---

## Task 6: 前端队列页

**Files:**
- Modify: `web/src/lib/types.ts`、`api.ts`、`queries.ts`、`stores/live.ts`、`useEvents.ts`、`pages/Generate.tsx`、`App.tsx`、`Sidebar.tsx`、`styles.css`
- Create: `web/src/pages/Queue.tsx`、`web/src/components/queue/*.tsx`

- [ ] **Step 1: 类型与 API**：`Job` 等类型；`api.jobs/createJob/job/cancelJob/retryJob/jobLogs/revealJob`。
- [ ] **Step 2: queries**：`useJobs(status?)`（运行中 2s 轮询）、`useJob(id)`、`useJobLogs(id, afterSeq)`。
- [ ] **Step 3: 事件桥接**：`job.log` 追加到 live store 的环形缓冲；`job.finished/failed/cancelled/created` 失效 `["jobs"]` 与 `["job", id]`。
- [ ] **Step 4: 队列页**：左列表（状态徽标、模式、耗时、进度条）、右详情（诊断卡片、命令、产物、日志面板）。
- [ ] **Step 5: 工作台入队**：`开始生成` 在 `summary.ok` 时可用，POST 后跳转 `#/queue` 并选中新任务。
- [ ] **Step 6: 构建** → `pnpm exec tsc --noEmit; pnpm build`

- [ ] **Step 7: 提交** → `M1-C: add queue page`

---

## Task 7: 文档与验收

- [ ] README：新增「任务队列」小节 + API 表 7 行；AGENTS：状态改 M1-C、补 `jobs.py`/`runner.py`/`diagnose.py`/`jobprobe.py`、路由、缺口；主计划 Phase C 状态。
- [ ] 全量验证：`python -m pytest -q`、`tsc`、`pnpm build`。
- [ ] 手动核对：入队 → 进度 → 成功；取消 → `cancelled` 且无残留进程；失败 → 中文诊断；重启 → `interrupted`。

---

## 5. 风险与取舍

| 风险 | 影响 | 处理 |
|---|---|---|
| 真实 tela 的进度行格式未知 | 进度显示不出 | 解析失败即 `pct = null`，只显示已运行时长；不伪造 |
| Job Object 在非 Windows 不可用 | 取消残留 | `sys.platform` 判断，退回 `taskkill` / `terminate` |
| 日志高频刷屏 | UI 卡顿 | 100ms 批量合并 + 前端 5000 行环形缓冲 |
| 产物识别靠 mtime 可能误收 | 作品库脏数据 | 只在 `startedAt` 之后、扩展名与期望输出一致、且位于输出目录内时收录 |
| SQLite 与 job.json 双写不一致 | 列表状态错 | 索引为索引、job.json 为准；`list()` 在索引缺行时回读 job.json |
