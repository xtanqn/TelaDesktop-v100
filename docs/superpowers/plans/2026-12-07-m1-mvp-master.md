# M1 · MVP 核心闭环实施计划（总览）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按 `features.md` 的 M1 口径，交付“选素材 → 写提示词 → 校验 → 出片 → 取消/诊断 → 预览 → 入库 → 一键复现”的本地闭环。

**Architecture:** 在现有 M0 外壳与引擎运维之上，先建立后端权威层（Spec、模型扫描、命令构建、校验、运行器、作品索引），再由前端工作台消费同一套 JSON 契约；长任务走后台线程 + SSE，产物与快照落盘，前端只做编辑与展示。

**Tech Stack:** Python 3.12+ / FastAPI / sqlite3 / subprocess + Windows Job Object；React 18 + TypeScript strict + Vite 6 + TanStack Query + Zustand；PyInstaller + NSIS。

---

## 1. 范围与口径

本计划采用 `features.md` 的 M1，而不是 `design.md` 的窄口径 M1。`design.md` 把“运行与结果”放在 M2，`features.md` 把它压进 M1；本项目以 `features.md` 为准。

### 1.1 M1 必须交付

| 分层 | 内容 | features.md 对应 |
|---|---|---|
| 数据与命令 | Spec 模型、JSON Schema、草稿持久化、命令构建器、命令预览与导出 | C01/C04/C09–C21 |
| 校验 | 27 条硬约束规则，block / warn / info 分级、字段定位、一键修复 | C20、§6 |
| P0 模式 | 角色替换 Ref2VA、16.82 MP 静图、单图动画 I2V（另保留 T2V 壳） | C01、§7 |
| 工作台 | 素材槽、六段式提示词、参数检查器、底部校验条、拖放排序 | C02–C05、C09–C11 |
| 运行 | 开始/取消/强制结束、GPU 独占、日志、进度、失败诊断 | C23–C27、D01/D02 |
| 结果 | 图片预览、视频内嵌播放、新结果聚焦 | C28 |
| 作品库 | 自动索引、网格/过滤、元数据旁车、一键复现 | E01–E06 |
| 系统集成 | 单实例（M0 已有）、全局拖放、快捷键、通知 | L01/L02、K10、D10 |

### 1.2 M1 明确不做

- 模型下载中心、推荐包、ComfyUI 复用（M3 / features B03–B07）。
- RefMod 向导、故事板编辑器、局部重绘、FaceFix（M5）；量化已改归 M6（2026-12-09 调整，见 design.md §12）。
- `tela serve` 控制台（M6）。
- 多语言、浅色主题、便携模式、文件关联（P2）。
- 批量矩阵、任务依赖、定时开始（M2+）。
- 前端单元测试框架若 Phase B 不引入，则不做“前端测试已通过”的声明；双端一致性用构建期脚本 + 后端黄金样例保证。

### 1.3 版本与提交

- M1 开工时版本保持 `0.1.0`；M1-E 验收通过后统一升到 `0.2.0`（`app/__init__.py`、`web/package.json`、`build.ps1` 默认值、NSIS `APP_VERSION`）。
- 每个 Phase 独立提交，提交信息以 `M1-A:`、`M1-B:` 前缀开头。
- 当前仓库已有 git；不要重写历史。每次提交前跑后端测试与前端 `tsc`。

---

## 2. 阶段拆分

M1 包含四个可独立验证的子系统。按依赖顺序拆成 4 份可执行计划 + 1 次验收：

| Phase | 计划文件 | 产出 | 出口标准 |
|---|---|---|---|
| A | `2026-12-07-m1a-foundation.md` | Spec、模型扫描、命令构建、27 条校验、只读 API | 任意 spec 能归一化、构建 argv、返回稳定 issue 集合；`pytest` 全绿 |
| B | `2026-12-07-m1b-workbench.md` | 生成工作台 UI、三种 P0 模式、素材槽、六段式编辑器、命令预览、校验 UX、草稿 | 不运行任务也能完成“选素材 → 写提示词 → 看到正确命令与校验结果” |
| C | `2026-12-07-m1c-runner-queue.md` | JobRunner、SQLite 任务表、SSE 日志/进度、取消、失败诊断、队列页 | 用假引擎完成出片、取消、失败三种路径；重启后中断任务可识别 |
| D | `2026-12-07-m1d-results-library.md` | `/api/files`、结果预览、缩略图、作品索引、一键复现、作品库页 | 产物自动入库；从作品库还原到工作台并再次生成 |
| E | 验收记录 | 版本 0.2.0、打包、真实引擎冒烟、文档更新 | 干净安装后完成 features.md §12 的第 1/2/5 个验收场景 |

**执行顺序是硬依赖：A → B → C → D → E。** B 依赖 A 的 API；C 依赖 A 的 command 与 B 的校验结果；D 依赖 C 的 `job.json` 与产物路径。

**Phase A 状态：已完成（2026-12-07）。** 代码提交范围 `6ebe205..d2eeb05`（文档同步随后提交）；`python -m pytest -q` → **147 passed**。实现过程中对计划做了三处必要加固：`prepare_spec` 对恶意 JSON 的崩溃防护与 JSON 安全化、V04 统一使用 32 倍数“半数向上”吸附、CUDA 上限比较兼容 `12.8` / `13.5` 两段式版本。Phase B 尚未开始。

**Phase B 状态：已完成（2026-12-07）。** 计划文件 `2026-12-07-m1b-workbench.md`；提交前缀 `M1-B:`。`python -m pytest -q` → **181 passed**（新增草稿存储 9、媒体探测/白名单 15、草稿与媒体 API 10，`test_server` 的 bootstrap 断言随 `features` 扩充调整）；`tsc --noEmit` 与 `pnpm build` 通过。

相对计划的三处偏差，均是有意为之：

1. **计划中 Task 5–9 合并为一次提交。** 工作台的 `Generate.tsx` 依赖全部子组件才能通过 `tsc`，拆成四次提交会留下不可编译的中间状态；因此按“骨架 + 全组件 + 接线”一次落地，任务清单仍保留分步记录。
2. **不做 `.ps1` / `.bat` 文件导出。** 计划原想复用 `/api/fs/pick` 的 save 模式落盘，但 M1-B 没有写文件端点，伪造“已保存”会误导用户；改为复制到剪贴板并在 UI 说明导出留给 M1-C。
3. **前端 `adoptSpec` 改为 `setSpec`。** 计划要求“自动吸附不标记 dirty”，实际测试发现吸附值必须落盘，否则重开草稿又会被再次吸附；现在采纳会标 dirty 并触发自动保存，代价是首次加载可能多一次保存。

Phase C 尚未开始。

**Phase C 状态：已完成（2026-12-07）。** 计划文件 `2026-12-07-m1c-runner-queue.md`；提交前缀 `M1-C:`。`python -m pytest -q` → **255 passed**（连续 6 次全绿）；`tsc --noEmit` 与 `pnpm build` 通过。用假引擎端到端验证了成功 / OOM 诊断 / 取消 / 重试 / 中断恢复五条路径。

实现过程中发现并修掉了五个真实缺陷，均已补回归测试：

1. **`JobStore` 读快照未加锁** → Windows 上 `os.replace` 期间文件短暂不可读，队列页轮询会拿到假的 `JOB_NOT_FOUND` 404。
2. **`atomic_write_*` 用固定 `<name>.tmp`** → runner 线程与 HTTP 线程同时更新同一 `job.json` 时互相吞掉临时文件，`os.replace` 抛 `FileNotFoundError`；改为 pid + thread ident 唯一命名，并对 Windows 的短暂 `PermissionError` 重试。
3. **SQLite 连接泄漏** → `with sqlite3.connect(...)` 只管理事务不关闭句柄，`index.sqlite3` 在 Windows 上被锁住无法删除/重建；改为显式关闭的上下文管理器，并在每次打开时确保 schema 存在（索引文件被删后可自愈）。
4. **同秒创建的任务排序不稳定** → `createdAt` 精度只到秒，同一秒的两个任务会退化到比较随机 uuid；新增 `createdEpoch`（微秒）作为排序键。
5. **`durationS` 差了整个时区** → `now_iso()` 产出 UTC 的 `...Z`，但 `time.mktime` 按本地时间解析，在东八区把 0.18 秒算成 28800 秒；改用 `calendar.timegm`。

另有一处安全加固：`JobRunner._assert_runnable` 原本在构造 `ValidationContext` 失败时 `except Exception: return`，这会**静默跳过运行前校验**；现在改为拒绝入队（`JOB_VALIDATION_UNAVAILABLE`），fail closed。

**Phase D 状态：已完成（2026-12-07）。** 计划文件 `2026-12-07-m1d-results-library.md`；提交前缀 `M1-D:`。`python -m pytest -q` → **312 passed**；`tsc --noEmit` 与 `pnpm build` 通过；浏览器端到端验证了「卡片 → 详情 → 一键复现 → 工作台」。

相对计划的四处偏差，均有实际原因：

1. **索引用 SQLite 而不是计划里的 `library/index.json`。** 需要按 mtime/size 增量、按类型/模式/收藏/关键词过滤、并记录标签与墓碑；JSON 单文件在并发写与多条件查询上都不合适。
2. **不是虚拟滚动**，改为分页 + 加载更多；`/api/files/thumb` 对视频/音频返回 415（没有 ffmpeg 抽帧），前端显示占位。
3. **移除采用墓碑表。** 只删索引后，列表请求会重扫并把它重新索引回来（实测复现）。墓碑按 path + mtime 记录：文件未变则保持移除，文件被重新渲染（mtime 变化）时才允许再次入库。
4. **一键复现的 spec 先在接口层归一化。** 任务快照里可能是非归一化的部分 spec（缺 `refs/sampling/loras`），直接交给工作台会让编辑器崩溃（实测整页白屏）。

**Phase E 状态：已完成（2026-12-07），版本升到 `0.2.0`。**

- `python -m pytest -q` → **314 passed**；`pnpm exec tsc --noEmit` 与 `pnpm build` 通过。
- 假引擎路径（入队 / 进度 / 成功 / 取消 / 失败诊断 / 中断恢复 / 复现）由自动化测试覆盖。
- 真实引擎 `sfumato tela 0.4.27 (abi v2)` 以外部链接方式接入：doctor 正常返回（驱动、CUDA 12.8、ffmpeg、缓存目录均 ok；`models` 为 warn `MODELS_MISSING`）；`/api/command/preview` 输出 `--width/--height`，不再出现遗留的 `--size`。
- 真实产物索引：`C:\Users\mailz\tela-output` 的历史 mp4 被索引为 video（704×1280，5.167s），`/api/files/meta` 正常。
- 验收场景 §12-5（首帧 + `--ref` 图片冲突）通过：`V06_FIRSTLAST_REF_CONFLICT` 定位到 `refs.0`。
- **环境限制，未验证**：§12-1（本机没有任何模型文件，无法完成真实出片，doctor 报 `MODELS_MISSING`）与 §12-2（本机只有 RTX 5090，无法验证不支持硬件的启动阻断）。


---

## 3. 跨阶段契约

### 3.1 数据目录

```text
<dataRoot>/
  jobs/<jobId>/
    job.json                 # 事实快照：spec、argv、环境、状态、产物
    run.log                  # 合并 stdout/stderr
    assets/prompt.txt        # UTF-8 无 BOM
    assets/prompt-neg.txt    # 可选
  library/index.sqlite3      # 作品索引（SQLite：增量、过滤、收藏、墓碑）
  library/thumbs/            # 缩略图缓存
  config/specs/<id>.json     # 草稿 / 配方
```

`<dataRoot>` 在源码模式是 `<repo>/.devdata`，安装版是 `%LOCALAPPDATA%\TelaStudio`。

### 3.2 后端接口（M1 全量）

| 方法 | 路径 | Phase | 说明 |
|---|---|---|---|
| GET | `/api/spec/modes` | A | 模式元数据 + 默认输出类型 |
| GET | `/api/spec/defaults?mode=` | A | 某模式的默认 Spec |
| POST | `/api/spec/normalize` | A | 归一化 + 自动吸附提示 |
| POST | `/api/validate` | A | 权威校验，返回 `{spec, issues, summary}` |
| POST | `/api/command/preview` | A | 返回 `argv`、展示串、`.ps1` / `.bat` |
| GET | `/api/models` | A | 模型目录扫描结果（缓存 10s） |
| POST | `/api/models/scan` | A | 强制刷新扫描 |
| GET/PUT | `/api/specs/{id}` | B | 草稿读取/保存 |
| GET | `/api/specs` | B | 草稿列表 |
| POST | `/api/jobs` | C | 校验通过后入队，返回 `{job}` |
| GET | `/api/jobs` | C | 队列列表（可按状态过滤） |
| GET | `/api/jobs/{id}` | C | 任务详情（含最近日志尾部） |
| POST | `/api/jobs/{id}/cancel` | C | 取消进程树 |
| POST | `/api/jobs/{id}/retry` | C | 复制为新任务重跑 |
| GET | `/api/jobs/{id}/logs` | C | 分页/增量日志 |
| GET | `/api/files?path=` | D | 允许根内的文件流，支持 `Range` |
| GET | `/api/library` | D | 作品索引（过滤/搜索/分页） |
| GET | `/api/library/{id}` | D | 作品详情 |
| POST | `/api/library/scan` | D | 重新扫描输出目录 |
| POST | `/api/library/{id}/reveal` | D | 资源管理器定位 |

### 3.3 SSE 事件

```text
job.created   { jobId, status, mode, createdAt }
job.started   { jobId, startedAt, engineVersion, pid }
job.log       { jobId, seq, stream, level, line, ts }
job.progress  { jobId, phase, step, total, pct, fps, etaS, window }
job.finished  { jobId, status, durationS, peakVramMb, artifacts }
job.failed    { jobId, error: { code, message, detail, hint } }
job.cancelled { jobId, durationS }
```

新连接只回放最近一条 `engine.state`（M0 规则）；任务列表由 TanStack Query 拉取，不依赖历史事件重放。断线重连带 `Last-Event-ID` 时仍按 M0 的补发逻辑。

### 3.4 任务状态机

```text
queued → running → succeeded
                 ├→ failed
                 └→ cancelled
queued → cancelled
running → interrupted（应用崩溃/被杀，重启后识别）
```

- 全局单 GPU 锁：同一时刻最多一个 `render`。
- `queued` 可取消；`running` 取消走 Job Object → 3s → `taskkill /T /F` → 2s。
- 重启时 `running` 且 PID 不存在 → `interrupted`，不自动重跑。

### 3.5 校验 Issue 契约

```ts
type Issue = {
  code: string;          // V06_FIRSTLAST_REF_CONFLICT
  ruleId: number;        // features.md §6 的编号
  level: "block" | "warn" | "info";
  field?: string;        // spec 点路径，DOM id 为 f:<field>
  message: string;
  hint?: string;
  fix?: { kind: "set" | "clear" | "download" | "openSettings" | "switchMode"; label: string; value?: unknown; route?: string };
};
```

后端是权威；前端即时校验允许短暂不一致，但提交 `/api/jobs` 前必须以后端结果为准。

---

## 4. 关键技术决策

1. **Spec 用普通 dict + 归一化函数，不用 dataclass 树。** 前端 JSON 与后端共享键名（camelCase），避免两套序列化；模式元数据与默认值集中在 `app/spec.py`。`design.md` 的 dataclass 表述按“结构化模型”理解，不强制 Python dataclass。
2. **命令构建只产出 argv 数组。** `prompt.txt` / `prompt-neg.txt` 总以 `@file` 传入；`subprocess` 用列表，禁止 `shell=True`。
3. **校验分两段：`prepare_spec` 负责自动吸附，`validate_spec` 负责阻断/警告。** 自动吸附产生 `info` issue，保证用户知道值被改过。
4. **任务与作品使用 SQLite（`sqlite3`）作为索引，`job.json` 作为事实快照。** 与 `design.md` ADR-004 一致；M1 只建 `jobs` / `artifacts` 两张表，配方与下载表后置。
5. **文件服务只允许白名单根。** `TELA_OUTPUT_DIR`、`TELA_MODELS`、当前任务 `assets`、用户显式选择的只读目录；解析 `realpath` 后必须位于根内，拒绝 `..` 与 Windows 设备路径。
6. **进度不伪造。** 能解析 `step n/m` 就显示确定进度；解析失败只显示已运行时长与最近活动时间。
7. **P0 模式先做三个，其余模式保留入口与默认值但不保证命令完整。** `ref2va-swap`、`i2v`、`image-16mp` 必须有黄金 argv 与端到端测试；`t2v` 作为通用视频壳一并打通。

---

## 5. 验收清单（M1 总出口）

- [ ] `python -m pytest -q` 全绿，新增测试覆盖 Spec、命令、校验、运行器、库索引。
- [ ] `cd web; pnpm exec tsc --noEmit` 与 `pnpm build` 通过。
- [ ] 用假引擎完成：入队 → 进度 → 成功 → 入库 → 一键复现 → 再次入队。
- [ ] 用假引擎完成：取消 → 状态 `cancelled` → 无残留进程。
- [ ] 用假引擎完成：失败 → 中文诊断 → 原始日志可折叠。
- [ ] 应用重启后，原 `running` 任务变 `interrupted`，可重跑。
- [ ] 真实 tela 0.4.27 + 至少一个可用 checkpoint 完成一次 16.82 MP 静图（无模型时记录为环境限制，不算通过）。
- [ ] 安装版 `TelaStudio-Setup-0.2.0.exe` 安装/卸载/静默卸载保留数据通过。
- [ ] `README.md` API 表、`AGENTS.md` 当前状态、`features.md` 的 M1 勾选口径同步。

---

## 6. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 上游 flag 在 0.4.31+ 变化 | 命令构建失效 | 能力探测 + `V27` 阻断；黄金测试锁 0.4.x 基线 |
| 真实模型缺失，无法端到端 | 验收卡住 | 假引擎覆盖生命周期；真实引擎只验证 doctor 与命令 dry-run |
| 视频编解码在 WebView2 差异 | 预览失败 | tela 固定 H.264 yuv420p；失败时“用系统播放器打开” |
| 长任务取消残留 | 后续 OOM | Job Object + taskkill 兜底 + 显存回落检查 |
| 前端校验与后端漂移 | 用户困惑 | 后端权威；共享 fixtures + Phase B 的 TS 校验测试 |
| SQLite 引入打包问题 | 启动失败 | 只用标准库 `sqlite3`，不新增依赖；PyInstaller hidden import 已验证 |
