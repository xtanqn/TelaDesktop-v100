# Tela Desktop 0.7.0

> 提示词助手：一句描述，编译成 MiniMax H3 规范提示词；云端与本地 llama.cpp 双通道。

这是 `v0.6.2` 之后的第一个功能版本。工作台提示词卡片新增「AI 优化」，工具中心新增
`#/tools/prompt` 全页；同时补上 llama.cpp / FFmpeg 的运行时依赖检测与一键安装。
**长视频分窗与故事板逐镜批量生成按已确认决策后置**，不在本版本内。

---

## 亮点

- **工作台「AI 优化」弹窗。** 在提示词卡片里写一句简短描述，选择目标格式与扩写方式
  （扩写 / 改写 / 润色 / 中译英），生成后先预览字段、警告与参考标签，再显式「应用」。
  提示词框已有内容时，会一并带入「简短描述」字段，关闭再打开重新取最新文本。

- **工具中心独立页 `#/tools/prompt`。** 不依赖当前草稿也能用：手动选 T2VA / I2VA /
  FL2VA / L2VA / Ref2VA、时长、镜头数、参考标签与首尾帧开关；支持复制、下载 `.txt`、
  「应用回工作台」（只写 `prompt.text`，不改模式与素材）。

- **真正按 H3 技能生成。** `h3-prompt-writing` 的 `SKILL.md`、`base-en.txt`、
  `ref-en.txt` 已随应用打包到 `resources/skills/`。基础模式写三字段，
  Ref2VA 写六段式；I2VA / FL2VA / L2VA 的首行对齐指令由后端按帧数精确拼装，
  不让模型自己算 `S.SS`。

- **云端只做自定义端点。** 设置 → 提示词助手 → 云端 API，填写你自己的 OpenAI 兼容
  `Base URL`、模型名与 API Key；**没有 DeepSeek / OpenAI 厂商预设，也不会自动填充**。
  Key 存在 `config/secrets.json`，不进入 `settings.json`、日志或诊断包；可用
  `TELA_LLM_API_KEY` 覆盖。

- **本地 llama.cpp，无需另装服务端。** 应用直接从 `<模型根>/llm/` 扫描 GGUF
  （例如 `Inkling-2-Mini-GGUF`），自动排除 `mmproj*` 与 `dspark*`，用托管的
  `llama-server` 加载。首次加载 17 GB 模型约 30–90 秒；空闲达到设定分钟数自动卸载。

- **渲染与本地 LLM 互斥。** 开始渲染前会取消进行中的提示词请求并卸载
  `llama-server`；渲染运行或队列有待渲染任务时，本地优化返回 `LLM_RENDER_BUSY`，
  可切到云端或等渲染结束。云端优化不受影响。

- **首次向导与设置页的依赖检查。** llama.cpp 与 FFmpeg 按
  **手动指定 > 全局 PATH > 应用安装 > 常见位置** 查找；全局已装只展示版本、路径、
  CUDA 设备或 `ffprobe` 信息，不重复下载。未安装可一键安装到 `tools/`，
  FFmpeg 会自动前置到应用与 tela 子进程的 `PATH`，不需要改系统环境。

- **提示词格式与校验同步。** V19 现在把首/尾帧计入 `<Picture 1/2>`，I2VA / FL2VA /
  L2VA 的提示词不会再被自己的校验误拦；V20 对基础三字段给提示；提示词编辑器会按内容
  自动切换「H3 三字段 / 六段式」。

---

## 安装

**`TelaDesktop-Setup-0.7.0.exe`**（21.6 MB，22,613,921 字节）

- 按用户安装到 `%LOCALAPPDATA%\TelaStudio`，**原地升级**，草稿 / 队列 / 作品库 / 设置都不丢。
- 静默卸载（`/S`）默认**保留**用户数据；模型、输出、缓存不在安装目录内，卸载永不删除。
- **本版本未内置 tela 引擎**，首次启动需在「设置 → 引擎」下载，或用 `--engine-dir` /
  `TELA_ENGINE_DIR` 链接本机已有引擎。

```
SHA256  1584DF5EF6B87F43C976EC160448509E03B2FE0C49C451E347932B8B5C0863AD
```

> 安装包**未做 Authenticode 签名**，SmartScreen 可能拦截，需手动「仍要运行」。

---

## 使用提示

### 云端

- `Base URL` 可以填裸域名、`/v1` 或完整的 `/v1/chat/completions`；应用会补成
  `/v1/chat/completions`。
- 只在你点「生成」时把简短描述发到你配置的端点；本地模式不联网。
- 描述字段固定用英文，台词 / 歌词 / 画面文字保留原文，这是 H3 规范的要求。

### 本地

- 模型放在 `<模型根>/llm/`，例如 `~/TELA-MODELS/llm/Inkling-2-Mini-GGUF/`；
  应用只扫描该子目录，不碰 `diffusion_models` / `text_encoders`。
- 默认选最大的主 GGUF，排除 `mmproj*` 与 `dspark*`；分片 GGUF 只取第一片。
- 设置页可调 `ctx`、GPU 层数、空闲卸载分钟、是否在渲染前自动卸载。
- 首次启动可在「依赖」里安装 llama.cpp；已全局安装则直接复用，不重复下载。

### 应用回工作台

- 弹窗与工具页都只写 `prompt.text`，不改模式、素材或负面提示词。
- 工具页「应用回工作台」会更新内存里的 Spec 或主草稿，然后跳转 `#/generate`。
- 如果工具页的目标格式与当前草稿模式不同，应用后只写提示词；请自行确认素材槽与
  `<Picture N>` 是否匹配，工作台校验会给出明确提示。

---

## 验证

- `pytest`：**850 passed**（新增依赖检测/安装、云端客户端、H3 格式、本地
  llama-server、API、V19/V20 等 60 条）。
- `tsc --noEmit`：通过。
- Vite build：通过（`index-BxtaNzcH.js` 632.52 kB / `index-DruUlw4j.css` 78.04 kB）。
- `build.ps1 -SkipWeb`：PyInstaller + 冒烟 + NSIS 全部通过。
- 打包产物健康检查：`version = 0.7.0`；技能资源已打入
  `_internal/resources/skills/h3-prompt-writing`。
- 构建产物：应用目录 **45.1 MB**，安装包 **21.6 MB**。
- **真实本地链路**：本机 `llama-server b13171` + `Inkling-2-Mini-UD-Q4_K_XL.gguf`
  启动、`/v1/chat/completions`、`PromptService` 本地生成 T2VA 均通过。
- **云端链路**：本地 mock OpenAI 端点 → `PromptService` 生成 T2VA 通过。

---

## 升级须知

- **0.6.2 → 0.7.0 无破坏性变更**，无需迁移数据。
- 安装目录与 `APP_ID` 未变，可直接覆盖安装。
- `settings.json` 新增 `promptAssistant` / `tools` 两节，深合并补默认值；
  已有设置不会被覆盖。
- 新增 `config/secrets.json`（仅云端 API Key）和 `tools/`（托管 llama.cpp / FFmpeg）。
  卸载应用时 `tools/` 随应用删除，`config / jobs / library / logs` 按卸载选项保留。
- 已有提示词不会被自动改写；只有你点「应用」才写入草稿。

---

## 已知限制

- **生成的 H3 提示词尚未用真实 tela 渲染验证**：基础三字段 + 首行指令是否被引擎完整
  接受，仍是发布前的验收门。
- **本地 17 GB 模型与 tela 同时占用显存的真实 OOM 边界未验证**：代码侧只做了渲染前
  卸载与 `LLM_RENDER_BUSY`，没有做显存占用估算。
- **长视频分窗、故事板逐镜批量生成后置**；当前可在工具页按单条提示词生成后手动拆分/粘贴。
- **云端不做厂商预设**，需要自己填写 OpenAI 兼容端点与模型名。
- **不自动下载 GGUF 模型权重**；模型仍由用户放进模型根。
- **Key 只做本地明文存储 + 环境变量覆盖**，本版没有 DPAPI 加密。
- **本地只支持 `llama-server` 常驻模式**，没有实现 `llama-completion` 一次性 CLI 模式。
- llama.cpp / FFmpeg 不随安装包分发，由应用按需下载；安装包未签名，无自动更新通道。
- 中文模型根仍未验证，模型根请保持纯 ASCII；素材与输出路径的中文已由 ASCII 工作区支持。
- `tela serve` 控制台、RefMod 向导、局部重绘 · FaceFix、模型离线 zip 导入、提示词库仍未实现。
