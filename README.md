> 🌐 语言 / Language: **简体中文** ([README.md](README.md)) · [English](README.en.md)

# TelaDesktop-v100（非官方 V100 分支）

> 本项目是 [mailzwj/TelaDesktop](https://github.com/mailzwj/TelaDesktop) 的 **V100 sm70 定制分支**（应用版本 `0.16.0`），与上游社区客户端无官方关联。内核请配套 [xtanqn/tela-v100](https://github.com/xtanqn/tela-v100) 的 sm70/CUDA 12.8 发布包（引擎版本 `0.5.25`）；两个项目均保留各自上游许可（客户端 Apache-2.0，引擎 BUSL-1.1）。

Tela Desktop 是 [tela](https://github.com/sfumato-ai/tela) 推理引擎的 Windows 桌面工作台。
它把 tela 的命令行能力翻译成一套本地 GUI：硬件检测、引擎安装与回滚、生成工作台、任务队列、
模型资产与下载中心、作品库与诊断，全部跑在本机，**没有遥测、不上传任何用户数据**
（联网只发生在：检查/下载 tela 引擎、从 Hugging Face 或其镜像下载模型权重、按需下载
llama.cpp / FFmpeg，以及**你主动使用云端提示词助手 / 素材理解**时把简短描述、参考图片或
视频抽帧发到你配置的端点；本地 llama.cpp 模式完全离线）。

目前已接通的 CLI 能力是 `render`（含 `render --shots` 的故事板整板渲染）、`refmod`、`doctor`
与 `serve`（本地服务控制台）。`quantize` 还没有 GUI（Spec 层能生成合法 argv）。工具页
`#/tools` 有故事板编辑器、提示词助手、RefMod 构建器（含批量创建 / 外部导入）与局部重绘 / FaceFix，
工作台提示词卡片有可搜索的片段库，配音页有按 `--dub` 规范改写现有描述的 AI 优化；服务页 `#/serve`
可启动 / 停止 `tela serve`、查看 `/health`、释放显存并浏览端点。

- 当前版本：`0.13.102`（V100 sm70 专版分支；官方基线为 `0.13.0`）（0.10.0 交付提示词库 C07 / RefMod F05；0.10.1 补任务详情采样预览并居中；0.10.2 新增素材槽「从作品库选」与提示词助手「素材理解」；0.11.0 把受管引擎升级到 tela 0.5.22，并一并交付引擎适配复核修复、故事板串接、`:prompt`、RenderSpec 复现/回放、guidance/slg/dial、`--extend` 续写与 `--dub` 配音；0.12.0 接入 tela 0.5.20+ 的 SelfLift 两段式 `--latent-upscaler`，新增规则 33 `V33`；0.12.1 把任务详情采样预览升级为 tela 0.5.22 的 TAEH3 实时预览，支持 ANSI / Kitty 双通道与可下载解码器，同版本重打包修复 SOCKS / 无 scheme 代理导致的下载失败；0.12.2 支持 tela 0.5.21+ 直接加载未剪枝 Comfy-Org H3 检查点，含布局探测、引擎版本门、`quant.dit` 自动对齐与入队前拦截，并在同版本重打包中补 `--dub` 配音提示词规范与配音页 AI 优化；0.13.0 交付局部重绘 / FaceFix：`#/tools/inpaint` 独立工具页、`app/inpaint.py`、规则 34 `V34` 与 `POST /api/inpaint/mask`，`inpaint` 退出工作台模式选择器）
- 平台：Windows 10/11 x64（NVIDIA RTX 30/40/50 系 `sm_86` / `sm_89` / `sm_120` / `sm_121`；Tesla V100 `sm_70` 需 V100 专版内核，详见 [`docs/v100-profile.md`](docs/v100-profile.md)）
- 形态：单实例桌面进程，WebView2 窗口 + 本地 FastAPI，SPA 与 API 同源

页面级使用说明（工作台、队列、引擎更新、客户端自更新、启动排障、已知限制）见
[`docs/usage.md`](docs/usage.md)；本地 API 的完整端点表见 [`docs/api.md`](docs/api.md)。

## 界面预览

![Tela Desktop 任务队列页：已完成任务、运行信息与视频产物预览](docs/preview.png)

任务队列页：左侧是工作区导航与硬件 / 引擎状态，中间是任务列表，右侧是选中任务的
状态、运行信息、日志与产物预览。图片显示缩略图，视频可直接播放；完整参数与一键复现
在作品库。

## 快速开始（开发）

要求：

- Windows 10/11 x64
- Python 3.12+（开发环境使用 3.14）
- Node.js 18+，pnpm 10+
- Microsoft Edge WebView2 Runtime（Win11 通常已内置）

安装依赖：

```powershell
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt   # pytest
cd web
pnpm install
```

启动后端 + WebView2：

```powershell
python -m app.main
```

前端热更新开发（后端固定 8765，Vite 代理 `/api`）：

```powershell
python -m app.main --no-window --dev --port 8765
cd web
pnpm dev
```

链接本机已有的 tela（只读，不参与版本管理）：

```powershell
python -m app.main --engine-dir "F:\Workspace\tela-windows-x86_64"
```

其他入口：

```powershell
python -m app.main --browser        # 默认浏览器模式
python -m app.main --no-window      # 只跑 API
python -m app.main --no-window --host 0.0.0.0 --port 8800   # 局域网访问（仅可信内网）
python -m app.main --smoke-test     # 启动、健康检查、退出
python -m app.main --smoke-test --smoke-out build\smoke.json
```

默认只监听 `127.0.0.1`。传 `--host 0.0.0.0`（或设 `TELA_BIND`）会让 UI 暴露到内网，
此时还需用 `TELA_ALLOW_ORIGINS` 登记浏览器实际使用的来源（如 `http://192.168.1.6:8800`），
否则写操作会被 CSRF 校验拒绝。`--host` 只能与 `--no-window` / `--browser` 搭配：窗口模式
始终加载本机地址，在那里绑定内网地址会被拒绝并退出，避免「端口已对外开放但界面无提示」。
**仅限可信内网**：接口不带 TLS，任何能连上该端口的设备
访问首页即获得会话凭证；请用防火墙把来源限制在固定网段。详见 `docs/usage.md`。

源码模式的数据目录是仓库下的 `.devdata/`，可用 `TELA_DATA_DIR` 覆盖。

## 测试

```powershell
python -m pytest -q
```

测试使用假的 `tela.exe` 与 monkeypatch 的 `run_capture`，不需要下载约 600 MB 引擎，
也不需要 GPU 或网络。`tests/conftest.py` 的 `make_engine_zip()` 会生成带假 `tela.exe`
的 release 结构。

当前覆盖范围：

- **引擎**：安装 / 升级 / 单备份回滚 / 删除保护 / 外部只读；zip 路径穿越、绝对路径、
  符号链接拒绝；缓存复用、失败保留缓存、移动锁重试。
- **基础设施**：设置深合并、API 鉴权、bootstrap 形状、诊断 zip、SPA 托管、SSE 重放。
- **Spec 与校验**：归一化与恶意输入防护、模型扫描、命令构建与预览、34 条校验规则。
- **工作台**：草稿存储（id 校验、体积上限、损坏容忍、往返）、媒体探测（PNG/JPEG/GIF/BMP
  头解析）、预览白名单（允许根、原生选择记忆、跨根拒绝、草稿引用回灌）。
- **任务**：进度解析（不伪造、不越界）、失败诊断（15 类映射 + 未知回退 + 取消退出码）、
  任务存储（快照 / 日志分页 / 恢复 / 索引重建 / 并发读写不 404 / UTC 耗时）、JobRunner
  （成功 / OOM / 参数错 / 取消 / 串行 / 缺引擎 / 重试 / 阻断 / 事件 / 关闭清理）。
- **作品库**：增量扫描、幂等、隐藏文件跳过、缺失清理、收藏标签、旁车、spec 往返、
  路径白名单；files API 的 Range 206、缩略图缓存命中、非图片 415、越权 403。
- **M2 增量**：显存 / 耗时预估的单调性与上限分级、批量 seed 的序列与上限夹取、
  引擎互斥 5 个端点全部 409、阻止休眠、keepZip、脚本导出。
- **M3 增量（下载中心）**：清单解析与非法条目拒绝、推荐包阈值、下载后 MD5（ETag）与
  SHA256 校验、Range 续传、镜像切换仍续传、revision 变更重新开始、服务器忽略 Range 时清空重下、
  4xx 不重试、断网重试、暂停保留字节、取消删除 `.part`、已存在不再下载、目标不可写提前失败，
  以及下载 API 的形状、整包下载、排队取消、404 / 400。
- **M5 增量（故事板）**：`--shots` 时 argv 不含 `--prompt` / `--prompt-neg`、镜头白名单清洗与
  `prev` 丢弃、`StoryboardStore` 往返 / 损坏容忍 / id 校验 / 超体积 / 排序、`V30` 各分支、
  `preflight` 的求和估算、8 条故事板端点与 `import` 的格式校验、整板入队写出
  `assets/storyboard.json`。

改前端后至少运行：

```powershell
cd web
pnpm exec tsc --noEmit
pnpm build
```

`pnpm build` 会先跑 `tsc --noEmit` 再跑 Vite。注意在 PowerShell 中直接管道到
`Select-Object` 可能把 stderr 当成错误并让 `$LASTEXITCODE` 看起来是 1；需要可靠退出码时用
`pnpm build; $LASTEXITCODE` 或 `cmd /c pnpm build`。

> 沙箱环境下 `python -m pytest` 可能因临时目录 ACL 直接报 `PermissionError: [WinError 5]`
> （pytest 按 `mode=0700` 建目录）。这不是代码问题；以完整权限运行，或用
> `--basetemp` 指向可访问的位置。

## 打包与构建

```powershell
.\build.ps1                                  # 前端 + 应用 + NSIS 安装包
.\build.ps1 -SkipWeb                         # 复用 web\dist
.\build.ps1 -SkipApp                         # 复用 dist\TelaDesktop，只重打安装包
.\build.ps1 -EngineDir "F:\Workspace\tela-windows-x86_64"  # 内置该 tela 引擎
.\build.ps1 -NoInstaller                     # 只出 dist\TelaDesktop
.\build.ps1 -Clean                           # 清理后重建
```

产物：

- `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版
- `dist\TelaDesktop-Setup-<version>.exe` —— NSIS 安装包
- `F:\TelaStudio-发布\...` —— 工作区外的发布副本（便于直接双击安装，可用
  `TELASTUDIO_RELEASE_DIR` 覆盖）

说明：

- `build.ps1` 会校验 `-Version`、`app/__init__.py`、`web/package.json` 三处版本一致，
  并生成 PyInstaller 版本资源 `build\version_info.txt`。改版本时四处（含 NSIS 的
  `APP_VERSION` / `APP_VERSION4`）一起改。
- 不传 `-EngineDir` 时安装包不内置引擎（约 20 MB），首次启动在「设置 → 引擎」下载。
- 传入 `-EngineDir` 时会把整个引擎复制到 `build\payload\engines\tela\versions\<ver>`，
  安装包提供「内置 tela 引擎」可选组件。
- `installer\installer.nsi` 与 `build.ps1` 必须保持 **UTF-8 with BOM**。
- 当前沙箱环境下 makensis 直接从工作区运行会报 mmap / 输出文件错误；构建脚本会把
  NSIS 复制到系统临时目录后运行，产物仍输出到 `dist\`。
- 构建前先关闭正在运行的 `TelaDesktop.exe`，否则删除 `dist\TelaDesktop` 时日志文件被占用。
- `dist\`、`build\`、`web\dist\`、`.devdata\`、`web\node_modules\` 都是生成物，已在
  `.gitignore` 中，不要手改。

## 目录与数据

源码：

```text
app/                 FastAPI 后端、引擎管理、任务运行器、窗口/对话框
  main.py            入口：参数、单实例、启动 uvicorn、WebView2 窗口
  server.py          FastAPI 工厂、鉴权中间件、REST、SSE、SPA、诊断 zip
  spec.py            模式元数据、默认值、归一化与自动吸附
  validate.py        34 条硬约束规则（含故事板 V30 / RefMod V31 / V32 / SelfLift V33 / 局部重绘 V34）、Issue 分级与修复建议
  command.py         Spec → tela argv、命令预览与 .ps1/.bat 格式化
  models.py          模型根扫描、角色分组、精度推断、缺失检测
  manifest.py        模型下载清单（resources/models/manifest.json）解析、URL 与推荐包
  downloader.py      单文件断点续传（.part / .part.json、Range、ETag / SHA256、重试）
  downloads.py       下载中心服务：并发 2 的队列、暂停 / 继续 / 取消、SSE 事件
  engine.py          引擎发现/下载/校验/解压/落位/激活/回滚/删除/doctor
  runner.py          串行 JobRunner：子进程 + Job Object、日志流、进度、取消
  preview.py         TAEH3 / ANSI 半块 / Kitty APC → PNG 的实时预览解码（标准库 zlib，无新依赖）
  jobs.py            任务索引（SQLite）+ job.json 快照 + run.log + 启动恢复
  library.py         作品库索引、元数据旁车、收藏标签、一键复现 spec
  thumbs.py          GDI+ / ffmpeg 缩略图渲染 + 按 path/mtime/size 的磁盘缓存
  estimate.py        显存 / 耗时预估
  services.py        后台安装线程、进度状态机、SSE 事件
  serve.py           tela serve 生命周期：启动 / /health 轮询 / 释放显存 / 停止 / 日志
tests/               pytest（不依赖真实引擎或 GPU）
web/                 React 18 + TypeScript + Vite 前端
  src/pages/         Overview / Generate / Queue / Library / Assets / Presets / Tools（工具）/ Storyboard（故事板编辑器）/ Serve（tela serve 控制台）/ Settings
  src/components/storyboard/  镜头卡片、镜头列表、时间轴、故事板底栏、模型卡
  src/components/    AppShell、workbench/、queue/、library/、settings/
  src/lib/           api.ts、queries.ts、spec.ts、router.ts、useEvents.ts
  src/stores/        Zustand：ui / live / toasts / workbench
installer/           NSIS 脚本、许可证、图标、版本资源模板
docs/                api.md（端点表）、usage.md（使用与排障）
build.ps1            构建流水线
TelaDesktop.spec     PyInstaller 配置（onedir、windowed）
main.py              PyInstaller 入口（窗口版异常落盘）
```

前端路由是手写 hash 路由（不引入 React Router）：

| 路由 | 页面 |
| --- | --- |
| `#/` | 总览 |
| `#/generate` | 生成工作台 |
| `#/queue`、`#/queue/<jobId>` | 任务队列 |
| `#/library`、`#/library/<itemId>` | 作品库 |
| `#/assets`、`#/assets/downloads` | 模型资产（后者展开下载中心） |
| `#/presets` | 配方库 |
| `#/tools` | 工具页（故事板、提示词助手、RefMod、局部重绘均可用） |
| `#/tools/storyboard`、`#/tools/storyboard/<id>` | 故事板编辑器（新建 / 打开指定故事板） |
| `#/tools/refmod` | RefMod 构建向导（三步 + 已有列表 + 预检） |
| `#/tools/inpaint` | 局部重绘 / FaceFix（画布 / 遮罩 / 参数 / 结果对比） |
| `#/tools/prompt` | 提示词助手全页 |
| `#/settings`、`#/settings/<tab>` | 设置（`general` / `paths` / `engine` / `appearance` / `diagnostics` / `about`） |
| `#/serve` | `tela serve` 控制台：启停 / `/health` 状态 / 释放显存 / 端点表 / 局域网开关 |
| `#/soon/<key>` | 旧链接兼容层，统一重定向到 `#/serve`（`#/soon/tools` → `#/tools`） |

安装后（按用户安装，`%LOCALAPPDATA%\TelaStudio`）：

```text
TelaDesktop.exe
_internal\           运行时、web/dist
engines\tela\        受管引擎
  versions\<ver>\
  state.json
  .downloads\ .staging\ .trash\
config\              设置、实例锁、能力缓存
  settings.json      用户设置
  specs\<id>.json    生成工作台草稿
  storyboards\<id>.json  故事板（镜头列表 + 渲染 spec）
logs\                轮转日志
webview\             WebView2 用户数据
jobs\                任务快照与索引
  index.sqlite3      可重建的查询索引
  <jobId>\job.json   事实快照：spec、argv、状态、产物
          run.log    stdout + stderr 合并日志
          assets\    prompt.txt、prompt-neg.txt；故事板任务另写 storyboard.json
library\             作品库索引与缩略图缓存
downloads\           模型下载的 .part / .part.json / .state.json（不进模型根）
```

内置的模型下载清单随应用分发在 `resources\models\manifest.json`（`_internal\resources\models\`），
记录每个模型的仓库、仓库内路径、目标角色目录与可选 SHA256；下载落盘到
`<模型根>\<角色目录>\`，未完成的 `.part` 留在 `downloads\`，所以半截文件不会被扫描成可用模型。

模型、输出、缓存默认位于用户目录（`~/.tela/models`、`~/.cache/h3`、
`~/tela-output`），可通过 `TELA_MODELS`、`TELA_CACHE`、`TELA_OUTPUT_DIR` 覆盖。
模型根可以在「设置 → 路径」里指向任意目录；另外还能指定一个**只读的 ComfyUI 模型目录**
（`~/ComfyUI/models`、`~/Documents/ComfyUI/models` 会被自动探测，也可以手填）：
该目录下的 DiT 与 LoRA 会并入工作台的模型下拉，选中后以**绝对路径**传给引擎，
文件本身不会被复制或改写。

注意引擎的读取规则：`--checkpoint` / `--lora` / `--image-vae` 既接受绝对路径，
也接受相对 `TELA_MODELS` 的文件名；文本编码器与视频 VAE 也可以由客户端显式传路径。
本客户端会在资产页「设为默认」保存所选组件（`settings.modelDefaults`），生成命令与极简生成
优先使用这些默认模型；未设置默认时才回退引擎固定文件名与模型根顶层规则（不递归子目录）。
只把模型根指向 ComfyUI 目录又未设置默认组件时，常会缺
`vae/minimax_h3_video_vae_fp16.safetensors` 这类文件，入队前校验会说明缺哪一个。

DiT 支持两种格式：剪枝检查点（含 `adaln_t_table`），以及 tela **0.5.21+** 可直接加载的
未剪枝 Comfy-Org 检查点（`minimax_h3_{fl2va,ref2va}_{bf16,int8_convrot}.safetensors`）——
后者在加载时把 AdaLN 投影成 rank-8，不增加运行时显存。选择 checkpoint 时应用会按文件名里的
精度自动对齐 `quant.dit`；未剪枝文件在 0.5.21 以下会被校验拦下（`V22_CHECKPOINT_UNPRUNED_UNSUPPORTED`），
并且不支持 `--dwd-adapter`、ControlNet 与作用于 AdaLN 的 LoRA。
它们都在安装目录之外，不随卸载删除。

交互式卸载会询问是否保留 `config / jobs / library / logs`；静默卸载
（`Uninstall.exe /S`）没有交互机会，**默认保留**这些用户数据。引擎与 WebView 数据始终
随应用删除；模型 / 输出 / 缓存始终保留。

所有配置写入都是「临时文件 + 原子替换」；设置变更时同步更新
`web/src/lib/types.ts` 的 `SettingsFile`。

## 功能列表

图例：✅ 已完成 · 🚧 计划中

### 安装、环境与引擎

| 状态 | 功能 |
| --- | --- |
| ✅ | NSIS 按用户安装 / 卸载，自定义目录、快捷方式，卸载可保留用户数据 |
| ✅ | 首次启动向导（硬件 → 引擎 → 路径 → 完成；可跳过、可从设置重跑） |
| ✅ | GPU / 显存 / 驱动 / 计算能力 / CUDA 上限 / 内存检测，`tela doctor --json` 映射 |
| ✅ | 单实例桌面外壳，WebView2 失败时降级到默认浏览器 |
| ✅ | 本地 API：仅 `127.0.0.1`、会话 Cookie、Origin 白名单、CSP、SSE |
| ✅ | 引擎发现、检查更新、断点续传下载、SHA256 校验、安全解压、`--version` 冒烟、原子落位 |
| ✅ | 引擎激活、单备份回滚、删除非活动版本、外部只读链接、能力（flags / 子命令）探测 |
| ✅ | 有任务运行时引擎操作返回 `409 ENGINE_BUSY`；启动时检查更新（12h 缓存，只提示） |
| ✅ | 客户端自更新：启动时检查 GitHub Release、顶栏提醒、更新说明弹窗、一键下载并静默安装；有任务运行或排队时阻止安装；源码 / 免安装目录版只提示手动下载 |
| ✅ | 路径与模型根管理、ComfyUI 目录只读复用（DiT / LoRA 以绝对路径借用）、网络代理（「设置 → 路径 → 网络代理」写 `download.proxy`）与镜像切换（下载中心底部）；两者只注入下载器与 tela 子进程 |
| ✅ | 诊断：支持信息、doctor、日志查看、可脱敏的诊断 zip |
| ✅ | 可选内置 tela 引擎的安装包组件 |
| 🚧 | 不支持硬件（RTX 20 系等）的启动阻断 —— 阻断、支持范围解释与安装拦截均有自动化测试覆盖，仍缺真实机器验证 |

### 模型与资产

| 状态 | 功能 |
| --- | --- |
| ✅ | 模型扫描与角色分组（DiT / 文本编码器 / VAE / LoRA / RefMod），精度与量化徽标 |
| ✅ | 空角色与关键缺失提示、定位文件、复制路径、重新扫描 |
| ✅ | ComfyUI 目录复用：DiT / LoRA 并入下拉并标记「外部目录」，以绝对路径传给引擎；未剪枝 Comfy-Org 检查点在 tela 0.5.21+ 上可直接加载（标记「未剪枝」，自动对齐 `quant.dit`） |
| ✅ | 入队前拦截引擎取不到的模型：缺文件、相对路径越界、只存在于外部目录、文件名不匹配 |
| ✅ | 下载中心：清单驱动的模型下载、整文件断点续传、`Content-Length` / ETag / 可选 SHA256 校验、2 文件并发、暂停 / 继续 / 取消、自动重试、官方与 hf-mirror 镜像切换 |
| ✅ | 推荐方案包：按显存与架构自动推荐极简 / 标准 / Blackwell NVFP4 包，一键补齐缺的文件 |
| ✅ | 入队前提示缺模型：`/api/validate` 附带清单计划，工作台「去下载」直连下载中心 |
| ✅ | 手动导入模型：资产页按角色选择本地文件复制进模型根，`.safetensors` 先校验文件头，同名不覆盖 |
| ✅ | 删除 / 移动模型：删除走 Windows 回收站（可还原），同根内可换角色目录，只读目录一律拒绝 |
| ✅ | 缓存与磁盘：缓存文件数 / 体积 / 最近写入，缓存 / 模型根 / 输出目录三条磁盘用量，一键清理缓存（移入回收站，带护栏） |
| 🚫 | 不做：每文件多连接分段下载、限速、剩余时间估算、下载并发可调（2026-12-10 从计划移除；引擎 zip 导入已支持，模型侧没有离线导入） |
| 🚧 | LoRA 管理、从 ComfyUI 目录直接复制模型、低空间预警 |

### 生成工作台

| 状态 | 功能 |
| --- | --- |
| ✅ | Spec 共 14 种模式；工作台 11 张卡片分「核心模式 / 扩展视频 / 专业工具」三组，新建时默认选中**多参考生视频**，切换套用推荐默认值（故事板、RefMod 与局部重绘有各自的整页编辑器，不在工作台卡片里） |
| ✅ | 素材槽：图片 / 视频 / 音频（原生选择对话框，或「从作品库选」已有作品），顺序即 `<Picture N>`，尺寸修饰，上下排序 |
| ✅ | 六段式提示词分区编辑与纯文本双向同步、台词标签计数、引用一致性检查 |
| ✅ | 参数面板：checkpoint / LoRA / 采样 / 输出 / 分部件精度 / 加速与显存 / 专家模式 |
| ✅ | 帧数网格吸附、尺寸 32 倍数强制，输入时给预览提示，权威值来自后端 |
| ✅ | 34 条硬约束分级校验、定位到控件、一键修复 |
| ✅ | 命令预览（argv / 展示串 / PowerShell / 批处理）与 `.ps1` / `.bat` 导出 |
| ✅ | 草稿自动保存（1.2 秒防抖）、另存为、删除 |
| ✅ | 显存与耗时预估，随帧数 / 步数 / 分辨率 / 精度单调变化并分级 |
| ✅ | 批量 seed 入队（≤50，整批共用一次校验） |
| ✅ | 批量矩阵：seed × 步数 × 采样器 × 尺寸 × CFG 五轴笛卡尔积，上限 50 |
| ✅ | 输出文件名模板（`{mode}` `{seed}` `{steps}` `{frames}` `{size}` `{sampler}`），非法模板由校验阻断 |
| ✅ | 失败即停：失败策略逐任务生效，`stop` 只取消同批排队任务，不影响手动开始的任务 |
| ✅ | 队列导入导出（schema 1，≤50 条，坏 spec 单条跳过） |
| ✅ | 配方与示例：保存 / 加载 / 删除配方，5 个只读内置示例一键载入 |
| ✅ | 故事板编辑器（`#/tools`）：多镜卡片 + 时间轴、每镜时长三选一、可选全局参考（`--ref`）、语音生成模式（默认 generate）、`V30` 校验、导入导出 `storyboard.json`、整板一次渲染 |
| ✅ | 提示词助手：工作台「AI 优化」弹窗与工具中心 `#/tools/prompt`；云端自定义 OpenAI 兼容端点或本地 llama.cpp，生成 T2VA / I2VA / FL2VA / L2VA / Ref2VA 的 H3 提示词；参考素材可先做「素材理解」（图片转码 / 视频 5–10 帧 / 音频元数据 + 手写），结果作为 `subject_definitions` 与首尾帧描述的输入 |
| ✅ | 提示词库：工作台提示词卡「提示词库」，保存片段 / 整段、标签与搜索、追加或替换插入、导入导出 JSON，内置 7 条只读模板（含「配音 · 声音层」） |
| ✅ | 配音提示词：`#/tools/dub` 提示词区「AI 优化」按 `--dub` 规范改写现有描述（只写声音层、`<d>[语言]` 台词、2–3 词/秒），预览后应用；规范见 `docs/usage.md` |
| ✅ | 运行时依赖：首次向导与设置页检测 llama.cpp / FFmpeg，全局已装直接复用，未装可一键安装到应用目录 |
| ✅ | RefMod：`#/tools/refmod` 三步构建向导（参考 → 概念/保留度 → 预检），已有列表支持重命名 / 回收站 / 定位；生成页可挂载多个 RefMod（strength / copies） |
| ✅ | RefMod 批量创建（一图一任务，最多 50）与外部 `.safetensors` 导入（校验 `refmod_meta`，同名可覆盖） |
| ✅ | 局部重绘 / FaceFix（`#/tools/inpaint`）：图片 / 视频画布（跟随画布几何）、遮罩导入与 `invert/grow/feather`、`denoise` / `diff-diffusion`、FaceFix、原音轨保留、结果对比；规则 `V34`。**未做**：H04 画刷、逐帧视频遮罩、latent 画布 UI |
| 🚧 | 独立示例工程、跨盘 RefMod 移动 / 批量删除 |
| 🚧 | 长视频分窗与故事板逐镜的批量提示词生成（后置） |

### 队列与作品库

| 状态 | 功能 |
| --- | --- |
| ✅ | 串行队列（GPU 独占）、入队即校验、取消整棵进程树、重试为新任务 |
| ✅ | 进度解析 `step n/m` / `frame n/m` / `NN %`，解析不到只显示阶段与已运行时长，不伪造百分比 |
| ✅ | 任务详情实时预览：tela 0.5.22 TAEH3 神经解码，约 4 帧/秒；ANSI 半块 120–160 px 或 Kitty 512–768 px，缺解码器时自动回退线性估算（不是最终画质；可下载解码器 / 可关闭） |
| ✅ | 日志流（ANSI / OSC / Kitty APC 与控制帧去噪）、过滤、搜索、暂停滚动、复制 |
| ✅ | 失败诊断：15 类常见错误映射为中文可行动建议（含未剪枝 checkpoint 的版本 / 功能限制） |
| ✅ | 崩溃恢复：`running` 但进程已消失的任务标记为 `interrupted` |
| ✅ | 任务完成 / 失败 / 取消的应用内通知；渲染期间可阻止系统睡眠 |
| ✅ | 作品库自动索引（SQLite + 元数据旁车）、网格、过滤、详情、收藏与标签编辑 |
| ✅ | 缩略图磁盘缓存（图片 GDI+；视频在检测到 ffmpeg 时抽帧，否则保持播放图标占位）、Range 流式播放、一键复现、删除（可选连文件一起删，不进回收站） |
| ✅ | 记住上次页面（页面级 hash，默认关闭） |
| ✅ | 批量矩阵（多维笛卡尔积）与队列导入导出 |
| 🚧 | 对比视图、评分、批量操作与分享 |
| 🚧 | 任务依赖、定时开始 |

### 平台化

| 状态 | 功能 |
| --- | --- |
| ✅ | 引擎检查更新与版本回滚；安装成功后保留引擎包的开关 |
| ✅ | 深色电影感主题与设计令牌、可访问性（Radix / 键盘焦点 / Tooltip） |
| ✅ | 配方库（`#/presets`）：用户配方存 `config/presets/`，另有 5 个只读内置示例 |
| ✅ | 任务结束的 Windows 通知（窗口不在前台时）与任务栏进度条；可在「设置 → 通用」关闭 |
| ✅ | `tela serve` 控制台（`#/serve`）：启停、`/health` 状态、释放显存、端点表、局域网二次确认、与渲染互斥 |
| 🚧 | `tela serve` 在线试调表单（端点卡目前只提供 curl 复制） |
| 🚧 | `tela quantize` 向导（UI 挂在工具页，排期归平台化这一批） |
| 🚧 | 其余快捷键（`Ctrl+K` / `Ctrl+O` / `Ctrl+L` / `F1` / `Esc`；已实现 `Ctrl+Enter`、`Ctrl+S`、`Ctrl+,`、`Ctrl+1…8`、`F5`）、多语言、主题切换、便携模式 |
| 🚧 | Authenticode 代码签名（安装包与 exe 目前未签名） |

明确不做：节点图 / 连线工作流、模型训练、视频剪辑时间线、云端推理、CPU 推理，
以及 Linux / macOS GUI。

## 协议与上游依赖

### 本项目协议

本项目使用 **Apache License 2.0** 协议，全文见 [`LICENSE`](LICENSE)。
安装器在许可页展示同一份协议（`installer\LICENSE.txt`），并在其后列出第三方组件说明。

### tela 引擎

本项目的推理能力全部来自上游 tela 引擎，GUI 不加载 tela 动态库、不做 ABI 绑定，
只通过子进程调用 `tela.exe`。tela 是独立项目，**自动遵循 tela 官方的开源协议**，
与本项目的 Apache-2.0 无关，也不因本项目而改变：

- 官方仓库：[sfumato-ai/tela](https://github.com/sfumato-ai/tela)
- 协议：**Sfumato AI — Tela (Business Source License 1.1)**，许可方为
  ScrapeGraphAI Inc.（d/b/a Sfumato AI）。个人、学术 / 非营利研究，以及总营收、
  外部融资、运营预算三项的最高值低于 100 万美元的主体可免费用于生产；达到或超过
  该门槛需要商业授权（另有 60 天过渡期）。该版本在首次公开分发 4 年后
  （Change Date：2030-12-07）转为 Apache License 2.0。
- 注意：该协议只覆盖软件本体，**不授予第三方模型权重的任何权利**。
- 以官方仓库的 `LICENSE` 为准：<https://github.com/sfumato-ai/tela/blob/main/LICENSE>

使用 tela 前请自行阅读并遵守上述协议；本项目的 Apache-2.0 声明**不覆盖** tela 二进制。

### tela 引擎依赖说明

Tela Desktop 本身不打包 tela 引擎（除非构建时显式传入 `-EngineDir`）。运行时按以下方式
之一取得引擎，并统一记录在 `engines\tela\state.json`：

| 来源 | 说明 |
| --- | --- |
| GitHub Release 下载 | 默认路径。资产名以 `windows-x86_64.zip` 结尾，可选 `SHA256SUMS.txt` 校验；Range 断点续传，安全解压后 `--version` 冒烟再原子落位 |
| 安装包内置 | 构建时 `-EngineDir <tela目录>`，安装器提供「内置 tela 引擎」可选组件 |
| 本地 zip 导入 | `POST /api/engine/install { zipPath }` |
| 外部只读链接 | `--engine-dir` 或 `TELA_ENGINE_DIR`，标记 `source=linked`，禁用安装 / 删除 |

运行引擎还需要的环境条件：

- NVIDIA 驱动（tela 自带 CUDA 内核，不依赖系统 CUDA 工具包）
- ffmpeg / ffprobe（用于视频封装、探测与作品库视频缩略图）。**安装包不预装**：应用与引擎按
  「设置里指定的路径 → 全局 `PATH` → 应用安装的 `tools/ffmpeg/bin`」查找
  `ffmpeg.exe` / `ffprobe.exe`，也可以在「设置 → 工具依赖」一键安装；都没有时 `doctor` 与
  失败诊断会报 `JOB_FFMPEG_MISSING`，作品库视频缩略图保持播放图标占位。
- 模型权重：**不随安装包分发**，默认从 Hugging Face 取得并放在 `~/.tela/models`；
  权重继承 MiniMax-H3 Community License，与引擎协议相互独立。

### 其他第三方组件

| 组件 | 协议 |
| --- | --- |
| FastAPI / uvicorn / httpx / pywebview | 各自的 MIT / BSD 类协议 |
| React、TypeScript、Vite、Tailwind CSS v4、Radix Primitives、TanStack Query、Zustand、lucide-react | 各自的 MIT 协议 |
| Microsoft Edge WebView2 Runtime | Microsoft Edge WebView2 Runtime 许可条款 |
| llama.cpp | MIT（按需下载，未内置） |
| FFmpeg | LGPL 2.1+ 核心 / GPL 构建（按需下载，未内置） |
| h3-prompt-writing 技能文本 | 随应用分发，来源见 `resources/skills/h3-prompt-writing/SOURCE.md` |

安装器会把上述组件的归属说明附在许可页末尾（`installer\LICENSE.txt`）。

## 共建邀请

Tela Desktop 是一个仍在快速成型的个人项目，欢迎任何人参与——无论你写代码、做设计、
写文档，还是只是把用得不顺手的地方讲清楚。

### 特别欢迎的方向

- **不支持硬件的验证**：阻断逻辑已经写好并有自动化测试（`sm_75` 上下文下启动阻断、
  引擎安装返回 `ENGINE_GPU_UNSUPPORTED`、显存预估降级为 `block`），但开发者手上只有
  RTX 5090，RTX 20 系 / A100 / H100 等未验证机型的真实表现需要有人帮忙跑一遍——
  尤其是「真实硬件上不会冒出裸 CUDA 报错」这一条目前只有应用层入队校验兜底。
- **下载中心的边界**：已支持清单驱动下载、整文件断点续传、镜像切换与校验。
  多连接分段下载、限速与剩余时间**已明确不做**（单连接 + 并发 2 是有意取舍）；
  欢迎用真实的大文件验证极端网络下的续传。
- **本地 LLM 提示词助手**（已交付 `0.7.0`）：集成 llama.cpp，做提示词优化 / 扩写；
  与渲染任务互斥（渲染前卸载本地模型，`LLM_RENDER_BUSY`）。
- **专业工具页**：故事板编辑器、提示词助手、RefMod 构建器与局部重绘 / FaceFix 都已交付（`#/tools`）；
  H04 画刷绘制（在画布上直接涂遮罩）与逐帧视频遮罩仍未做。
  量化向导最终也落在工具页，但按平台化（`design.md` M6）排期，不随创作增强一起做。
- **真实引擎下的边界情况**：不同驱动版本、长视频、超大分辨率、显存不足的失败路径。

### 怎么参与

- 发现 bug 或有想法：开 [Issue](https://github.com/mailzwj/TelaDesktop/issues)，
  尽量附上系统信息、`tela --version` 和复现步骤。诊断包（设置 → 诊断）会把
  `token` / `secret` / `password` / `apikey` 这类键名替换成 `***`，但路径与日志
  原文仍会保留，分享前请自己扫一眼。
- 想改代码：先开 Issue 说一下方向，避免和正在进行的工作撞车；然后 Fork、
  在分支上改、提 Pull Request。
- 提交前请确认：
  - `python -m pytest -q` 全绿；
  - `cd web; pnpm exec tsc --noEmit` 通过；
  - 涉及后端 API 时，`docs/api.md` 与 `web/src/lib/api.ts`、`types.ts` 同步；
  - 没有把计划中的功能写成已实现。

仓库里的 [`AGENTS.md`](AGENTS.md) 记录了架构约定、必须保持的不变量（安全边界、
引擎安装流水线、进度不伪造等）和已知易踩坑点，动手前值得先读一遍。

### 关于 AI 辅助开发

本项目在开发过程中大量使用 AI 编码代理，`AGENTS.md` 就是为此写的。如果你也用 AI
工具参与，请让它先读 `AGENTS.md`——里面的不变量都是踩过坑总结出来的，绕过去很容易
引入回归。
