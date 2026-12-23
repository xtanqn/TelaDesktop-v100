# M5 · 故事板编辑器设计（第一阶段，不含 RefMod）

**版本**：`0.6.0`　**范围**：`#/tools` 工具页 + 故事板编辑器　**日期**：2026-12-12

> 本轮只交付**故事板**。RefMod 向导按用户决定放到下一轮（应用 `0.6.x` 或 `0.7.0`），
> 本设计里所有 RefMod 相关内容都不实现，只在工具页留一张标注「下一阶段」的卡片。

---

## 1. 背景：两个必须先修的事实

设计前用真机引擎 `tela 0.5.18`（`F:\Workspace\tela-windows-x86_64-cu134-0.5.18\bin\tela.exe`）
做了行为探测，结论直接决定实现方式：

1. **`--shots` 与 `--prompt` 互斥**（引擎原文：`--shots cannot be combined with --prompt`）。
   `app/command.py` 的 `build_args()` 目前**无条件**追加 `--prompt @<file>`，所以
   故事板模式一旦真的走 `--shots` 就会被引擎拒绝。这是必须先在命令构建层修掉的缺陷，
   不是 UI 问题。
2. **镜头对象只认 `prompt` + 几个可选标量**。实测：`{"prompt": "..."}` 是唯一必填字段；
   `frames` / `seconds` / `seed` / `prompt_neg` 通过 dry-run 被接受；`prev` 无论 `true` 还是 `1`
   都报 `unknown option 'prev'`。所以 design.md 里「`prev` 串接」**在 0.5.18 上不存在**，
   本轮按用户决定**不做串接**，界面明确说明「各镜独立生成，不做首尾帧串接」。
3. **`--shots` 时引擎不汇总时长**：dry-run 的 `frames`/`total` 恒为全局 `--frames` 或 `0`，
   不会按镜头相加。所以故事板的「预计耗时」只能按镜头帧数**求和后估算**，并在 UI 标注为估算。
4. **每镜 `frames` 必须落在 17k+5 网格**（1 或 `5 + 17k`）。全局 `output.frames` 校验（V03）在
   故事板模式下需要逐镜检查。

能力探测无需新增：`tela --help` 里含 `refmod` 与 `shots`，现有
`EngineManager.capabilities()` 已经返回 `subcommands` 与 `flags`，直接复用。

---

## 2. 路由与页面结构

| 路由 | 变化 |
| --- | --- |
| `#/tools` | **新增**真页：工具列表（RefMod 卡片标注「下一阶段」、故事板卡片可进入、局部重绘·FaceFix 标注「后续」） |
| `#/tools/storyboard` | **新增**：故事板编辑器，打开最近编辑的故事板或新建 |
| `#/tools/storyboard/<id>` | **新增**：打开指定故事板 |
| `#/soon/tools` | 保留解析，`parseHash` 后重定向到 `#/tools`（旧链接不落 404） |
| `#/soon/serve` | 不变（M6） |

- `Sidebar.tsx` 的「工具」入口 `href` 改为 `#/tools`，去掉 `M5` 徽标。
- `router.ts`：`Route` 增加 `{ name: "tools" }`、`{ name: "storyboard"; id: string }`；
  `NUMBERED_PAGES` 的 `tools` 项改指 `#/tools`；`rememberableHash` 增加 `tools`（记得住
  `#/tools`，**不记** `#/tools/storyboard/<id>`，与队列/作品库的处理一致）。
- `App.tsx` 增加两个 `case`：`tools` → `<ToolsPage .../>`，`storyboard` → `<StoryboardPage .../>`。

---

## 3. 后端：命令构建层

### 3.1 `app/command.py`

```python
def build_args(spec, *, prompt_path: str | None, negative_path: str | None = None,
               output_path: str | None = None) -> list[str]:
```

- `prompt_path is None` 时**不输出** `--prompt`，也不输出 `--prompt-neg`（与 `--shots` 互斥）。
- 新增 `build_storyboard_args(spec, *, storyboard_path, output_path)`：`["render", <模型/LoRA/采样/尺寸等共用 flag>, "--shots", f"@{storyboard_path}", "-o", output]`。
  复用现有 `_add` 序列，只是把 `--prompt` 那一段换成 `--shots`，**顺序与渲染模式一致**。
- 新增 `storyboard_payload(shots: Any) -> list[dict[str, Any]]`：按引擎白名单裁剪：

  | 键 | 类型 | 约束 |
  | --- | --- | --- |
  | `prompt` | string | 必填，`strip()` 后非空（空串的镜头由 V30 报错，但仍原样保留，避免用户丢失文本） |
  | `frames` | int | `1` 或 `≥5` 且 `(n-5) % 17 == 0`，与 `seconds` 互斥 |
  | `seconds` | float | `> 0`，与 `frames` 互斥；两者同给时**只保留 `frames`** 并报 warning |
  | `seed` | int | `-1 … 2**31-1` |
  | `prompt_neg` | string | 可选 |

  其它键（含历史遗留的 `prev` / `chain` / `sheet` / `guides`）**静默丢弃**，并在返回的
  issues 里对丢弃的非空键追加一条 `info`：「镜头 N 的字段 `prev` 不被当前引擎支持，已忽略」。

### 3.2 `app/spec.py`

- `storyboard.shots` 从裸 `_as_list()` 透传改为逐镜归一化，复用 `storyboard_payload()` 的校验逻辑
  （共享一个 `normalize_shot()`，避免两处规则漂移）。
- 每镜上限 100（`MAX_STORYBOARD_SHOTS = 100`）；`prompt` 长度上限 8000 字符（超长截断 + info）。
- `storyboard.source` 固定 `"inline"`；`filePath` 保留字段但界面不写（导入外部 `storyboard.json`
  时会被读进 `shots`，再以 inline 形式写回）。

### 3.3 `app/validate.py`（规则 30）

新增 `V30_STORYBOARD_SHOTS`（`storyboard.shots*`）：

| 情形 | 级别 | field |
| --- | --- | --- |
| 引擎能力里没有 `render` 或 `--shots`（能力已知时） | block | `storyboard` |
| 模式是 storyboard 但 `shots` 为空 | block | `storyboard.shots` |
| 某镜缺 `prompt` 或为空白 | block | `storyboard.shots.<i>.prompt` |
| 某镜 `frames` 不在 17k+5 网格 | block | `storyboard.shots.<i>.frames` |
| 某镜 `frames` 与 `seconds` 同时给出 | warn | `storyboard.shots.<i>.frames` |
| 镜头数 > 100 | block | `storyboard.shots` |

规则总数 **29 → 30**，`V28` 对 storyboard 的豁免保持（故事板每镜本来就是一段 beat）。

---

## 4. 后端：执行与持久化

### 4.1 `JobRunner` 支持 `--shots`

- `submit()` 判定 `prepared["mode"] == "storyboard"`：
  1. 先把 `storyboard_payload()` 结果写成 `<job_dir>/assets/storyboard.json`（UTF-8 无 BOM，原子写）。
  2. 调 `build_storyboard_args(...)` 而不是 `build_args(...)`。
  3. 不写 `assets/prompt.txt`。
- 其余路径（Job Object、取消、日志、进度、`pathalias`、nvsmi 兼容层、失败策略）**完全复用**。
- `_run_one()` 里 `previewArgs` 只在 argv 已含 `render` 时追加（`--shots` 也是 render 子命令，条件成立）；
  `refmod` 将来不追加，避免 `unknown option '--preview'`。
- 产物：`ARTIFACT_EXTS` 已含 `.mp4`，无需改。

### 4.2 `app/tools.py`（新文件，仿 `drafts.py`）

```python
class StoryboardStore:
    def __init__(self, root: Path)          # <data_root>/config/storyboards
    def list(self) -> list[dict]            # [{id,title,shotCount,updatedAt}]
    def load(self, sb_id: str) -> dict      # {id,title,shots,spec,createdAt,updatedAt}
    def save(self, sb_id: str | None, title: str, shots: list, spec: dict) -> dict
    def delete(self, sb_id: str) -> bool
```

- `id` 走 `DRAFT_ID_RE`（复用 `drafts.valid_draft_id` 的规则，实现放在 `tools.py` 以免跨模块耦合），
  新建时生成 `sb-<时间戳>-<4位>`。
- 原子写、2 MB 上限、损坏文件在 `list()` 里跳过（与 `DraftStore` 一致）。
- 内部存 `{"schema": 1, "title", "shots", "spec", "createdAt", "updatedAt"}`。
- `save()` 里对 `spec` 跑 `prepare_spec(mode="storyboard")`，**并同步把该 spec 的 `shots` 换成传入的 shots**，
  保证落盘的东西一定能渲染。

### 4.3 端点（`app/server.py`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/storyboards` | `{ "storyboards": [...] }` |
| GET | `/api/storyboards/{id}` | `{ "storyboard": {...} }` |
| POST | `/api/storyboards` | 新建 / 保存：`{ id?, title, shots, spec }` → `{ "storyboard": {...} }` |
| DELETE | `/api/storyboards/{id}` | `{ "ok": true, "id": "..." }` |
| POST | `/api/storyboards/preflight` | 只校验不入队：`{ spec, issues, summary, estimate, totalFrames, totalSeconds, shots }` |
| POST | `/api/storyboards/{id}/submit` | 预检通过后入队：`{ "job": {...} }` |

- `preflight` 的 `spec` 允许 `shots` 为空（编辑器边写边看），但 `summary.ok` 为 false。
- `estimate` 基于**求和后的总帧数**：克隆 spec、把 `output.frames` 换成 `totalFrames`
  （`sum(shot.frames or frames_for_duration(seconds))`）再调 `estimate_job`，返回里带
  `frameMode: "sum"` 标明这是求和估算、不是引擎自己的统计。
- 错误码：

| code | 状态 | 含义 |
| --- | --- | --- |
| `STORYBOARD_NOT_FOUND` | 404 | 故事板不存在或已损坏 |
| `STORYBOARD_ID_INVALID` | 400 | id 不合 `DRAFT_ID_RE` |
| `STORYBOARD_TOO_LARGE` | 400 | 序列化后超过 2 MB |
| `STORYBOARD_EMPTY` | 400 | 提交时没有镜头或有镜头缺 `prompt` |
| `JOB_STORYBOARD_UNSUPPORTED` | 400 | 当前引擎 `subcommands` 不含 `render` 或 `--help` 不含 `--shots` |

---

## 5. 前端：工具页

`web/src/pages/Tools.tsx`

```
┌ 创作工具 ────────────────────────────────────────────┐
│ [故事板]  多镜头镜头卡片 + 时间轴，一次按 --shots 渲染   │ [打开编辑器]
│ [RefMod]  从参考素材构建可复用潜变量      · 下一阶段     │   (禁用)
│ [局部重绘] 遮罩与 FaceFix                  · 后续        │   (禁用)
└──────────────────────────────────────────────────────┘
┌ 最近的故事板 ────────────────────────────────────────┐
│ 标题 · 5 镜 · 更新于 …                   [打开] [删除] │
└──────────────────────────────────────────────────────┘
```

- 禁用的卡片用 `aria-disabled` + Tooltip 说明原因，不伪装成可用。
- 「最近的故事板」列表来自 `GET /api/storyboards`，空态给「新建故事板」按钮。

---

## 6. 前端：故事板编辑器

`web/src/pages/Storyboard.tsx` + `web/src/components/storyboard/`：

| 文件 | 职责 |
| --- | --- |
| `StoryboardPage.tsx` | 路由参数解析、加载 / 新建 / 删除、三栏布局 |
| `ShotList.tsx` | 镜头卡片列表：增删改排、复制、折叠、序号 |
| `ShotCard.tsx` | 单镜：`prompt` 多行框、`frames`/`seconds` 二选一、`seed`、`prompt_neg` |
| `Timeline.tsx` | 横向时间轴：每镜一段，宽度按帧数；悬停显示时间区间 |
| `GlobalParams.tsx` | 复用 `ParamsPanel` 里的模型 / 采样 / 输出几何子控件 |
| `StoryboardBar.tsx` | 底部：校验摘要、镜头统计、命令预览切页、保存状态、渲染按钮 |
| `useStoryboard.ts` | 本地编辑状态（shots/spec/dirty）、800ms 防抖自动保存、冲突处理 |

编辑语义：

- **`shots` 是编辑区**；服务端归一化后的 `shots` 整体采纳（等同 `adoptSpec`），不在前端二次改写数值。
  但**避免光标跳位**：只在对应用户输入失焦或输入停顿 600ms 后才提交归一化往返
  （与 `PromptEditor` 的 `lastEmitted` ref 做法一致）。
- `frames` 与 `seconds` 互斥：改一个自动清空另一个，并在卡片上提示换算出的帧数。
- 顶部工具条：故事板标题可改名、导出 `storyboard.json`、导出 `.ps1`、导入。
  - **导出 `storyboard.json`**：就是 `storyboard_payload()` 的结果数组，可直接
    `tela render --shots @storyboard.json`（不经应用也能用）。
  - **导出 `.ps1`**：`build_storyboard_args()` 的完整命令行 + 同目录 `storyboard.json`。
  - **导入**：接受 `storyboard.json`（纯数组）或本应用保存的整份文档；逐镜过 `storyboard_payload()`，
    跳过坏镜头并在结果里报告。
- **渲染整板**：先 `POST /api/storyboards/preflight`，`summary.ok` 为真才调 `submit`；
  成功后 toast「已加入队列」并给 `#/queue/<jobId>` 跳转。
- 界面显著位置说明：**当前引擎各镜独立生成，不做首尾帧串接**；全局帧数只是没有自己的帧数的镜头的默认值。

### 6.1 全局帧数的实际用途（避免 UI 撒谎）

dry-run 实测表明：引擎在 `--shots` 下**不按镜头求和**，`frames`/`total` 恒等于命令行上的 `--frames`
（不给则 `0`）。所以：

- 无镜写 `frames` 时，`--frames` 就是每镜的帧数；某镜写了自己的 `frames` 就覆盖它。
- 因此**只要有一个镜没写 `frames`，`--frames` 就必须显式给出**；全部镜头都写了 `frames` 时，
  命令行仍带上求和值，只用于给进度条一个总量参照（jobprobe 的 `step n/m` 按窗口计数，与本值无关）。
- `StoryboardBar` 把「该值可能不是引擎真实总量」这句话直接放在帧数控件旁，不在 UI 上声称精确。

---

## 7. 数据流

```
编辑器 shots/spec ──(800ms 防抖)──> POST /api/storyboards
        │                                   └─> config/storyboards/<id>.json
        └──(预检)──> POST /api/storyboards/preflight ──> issues / estimate(求和)
        └──(渲染)──> POST /api/storyboards/{id}/submit
                          └─ JobRunner.submit → assets/storyboard.json
                              → tela render ... --shots @… → 产物入作品库
```

---

## 8. 错误处理

- 引擎不支持 `--shots`：`V27_FLAGS` 只扫 `advanced.extraArgs`，**不会**看到 `--shots`，所以能力检查
  必须新写一条 —— 在 `V30` 里加一个前置分支：`ctx.capabilities` 存在、其 `subcommands` 不含 `render`
  或其 `flags` 不含 `--shots` 时，报 block 级 `V30_STORYBOARD_UNSUPPORTED`（与 `JOB_STORYBOARD_UNSUPPORTED`
  同一判据，抽成 `validate.storyboard_supported(caps)` 供两处共用，不各写一套）。
  能力未知（`capabilities is None`）时**不报**，与现有 `_rule_flags` 的容忍策略一致。
- 镜头 JSON 写盘失败 → `JOB_ALIAS_FAILED` 语义（端口已有回滚 job 记录的逻辑，直接复用）。
- 引擎因某镜失败而退出：`diagnose` 已有的退出码映射足够；额外认一行
  `--shots: shot <n> is missing a string 'prompt'` → `JOB_STORYBOARD_SHOT_INVALID`，
  消息指明第几镜。
- 自动保存失败**不阻塞编辑**：底部显示「未保存 · 重试」，最近一份成功保存的版本仍在磁盘。

---

## 9. 测试

### pytest（新增）

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_command.py` | `--shots` 时不出现 `--prompt` / `--prompt-neg`；`build_storyboard_args` 黄金 argv；`storyboard_payload` 白名单与 `prev` 丢弃 |
| `tests/test_spec.py` | 镜头归一化：`prev` 丢弃 + info、超大 int 夹取、非 list、超长 prompt 截断、>100 镜 |
| `tests/test_validate.py` | `V30` 五个情形各一条；storyboard 模式下 V03 逐镜检查 |
| `tests/test_tools.py` | `StoryboardStore` 往返 / 损坏容忍 / id 校验 / 超体积 / 排序 |
| `tests/test_server.py` | 6 个端点形状 + 鉴权 + 404/400；preflight 求和估算 |
| `tests/test_runner.py` | storyboard 提交写出 `assets/storyboard.json` 且 argv 用 `--shots`；引擎无 `--shots` 时 `JOB_STORYBOARD_UNSUPPORTED` |

### 前端

`pnpm exec tsc --noEmit` 必须通过；`pnpm build` 在完整权限环境跑一次（沙箱内 `spawn EPERM`）。
项目没有 Vitest，**不新增前端单测**，不声称有。

### 真机（选择性，不阻塞交付）

用 `F:\Workspace\tela-models` + `0.5.18` 跑一次 2 镜 `--shots` 渲染，验证「各镜独立生成」的实际表现与
作品库入库。耗时不可控（20 GB 级模型上 GPU），只作为交付后的补充验证。

---

## 10. 文档与版本

- 版本 `0.5.0 → 0.6.0`：`app/__init__.py`、`web/package.json`、`build.ps1`、`installer/installer.nsi` 四处。
- 规则总数 29 → 30：`features.md` §6、`design.md`、`README.md`、`docs/api.md`、`docs/usage.md`。
- 路由表：`AGENTS.md` §3、`design.md` §7.4.6。
- 端点表：`docs/api.md` 第 4 章 + 错误码表；`web/src/lib/api.ts`、`types.ts`。
- `docs/history.md` 新增条目；`AGENTS.md` §1 状态更新。

---

## 11. 明确不做

- 镜头间 `prev` 串接（引擎 0.5.18 不支持；设计意图记录在此，等引擎提供）。
- RefMod 向导（下一阶段）。
- 局部重绘 · FaceFix（M5 后续）。
- 镜头拖拽排序（先做上移/下移按钮；拖拽需要 `@dnd-kit` 等新依赖，不在本轮引入）。
- 故事板按镜头不同尺寸/采样（引擎 `--shots` 只接受全局采样参数）。
- 故事板预览用的干跑（dry-run 在 `--shots` 下不算时长，只会误导）。
