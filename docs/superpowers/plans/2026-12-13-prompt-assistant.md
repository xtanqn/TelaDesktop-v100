# 提示词输入强化 · 实现方案（LLM 提示词助手 + 本地 llama.cpp + 依赖引导）

> 状态：**已实施并交付（`0.7.0`，2026-12-13）**。本文是实施基线；实现与本文的差异见
> 文末「实施结果」。按用户要求，本文不写实现代码；每个 Task 只给文件、接口/数据形状、
> 测试点与验收命令。仓库当前版本 `0.7.0`。

**已确认决策**

| # | 决策 | 落地影响 |
| --- | --- | --- |
| 1 | `h3-prompt-writing` **允许随应用分发**，技能打包进应用 | 资源直接入库 `resources/skills/...`；加 `SOURCE.md` 与许可页归属；不再有“授权未定”分支 |
| 2 | **不做厂商预设**，云端只做“自定义 OpenAI 兼容端点” | 设置页不预置 DeepSeek/OpenAI 按钮，`baseUrl` / `model` 默认空；UI 只给占位示例，不自动填充 |
| 3 | **长视频分窗、故事板逐镜后置**；**工具中心新增“提示词助手”工具模块** | 两种后置能力不进本版任务/验收；`#/tools` 增加可用卡片，新增全页 `#/tools/prompt`（与工作台快捷弹窗共用逻辑） |
| 4 | **按方案执行** | 按 §10 的 PR A → D 推进；每个 PR 独立通过 pytest / tsc / build |

**Goal:** 在工作台提示词卡片里加入“AI 优化”：用户写一句简短描述，应用调用云端
OpenAI 兼容服务或本地 llama.cpp（加载 `TELA-MODELS/llm` 下的 GGUF），按
`h3-prompt-writing` 技能生成 MiniMax H3 规范格式的提示词；支持 T2VA / I2VA /
FL2VA / L2VA / Ref2VA 五种目标格式。首次启动向导与设置页新增 llama.cpp / FFmpeg
依赖检测，未安装时可一键安装到应用目录。

**Architecture:** 新增四层：① `app/deps.py` + `app/depservice.py` 负责运行时依赖的
发现、安装与后台进度；② `app/prompt_h3.py` 负责技能加载、模式映射、系统提示词与
输出后处理；③ `app/llm_cloud.py` / `app/llm_local.py` 分别封装云端与本地推理；
④ `app/prompts.py` 作为单飞编排层，串起“解析 Spec → 构建消息 → 调用 → 校验 → 修复”。
`server.py` 只做 HTTP 信封，前端在提示词卡片弹窗中预览并显式“应用”。

**Tech Stack:** Python 3.12+ / FastAPI / httpx / pytest；llama.cpp `llama-server`
（子进程，不内嵌、不做 ABI 绑定）；React 18 / TypeScript strict / TanStack Query /
Zustand；PyInstaller onedir + NSIS。

---

## 0. 结论摘要（TL;DR）

1. **两种推理来源互斥**：设置里 `promptAssistant.provider = off | cloud | local`。
   云端走 OpenAI 兼容的 `/chat/completions`；本地由应用托管一个 `llama-server`
   子进程，模型从 `<TELA_MODELS>/llm/**/*.gguf` 里选，默认挑最大的主模型，
   自动排除 `mmproj*` 与 `dspark*`（草稿模型）。
2. **技能真正“植入”**：把 `h3-prompt-writing` 的 `SKILL.md` 与
   `references/base-en.txt` / `ref-en.txt` 作为只读资源打进包（`resources/skills/...`），
   运行时按目标格式选择指南；本地上下文不足时退回一份精简契约（compact guide）。
3. **格式确定性由应用保证，不交给模型自由发挥**：模型只负责写
   `integrated_multimodal_description` / `overall_soundscape` / `non_diegetic_music`
   （基础模式）或六个 Ref2VA 小节；I2VA / FL2VA / L2VA 的首行对齐指令由后端按
   `frames / 24` 精确拼装，避免模型算错 `S.SS`。
4. **依赖检查“全局优先”**：设置路径覆盖 > 全局 `PATH` > 应用托管目录 > 常见安装位置；
   全局已安装就只展示版本/路径/设备信息，不重复下载；未安装才提供一键安装。
   FFmpeg 用同一套机制，并把它注入 `PATH`，让 tela 与 `media.py` 不用改 PATH 就能找到。
5. **显存互斥是硬约束**：本地 LLM 加载期间不允许开始渲染；渲染开始时 JobRunner
   先取消进行中的提示词请求并卸载 `llama-server`；渲染/排队期间拒绝启动本地 LLM
   （`LLM_RENDER_BUSY`）。云端优化不受影响。
6. **工具中心新增“提示词助手”**：`#/tools` 增加可用卡片，进入全页
   `#/tools/prompt`；工作台提示词卡片里的“AI 优化”弹窗保留，两者共用同一套
   表单/结果/应用逻辑。工具页可以脱离当前 Spec 独立使用（手动选 H3 模式、时长、
   镜头数、参考标签），也可以“从当前草稿载入”。
7. **首版范围**：五种 H3 视频格式 + 云端/本地双通道 + 依赖引导 + 工具页。
   长视频分窗、故事板逐镜、自动下载 GGUF 模型权重**后置**，不进本版任务与验收。
8. **云端只做自定义端点**：不预置厂商；`baseUrl` / `model` 默认为空，用户填
   OpenAI 兼容地址与模型名。UI 给占位示例，但不会自动填入或覆盖。

---

## 1. 现状与约束

### 1.1 已有能力（本方案要复用的）

| 能力 | 位置 | 复用方式 |
| --- | --- | --- |
| Spec 归一化 / 模式元数据 | `app/spec.py` 的 `MODE_META`、`prepare_spec` | 优化请求直接收整份 Spec，后端归一化后取 mode / frames / refs / firstFrame / lastFrame |
| 提示词分区解析 | `web/src/lib/spec.ts` 的 `splitPrompt` / `SIX_SECTIONS` | 扩展为“基础三字段 + Ref2VA 六字段”两种格式 |
| 校验规则 | `app/validate.py` 的 `_rule_picture_refs`、`_rule_prompt_sections` | 修 V19 的首尾帧标签；扩展 V20 覆盖基础模式 |
| 后台长任务 + SSE | `app/services.py` 的 `EngineService`、`app/events.py` | 依赖安装照抄状态机与节流事件 |
| 断点续传下载 | `app/engine.py` 的 `_download_asset` | 抽到 `app/fetch.py`，依赖安装共用（保留原方法做薄包装，避免测试失效） |
| 安全解压 | `app/util.py` 的 `safe_extract_zip` | 解压 llama.cpp / FFmpeg 包 |
| 子进程无窗口 + Job Object | `app/runner.py` 的 `_JobObject` | 抽到 `app/winjob.py`，渲染与 llama-server 共用 |
| 设置深合并 | `app/config.py` 的 `DEFAULT_SETTINGS` | 新增 `promptAssistant` / `tools` 两节 |
| 引导与设置页 | `web/src/components/Onboarding.tsx`、`web/src/pages/Settings.tsx`、`web/src/pages/Tools.tsx` | 增加“依赖”步骤、“依赖/提示词助手”两个设置分区，以及工具页“提示词助手”卡片 |

### 1.2 必须遵守的仓库不变量

- 不内嵌 tela 动态库、不做 ABI 绑定；llama.cpp 同样只走子进程，**不把 llama.cpp
  链接进 Python**。
- 所有子进程用 argv 列表、`CREATE_NO_WINDOW`、禁止 `shell=True`；`run_capture` 的
  超时/缺失可执行文件约定不变。
- 本地 API 只绑定 `127.0.0.1`，新增端点仍走同源 Cookie / `Origin` 白名单；
  新增 HTML 不用（本方案不加页面）。
- 长操作走后台线程 + SSE，不阻塞 HTTP worker；SSE 只节流推送，不逐 token 刷屏。
- 用户数据不随意删除；安装器的“静默卸载保留用户数据”不能改。
- 不把 API Key、会话 token 写进日志、诊断包或前端错误信息；`_redact()` 已覆盖
  `apikey` / `api_key` 这类键名，但**密钥不放进 `settings.json`**。
- 前端不引入 React Router / 重型 UI 库；样式沿用设计令牌与 `styles.css`。
- 新增运行时依赖必须同步 `requirements.txt`、`TelaDesktop.spec`、打包验证。
  本方案不新增 Python 依赖（`httpx` 已有）。

### 1.3 关键判断（为什么这样做）

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 云端协议 | 只做 OpenAI 兼容 `POST {baseUrl}/chat/completions` | DeepSeek / OpenAI / Moonshot / Ollama / LM Studio 都兼容；不必为每家写 SDK |
| 本地运行时 | 应用托管 `llama-server`，不内嵌 | 与 tela 的“只调子进程”架构一致；升级/替换模型简单 |
| 本地模型目录 | `<models>/llm`（`TELA-MODELS/llm`） | 现有模型根已经允许 `llm` 子目录；不污染 `diffusion_models` / `text_encoders` |
| 模型自动选择 | 最大主 GGUF，排除 `mmproj*` / `dspark*` / 分片非首片 | 用户示例目录里三者并存，只有主模型能直接 `-m` |
| 依赖优先级 | 覆盖 > 全局 PATH > 托管 > 常见位置 | 需求明确“先检查用户是否已全局安装” |
| FFmpeg 注入 | 启动时把托管 `tools/ffmpeg/bin` 前置进进程 `PATH`，并写进 `env_for_engine()` | tela、`media.py`、`doctor` 都通过 `PATH` 找 ffmpeg，改一处全通 |
| 技能注入 | 资源文件 + 运行时拼系统提示词 | 技能是纯文本规范，不需要额外运行时；可离线、可审计 |
| 输出格式 | 模型写内容，应用拼“首行对齐指令” | 对齐指令依赖精确时长/镜头号，模型最容易算错 |
| 密钥 | `config/secrets.json` + `TELA_LLM_API_KEY` 覆盖 | 不把 Key 放进 `settings.json`/诊断包；首版不做 DPAPI |
| 显存 | 本地 LLM 与渲染互斥，渲染前自动卸载 | RTX 5090 32 GB 也放不下 17 GB LLM + DiT 同时跑 |

---

## 2. 范围与非目标

### 2.1 首版范围（P0）

- 设置 / 引导中的 **llama.cpp 与 FFmpeg 依赖检测**：全局/托管/覆盖三种来源，
  版本、路径、CUDA 设备、FFprobe 信息；未安装一键安装、进度、取消、卸载。
- **云端提示词优化**：OpenAI 兼容端点、Key 管理、连接测试、单飞请求、取消。
- **本地提示词优化**：`llama-server` 启停、模型发现、健康检查、空闲卸载、
  与渲染互斥。
- **五种 H3 格式**：T2VA、I2VA、FL2VA、L2VA、Ref2VA；支持“扩写 / 改写 / 润色 /
  中译英”四种动作。
- 工作台提示词卡片内的**优化弹窗**：简短描述 → 预览 → 应用；显示字段完整度与警告。
- **工具中心“提示词助手”全页**（`#/tools/prompt`）：可脱离当前 Spec 独立使用；
  工具页卡片显示可用状态；支持“从当前草稿载入”、复制、下载 `.txt`、
  应用回工作台（写入主草稿并跳转 `#/generate`）。
- 校验与编辑器适配：V19 首尾帧标签、V20 基础三字段、PromptEditor 动态字段。

### 2.2 非目标（本版不做）

- **长视频分窗**（`||` 多段）与**故事板逐镜批量优化**：明确后置到下一阶段，
  不进本版任务、测试与验收。工具页对这两种用途的引导是“先用 T2VA 生成，
  再手动拆分”；接口保留扩展点，见 §6.2。
- 自动下载 Inkling 或其他 GGUF 权重；模型仍由用户放进 `TELA-MODELS/llm`。
- 把 llama.cpp / FFmpeg 打进安装包。
- **云端厂商预设**（DeepSeek / OpenAI 一键填充）；只做自定义端点。
- 原生 Anthropic / Gemini / Bedrock 协议；如需，再加 `ChatProvider` 适配器。
- 流式 token 输出（首版只推阶段与耗时）；提示词历史/收藏；DPAPI 密钥加密。
- 云端提示词优化以外的任何遥测或上传。

---

## 3. 总体架构

### 3.1 模块与职责

```text
┌──────────────────────────── 前端（React） ────────────────────────────┐
│ PromptEditor ── PromptOptimizeDialog ── usePromptOptimize            │
│ Tools ── PromptAssistantPage（#/tools/prompt）── 同一套表单/结果组件  │
│ Settings ── DependencySettings / PromptAssistantSettings             │
│ Onboarding（新增“依赖”步骤）                                          │
└───────────────┬──────────────────────────────────────────────────────┘
                │ 同源 fetch / SSE
┌───────────────▼──────────────────────────────────────────────────────┐
│ app/server.py  只做参数解析、线程池/后台线程调用、JSON 信封           │
│   /api/deps*   /api/llm*   /api/prompt/optimize*                      │
└───────┬───────────────────┬────────────────────┬─────────────────────┘
        │                   │                    │
┌───────▼─────────┐ ┌───────▼─────────┐ ┌────────▼─────────┐
│ app/deps.py     │ │ app/prompts.py  │ │ app/llm_local.py │
│ 检测/安装/卸载  │ │ 单飞编排/修复   │ │ llama-server 管理│
│ app/depservice  │ │ app/prompt_h3   │ │ app/llm_cloud.py │
└───────┬─────────┘ │ 技能/格式/校验  │ └────────┬─────────┘
        │           └───────┬─────────┘          │
┌───────▼───────────────────▼────────────────────▼─────────┐
│ 复用：fetch.py（断点续传）/ util.safe_extract_zip /       │
│ winjob.py（Job Object）/ events.py / config.py / paths.py │
└──────────────────────────────────────────────────────────┘
```

### 3.2 新增文件

| 文件 | 责任 |
| --- | --- |
| `app/deps.py` | 两个依赖的常量、发现、版本/设备探测、安装、卸载、`state.json` |
| `app/depservice.py` | 单飞后台安装线程、进度状态机、SSE 事件 |
| `app/fetch.py` | 通用断点续传下载（从 `engine._download_asset` 抽出） |
| `app/winjob.py` | Windows Job Object 包装（从 `runner._JobObject` 抽出） |
| `app/llm_cloud.py` | OpenAI 兼容客户端、错误映射、usage 解析 |
| `app/llm_local.py` | GGUF 扫描、`llama-server` 生命周期、健康检查、空闲卸载 |
| `app/prompt_h3.py` | 模式矩阵、技能加载、系统提示词、确定性拼装、后处理/校验 |
| `app/prompts.py` | `PromptService`：单飞、取消、阶段事件、云端/本地分派、修复重试 |
| `app/secrets.py` | `config/secrets.json` 的读写与公共视图（只暴露 `keySet`） |
| `resources/skills/h3-prompt-writing/` | `SKILL.md`、`references/base-en.txt`、`references/ref-en.txt`、`SOURCE.md`、`compact.md` |
| `resources/tools/llama.json` | 推荐/最低 build、资产名正则、下载源说明（可选） |
| `web/src/pages/PromptAssistant.tsx` | 工具中心全页 `#/tools/prompt`：输入 / 结果 / 应用 |
| `web/src/components/prompt/PromptAssistantForm.tsx` | 全页与弹窗共用的输入表单（模式、时长、镜头、动作、参考标签） |
| `web/src/components/prompt/PromptResultView.tsx` | 全页与弹窗共用的结果预览（字段、警告、元信息、操作） |
| `web/src/components/prompt/PromptOptimizeDialog.tsx` | 工作台快捷弹窗（薄壳，复用上面两个组件） |
| `web/src/components/settings/PromptAssistantSettings.tsx` | 设置页“提示词助手”分区（云端自定义 / 本地 / 默认值） |
| `web/src/lib/workbenchPrompt.ts` | `applyPromptToWorkbench(text)`：更新内存 Spec 或主草稿并跳转 |

### 3.3 修改文件（摘要）

- 后端：`app/config.py`、`app/paths.py`、`app/server.py`、`app/runner.py`、
  `app/media.py`（如需显式解析）、`app/validate.py`、`app/engine.py`（下载薄包装）。
- 前端：`web/src/lib/types.ts`、`api.ts`、`queries.ts`、`useEvents.ts`、`spec.ts`、
  `router.ts`（新增 `#/tools/prompt` 路由）、`App.tsx`（渲染新页面）、
  `components/Onboarding.tsx`、`components/workbench/PromptEditor.tsx`、
  `components/prompt/PromptOptimizeDialog.tsx`（改为薄壳）、
  `components/settings/DependencySettings.tsx`（新）、
  `components/settings/PromptAssistantSettings.tsx`（新）、
  `pages/Tools.tsx`（新增“提示词助手”卡片）、`pages/PromptAssistant.tsx`（新）、
  `pages/Settings.tsx`、`styles.css`。
- 打包/文档：`TelaDesktop.spec`、`installer/installer.nsi`、`installer/LICENSE.txt`、
  `README.md`、`features.md`、`design.md`、`docs/api.md`、`docs/usage.md`、`AGENTS.md`、
  版本四处。

---

## 4. 依赖检查与安装（llama.cpp / FFmpeg）

### 4.1 数据布局

```text
<data_root>/                         # .devdata（源码）或 %LOCALAPPDATA%\TelaStudio（冻结）
  tools/
    llama/
      <build>/                       # 例如 b12977
        llama-server.exe
        *.dll                        # 含 cudart（如需要）
      state.json                     # {schema, version, build, source, installedAt, assets}
    ffmpeg/
      bin/
        ffmpeg.exe
        ffprobe.exe
      state.json
  downloads/
    tools/
      llama-b12977-bin-win-cuda-13.5-x64.zip
      cudart-llama-bin-win-cuda-13.5-x64.zip
      ffmpeg-release-essentials.zip
      *.part / *.part.json
  config/
    secrets.json                     # 仅提示词助手的 API Key，不进入 settings.json
  logs/
    llama-server-<port>.log
```

新增 `app/paths.py`：

```python
def tools_dir() -> Path: ...
def llama_tools_dir() -> Path: ...
def ffmpeg_tools_dir() -> Path: ...          # tools/ffmpeg
def ffmpeg_bin_dir() -> Path: ...            # tools/ffmpeg/bin
def tools_downloads_dir() -> Path: ...       # downloads/tools
def h3_skill_dir() -> Path: ...              # resources/skills/h3-prompt-writing
def user_secrets_path() -> Path: ...         # config/secrets.json
```

`ensure_runtime_dirs()` 增加 `tools_dir()`、`tools_downloads_dir()`。

### 4.2 发现算法（全局优先）

`DependencyManager.snapshot(refresh=False, deep=False)` 对每个依赖按以下顺序解析：

1. **显式覆盖**：`settings.tools.llamaPath` / `settings.tools.ffmpegPath`。
   - 必须是绝对路径、文件存在、可执行探测通过；失败则 `state="broken"` 并保留
     `detail`，**不回退到其他来源**（用户显式指定时，静默换源更难排查）。
2. **全局 PATH**：`shutil.which("llama-server")` / `shutil.which("ffmpeg")`，
   再解析 `ffprobe`。若命中的路径位于应用托管目录下，则归类为 `managed`，不算全局。
3. **应用托管目录**：扫描 `tools/llama/*/llama-server.exe`（取最高 build）、
   `tools/ffmpeg/bin/ffmpeg.exe`。
4. **常见位置**（仅 Windows，作为最后兜底）：
   - llama：`%LOCALAPPDATA%\Programs\llama.cpp\llama-server.exe`、
     `%USERPROFILE%\scoop\apps\llama.cpp\current\llama-server.exe`、
     `C:\Program Files\llama.cpp\llama-server.exe`。
   - ffmpeg：`C:\Program Files\ffmpeg*\bin\ffmpeg.exe`、
     `%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\**\bin\ffmpeg.exe`、
     `%ChocolateyInstall%\bin\ffmpeg.exe`。

返回结构（`GET /api/deps` 的 `deps`）：

```json
{
  "llama": {
    "key": "llama",
    "label": "llama.cpp",
    "required": false,
    "installed": true,
    "state": "ok",
    "source": "path",
    "path": "D:\\UserApps\\llama-b13171-bin-win-cuda-13.5-x64\\llama-server.exe",
    "version": "b13171",
    "build": 13171,
    "backend": "CUDA",
    "devices": ["CUDA0: NVIDIA GeForce RTX 5090 (32579 MiB, 30991 MiB free)"],
    "compiler": "Clang 22.1.8",
    "detail": "",
    "managed": false,
    "checkedAt": "2026-12-13T03:20:00Z"
  },
  "ffmpeg": {
    "key": "ffmpeg",
    "label": "FFmpeg",
    "required": true,
    "installed": true,
    "state": "ok",
    "source": "path",
    "path": "C:\\Program Files\\ffmpeg-8.0.1-full_shared\\bin\\ffmpeg.exe",
    "version": "8.0.1",
    "ffprobePath": "C:\\Program Files\\ffmpeg-8.0.1-full_shared\\bin\\ffprobe.exe",
    "ffprobeVersion": "8.0.1",
    "features": ["libx264", "nvenc"],
    "detail": "",
    "managed": false,
    "checkedAt": "2026-12-13T03:20:00Z"
  }
}
```

**探测细节**

- llama.cpp：
  - `llama-server --version`（stdout+stderr 合并）解析
    `version:\s*(\S+)\s+\(build\s+(\d+)` 与 `built with (.+) for Windows`；
    目录名 `llama-b(\d+)-...` 作为版本兜底。
  - `deep=True` 时再跑 `llama-server --list-devices`，解析
    `CUDA0: NVIDIA GeForce RTX 5090 (...)`；输出里没有 `CUDA` 则
    `state="broken"`、`detail="未检测到 CUDA 设备"`。
  - 缓存 60 秒；`deep` 结果缓存 5 分钟，避免每次进设置都初始化 CUDA。
- FFmpeg：
  - `ffmpeg -version` 第一行 `ffmpeg version (\S+)`；
  - `ffprobe -version` 第一行；
  - 两者都存在且退出码 0 才算 `installed=true`，缺一个即 `broken`；
  - `features` 从 `configuration:` 行提取 `--enable-libx264`、`--enable-nvenc`、
    `--enable-cuda-llvm` 等少量关键项，不返回整行。
- 可注入 `run_capture` / `which` / `clock`，测试不依赖真实二进制。

### 4.3 安装流水线

`DependencyManager.install(name, emit, cancel)`，后台线程由 `DependencyService` 驱动。

#### llama.cpp

1. **解析发布**：请求 GitHub API
   `GET https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=20`，
   缓存 1 小时；挑选最新的、资产里含 Windows CUDA x64 的 release。
   - 资产正则：
     `^llama-b(\d+)-bin-win-cuda-(\d+\.\d+)-x64\.zip$`
   - cudart 正则：
     `^cudart-llama-b(\d+)-bin-win-cuda-(\d+\.\d+)-x64\.zip$`
   - 选择 CUDA 变体：优先与 `hardware.driverCudaCeiling` **同主版本的最高次版本**
     （CUDA 13.x 的次版本可以在较旧的 13.x 驱动上运行，允许资产次版本高于驱动上限，
     例如驱动上限 13.1 仍可选 13.5）；没有同主版本时，取不超过上限的最高版本；
     仍没有则取最低可用版本并在 `detail` 里说明。
   - 允许 `resources/tools/llama.json` 固定 `testedBuild`；默认 `latest`，
     但不得低于 `minBuild`。
2. **cudart 复用**：若 `PATH`/`System32` 已存在与所选 CUDA 主版本匹配的
   `cudart64_*.dll`，跳过 cudart 下载；否则两个包都下（合计约 700 MB，
   安装前在 UI 里显示预估体积）。
3. **下载**：`fetch.download_resumable(url, dest, expected_sha256=asset.digest, ...)`，
   支持 Range 续传、代理、取消；校验 SHA256，失败删除 `.part` 并报
   `DEP_VERIFY_FAILED`。
4. **解压**：`safe_extract_zip` 到 `tools/llama/.staging/<ts>-<rand>/`；
   cudart 包解压后把 `*.dll` 归一到 `llama-server.exe` 同目录。
5. **冒烟**：在 staging 内执行 `llama-server --version`，再执行
   `llama-server --list-devices`。CUDA 初始化失败时报 `DEP_LLAMA_NO_CUDA`，
   保留日志尾部（30 行）供排查，删除 staging。
6. **落位**：`os.replace(staging, tools/llama/<build>)`；Windows 占用时最多重试 5 次
   （短退避）；跨卷才退回 `shutil.move`。
7. **写状态**：`tools/llama/state.json` 原子写；发布 `dep.changed`。
8. **失败**：删除 staging，保留已下载的 zip 以便重试；**不改变现有可用版本**
   （安装新版本失败时，旧目录仍是发现结果）。

#### FFmpeg

1. 下载 `https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip`
   （主源，约 90 MB）；失败时回退 BtbN：
   `https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip`。
2. 解压到 `tools/ffmpeg/.staging/<ts>/`；在解压树里找 `bin/ffmpeg.exe` 与
   `bin/ffprobe.exe`（允许一层版本目录）。
3. 冒烟：`ffmpeg -version`、`ffprobe -version`；版本号写进 `state.json`。
4. 把 `bin/` 移到 `tools/ffmpeg/bin/`，原子替换；失败保留旧 bin。
5. 记录 `sourceUrl`；UI 明示“第三方构建、未签名”，不声称已做发布者签名校验。

**安装状态机**（与 `EngineService` 同构）：

```text
idle → running → succeeded | failed | cancelled
phase: resolve → download → verify → extract → probe → activate
```

`DependencyService` 同一时间只允许一个安装；`guard_idle()` 抛 `DEP_BUSY`；
取消用 `threading.Event`，下载 chunk 循环与解压条目循环都检查。

### 4.4 PATH 注入（关键）

只装到 `tools/` 不够：tela 的 `ffmpeg`/`ffprobe`、`app/media.py` 的
`shutil.which("ffprobe")`、`tela doctor` 都依赖 `PATH`。因此：

- **启动时**（`app/main.py`，`SettingsStore` 创建之后、`EngineManager` 之前）调用
  `deps.apply_process_path()`：把存在的 `tools/ffmpeg/bin`、`tools/llama/<build>`
  前置到 `os.environ["PATH"]`，去重、不改大小写、保留用户原有 PATH。
- **子进程环境**：`SettingsStore.env_for_engine()` 返回的字典里显式带 `PATH`，
  保证 JobRunner 与 `engine.doctor()` 的子进程也看得到（不依赖进程环境是否被改过）。
- 覆盖路径优先：如果 `tools.ffmpegPath` 指向别处，用它所在目录参与 PATH，
  而不是托管 bin。
- 托管目录只加一次；安装完成/卸载后重新计算（`apply_process_path()` 可重复调用）。

这样用户不需要手工改系统 PATH，也不需要重启应用。

### 4.5 引导与设置 UI

**Onboarding（`web/src/components/Onboarding.tsx`）**

`STEPS` 从 4 步变 5 步：

```text
硬件 → 依赖 → 引擎 → 路径 → 完成
```

- 进入“依赖”步骤时请求 `GET /api/deps?refresh=1`（带 `deep=1`），两张卡片：
  - **llama.cpp（可选）**：已安装 → 绿色 `StatusPill`，显示 `b13171 · CUDA0:
    RTX 5090 · D:\...\llama-server.exe`；未安装 → 黄色提示 + “前往设置安装”按钮。
  - **FFmpeg（渲染必需）**：已安装 → 显示 `8.0.1 · ffmpeg + ffprobe · 路径`；
    未安装 → 红色/黄色提示“未安装 FFmpeg，渲染会失败” + “前往设置安装”。
- “前往设置安装”：
  1. `dismissWizard()` 关闭弹窗；
  2. `onNavigate("#/settings/tools")`；
  3. 不强制把 `ui.onboarded` 置真（用户下次启动仍可完成向导）。
- 不阻断“下一步/完成设置”：依赖缺失只警告，允许先进入主界面。
- “完成”步骤的 `wizard-summary` 增加 `llama.cpp` 与 `FFmpeg` 两行。

**Settings（`web/src/pages/Settings.tsx`）**

新增两个 tab：

```text
general / paths / engine / tools(依赖) / prompt(提示词助手) / appearance / diagnostics / about
```

`#/settings/tools` 与 `#/settings/prompt` 由现有 `settingsHash()` 自动支持，
无需改路由。

`DependencySettings.tsx` 两张卡（llama / ffmpeg），共用：

- 状态徽标：`已就绪` / `未安装` / `不可用`；来源徽标：`全局` / `应用安装` / `手动指定`。
- 信息行：版本、路径（`mono`、`title` 全文）、llama 的 CUDA 设备、FFmpeg 的
  `ffprobe` 与关键特性。
- 操作：
  - `重新检测`（`GET /api/deps?refresh=1`）；
  - `一键安装` / `重新安装`（`POST /api/deps/install`，`force` 见 §7.2）；
  - `取消`（安装中）；
  - `指定路径`（`PathPicker`，写 `tools.*Path`；选完重新检测）；
  - `使用全局版本`（清空覆盖）；
  - `打开目录`（`api.openPath` / `reveal`）；
  - `卸载`（仅 `managed`，`DELETE /api/deps/{name}`）。
- 安装进度条 + 阶段文案（解析发布 / 下载 312 MB / 校验 / 解压 / 冒烟 / 完成），
  来自 SSE；失败时展示 `message` + `detail` 与“重试”。

### 4.6 错误码

| code | HTTP | 含义 |
| --- | --- | --- |
| `DEP_BUSY` | 409 | 已有依赖安装在进行 |
| `DEP_NOT_MANAGED` | 400 | 试图卸载全局/手动指定的依赖 |
| `DEP_ALREADY_INSTALLED` | 400 | 未带 `force` 且已安装 |
| `DEP_DOWNLOAD_FAILED` | 502 | 下载失败/网络中断 |
| `DEP_VERIFY_FAILED` | 502 | SHA256 不符 |
| `DEP_EXTRACT_FAILED` | 502 | 解压失败或缺少预期文件 |
| `DEP_INSTALL_FAILED` | 502 | 冒烟/落位失败（含日志尾部） |
| `DEP_LLAMA_NO_CUDA` | 400 | llama.cpp 冒烟时没检测到 CUDA 设备 |
| `DEP_CANCELLED` | 409 | 用户取消（沿用 `*_CANCELLED` 映射） |

---

## 5. LLM 接入

### 5.1 设置结构

`DEFAULT_SETTINGS` 新增（`schema` 仍为 1，深合并即可兼容旧配置）：

```json
{
  "tools": {
    "llamaPath": "",
    "ffmpegPath": "",
    "preferManaged": false
  },
  "promptAssistant": {
    "provider": "off",
    "cloud": {
      "baseUrl": "",
      "model": "",
      "temperature": 0.6,
      "maxTokens": 4096,
      "timeoutS": 180
    },
    "local": {
      "binaryPath": "",
      "modelPath": "",
      "mmprojPath": "",
      "ctxSize": 16384,
      "gpuLayers": 99,
      "idleMinutes": 10,
      "unloadBeforeRender": true,
      "useMmproj": false,
      "extraArgs": []
    },
    "defaults": {
      "durationSeconds": 5,
      "shots": 1,
      "language": "en",
      "fullGuide": true
    }
  }
}
```

- `provider` 三态：`off`（隐藏/禁用优化入口）、`cloud`、`local`。**互斥由后端校验**：
  `provider=cloud` 时不启动 `llama-server`；`provider=local` 时不读云端 Key。
- `cloud.baseUrl` / `cloud.model` **默认为空，不做厂商预设**；只有用户显式填写后
  才能用云端。占位示例仅用于提示格式，不写入配置。
- `cloud.apiKey` **不在** `settings.json`：见 §5.5。
- `local.modelPath` 为空时自动选 `<models>/llm` 下最大的主 GGUF；
  非空时必须是存在的 `.gguf`，否则 `LLM_MODEL_MISSING`。
- `local.ctxSize` 默认 16384；Ref2VA 的完整指南约 8k tokens，加上输出预算
  4096 仍能放进 16k。设置页允许 4096–131072。

### 5.2 云端（OpenAI 兼容）

`app/llm_cloud.py`：

```python
@dataclass
class ChatResult:
    content: str
    usage: dict[str, int] | None
    model: str
    finish_reason: str
    elapsed_ms: int

class CloudProvider:
    name = "cloud"
    def __init__(self, settings, secrets, *, client_factory=None): ...
    def endpoint(self) -> str: ...          # 规范化 baseUrl
    def chat(self, messages, *, temperature, max_tokens, timeout, cancel) -> ChatResult: ...
```

- **URL 规范化**：去尾部 `/`；已以 `/chat/completions` 结尾则原样；已以 `/v1`
  结尾则拼 `/chat/completions`；否则拼 `/v1/chat/completions`。
- 请求头 `Authorization: Bearer <key>`；`Content-Type: application/json`；
  body `{model, messages, temperature, max_tokens, stream: false}`。
- Key 解析顺序：`TELA_LLM_API_KEY` 环境变量 > `config/secrets.json`。
  环境变量存在时 UI 显示“由环境变量提供”，禁用输入框。
- 错误映射：
  - 401/403 → `LLM_AUTH_FAILED`（400，提示“Key 无效或无权限”）；
  - 404 → `LLM_NOT_CONFIGURED` / `LLM_MODEL_MISSING`（按是否配置了 model）；
  - 429 → `LLM_RATE_LIMITED`（429）；
  - 连接失败 → `LLM_OFFLINE`（502）；
  - 超时 → `LLM_TIMEOUT`（504）；
  - 非 JSON / 无 `choices[0].message.content` → `LLM_BAD_RESPONSE`（502）。
- **取消**：用 `client.stream("POST", ...)` 逐块读，循环内检查 `cancel.is_set()`；
  取消时关闭 stream 并抛 `LLM_CANCELLED`。
- 代理：沿用 `download.proxy`（`httpx.Client(proxy=...)`），与引擎下载一致。
- 不记录请求/响应正文；日志只记 endpoint host、model、耗时、token 数。

### 5.3 本地（llama.cpp）

`app/llm_local.py`：

```python
class LlamaServer:
    def __init__(self, settings, deps, bus, *, popen=subprocess.Popen, clock=time): ...
    def status(self) -> dict: ...
    def start(self, *, wait=False) -> dict: ...
    def ensure_ready(self, timeout: float) -> dict: ...
    def stop(self, *, reason: str = "") -> dict: ...
    def stop_for_render(self) -> None: ...
    def chat(self, messages, *, temperature, max_tokens, timeout, cancel) -> ChatResult: ...
    def list_models(self) -> list[dict]: ...
    def shutdown(self) -> None: ...
```

**模型发现 `scan_llm_models(roots)`**

- 只扫描 `<root>/llm`（不递归到 DiT/VAE 目录），扩展名 `.gguf`。
- 排除：
  - 文件名以 `mmproj` 开头（多模态投影）；
  - 文件名以 `dspark` 开头（草稿/投机解码模型）；
  - 分片名 `*-0000N-of-0000M.gguf` 中 `N != 1` 的片（只把第 1 片当入口）。
- 每个条目返回 `{path, name, sizeBytes, quant, family, mmproj, modifiedAt}`；
  `quant` 从文件名正则 `(Q\d[^.]*|IQ\d[^.]*|BF16|FP16|F16|F32)` 提取；
  `mmproj` 为同目录下 `mmproj*.gguf` 的第一个。
- 排序：`sizeBytes` 降序；默认选第一个。
- 不加入 `app/models.py` 的 `ROLE_DIRS`，避免影响渲染校验与下载计划；
  设置页单独展示（后续若要在资产页管理，再加 `llm` 角色）。
- **非 ASCII 模型路径**：llama.cpp 在 Windows 上对非 ASCII `-m` 路径的兼容性没有
  像 tela 那样验证过。启动前若 `modelPath` 含非 ASCII，显示黄色警告并建议放到
  ASCII 目录；**不做别名/复制**（17 GB 复制不现实），失败时在 `detail` 里给出
  原始路径与日志尾部。

**启动参数**

```text
llama-server.exe
  -m <model.gguf>
  --host 127.0.0.1
  --port <随机空闲端口>
  -c <ctxSize>
  -ngl <gpuLayers>
  -np 1
  --no-ui
  --jinja
  --api-key <每次启动随机 32 位 hex>
  --alias tela-prompt
  [--mmproj <mmproj.gguf>]        # 仅 useMmproj=true
  [用户 extraArgs]
```

- `cwd` 设为 `llama-server.exe` 所在目录（CUDA DLL 搜索）；
- `env` = 当前环境 + 托管 PATH；`creationflags=CREATE_NO_WINDOW`；
- stdout/stderr 重定向到 `logs/llama-server-<port>.log`（每次启动截断）；
- 进程加入 Job Object，应用退出/停止时整棵树终止；
- `--jinja` 失败（模板错误）时自动去掉重试一次，并在状态里标注。

**就绪与信息**

- 轮询 `GET http://127.0.0.1:<port>/health`，200 即 ready；503 继续等；
  默认超时 180 秒（17 GB 模型首次加载可能 30–90 秒）。
- 就绪后 `GET /props` 读取 `n_ctx`、`model_path`；若 `n_ctx < ctxSize`，
  在状态里显示实际值（llama.cpp 会按模型训练上下文截断）。
- 状态结构：

```json
{
  "state": "ready",
  "installed": true,
  "model": "F:\\...\\Inkling-2-Mini-UD-Q4_K_XL.gguf",
  "modelLabel": "Inkling-2-Mini-UD-Q4_K_XL",
  "quant": "Q4_K_XL",
  "sizeBytes": 17629760736,
  "ctxSize": 16384,
  "actualCtx": 16384,
  "gpuLayers": 99,
  "port": 51234,
  "pid": 12345,
  "loadedAt": "2026-12-13T03:30:00Z",
  "lastUsedAt": "2026-12-13T03:35:00Z",
  "error": null,
  "logPath": "F:\\...\\logs\\llama-server-51234.log"
}
```

**空闲卸载**

- 后台 watchdog 每 30 秒检查；`now - lastUsedAt > idleMinutes` 且无进行中的
  请求 → `stop(reason="idle")`。
- watchdog 同时 `proc.poll()`：进程被外部杀掉/崩溃时状态转 `failed`，
  `error.detail` 带日志尾部；下一次优化请求自动重新启动（最多一次）。
- 卸载前发 `llm.state {state:"stopping"}`；完成后 `{state:"stopped"}`。
- 用户切换 provider、修改模型路径、退出应用时立即卸载。
- 启动失败：状态 `failed`，`error.detail` 带日志尾部 30 行；常见原因
  （显存不足、模型损坏、缺少 CUDA DLL）在 message 里给出可行动提示。

**推理请求**

- `POST http://127.0.0.1:<port>/v1/chat/completions`，
  `Authorization: Bearer <随机 api-key>`，
  body `{model:"tela-prompt", messages, temperature, max_tokens, stream:false}`；
- 超时：本地默认 300 秒（含等待模型加载）；用 stream 读以支持取消；
- 只允许应用自己访问：随机 Key + 127.0.0.1 + 随机端口，不写进日志/前端。

### 5.4 与渲染互斥（核心）

**规则**

1. 本地 LLM `state ∈ {starting, ready}` 时，`POST /api/jobs`、`/api/jobs/batch`、
   `/api/storyboards/*/submit` 仍可入队；但在真正开始渲染前，JobRunner 必须先
   卸载 LLM。
2. 渲染正在运行、或队列里有 `queued` 任务时，本地优化请求直接拒绝：
   `LLM_RENDER_BUSY`（409），“渲染任务进行中/排队中，本地模型暂不可用；
   可切换到云端或等待渲染结束”。云端优化不禁。
3. 卸载顺序：
   `PromptService.cancel_active("render")` → 等待最多 5 秒 →
   `LlamaServer.stop(reason="render")`（Job Object 终止 → 5 秒 → `terminate()`）。
   卸载失败只记录 warning，不阻断渲染（后续 OOM 会走既有诊断）。
4. 渲染结束后不自动重载 LLM；下次优化时懒加载（避免与下一个排队任务抢显存）。

**接入点**

- `JobRunner.__init__` 新增 `before_render_provider: Callable[[], None] | None`；
  在 `_run_one()` 真正构建 argv 之前调用（try/except 只记日志）。
- `AppContext` 注入：

```python
def _before_render(self) -> None:
    self.prompts.cancel_active("渲染任务开始，已停止本地提示词生成")
    self.llm.stop_for_render()

self.runner = JobRunner(..., before_render_provider=self._before_render)
```

- 优化端点启动前检查：

```python
if provider == "local" and (runner.active_job_id() or jobs.count_queued()):
    raise LLMError("LLM_RENDER_BUSY", ...)
```

- `JobStore` 增加 `count_queued()`（SQL `status='queued'`），与 `run_one()` 开头
  重查 `status == "queued"` 的既有逻辑一致。
- 退出顺序（`app/main.py` 的 `finally`）：`ctx.prompts.cancel_active("应用退出")` →
  `ctx.llm.shutdown()` → `ctx.runner.shutdown()` → uvicorn 退出。

**显存提示**

- 设置页在“启动本地模型”旁显示：模型体积、当前空闲显存、tela 渲染的大致需求。
- 若 `gpu.memoryMb - model.sizeBytes` 低于 4 GB，启动前给黄色警告（不阻断）。
- 不伪造精确 KV 缓存估算；只做“模型体积 + 余量”的保守提示。

### 5.5 密钥与安全

- `app/secrets.py`：

```python
class SecretStore:
    def __init__(self, path: Path | None = None): ...
    def llm_api_key(self) -> str: ...
    def set_llm_api_key(self, value: str) -> None: ...
    def clear_llm_api_key(self) -> None: ...
    def public(self) -> dict: ...   # {"llmApiKey": bool}
```

- 文件 `config/secrets.json`，原子写；首版不做 DPAPI，文档明确“本地明文，
  仅当前 Windows 用户可读；可用 `TELA_LLM_API_KEY` 避免落盘”。
- `TELA_LLM_API_KEY` 优先级最高，且永不写回文件。
- `GET /api/settings` 不返回 Key；`GET /api/llm` 只返回 `keySet: true/false`。
- 诊断包 `_redact()` 已覆盖 `apikey`/`api_key` 键名；`secrets.json` 不进入诊断包。
- 云端请求只在用户点击“生成”时发生；UI 首次使用显示一行说明：
  “将把这段简短描述发送到你配置的端点；本地模式不会联网。”
- `baseUrl` 校验：只允许 `http://` / `https://`，拒绝 `file:`、含用户名密码的
  URL、超过 500 字符；允许 `http://127.0.0.1:*`（Ollama/LM Studio）。
- 模型输出只作为文本写入 `prompt.text`，不执行、不解析为命令。
- 提示词正文不写日志、不进诊断包、不建历史库；只有用户点“应用”后才随草稿
  `config/specs/<id>.json` 落盘（沿用现有草稿机制）。

---

## 6. H3 技能与提示词编译

### 6.1 技能植入

**资源**

```text
resources/skills/h3-prompt-writing/
  SKILL.md
  references/base-en.txt
  references/ref-en.txt
  SOURCE.md            # 来源、拷贝日期、各文件 sha256、分发许可说明
  compact.md           # 本方案新增的精简契约（约 2 KB）
```

- 从当前机器 `C:\Users\mailz\.dsh\skills\h3-prompt-writing` 拷贝；`SOURCE.md`
  记录来源、拷贝日期、各文件 sha256，便于升级时比对。
- **已确认允许随应用分发**：技能文件直接提交到仓库并打进安装包；不采用
  “构建时从用户目录拷贝”的备选方案。`SOURCE.md` 写明来源与分发许可，
  `installer/LICENSE.txt` 增加一行归属说明（见 §12）。
- `paths.h3_skill_dir()`：优先 `resource_root()/resources/skills/...`，
  源码模式回退 `app_dir()/resources/skills/...`。
- `TelaDesktop.spec` 的 `datas` 增加 `(str(ROOT / "resources" / "skills"), "resources/skills")`。
- 测试断言：资源存在、`base-en.txt` 含 `integrated_multimodal_description`、
  `ref-en.txt` 含 `subject_definitions`；打包冒烟后 `_internal/resources/skills/...`
  存在。

**加载**

```python
def load_skill(target: str, *, compact: bool = False) -> str:
    # target: T2VA | I2VA | FL2VA | L2VA | Ref2VA
    # compact=True -> compact.md；否则 Ref2VA 用 ref-en.txt，其余用 base-en.txt
```

`SKILL.md` 作为“角色与工作流”说明，参考指南作为“格式与示例”附录；
两者在同一 system message 内拼接，避免多轮系统消息被某些兼容端点丢弃。

### 6.2 模式矩阵

| Spec mode | 条件 | H3 目标 | 说明 |
| --- | --- | --- | --- |
| `t2v` | 无 refs | `T2VA` | 纯文本三字段 |
| `t2v` | 有 refs | `T2VA` + 警告 | 该模式不消费 refs；提示“参考不会写入提示词” |
| `pih3-fast` | — | `T2VA` | 快速采样只影响步数，不影响格式 |
| `i2v` | 有 firstFrame | `I2VA` | 首行固定“fully referenced” |
| `i2v` | 只有 lastFrame | `L2VA` | 兼容用户残留 |
| `fl2va-keyframes` | first+last | `FL2VA` | 首行 `Picture 1/2` 对齐 |
| `fl2va-keyframes` | 只有 first | `I2VA` | 降级并提示 |
| `fl2va-keyframes` | 只有 last | `L2VA` | 降级并提示 |
| `ref2va-swap` / `ref2va-multi` | — | `Ref2VA` | 六段式 |
| `viggle-remake` | — | `Ref2VA` | 视频 guide 用 `<Video 1>` |
| `image-16mp` / `image-4-8mp` | — | 不支持 | 提示“静图模式不使用 H3 视频提示词” |
| `long-video` | — | **后置** | 提示“本版未接入；可在工具中心按 T2VA 生成后手动分窗” |
| `storyboard` | — | **后置** | 提示“本版未接入；可在工具中心逐镜生成后粘贴” |
| `inpaint` / `refmod` / `quantize` | — | 不支持 | 无提示词或非视频 |

**扩写动作**

| action | 输入 | 行为 |
| --- | --- | --- |
| `draft` | 简短描述 | 从零生成完整 H3 提示词 |
| `rewrite` | 现有提示词 | 保留意图与关键细节，重排成目标格式 |
| `polish` | 已是 H3 的提示词 | 只修结构与措辞，不新增剧情 |
| `translate` | 中文提示词 | 译成英文并按目标格式组织；台词/画面文字保留原文 |

**后置扩展点（下一阶段，本版不实现）**

- `long-video`：按 `window_plan()` 的窗口数逐窗调用，每窗一段完整 T2VA，
  用 ` || ` 拼接；需要 `windowFrames` / `overlap` / `frames` 与“第 i/N 窗”的
  上下文，接口已能拿到，后续加 `action="windows"`。
- `storyboard`：逐镜调用，payload 增加 `shot` 与 `prevSummary`；
  `MAX_STORYBOARD_SHOTS` 上限 100，批量时必须限流并显示进度。

### 6.3 系统提示词（模板）

> 说明：以下为模板骨架；实现时用 f-string/占位符填充，**不把用户 brief 拼进
> 系统指令区**（brief 单独作为 user message），以降低提示注入风险。

```text
You are Tela Desktop's MiniMax H3 prompt compiler.

TASK
- Convert the user's brief into ONE production-ready MiniMax H3 prompt.
- Target format: {TARGET}
- Duration: {SECONDS:.2f} seconds ({FRAMES} frames at 24 fps)
- Shots: {SHOTS}
- Description language: English. Preserve dialogue, lyrics, and on-screen text
  in their original language, wrapped as <d>[Language] ...</d>.
- Available reference labels: {LABELS}
  (Only these labels may appear. Never invent <Picture N>, <Video N>,
  <Audio N>, or <Subject N> that are not listed.)

OUTPUT CONTRACT
{FORMAT_CONTRACT}

RULES
- Return the prompt text only. No markdown fences, no preface, no explanation.
- The first shot is [Shot 1] with no timestamp. Later shots start with
  "At MM:SS.mmm, ..." and strictly increasing cut times inside the duration.
- Every shot must describe composition, subjects, environment, action, camera,
  and sound. Avoid plot summaries and abstract words.
- Do not exceed the requested shot count. Do not add timestamps outside
  0.00–{SECONDS:.2f}.
- Do not add music to overall_soundscape; non_diegetic_music is audience-only.
- For Ref2VA, define every label in subject_definitions and keep labels
  consistent across all six sections.
```

`{FORMAT_CONTRACT}` 二选一：

**基础模式（T2VA / I2VA / FL2VA / L2VA）**

```text
Write exactly three fields, in this order, separated by one blank line:
integrated_multimodal_description: ...
overall_soundscape: ...
non_diegetic_music: ...
The application will prepend the keyframe alignment instruction; do not write it.
```

> 注意：I2VA / FL2VA / L2VA 的“首行对齐指令”由后端拼，**不让模型写**；
> 模型只写三个字段。这样 `S.SS` 一定等于 `frames / 24`，不会算错。

**Ref2VA**

```text
Write exactly six sections, in this order, each starting on its own line:
subject_definitions:
summary:
retention_analysis:
detailed_description:
overall_soundscape:
non_diegetic_music:
```

随后拼接 `SKILL.md` + 对应参考指南（完整或 compact）。最后是 user message：

```text
BRIEF
{用户输入}

SPEC CONTEXT
- mode: {spec.mode}
- frames: {frames} / duration: {seconds:.2f}s
- refs: {逐条：<Picture 1> = 文件, 备注}
- keyframes: first={bool}, last={bool}
- audio mode: {spec.audio.mode}

{如果是 rewrite/polish/translate：}
EXISTING PROMPT (keep its intent and concrete details)
{原文}
```

### 6.4 确定性拼装与后处理

`app/prompt_h3.py` 的纯函数：

```python
def target_for(mode: str, spec: dict) -> str | None: ...
def instruction_for(target: str, *, seconds: float, shots: int) -> str: ...
def build_messages(target, spec, brief, action, *, compact, existing="") -> list[dict]: ...
def finalize(raw: str, *, target, seconds, shots, labels) -> PromptResult: ...
def validate_prompt(text, *, target, seconds, shots, labels) -> list[str]: ...
```

**首行指令（逐字取自技能指南，不改写）**

- I2VA：
  `For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.`
- FL2VA：
  `How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; Picture 2 (from Shot N) aligns with the S.SS-second mark of the target video.`
  （`N` = 最后一镜编号，`S.SS` = `seconds` 两位小数）
- L2VA：
  `How the reference pictures align with the target video — <Picture 1> (from [Shot N]) aligns with the S.SS-second mark of the target video.`

其中 `N` 一律取请求的镜头数（最后一镜编号），`S.SS` 取 `frames / 24` 并格式化为
两位小数；两者都由后端计算，不接受模型输出。

**`finalize` 步骤**

1. 去掉 Markdown 代码围栏（``` 与 ```text）。
2. 丢弃第一个字段/第一节之前的寒暄（“Here is the prompt…”）。
3. 字段名归一化：`**Summary**:`、`Summary：`、`SUMMARY :` → `summary:`；
   只保留小写规范名。
4. 按规范顺序重排字段；未知的额外小节丢弃并记 warning。
5. 基础模式：把 `instruction_for(...)` 插到最前面，空一行再接三字段。
6. 合并多余空行，统一 `\n\n`；保留 `[Shot N]` 内部换行。
7. 长度上限 `MAX_PROMPT_CHARS = 16000`：超长时从 `detailed_description` 尾部
   截断到最后一个完整句子，记 warning；不截掉声音字段。
8. 返回：

```json
{
  "text": "...",
  "format": "base" | "ref2va",
  "h3Mode": "T2VA",
  "sections": {"integrated_multimodal_description": "...", "...": "..."},
  "missing": [],
  "warnings": [],
  "charCount": 1234
}
```

### 6.5 质量校验与修复

**校验项**（`validate_prompt`）

- 所有必需字段存在且非空。
- 基础模式：`[Shot 1]` 存在；`[Shot N]` 的 `N` 不超过请求镜头数；
  时间戳严格递增且 ≤ 时长；`<d>` 配对。
- 关键帧模式：后端已拼首行，无需校验模型输出首行；只校验
  `<Picture 1/2>` 不越界。
- Ref2VA：
  - `subject_definitions` 中每个 `<Subject N>` 有定义；
  - 正文出现的 `<Picture N>` / `<Video N>` / `<Audio N>` 都在可用标签内；
  - `retention_analysis` 至少提到每个被跟踪标签一次（warn，不 block）。
- 语言：`integrated_multimodal_description` / `detailed_description` 的 CJK
  比例 > 0.2 时 warn（台词标签内的中文不计）。
- 空字段、重复字段、超过 16k 字符。

**修复重试**

- 仅当 `missing` 非空或字段为空时触发，最多 1 次。
- 第二次请求：

```text
Your previous answer had these defects:
- missing section: overall_soundscape
- <Picture 3> is not an available label

Rewrite the COMPLETE prompt, keep the same content, fix only these defects.
Return prompt text only.
```

- 仍缺字段：返回 `missing` + `warnings`，UI 允许“仍然应用”，但显式标注
  “格式不完整，工作台校验会提示”。

**不做**

- 不让模型自动补参考标签、自动增加镜头、自动编造台词；
- 不把修复结果静默写回用户草稿；必须用户点“应用”。

---

## 7. API 设计

### 7.1 端点表

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/deps?refresh=1&deep=1` | 依赖快照 + 安装状态 |
| POST | `/api/deps/install` | 启动安装（`{name, force?}`） |
| POST | `/api/deps/install/cancel` | 取消安装 |
| DELETE | `/api/deps/{name}` | 卸载托管依赖 |
| GET | `/api/llm` | 云端/本地状态、模型列表、`canOptimize` |
| POST | `/api/llm/start` | 启动本地 llama-server（异步，立即返回 `starting`） |
| POST | `/api/llm/stop` | 停止本地 llama-server |
| POST | `/api/llm/test` | 连接/推理自检（云端发 1 条 ping；本地确保就绪后发） |
| PUT | `/api/llm/credentials` | 写入云端 API Key（`{apiKey}`） |
| DELETE | `/api/llm/credentials` | 清除云端 API Key |
| POST | `/api/prompt/optimize` | 生成/改写提示词 |
| POST | `/api/prompt/optimize/cancel` | 取消当前优化请求（`{requestId}`，可省略表示“取消当前”） |

`docs/api.md` 需同步端点表、错误码表与 SSE 事件。

### 7.2 请求 / 响应

**`POST /api/prompt/optimize`**

```json
{
  "spec": { "mode": "fl2va-keyframes", "output": {"frames": 121}, "firstFrame": "...", "lastFrame": "..." },
  "brief": "雨夜便利店，女侦探推门而入，霓虹映在湿漉漉的地面上",
  "action": "draft",
  "existingPrompt": "",
  "options": {
    "durationSeconds": 5.0,
    "shots": 2,
    "language": "en",
    "fullGuide": true
  }
}
```

- `spec` 走 `prepare_spec` 归一化；后端只读取 mode / frames / refs /
  firstFrame / lastFrame / audio，不写回。
- `options` 可省略，默认取 `promptAssistant.defaults` 与 spec 的 frames。
- `brief` 为空且 `existingPrompt` 也为空 → `PROMPT_EMPTY_BRIEF`（400）。
- `action` 非法 → `PROMPT_ACTION_INVALID`（400）。
- 返回：

```json
{
  "requestId": "p-8f3a2c",
  "prompt": {
    "text": "...",
    "format": "base",
    "h3Mode": "FL2VA",
    "sections": {"integrated_multimodal_description": "...", "overall_soundscape": "...", "non_diegetic_music": "..."},
    "missing": [],
    "warnings": [],
    "charCount": 1543
  },
  "meta": {
    "provider": "local",
    "model": "Inkling-2-Mini-UD-Q4_K_XL",
    "elapsedMs": 18420,
    "usage": {"promptTokens": 0, "completionTokens": 0},
    "finishReason": "stop",
    "repaired": false
  }
}
```

**`POST /api/prompt/optimize/cancel`**

```json
{ "requestId": "p-8f3a2c" }
```

- `requestId` 省略时取消当前唯一的活动请求；
- 没有活动请求返回 `{ "cancelled": false }`，不报错；
- 取消只对云端/本地 HTTP 读取循环与本地等待就绪生效，最多 5 秒内退出。

**`GET /api/llm`**

```json
{
  "provider": "local",
  "cloud": {"baseUrl": "", "model": "", "keySet": false, "endpoint": "", "envKey": false},
  "local": {
    "state": "ready",
    "installed": true,
    "model": "F:\\...\\Inkling-2-Mini-UD-Q4_K_XL.gguf",
    "models": [{"path": "...", "name": "...", "sizeBytes": 17629760736, "quant": "Q4_K_XL", "mmproj": "..."}],
    "ctxSize": 16384,
    "actualCtx": 16384,
    "gpuLayers": 99,
    "port": 51234,
    "pid": 12345,
    "error": null
  },
  "renderBusy": false,
  "queuedJobs": 0,
  "canOptimize": true,
  "reason": ""
}
```

**`POST /api/deps/install`**

```json
{ "name": "llama", "force": false }
```

- `name` 只能是 `llama` / `ffmpeg`，否则 `DEP_NOT_FOUND`（404）。
- 已安装且 `force=false` → `DEP_ALREADY_INSTALLED`（400），`detail` 提示
  “传 force=true 可重新安装/更新”。
- 安装中 → `DEP_BUSY`（409）。

**`PUT /api/llm/credentials`**

```json
{ "apiKey": "sk-..." }
```

- 空字符串表示清除；
- 返回 `{ "keySet": true }`，不回显 Key；
- 环境变量存在时返回 `LLM_ENV_KEY`（400，“已由 TELA_LLM_API_KEY 提供，
  不能在此修改”）。

### 7.3 错误码与 SSE

`_status_for()` 新增：

- 409：`LLM_BUSY`、`LLM_RENDER_BUSY`、`DEP_BUSY`、`DEP_CANCELLED`、
  `LLM_CANCELLED`
- 404：`LLM_MODEL_MISSING`、`DEP_NOT_FOUND`
- 429：`LLM_RATE_LIMITED`
- 504：`LLM_TIMEOUT`、`LLM_LOAD_TIMEOUT`
- 502：`LLM_OFFLINE`、`LLM_UPSTREAM`、`LLM_BAD_RESPONSE`、`LLM_START_FAILED`、
  `DEP_DOWNLOAD_FAILED`、`DEP_VERIFY_FAILED`、`DEP_EXTRACT_FAILED`、
  `DEP_INSTALL_FAILED`
- `LLM_UPSTREAM` 是兜底的“上游 5xx”，只有无法归类到上面几种时才用。
- 400：其余 `LLM_*`、`DEP_*`、`PROMPT_*`

完整新增码：

```text
DEP_BUSY / DEP_NOT_FOUND / DEP_NOT_MANAGED / DEP_ALREADY_INSTALLED /
DEP_DOWNLOAD_FAILED / DEP_VERIFY_FAILED / DEP_EXTRACT_FAILED /
DEP_INSTALL_FAILED / DEP_LLAMA_NO_CUDA / DEP_CANCELLED

LLM_DISABLED / LLM_NOT_CONFIGURED / LLM_NOT_INSTALLED / LLM_MODEL_MISSING /
LLM_START_FAILED / LLM_LOAD_TIMEOUT / LLM_RENDER_BUSY / LLM_BUSY /
LLM_OFFLINE / LLM_AUTH_FAILED / LLM_RATE_LIMITED / LLM_TIMEOUT /
LLM_BAD_RESPONSE / LLM_UPSTREAM / LLM_CONTEXT_TOO_SMALL / LLM_ENV_KEY / LLM_CANCELLED

PROMPT_MODE_UNSUPPORTED / PROMPT_KEYFRAME_MISSING / PROMPT_EMPTY_BRIEF /
PROMPT_ACTION_INVALID
```

**SSE 事件**（`EventBus`，沿用“新连接只回放最近一条 engine.state”的规则，
新事件不重放历史）：

- `dep.install.started` `{name}`
- `dep.install.state` `{name, phase, message, pct, receivedBytes, totalBytes, speedBps}`
- `dep.install.finished` `{name, version}`
- `dep.install.failed` `{name, error}`
- `dep.install.cancelled` `{name}`
- `dep.changed` `{name, installed, source}`
- `llm.state` `{state, model, port, error}`（`stopped|starting|ready|stopping|failed`）
- `prompt.state` `{requestId, phase, message, elapsedMs}`（不包含提示词正文）

节流：安装进度 ≥0.35 秒或 pct 变化 ≥1 才发；`prompt.state` 每阶段最多 1 条。

---

## 8. 前端设计

### 8.1 工作台提示词卡片

`PromptEditor.tsx` 头部按钮区（现有“插入六段骨架”）新增：

```text
✨ AI 优化
```

- 点击打开 `PromptOptimizeDialog`，传入当前 `spec` 与 `onApply(text)`。
- 按钮在 `provider=off` 时仍显示，但弹窗内提示“未启用提示词助手”，并提供
  “去设置”链接；不隐藏入口，避免用户找不到功能。
- `onApply` 只改 `prompt.text`，不改 `prompt.negative`；沿用 `latestSpec()`
  读取最新 Spec，避免覆盖并发编辑。
- 应用后 `setSpec` 会标 dirty，自动保存照常。
- 弹窗是**薄壳**：输入表单与结果预览复用
  `components/prompt/PromptAssistantForm.tsx` / `PromptResultView.tsx`，
  与工具中心全页保持一致；底部提供“在工具中心打开”链接到 `#/tools/prompt`。

**`PromptOptimizeDialog.tsx`**

布局：

```text
┌ 提示词助手 ─────────────────────────────── ✕ ┐
│ [云端 · 未配置] [本地 · Inkling 未加载]        │  ← 状态条，点击去设置
│ 目标：FL2VA · 5.00s / 121 帧 · 2 镜           │
│ ┌ 你的描述 ───────────────────────────────┐ │
│ │ 雨夜便利店，女侦探推门而入…             │ │
│ └─────────────────────────────────────────┘ │
│ [扩写] [改写] [润色] [中译英]  高级 ▾        │
│                              [生成提示词]     │
│ ── 结果 ─────────────────────────────────── │
│ 字段完整度 3/3 · 参考 2 · 1,543 字符         │
│ ┌ integrated_multimodal_description ──────┐ │
│ │ [Shot 1] ...                            │ │
│ └─────────────────────────────────────────┘ │
│ ⚠ 1 条警告                                  │
│ [复制] [在工具中心打开] [重新生成] [应用]     │
└─────────────────────────────────────────────┘
```

- 模式/时长/镜头数默认从 Spec 读，可在“高级”里覆盖。
- 有现有提示词时，“改写/润色”自动把原文传 `existingPrompt`，并显示
  “原文 / 结果”两个只读标签页；应用前二次确认“将覆盖当前提示词”。
- 生成中：阶段文案 + 已用时；本地首次加载显示“正在加载本地模型（首次约
  30–90 秒）”；提供“取消”。
- 结果区按 `sections` 渲染只读卡片；`missing` 用黄色，`warnings` 用列表；
  “应用”在有 `missing` 时仍可用，但按钮文案变“仍然应用”。
- 网络/服务错误：展示 `error.message` + `detail`，按 code 给行动：
  `LLM_NOT_CONFIGURED` → “去设置”；`LLM_RENDER_BUSY` → “等待渲染结束”；
  `LLM_NOT_INSTALLED` → “去安装 llama.cpp”；`LLM_AUTH_FAILED` → “检查 Key”。

### 8.2 设置页

**依赖（`tools`）**：`DependencySettings.tsx`，见 §4.5。

**提示词助手（`prompt`）**：`PromptAssistantSettings.tsx`。

- 顶部三张单选卡：`关闭` / `云端 API` / `本地 llama.cpp`。
  选中一个即禁用另外一组字段（互斥在 UI 与后端同时做）。
- 云端表单（**只做自定义，不做厂商预设**）：
  - `Base URL`、`模型`、`API Key`（password，占位“已保存，留空保持不变”）、
    `Temperature`、`Max tokens`、`超时秒`；
  - `Base URL` / `模型` 默认空；占位示例仅作提示，例如
    `https://api.example.com/v1`、`your-model-name`，**不提供 DeepSeek/OpenAI
    一键填充按钮**，也不在保存时替换用户输入；
  - `测试连接`：显示延迟、模型名、回复前 40 字（不带 Key）；
  - `清除 Key`。
- 本地表单：
  - 依赖状态行：`llama.cpp 已就绪（b13171）` / `未安装 → 去依赖设置`；
  - 模型下拉：`GET /api/llm` 的 `local.models`，显示文件名、量化、体积；
    “刷新”重新扫描；`mmproj` 开关（默认关）；
  - `ctxSize`、`gpuLayers`、`空闲卸载分钟`、`渲染前自动卸载`；
  - 状态卡：`未加载 / 加载中 / 已就绪 / 失败`，显示端口、PID、日志路径；
  - `启动` / `停止` / `测试生成`；
  - 显存提示：模型体积 vs 当前空闲显存。
- 公共默认：`默认时长`、`默认镜头数`、`输出语言`（固定 `en` 并说明）、
  `使用完整技能指南`（高级；关闭时用 compact）。
- 保存走 `PUT /api/settings`；Key 走 `/api/llm/credentials`；保存后
  `invalidateQueries(["llm"])`、`["settings"]`、`["bootstrap"]`。

### 8.3 引导

见 §4.5。`Onboarding` 需要新增 prop `onNavigate`（`App.tsx` 已持有
`navigate`，当前只传 `bootstrap` / `onClose`）。

### 8.4 类型、API 与事件

`types.ts` 新增：

```ts
export interface DepInfo { ... }
export interface DepsEnvelope { deps: { llama: DepInfo; ffmpeg: DepInfo }; install: DepInstallState }
export interface LlmModelInfo { path: string; name: string; sizeBytes: number; quant: string; mmproj: string }
export interface LlmStatus { ... }
export interface PromptSectionResult { ... }
export interface PromptOptimizeResult { ... }
```

`SettingsFile` 增加 `promptAssistant`、`tools`；`Bootstrap` 增加 `deps`、
`depInstall`；`SettingsPublic` 增加 `secrets: { llmApiKey: boolean }`。

`api.ts` 新增：

```ts
deps: (refresh = false) => request<DepsEnvelope>(`/api/deps${refresh ? "?refresh=1&deep=1" : ""}`),
installDep: (name, force = false) => ...,
cancelDepInstall: () => ...,
removeDep: (name) => ...,
llm: () => request<LlmStatus>("/api/llm"),
startLlm: () => ...,
stopLlm: () => ...,
testLlm: () => ...,
saveLlmKey: (apiKey: string) => ...,
clearLlmKey: () => ...,
optimizePrompt: (payload) => ...,
cancelOptimize: (requestId: string) => ...,
```

`queries.ts` 新增：`useDeps(enabled)`（`refetchInterval` 安装中 2 秒）、
`useLlmStatus()`（ready/starting 时 3 秒轮询兜底）、`usePromptOptimize()` mutation。

`useEvents.ts` 新增：

- `dep.*` → `invalidateQueries(["deps"])`、`["bootstrap"]`；完成/失败 toast；
- `llm.state` → `setQueryData(["llm"], ...)` 或 invalidate；
- `prompt.state` → 更新本地“阶段/耗时”（可由 dialog 订阅 store 或 query）。

### 8.5 工具中心“提示词助手”全页（`#/tools/prompt`）

**入口与路由**

- `pages/Tools.tsx` 新增第一张可用卡片“提示词助手”（放在故事板卡片之后，
  RefMod/FaceFix 之前），文案：
  “把一句描述编译成 H3 规范提示词；支持云端与本地模型。”
  卡片右侧显示 `Badge`：`可用` / `需配置`（`provider=off` 时），点击进入
  `#/tools/prompt`。
- `router.ts` 的 `Route` 增加 `{ name: "prompt-assistant" }`；
  `parseHash` 在 `parts[0] === "tools"` 分支里加 `parts[1] === "prompt"`。
- `App.tsx` 增加 `case "prompt-assistant": return <PromptAssistantPage onNavigate={navigate} />`。
- 工作台弹窗底部加一个次要按钮“在工具中心打开”，导航到 `#/tools/prompt`，
  不丢失当前输入（弹窗关闭；工具页可“从当前草稿载入”重新取）。

**页面布局**

```text
┌ 提示词助手 ─────────────────────────────── [云端 · 未配置] [去设置] ┐
│ 说明：把简短描述编译成 MiniMax H3 提示词；本地模式不联网。          │
├───────────────────────────────┬─────────────────────────────────────┤
│ 输入                          │ 结果                                │
│ 目标格式 [T2VA ▾]             │ 字段完整度 2/3 · 1,204 字符         │
│ 时长 [5.0] 秒  镜头 [1]       │ ┌ integrated_multimodal_description┐│
│ 动作 [扩写|改写|润色|中译英]  │ │ [Shot 1] ...                      ││
│ 参考标签（可选）              │ └───────────────────────────────────┘│
│  [Picture 1] [备注____] [x]   │ ⚠ 缺少 overall_soundscape           │
│  [+ 添加参考]                 │ [复制] [下载 .txt] [应用回工作台]   │
│ 首帧 [ ]  尾帧 [ ]            │                                     │
│ ┌ 简短描述 ─────────────────┐ │                                     │
│ │ ...                       │ │                                     │
│ └───────────────────────────┘ │                                     │
│ [从当前草稿载入] [生成提示词] │                                     │
└───────────────────────────────┴─────────────────────────────────────┘
```

**独立使用（不依赖当前 Spec）**

- 目标格式下拉直接给五种：`T2VA / I2VA / FL2VA / L2VA / Ref2VA`。
- 时长（秒）、镜头数手动填；默认取设置里的 `promptAssistant.defaults`。
- 首帧/尾帧是**布尔开关**，只用于决定 `<Picture 1/2>` 标签与首行指令；
  工具页不选真实图片文件——优化器只把“标签 + 备注”发给模型，不发送图片。
- 参考标签列表：`kind`（Picture/Video/Audio）+ `note`（如“女主角参考图”）。
  `Picture N` / `Video N` / `Audio N` 按类型自动编号；不要求对应文件存在。
- 结果“应用回工作台”时只写 `prompt.text`；如果当前草稿没有对应的 refs /
  首尾帧，提示“提示词里的 `<Picture N>` 可能超出草稿素材槽，请在工作台补齐”
  （应用后 V19 会给出明确 block，不静默）。

**从当前草稿载入**

- 优先读 `useWorkbench.getState().spec`；没有则 `GET /api/specs/main`。
- 填充：mode → 目标格式（按 §6.2 映射）、`output.frames` → 时长、refs →
  参考标签（名称取文件名，备注留空）、firstFrame/lastFrame → 开关、
  `prompt.text` → “改写”动作的原文。
- 只填充表单，不自动生成。

**应用回工作台**

- `web/src/lib/workbenchPrompt.ts`：

```ts
export function applyPromptToWorkbench(text: string): boolean {
  // 1. 内存里有 spec：setSpec({...spec, prompt: {...spec.prompt, text}})
  // 2. 否则读 /api/specs/main，patch prompt.text，loadDraft，再 setDraft
  // 3. 返回 false 表示没有主草稿且读取失败（调用方提示“先打开工作台”）
}
```

- 成功后 `onNavigate("#/generate")`，toast “提示词已写入主草稿（未改动模式与素材）”。
- **绝不**在工具页悄悄切换草稿模式或清空 refs；工具页的“目标格式”只影响生成，
  不写回 Spec。

**状态与错误**

- `provider=off`：表单禁用，顶部 CTA “去设置 → 提示词助手”；仍可浏览说明。
- 本地 `state=stopped`：点“生成”先启动并显示加载阶段；`starting` 时按钮显示
  “正在加载模型…”。
- 结果为空/失败：保留输入，显示错误码行动；不把输入清空。
- 页面不持久化历史；刷新即清空（首版不做提示词库）。
- 可访问性：所有控件有 `<label>`/`aria-label`；生成中焦点留在按钮；
  结果区用 `aria-live="polite"` 播报“生成完成/失败”。

---

## 9. 校验与格式兼容

### 9.1 V19：首尾帧也是 `<Picture N>`

现状：`_rule_picture_refs` 只把 `spec.refs` 里的图片/视频算作 `<Picture N>`，
而 I2VA / FL2VA / L2VA 的提示词规范用 `<Picture 1>` / `<Picture 2>` 指首尾帧。
若不修，优化生成的 I2VA 提示词会被自己的校验 **block**。

修改 `app/validate.py`：

```python
def _picture_slots(spec) -> int:
    refs = [ref for ref in spec.get("refs") or [] if ref.get("kind") in {"image", "video"}]
    if refs:
        return len(refs)
    slots = 0
    if spec.get("firstFrame"):
        slots += 1
    if spec.get("lastFrame"):
        slots += 1
    return slots
```

- `refs` 与首尾帧由 V06 保证互斥，所以二选一。
- 编号顺序：仅 first → 1；first+last → 1/2；仅 last → 1。
- 在 `hint` 里补一句“首/尾帧按 Picture 1/2 计入”。
- `PromptEditor` 的引用计数文案同步：“<Picture N> 引用（含首/尾帧）”。

### 9.2 V20：基础模式的 H3 结构

保持规则总数 30，不新增 V31；扩展 `_rule_prompt_sections`：

- `mode.startswith("ref2va")` 或 `mode == "viggle-remake"`：维持现状
  （warn，长度 <200 或字段 <3）。
- 基础视频模式（`t2v`、`pih3-fast`、`i2v`、`fl2va-keyframes`）：
  - 提示词为空 → 不报；
  - 三个字段一个都没有 → `info`，message
    “当前提示词不是 H3 三字段格式”，`fix` 提供插入三字段骨架；
  - 有部分字段 → `info`，列出缺失字段；
  - `i2v` / `fl2va-keyframes` 有首尾帧但提示词缺少 `<Picture N>` → `info`
    “关键帧提示词建议引用 <Picture 1/2>”（不 block，允许用户手写别的写法）。
- 图片模式、故事板、长视频不套用该规则。

这样“30 条规则”的文档口径不变，只更新 V20 的描述与示例。

### 9.3 PromptEditor 三字段

`web/src/lib/spec.ts`：

```ts
export const REF_SECTIONS = [...] as const;      // 现有 SIX_SECTIONS
export const BASE_SECTIONS = [
  "integrated_multimodal_description",
  "overall_soundscape",
  "non_diegetic_music",
] as const;

export type H3Section = (typeof REF_SECTIONS)[number] | (typeof BASE_SECTIONS)[number];
export type H3Format = "ref2va" | "base" | "unknown";

export function detectFormat(text: string): H3Format { ... }
export function splitH3Prompt(text: string): { preamble: string; sections: Record<H3Section, string>; format: H3Format } { ... }
export function joinH3Prompt(...): string { ... }
```

- 保留 `splitPrompt` / `SIX_SECTIONS` 作为兼容导出（故事板/其他调用方），
  内部改调 `splitH3Prompt`。
- `PromptEditor`：
  - 标签“六段式”动态为“六段式”或“H3 三字段”；
  - `sections` 模式按 `detectFormat` 渲染 6 或 3 行；
  - “插入六段骨架”动态为“插入 H3 骨架”，`mergeSkeleton` 按当前格式补；
  - 顶部元信息显示“格式：Ref2VA / H3 基础 / 未识别”。
- 纯文本模式不变。

---

## 10. 文件与任务拆分

> 建议拆 4 个 PR，按 A→B→C→D 顺序；每个 PR 可独立通过测试与 tsc。
> 每个 Task 完成即提交（Conventional Commits），提交前跑该 Task 的测试命令；
> 不把多个不相干的改动塞进同一个 commit。
> 工期估算按 1 名熟悉仓库的开发者：A 3–4 天，B 5–6 天（含工具页），
> C 4–5 天，D 2 天。

### PR A：依赖检查与安装

**Task A1：路径与发现**

- 修改：`app/paths.py`、`app/config.py`、`app/main.py`、`app/media.py`（如需）
- 新增：`app/deps.py`、`tests/test_deps.py`
- 步骤：
  1. 写失败测试：覆盖优先级（override > global > managed > common）、
     managed 路径归类、`ffprobe` 缺失 → broken、llama 版本/设备解析。
  2. 实现 `DepInfo` / `DependencyManager.snapshot()` / `apply_process_path()`。
  3. 在 `main.py` 启动时调用 `apply_process_path()`；`env_for_engine()` 加 `PATH`。
  4. 运行 `python -m pytest tests/test_deps.py -q`。
- 验收：`snapshot()` 在“全局已装”的机器上返回 `source=path` 与版本/路径；
  托管目录被正确归类；`os.environ["PATH"]` 前置且去重。

**Task A2：下载与安装**

- 新增：`app/fetch.py`、`app/depservice.py`、`tests/test_fetch.py`、
  `tests/test_deps_install.py`
- 修改：`app/engine.py`（`_download_asset` 改为 `fetch.download_resumable` 的
  薄包装，保持签名）、`app/deps.py`
- 步骤：
  1. 写失败测试：Range 续传、SHA256 不符、取消清理 `.part`、缓存复用。
  2. 写安装测试：用 `tests/hub_server.py` 提供假 zip（含带版本标记的
     `llama-server.exe` / `ffmpeg.exe` / `ffprobe.exe`），monkeypatch `run_capture`。
  3. 实现 llama/ffmpeg 安装流水线与 `state.json`；失败保留旧版本。
  4. 运行 `python -m pytest tests/test_deps.py tests/test_fetch.py tests/test_engine.py -q`。
- 验收：取消后无 staging 残留；失败后旧版本仍可用；成功后有 `state.json`。

**Task A3：API**

- 修改：`app/server.py`、`docs/api.md`
- 新增：`tests/test_api_deps.py`
- 步骤：
  1. 写失败测试：`GET /api/deps` 形状、`POST install` 409/400、cancel、
     DELETE 仅 managed、bootstrap 含 `deps`。
  2. 在 `AppContext` 构造 `DependencyManager` / `DependencyService`；
     `bootstrap()` 返回轻量快照（不跑 `--list-devices`）。
     新增的 `AppContext` 参数/服务一律给默认值或内部构造，避免 `tests/test_server.py`
     里十几处 `AppContext(...)` 调用全部改写。
  3. `_status_for()` 加 `DEP_*`。
  4. SSE 事件接入。
- 验收：TestClient 下完整走一遍“安装→完成→卸载”；`bootstrap` 不阻塞。

**Task A4：前端依赖 UI**

- 新增：`web/src/components/settings/DependencySettings.tsx`
- 修改：`types.ts`、`api.ts`、`queries.ts`、`useEvents.ts`、`Settings.tsx`、
  `Onboarding.tsx`、`App.tsx`（传 `onNavigate`）、`styles.css`
- 步骤：
  1. 加类型与 API。
  2. `Settings` 加 `tools` tab；四状态（未装/已装/损坏/安装中）与操作。
  3. `Onboarding` 加“依赖”步骤；两张卡；“前往设置安装”。
  4. `pnpm exec tsc --noEmit`、`pnpm build`。
- 验收：全局已装时显示版本/路径/设备；缺失时能跳到 `#/settings/tools`；
  安装进度实时更新；Esc/焦点/键盘可达。

### PR B：云端提示词助手 + H3 技能

**Task B1：技能资源与格式层**

- 新增：`resources/skills/h3-prompt-writing/*`、`app/prompt_h3.py`、
  `tests/test_prompt_h3.py`
- 修改：`app/paths.py`、`TelaDesktop.spec`
- 步骤：
  1. 拷贝技能文件，写 `SOURCE.md`（来源 + sha256）。
  2. 写失败测试：模式矩阵、首行指令逐字、字段顺序、去围栏、缺字段检测、
     标签越界、compact 指南含必需字段。
  3. 实现 `target_for` / `instruction_for` / `build_messages` / `finalize` /
     `validate_prompt`。
  4. `python -m pytest tests/test_prompt_h3.py -q`。
- 验收：五种目标的快照测试通过；I2VA 的首行与技能逐字一致；
  `finalize` 对脏输出（```、`**Summary**：`、寒暄）都能纠正。

**Task B2：密钥与云端客户端**

- 新增：`app/secrets.py`、`app/llm_cloud.py`、`tests/test_llm_cloud.py`
- 修改：`app/config.py`
- 步骤：
  1. 写失败测试：Key 优先级（env > file）、URL 规范化、401/429/超时映射、
     usage 解析、取消。
  2. 实现 `SecretStore` 与 `CloudProvider`；`client_factory` 可注入。
  3. 测试不访问网络（`httpx.MockTransport`）。
- 验收：`GET /api/settings` 不含 Key；`TELA_LLM_API_KEY` 覆盖文件；
  endpoint 兼容 `/v1`、`/v1/`、`/v1/chat/completions`、裸域名。

**Task B3：编排与 API**

- 新增：`app/prompts.py`、`tests/test_prompts.py`、`tests/test_api_prompt.py`
- 修改：`app/server.py`、`docs/api.md`
- 步骤：
  1. 写失败测试：单飞（第二个请求 409）、取消、`missing` 触发一次修复、
     未配置/未安装/不支持模式的错误码。
  2. 实现 `PromptService.optimize()`：解析 provider → 构建 messages →
     调用 → `finalize` → 可选修复 → 返回。
  3. 加 `/api/prompt/optimize`、`/cancel`、`/api/llm`、`/test`、
     `/credentials`；`_status_for()` 加 `LLM_*` / `PROMPT_*`。
  4. SSE `prompt.state`。
- 验收：云端 mock 下返回完整结构；取消返回 `LLM_CANCELLED`；
  并发第二个请求 `LLM_BUSY`。

**Task B4：共用表单/结果 + 工作台弹窗 + 设置**

- 新增：`web/src/components/prompt/PromptAssistantForm.tsx`、
  `web/src/components/prompt/PromptResultView.tsx`、
  `web/src/components/prompt/PromptOptimizeDialog.tsx`、
  `web/src/components/settings/PromptAssistantSettings.tsx`
- 修改：`PromptEditor.tsx`、`Settings.tsx`、`types.ts`、`api.ts`、`queries.ts`、
  `styles.css`
- 步骤：
  1. 类型与 API；`useLlmStatus` / `usePromptOptimize`。
  2. 抽出共用输入表单与结果视图；弹窗只做“薄壳 + 应用确认”。
  3. 设置：provider 三选一、**自定义云端表单（无厂商预设）**、测试连接、
     Key 保存/清除。
  4. `tsc --noEmit`、`pnpm build`。
- 验收：T2VA/Ref2VA 各生成一次并应用；覆盖确认；错误码行动提示正确；
  键盘 Esc 关闭、焦点返回触发按钮；设置页没有一键填充厂商的按钮。

**Task B5：工具中心“提示词助手”全页**

- 新增：`web/src/pages/PromptAssistant.tsx`、`web/src/lib/workbenchPrompt.ts`
- 修改：`web/src/lib/router.ts`（`#/tools/prompt`）、`web/src/App.tsx`、
  `web/src/pages/Tools.tsx`（新增卡片）、`styles.css`
- 步骤：
  1. 路由：`Route` 增加 `prompt-assistant`，`parseHash` 的 `tools` 分支识别
     `prompt`；`App.tsx` 渲染新页面。
  2. Tools 页卡片：可用状态、说明、跳转；`provider=off` 时显示“需配置”。
  3. 页面：左侧表单（目标格式、时长、镜头、动作、参考标签、首/尾帧开关、
     简短描述、“从当前草稿载入”），右侧结果（复用 `PromptResultView`）。
  4. `applyPromptToWorkbench(text)`：只写 `prompt.text`；成功后跳
     `#/generate` 并 toast；不改模式/素材。
  5. 错误与空状态、键盘/`aria-live`、窄窗口布局。
  6. `tsc --noEmit`、`pnpm build`。
- 验收：不打开工作台也能独立生成五种格式；能“从当前草稿载入”；
  应用后回到工作台只改提示词；工具页卡片状态与实际 provider 一致；
  弹窗“在工具中心打开”能跳转。

**Task B6：校验与编辑器格式**

- 修改：`app/validate.py`、`tests/test_validate.py`、`web/src/lib/spec.ts`、
  `PromptEditor.tsx`
- 步骤：
  1. 写失败测试：I2VA 的 `<Picture 1>` 不再被 V19 block；仅 last 时
     `<Picture 1>` 合法；基础模式缺字段报 info；ref2va 行为不变。
  2. 实现 `_picture_slots` 与 V20 扩展。
  3. `spec.ts` 的 `detectFormat` / `splitH3Prompt`；编辑器动态字段。
  4. 测试 + tsc。
- 验收：优化结果应用后 `/api/validate` 不再误报 V19；三字段可分区编辑。

### PR C：本地 llama.cpp

**Task C1：Job Object 抽取与本地管理器**

- 新增：`app/winjob.py`、`app/llm_local.py`、`tests/test_llm_local.py`
- 修改：`app/runner.py`（import 别名，行为不变）
- 步骤：
  1. 写失败测试：模型扫描排除 `mmproj`/`dspark`/分片非首片；最大模型选择；
     参数拼装（`-m/-c/-ngl/--no-ui/--jinja/--api-key`）；启动失败日志尾部；
     空闲停止；状态机。
  2. 抽取 `JobObject`；runner 测试保持全绿。
  3. 实现 `LlamaServer`；`popen`、`clock`、`http` 可注入。
  4. `pytest tests/test_llm_local.py tests/test_runner.py -q`。
- 验收：模型列表正确；启动命令无 shell；停止能杀掉整棵树；
  未安装/模型缺失错误明确。

**Task C2：互斥与生命周期**

- 修改：`app/server.py`、`app/runner.py`、`app/jobs.py`、`app/main.py`
- 新增测试：`tests/test_runner.py`（before_render hook）、
  `tests/test_api_prompt.py`（render busy）
- 步骤：
  1. `JobStore.count_queued()`。
  2. `JobRunner.before_render_provider`，在 `_run_one` 构建 argv 前调用。
  3. `AppContext._before_render` 取消提示词 + 停止 LLM。
  4. 优化端点检查 `active_job_id` / `count_queued`。
  5. `main.finally` 停止 LLM。
- 验收：渲染开始前 LLM 被停止；渲染/排队时本地优化 409；云端不受影响；
  退出无残留 `llama-server`。

**Task C3：本地设置 UI 与 API 完整化**

- 修改：`server.py`（`/api/llm/start|stop|test`）、`PromptAssistantSettings.tsx`
- 步骤：
  1. 启动异步 + `llm.state` SSE。
  2. 状态卡、模型下拉、启动/停止/测试、显存提示。
  3. `tsc`、`build`。
- 验收：首次启动显示加载阶段；就绪后可测试；停止后端口关闭；
  模型路径修改后重新扫描。

### PR D：打包、文档与验证

**Task D1：打包与许可**

- 修改：`TelaDesktop.spec`（resources/skills）、`installer/installer.nsi`
  （卸载删除 `$INSTDIR\tools`）、`installer/LICENSE.txt`（llama.cpp MIT、
  FFmpeg GPL/LGPL、GGUF 模型许可）、`build.ps1`（如资源复制需要）。
- 步骤：
  1. spec 加 datas；确认 `_internal/resources/skills/...` 存在。
  2. NSIS 保留用户数据时删除 `tools`（二进制可重下），不删 `config`。
  3. 许可页加两段第三方说明。
  4. `.\build.ps1 -Clean` + 冒烟。
- 验收：免安装版能读到技能资源；设置页依赖安装可用；卸载后 `tools` 被清理，
  `config/jobs/library/logs` 保留。

**Task D2：文档与版本**

- 修改：`README.md`、`features.md`、`design.md`、`docs/usage.md`、
  `docs/api.md`、`AGENTS.md`、`app/__init__.py`、`web/package.json`、
  `build.ps1` 默认版本、`installer/installer.nsi` 的 `APP_VERSION`/`APP_VERSION4`。
- 内容：
  - README 功能表：本地 LLM 提示词助手 🚧 → ✅；
    网络说明加“云端提示词优化”和“依赖下载”两处；
    第三方组件表加 llama.cpp / FFmpeg。
  - usage：云端/本地配置、显存互斥、依赖安装、故障排查（Key 无效、
    CUDA 设备缺失、模型加载超时、渲染中本地 LLM 被卸载）。
  - api：端点、错误码、SSE。
  - AGENTS：目录图新增文件、§5 不变量（密钥、PATH、互斥）、§8 测试覆盖。
  - 版本 `0.7.0` 四处一致。
- 验收：文档不把“云端模式”说成离线；不把 `--shots` 中文缺陷等旧问题混淆。

**Task D3：验收矩阵**

见 §14。

---

## 11. 测试计划

### 11.1 后端

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_deps.py` | 发现优先级、managed 归类、版本/设备解析、PATH 注入、卸载保护 |
| `tests/test_fetch.py` | Range 续传、SHA256、取消、HTTP 200 回退重下 |
| `tests/test_deps_install.py` | llama/ffmpeg 安装成功、取消、失败保留旧版、CUDA 冒烟失败 |
| `tests/test_prompt_h3.py` | 模式矩阵、首行指令、字段顺序、去围栏、缺字段、标签越界、compact |
| `tests/test_llm_cloud.py` | URL 规范化、Key 优先级、错误映射、usage、取消 |
| `tests/test_llm_local.py` | 扫描/选择、参数、状态机、空闲停止、日志尾部 |
| `tests/test_prompts.py` | 单飞、修复重试、取消、provider 分派 |
| `tests/test_api_deps.py` | 形状、鉴权、安装/取消/卸载、bootstrap |
| `tests/test_api_prompt.py` | 优化、凭据、render busy、模式不支持、错误码 |
| `tests/test_validate.py` | V19 首尾帧、V20 基础字段、ref2va 不回归 |
| `tests/test_server.py` | bootstrap 新键、SSE 事件、错误状态映射 |
| `tests/test_runner.py` | `before_render` 调用时机、失败不阻断、串行不变 |
| `tests/test_config.py`（新） | 新设置默认值/深合并、`env_for_engine` 的 PATH |

测试约定：

- 不依赖 GPU、网络、真实 llama/ffmpeg；假二进制 + `monkeypatch run_capture`。
- 安装测试用 `tests/hub_server.py` 或本地 `http.server` 提供 zip。
- SSE 断言等事件，不靠状态轮询（沿用现有 `_wait_event` 模式）。
- 沙箱跑 pytest 需 `.tmp/aclfix.py` 与 `--basetemp .tmp\pt`（见 AGENTS §8）。

### 11.2 前端

- 无 Vitest/ESLint；至少：
  - `cd web; pnpm exec tsc --noEmit`；
  - `pnpm build`；
  - 手动检查：键盘 Esc/Enter、焦点返回、加载/空/失败状态、窄窗口布局；
  - 工具页：`#/tools` 卡片状态、`#/tools/prompt` 独立生成、从草稿载入、
    应用回工作台后只改 `prompt.text`、弹窗与全页结果一致。
- 不声称前端单测通过。

### 11.3 真实环境冒烟

1. `TELA_DATA_DIR=.tmp\data-prompt python -m app.main --no-window --dev --port 8765`
   → 打开 `http://127.0.0.1:8765`，确认首次向导“依赖”步骤。
2. 全局 llama.cpp / FFmpeg 被识别，信息正确。
3. 云端：配置自定义端点 + Key → 测试连接 → T2VA 生成 → 应用 → `/api/validate` 通过。
4. 本地：选择 `Inkling-2-Mini-UD-Q4_K_XL.gguf` → 启动 → 生成 I2VA →
   应用 → 校验不报 V19。
5. 工具中心：`#/tools` 卡片 → `#/tools/prompt` 独立生成 FL2VA →
   “应用回工作台”只改提示词、模式/素材不变；弹窗“在工具中心打开”可跳转。
6. 本地加载时提交渲染：确认 LLM 被卸载、渲染正常；渲染中再点优化 →
   `LLM_RENDER_BUSY`。
7. 停止 LLM 后端口关闭、进程消失；退出应用无残留。
8. 打包版：`dist\TelaDesktop\TelaDesktop.exe` 能读技能资源、依赖页与工具页可用。

---

## 12. 打包、许可与文档

- **PyInstaller**：`TelaDesktop.spec` 的 `datas` 增加
  `(str(ROOT / "resources" / "skills"), "resources/skills")`；
  如加 `resources/tools/llama.json` 一并打包。
- **NSIS**：
  - 卸载“保留用户数据”分支增加 `RMDir /r "$INSTDIR\tools"`；
  - 不删除 `config` / `jobs` / `library` / `logs`；
  - 许可页（`installer/LICENSE.txt`）加：
    - `h3-prompt-writing` 技能文本：随应用分发，来源与允许分发说明；
    - llama.cpp：MIT，https://github.com/ggml-org/llama.cpp
    - FFmpeg：LGPL 2.1+（核心）/ GPL（gyan/BtbN 构建），按需下载、不再分发
    - GGUF 模型：MiniMax-H3 / Inkling 各自许可，不随包分发
- **README / features.md**：
  - 功能表“本地 LLM 提示词助手”改为 ✅，并注明云端/本地双通道；
  - 工具表新增“提示词助手（`#/tools/prompt`）”；
  - 网络说明改为：引擎、模型、依赖下载 + 用户主动的云端提示词优化；
  - 隐私段落明确“本地模式完全离线”；**不写厂商预设**。
- **features.md / design.md**：补功能边界、模块图、数据布局、工具页路由与
  M6 里程碑；长视频/故事板逐镜标注“后置”。
- **docs/usage.md**：新增“提示词助手”“依赖安装”“显存冲突”三节。
- **docs/api.md**：端点表、错误码、SSE、示例。
- **AGENTS.md**：
  - §1 状态、§3 目录图与前端路由（新增 `#/tools/prompt`）、
    §5 不变量（密钥、PATH、互斥、依赖安装失败不覆盖旧版）、
    §8 测试覆盖、§9 已知缺口；
  - 规则数仍是 30（V20 扩展，不新增规则）。
- **版本**：`0.7.0`，四处同步（`app/__init__.py`、`web/package.json`、
  `build.ps1`、`installer/installer.nsi`）。

---

## 13. 风险与开放问题

### 13.1 风险

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| 基础模式（三字段 + 首行指令）是否被 tela 正确解析未实测 | 生成的提示词可能被引擎忽略/报错 | 首版必须用真实引擎跑一次 T2VA/I2VA/FL2VA 的生成结果；不行则退回纯文本提示，不宣传“格式保证” |
| 工具页“应用回工作台”只写提示词、不改模式/素材 | 工具页选的格式与草稿模式不一致时，用户以为模式也被改了 | 应用后 toast 明确“只写提示词”；结果区显示“目标格式仅用于生成”；V19/V20 会在工作台兜底 |
| 本地 17 GB 模型 + tela 同时跑爆显存 | 渲染 OOM、LLM 被杀 | 渲染前卸载、渲染/排队时拒绝本地优化、启动前余量警告 |
| llama.cpp nightly 资产名/版本变化 | 一键安装失败 | 正则匹配 + 缓存 + `resources/tools/llama.json` 固定测试 build + 手动指定路径 |
| cudart 下载 700 MB | 安装慢/流量大 | 检测系统 CUDA DLL 跳过；UI 显示体积；允许手动指定全局 llama.cpp |
| 小模型不遵守格式/输出中文 | 提示词不可用 | 确定性首行、字段校验、一次修复、显式 warning；不静默应用 |
| 云端 Key 明文落盘 | 本机其他用户/进程可读 | 独立 `secrets.json`、不返回、不进诊断包、支持环境变量；后续 DPAPI |
| GitHub API 限流 | 检测/安装失败 | 1 小时缓存、ETag、错误提示“稍后重试/手动指定” |
| FFmpeg GPL | 许可合规 | 不作为安装包内置，只按需下载；许可页注明 |
| 长请求占用线程 | 并发优化/取消不彻底 | 单飞 + 取消事件 + 300 秒超时；首版不做流式 UI |
| 卸载误删用户数据 | 数据丢失 | `tools` 是应用二进制；`config/jobs/library/logs` 保留；测试覆盖 |

### 13.2 已确认 / 仍需确认

**已确认（2026-12-13，不再讨论）**

1. 技能允许随应用分发，直接打包。
2. 云端不做厂商预设，只做自定义 OpenAI 兼容端点。
3. 长视频分窗、故事板逐镜后置；工具中心新增“提示词助手”全页。
4. 按本方案 PR A → D 执行。

**仍需确认**

1. **输出语言**：技能要求描述用英文、台词保留原文；是否接受？
   方案默认 `en`，不提供中文描述开关（只做 `translate` 动作）。
2. **密钥是否首版就上 DPAPI**：方案首版明文 + 环境变量；如需 DPAPI，
   增加 `crypt32` 调用与迁移逻辑。
3. **本地模型是否允许应用自动下载**：方案不做；用户自行放入 `llm/`。

---

## 14. 验收标准

### 14.1 依赖

- [ ] 全局已安装 llama.cpp：设置/引导显示 `b<build>`、CUDA 设备、路径，
      不需要下载；`source=path`。
- [ ] 全局未安装：显示“未安装”与“前往设置安装”；设置页可一键安装、
      显示下载进度、可取消；完成后 `source=managed`。
- [ ] FFmpeg 同样；且安装后 tela 渲染与 `media.probe_video` 能找到 `ffprobe`，
      无需用户改系统 PATH 或重启。
- [ ] 卸载只允许托管版本；全局/手动指定的卸载按钮不可用。
- [ ] 安装失败不破坏已有可用版本；错误带可行动 detail。

### 14.2 云端提示词

- [ ] 配置自定义 OpenAI 兼容端点 + Key，`测试连接` 成功；设置页没有
      厂商一键填充按钮，`baseUrl` / `model` 默认空。
- [ ] 一句简短描述 → T2VA 三字段、Ref2VA 六段、I2VA/FL2VA/L2VA 首行指令
      与技能逐字一致。
- [ ] 结果预览显示字段完整度/警告；“应用”后草稿变 dirty 并自动保存。
- [ ] 覆盖已有提示词前有确认；取消不会写入。
- [ ] Key 不出现在 `GET /api/settings`、日志、诊断包或错误详情。

### 14.3 本地提示词

- [ ] 模型下拉能列出 `TELA-MODELS/llm/**/*.gguf`，默认选
      `Inkling-2-Mini-UD-Q4_K_XL.gguf`，不列 `mmproj` / `dspark`。
- [ ] 启动显示加载阶段，就绪后可生成；停止后进程与端口消失。
- [ ] 空闲 10 分钟自动卸载（可配置）。
- [ ] 本地加载/就绪时提交渲染：LLM 被自动卸载，渲染正常。
- [ ] 渲染运行/排队时点本地优化：409 `LLM_RENDER_BUSY`，文案可行动；
      云端优化仍可用。
- [ ] 未安装 llama.cpp / 模型缺失 / 启动失败：错误码与提示正确。

### 14.4 工具中心

- [ ] `#/tools` 出现“提示词助手”可用卡片；`provider=off` 时显示“需配置”，
      点击进入 `#/tools/prompt` 并给出设置入口。
- [ ] 工具页可脱离工作台独立生成 T2VA / I2VA / FL2VA / L2VA / Ref2VA；
      不要求选择真实素材文件。
- [ ] “从当前草稿载入”能带入模式、时长、镜头、参考标签与首/尾帧开关。
- [ ] “应用回工作台”只写 `prompt.text`，模式/素材/负面提示词不变；
      跳转 `#/generate`，草稿自动保存。
- [ ] 工作台弹窗“在工具中心打开”能跳转；弹窗与全页生成结果一致。
- [ ] 长视频/故事板不在本版验收内（按已确认决策后置）。

### 14.5 质量门

- [ ] `python -m pytest -q` 全绿（新增测试计入）。
- [ ] `cd web; pnpm exec tsc --noEmit` 通过；`pnpm build` 通过。
- [ ] `.\build.ps1 -Clean` 完整打包 + 冒烟通过；安装包含技能资源。
- [ ] 安装版：卸载保留 `config/jobs/library/logs`，删除 `tools` 与 `engines`。
- [ ] 文档：README/features/design/usage/api/AGENTS 与实现一致；
      不把云端模式描述成离线；不把未做的长视频/故事板逐镜写成已做。

---

## 15. 附：关键类型与接口草案

> 以下是给实施者的“形状约定”，不是最终代码；字段名在实现时保持一致即可。

```python
# app/deps.py
@dataclass
class DepInfo:
    key: str
    label: str
    required: bool
    installed: bool
    state: str            # ok | missing | broken
    source: str           # override | path | managed | none
    path: str
    version: str
    detail: str
    managed: bool
    extra: dict[str, Any]

class DependencyManager:
    def snapshot(self, *, refresh: bool = False, deep: bool = False) -> dict[str, DepInfo]: ...
    def install(self, key: str, *, emit, cancel) -> DepInfo: ...
    def uninstall(self, key: str) -> None: ...
    def tool_env(self) -> dict[str, str]: ...
```

```python
# app/llm_local.py
@dataclass
class LlmModel:
    path: Path
    name: str
    size_bytes: int
    quant: str
    family: str
    mmproj: Path | None

def scan_llm_models(roots: list[Path]) -> list[LlmModel]: ...
```

```python
# app/prompts.py
class PromptService:
    def optimize(self, spec: dict, brief: str, action: str, options: dict,
                 *, request_id: str, cancel: threading.Event) -> dict: ...
    def cancel_active(self, reason: str) -> None: ...
    def cancel(self, request_id: str) -> None: ...
```

```ts
// web/src/lib/types.ts（新增）
export type PromptAction = "draft" | "rewrite" | "polish" | "translate";
export type H3Mode = "T2VA" | "I2VA" | "FL2VA" | "L2VA" | "Ref2VA";

export interface PromptOptimizeResult {
  requestId: string;
  prompt: {
    text: string;
    format: "base" | "ref2va";
    h3Mode: H3Mode;
    sections: Record<string, string>;
    missing: string[];
    warnings: string[];
    charCount: number;
  };
  meta: {
    provider: "cloud" | "local";
    model: string;
    elapsedMs: number;
    usage?: { promptTokens?: number; completionTokens?: number };
    finishReason: string;
    repaired: boolean;
  };
}
```

---

## 16. 本次方案更新记录（2026-12-13）

按用户确认的四点更新：

1. **技能分发**：`h3-prompt-writing` 允许随应用分发；`resources/skills/...`
   直接入库并打进包，增加 `SOURCE.md` 与许可页归属；删除“授权未定/构建时拷贝”
   的备选分支与风险项。
2. **云端预设**：删除 DeepSeek/OpenAI 一键填充；设置页只做自定义
   OpenAI 兼容端点，`baseUrl` / `model` 默认空；验收改为“自定义端点”。
3. **范围调整**：长视频分窗、故事板逐镜明确后置到下一阶段，不进本版任务、
   测试与验收；工具页对这两种用途只给“先生成 T2VA 再手动拆分”的引导。
4. **工具中心**：新增 `#/tools` “提示词助手”卡片与全页 `#/tools/prompt`；
   新增 `PromptAssistant.tsx`、共用 `PromptAssistantForm` / `PromptResultView`、
   `applyPromptToWorkbench()`；工作台弹窗改为薄壳并加“在工具中心打开”；
   新增 Task B5 与 §8.5、§14.4 验收。

## 17. 实施结果（2026-12-13）

- **PR A**：`app/deps.py` / `app/depservice.py` / `app/fetch.py`；`tools/` 检测、安装、
  取消、卸载；`PATH` 注入；设置「依赖」与首次向导「依赖」步骤。
- **PR B**：`resources/skills/h3-prompt-writing`（技能 + compact）；`app/prompt_h3.py`
  / `app/llm_cloud.py` / `app/prompts.py` / `app/secrets.py`；`/api/prompt/optimize`
  与 `/api/llm`；工作台弹窗、`#/tools/prompt`、设置「提示词助手」；V19 首尾帧与
  V20 三字段。
- **PR C**：`app/llm_local.py` / `app/winjob.py`；真实 llama-server 启停、模型扫描、
  空闲卸载；`JobRunner.before_render_provider` 在渲染前卸载本地模型；渲染/排队时
  `LLM_RENDER_BUSY`。
- **PR D**：`TelaDesktop.spec` 打包技能；NSIS 卸载清 `tools`；许可页；README /
  features / design / usage / api / AGENTS / history 更新；版本 `0.7.0`。

验证：

- `pytest` **850 passed**；`tsc --noEmit` 通过；Vite build 通过。
- `build.ps1 -SkipWeb`：`dist\TelaDesktop` 45.1 MB、冒烟 health `0.7.0`；
  `dist\TelaDesktop-Setup-0.7.0.exe` 21.6 MB；技能资源在
  `_internal\resources\skills\h3-prompt-writing`。
- **真实本地链路**：`llama-server b13171` + `Inkling-2-Mini-UD-Q4_K_XL.gguf` 启动、
  `/v1/chat/completions`、`PromptService` 本地生成 T2VA 均通过。
- **云端链路**：mock OpenAI 端点 → `PromptService` T2VA 通过。

仍未验证/后置：

- 生成的 H3 提示词交给真实 tela 渲染（方案 §6 的验收门）；
- 17 GB 本地模型与 tela 同时占用显存的真实 OOM 边界；
- 长视频分窗、故事板逐镜批量生成（已确认后置）。

---

**方案结束。** 实施时按 PR A → B → C → D 推进；每个 PR 结束都跑
`pytest` 与 `tsc`，涉及打包的 PR 再跑 `build.ps1 -Clean` 冒烟。
