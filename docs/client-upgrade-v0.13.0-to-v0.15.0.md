# 客户端上游升级差异与回移策略（0.13.0 → 0.15.0）

> 基准：本地客户端从上游 `mailzwj/TelaDesktop` 的 `v0.13.0` 派生，当前内部版本 `0.13.100`。
> 对比范围：上游 `v0.13.1`、`v0.13.2`、`v0.14.0`、`v0.15.0` 四个正式版本。
> 目标：建立与内核 `V100_UPGRADE.md` 同类的客户端升级机制——先逐版本拆解差异，再分层回移，保留 V100 定制，不把上游改动直接覆盖到当前源码。

## 1. 结论摘要

- 上游四个版本共改动约 90 个源码/文档/测试文件，新增约 1.39 万行；真正需要客户端选择性回移的功能集中在三类：
  1. **提示词助手本地模型与输出语言**（0.13.1）；
  2. **主题换肤、预览恢复、回环代理绕过**（0.13.2）；
  3. **局域网鉴权与素材交互**（0.14.0 重打包 / 0.15.0）。
- `0.14.0` 主题是「极简生成」。按需求**不接入** `#/generate/minimal`、`app/minimal.py`、`GET /api/minimal/profile`、极简生成页面与相关侧边栏分组；但其中 `app/jobprobe.py` 的 SelfLift `5/5 ↔ 5/8` 进度修复属于独立 bug 修复，建议单独回移。
- 上游 `0.15.0` 的鉴权与素材交互不是单纯新增页面：它重构了 `app/server.py` 中间件、会话 cookie、局域网口令、Web 启动参数和前端 API 错误处理，和本地 V100 的 `workbench_runtime` / `serve` / `runner` 定制有冲突面，必须分层回移并逐项验证。
- 当前本地目录**不是 Git 仓库**，无法用 branch/tag 做回退；在正式回移前必须先建立本地基线备份或初始化独立工作区，不允许直接在 `D:\26-无限画布\口播\v0.8.2\TelaDesktop-源码-V100` 上做不可逆覆盖。

## 2. 客户端更新机制

### 2.1 工作区与版本线

- 上游仓库：`https://github.com/mailzwj/TelaDesktop`；本地参考镜像：`E:\Cindy\tela\_research\reference\TelaDesktop-upstream`。
- 本地 V100 客户端源码：`D:\26-无限画布\口播\v0.8.2\TelaDesktop-源码-V100`。
- 当前内部版本号：`0.13.100`（`app/__init__.py`、`web/package.json`、`build.ps1`、`installer/installer.nsi` 四处一致）。
- 客户端版本线建议：
  - `0.13.100`：当前稳定基线；
  - `0.13.101`：只含 bug 修复的回移；
  - `0.13.102`：含提示词助手 / 主题 / 素材交互等可选功能；
  - 若后续引入局域网鉴权重构，单独提升为 `0.14.100`，避免与上游 `0.14.0` 的「极简生成」混淆。

### 2.2 每次上游发版的 SOP

1. 拉取上游镜像：`git fetch origin --tags`。
2. 查看版本提交与文件规模：`git log --oneline <旧tag>..<新tag>`、`git diff --stat <旧tag>..<新tag>`。
3. 按版本读取上游 release notes（`docs/releases/*.md` 或 `docs/release-*.md`），把改动分成「功能 / 修复 / 文档 / 版本号」四类。
4. 建立对照工作区：`E:\Cindy\tela\_research\scratch\client_compare\vX.Y.Z`，只放上游同版本源码，不混入本地定制。
5. 回移顺序：先 bug 修复，再无冲突功能，再共享组件，最后鉴权 / 启动 / 路由等侵入式重构。
6. 每完成一组回移，立即跑：Python 单测、前端 `tsc --noEmit`、必要时 `pnpm build`；不能用「上游已测过」替代本地验证。
7. 更新本文档的回移状态，再决定是否打包。

### 2.3 分层原则

1. **V100 定制层（必须保留）**：GPU 多选与选中、V100 模型根解析、V100 预设与配方、统一端口 8766、Spectral 采样接入、`workbench_runtime` 热启动常驻、二采/LoRA/长视频校验。
2. **上游通用 bug 修复层（优先回移）**：预览静帧恢复、回环代理绕过、播放器 `nodownload`、SelfLift 进度修复、尺寸后缀只作用于图片。
3. **上游通用功能层（按价值回移）**：输出语言、本地模型切换边界、三套主题、素材拖拽、`@` 引用、故事板二级页面。
4. **侵入式重构层（最后处理）**：局域网鉴权、会话 cookie、首启向导访问步骤、Web 启动参数、agent/rate-limit 细节。
5. **明确排除层**：0.14.0 极简生成及其专用 API / 页面 / 组件 / 侧边栏分组；后续如要接入，另开任务。

## 3. 逐版本详细差异

### 3.1 v0.13.1（相对 0.13.0）

上游提交：`2aea2d0 feat(0.13.1): model download links, prompt output language, local-model fixes`。共 36 文件，约 +2083/-123 行。

**上游新增 / 修复**

- 提示词输出语言：H3、配音、FaceFix 均可选中文 / English；设置页保存默认值。
- 新增 `app/prompt_language.py`、`web/src/lib/promptLanguage.ts`、`web/src/components/prompt/PromptLanguageField.tsx`。
- 本地 llama.cpp：中文提示词格式归一化、结构化重试、compact 回退，本地生成温度由 0.6 降到 0.4。
- 本地模型切换边界：运行中修改 `local.modelPath` 返回 `409 LLM_MODEL_RUNNING`，状态显示 `runningModel` / `modelPendingRestart`。
- mmproj 显式文件选择：勾选加载 mmproj 后可选择文件，缺失报 `LLM_MMPROJ_MISSING`。
- 资产页新增官方模型网盘下载入口。
- `app/netutil.py` 尚未在此版本加入 `local_http_client()`；代理绕过是在 0.13.2。

**本地现状 / 冲突**

- 本地 `app/prompts.py`、`app/prompt_h3.py` 基于 0.13.0，未包含输出语言、中文归一化和重试改造；`app/llm_local.py` 仍是 0.13.0 基础。
- 本地 `app/netutil.py` 已有少量改动，但没有 `local_http_client()`。
- 本地 `app/presets.py`、`app/paths.py`、`app/serve.py` 有 V100 定制，不能整文件覆盖。

**建议**

- 优先级中：先回移 `prompt_language` 的输出语言 UI / API 契约，再回移本地模型状态与 409 边界。
- 中文成功率改造涉及真实模型行为，需要单独用固定用例集验证后再决定是否全量回移。

### 3.2 v0.13.2（相对 0.13.1）

上游提交：`2086641 feat(0.13.2): 赛博皮肤「霓虹」与播放器禁用原生下载`、`ea50aa0 feat(0.13.2): 浅色皮肤「晨曦」与换肤`、`57f5a94 fix(0.13.2): 采样预览卡顿后停在静帧且无法恢复`、`268c214 fix: bypass system proxy for loopback llama-server calls` 等。共 33 文件，约 +1697/-243 行。

**上游新增 / 修复**

- 三套皮肤：深色 `dark`、浅色 `light`、赛博 `cyber`；新增 `web/src/lib/theme.ts`、`web/src/lib/useTheme.ts`、`web/public/theme-init.js`。
- 首屏防闪烁：`ui.theme` 为权威值，`localStorage` 只缓存首屏；`theme-init.js` 在 `<head>` 预设 `data-theme`。
- 采样预览：取帧改单飞循环，慢机跳帧不自我取消；`/api/jobs/{id}/preview` 改为读入内存返回；SSE 与轮询按 `seq` 单调合并。
- 回环代理绕过：`app/netutil.py` 新增 `local_http_client()`，llama-server 与 `tela serve` 控制调用统一 `trust_env=False`。
- 播放器三处加 `controlsList="nodownload"`。

**本地现状 / 冲突**

- 本地 `app/netutil.py` 有少量改动但不含 `local_http_client()`；本地 `llm_local.py` / `serve.py` 对回环调用仍可能受系统代理影响。
- 本地 `web/src/components/queue/JobDetail.tsx` 与上游同源但本地无主题体系；`web/src/styles.css` 已有大量 V100 扩展样式，主题引入会形成大范围 CSS 冲突。
- 本地 `web/src/components/settings/BasicSettings.tsx` 已加入 V100 GPU 选择卡片，不能整文件覆盖。

**建议**

- 优先回移 bug 修复：`local_http_client()`、采样预览单飞循环、preview 端点内存返回、`seq` 合并、`nodownload`。
- 三套主题作为独立功能，待 bug 修复稳定后再引入；先只做语义令牌化，不直接套上游整份 CSS。

### 3.3 v0.14.0（相对 0.13.2）

上游提交：`109fa37 feat(0.14.0): 极简生成页面与 SelfLift 进度修复`。共 31 文件，约 +2743/-294 行。

**上游新增 / 修复**

- 新增极简生成页面 `#/generate/minimal`、`app/minimal.py`、`GET /api/minimal/profile?mode=`。
- 侧边栏「生成」改为一级分组，下含「极简生成」与「工作台」。
- `AssetSlots` 新增 `layout="cards"` / `defaultSizeExpr`，`PromptEditor` 新增 `showNegative` / `showMeta`。
- `app/jobprobe.py` 修复 SelfLift 分段进度 `5/5` 与 `5/8` 交替显示。

**本地现状 / 冲突**

- 本地没有 `app/minimal.py`、没有 `#/generate/minimal` 路由与页面，也没有极简生成相关侧边栏分组。
- 本地 `AssetSlots` / `PromptEditor` 未包含极简生成专用参数；本地 `web/src/lib/router.ts`、`web/src/App.tsx` 与上游差异较大。
- 本地 `app/jobprobe.py` 自 0.13.0 起有 31 行差异，回移 SelfLift 修复时应只取修复片段，不带入极简生成接口。

**建议**

- 明确排除：`app/minimal.py`、`web/src/pages/Minimal.tsx`、`web/src/components/minimal/*`、极简生成类型/API/路由/侧边栏变化、`AssetSlots` 的 `layout="cards"` 分支。
- 单独回移：`app/jobprobe.py` 的 SelfLift 进度修复。

### 3.4 v0.15.0（相对 0.14.0）

上游提交：`94d4cdb feat(web): 局域网访问卡片与鉴权失败整页提示`、`bdfd083 feat(auth): 重构本地 API 鉴权`、`f54c0ff feat(web): 首次启动向导复用局域网访问卡片`、`77c9302 feat(tools): 故事板新建与最近列表改为二级页面`、`7e2cb26 feat(workbench): 素材拖拽与提示词 @ 引用`。共 61 文件，约 +7499/-602 行。

**上游新增 / 修复**

- 局域网鉴权：`app/auth.py`（550 行）集中会话 cookie 与访问口令，会话 cookie 使用 HMAC 派生值，比较全部走 `hmac.compare_digest`，错误凭证统一响应，口令猜测限流，转发头失败关闭。
- 0.14.0 发布后同版本重打包的 6 个 PR：鉴权下沉、前端 401/403 整页恢复门、局域网访问卡片、首启向导访问步骤、`access_state` 契约、类型补齐。
- 素材交互：资源管理器拖拽图片/视频/音频到共用素材槽，提示词 `@` / `＠` 引用选择，引用标签着色，点击素材插入光标；浏览器模式明确提示不支持拖拽。
- 故事板新建 / 最近列表改为二级页面：新增 `web/src/pages/StoryboardHome.tsx`、`StoryboardRecent.tsx`。
- 修复：首次构建 WebView2 拖放桥跨线程访问；`:match` / `:max` 尺寸后缀只作用于图片；`@` 弹层靠近窗口底部时按实际高度定位。

**本地现状 / 冲突**

- 本地 `app/server.py` 已有 200 行 V100 改动，包括统一端口、V100 模型解析、预算解析和 `workbench_runtime` 联动；上游鉴权重构直接改同一文件的中间件和启动链路，冲突面最大。
- 本地 `web/src/components/Onboarding.tsx` 已有 V100 GPU 选择与路径向导改动，和上游首启向导访问步骤重叠。
- 本地 `web/src/pages/Storyboard.tsx` 有 V100 模型卡等改动；新增故事板二级页面会改变导航和路由。
- 素材交互涉及 `AssetSlots.tsx`、`PromptEditor.tsx` 及多个新 lib；本地 `AssetSlots` 已包含来源标签等 V100 特性，需手工合并。

**建议**

- 鉴权重构单独作为 `0.14.100` 里程碑，必须在隔离工作区完成，先加 `app/auth.py` 与单元测试，再替换中间件，最后接前端。
- 素材交互高价值但侵入中等；建议先回移 lib 层与尺寸后缀修复，再合并 `AssetSlots` / `PromptEditor`，最后接 WebView2 拖放桥。
- 故事板二级页面优先级低，可在素材交互稳定后单独处理。

## 4. 回移优先级与状态

| 优先级 | 项目 | 来源版本 | 回移状态 | 备注 |
|---|---|---|---|---|
| P0 | 回环代理绕过 `local_http_client()` | 0.13.2 | 已完成 | `netutil.local_http_client()` 强制 trust_env=False；llama-server chat/health 与 tela serve 控制调用统一接入；新增测试，28 passed |
| P0 | 采样预览单飞循环 + preview 内存返回 + seq 合并 | 0.13.2 | 已完成 | `/api/jobs/{id}/preview` 内存读并重试 PermissionError；JobDetail 单飞 pump；useEvents 按 preview.seq 单调合并；70 passed + tsc 0 error |
| P0 | SelfLift 进度 `5/5 ↔ 5/8` 修复 | 0.14.0 | 已完成 | 新增 `normalize_selflift_progress` 并在 runner 冷/热路径接入；75 passed |
| P0 | 尺寸后缀只作用于图片 | 0.15.0 | 已完成 | `prepare_spec` 与 `format_ref` 仅对 image 保留 sizeExpr；测试同步新契约；172 passed |
| P1 | 输出语言与本地模型切换边界 | 0.13.1 | 已完成 | 输出语言 zh/en 全链路、本地模型状态/409 边界、mmproj 显式选择、模型下载链接；llm_local/server/types/styles/ModelFiles 手工合并保留 V100 定制；126 passed + tsc 0 error |
| P1 | 三套主题 | 0.13.2 | 已完成 | theme.ts/useTheme/theme-init + 语义令牌三方合并 CSS（零冲突，保留 V100 样式）；BasicSettings 手工合并保留 GPU 卡片；types/ui store/App/顶栏接入；80 passed + tsc 0 error |
| P1 | 素材拖拽 + `@` 引用 + 点击插入 | 0.15.0 | 已完成 | native_drop.py + main.py 挂载；4 lib + 3 组件；AssetSlots/PromptEditor 三方合并；App 接 installNativeDrop；Storyboard 回退二级页面（保留 #/tools）；225 passed + tsc 0 error |
| P2 | 故事板二级页面 | 0.15.0 | 未开始 | 低优先级 |
| P2 | 局域网鉴权重构 | 0.14.0 重打包 / 0.15.0 | 未开始 | 侵入最大，独立里程碑 |
| 排除 | 极简生成页面与 API | 0.14.0 | 不接入 | 用户明确要求 |

## 5. 本地定制层清单（回移时必须保护）

### 5.1 后端

- `app/config.py`：ComfyUI 路径归一化、GPU 选择、多模型根去重与路径身份比较。
- `app/hardware.py`：多 GPU 枚举、compute capability 解析、按 UUID / PCI / 序号选择 GPU。
- `app/models.py` / `app/modelplan.py` / `app/validate.py`：多根模型扫描与校验语义，与 0.5.25 内核 `model_search_roots()` 对齐。
- `app/v100_profile.py`：V100 预设改为可移植裸文件名、旧草稿路径迁移。
- `app/command.py` / `app/renderspec.py` / `app/spec.py`：`--spectral` 选项与校验。
- `app/serve.py`：统一端口 8766、V100 checkpoint / LoRA 解析。
- `app/workbench_runtime.py`：generate 工作台进程常驻、热启动与端口一致性。

### 5.2 前端

- `web/src/components/settings/BasicSettings.tsx`：V100 GPU 选择卡片。
- `web/src/components/settings/PathsSettings.tsx`：保存路径后立即刷新模型 / presets / serve / validate 缓存。
- `web/src/components/assets/ModelFiles.tsx`、`web/src/pages/Assets.tsx`：V100 模型根与来源标签。
- `web/src/pages/Generate.tsx`、`web/src/pages/Serve.tsx`、`web/src/pages/Overview.tsx`：V100 预设、模型与端口显示。
- `web/src/components/storyboard/ModelCard.tsx`、`web/src/components/library/LibraryPickerDialog.tsx`：V100 模型选择。

## 6. 验证策略

- 回移每组改动后运行 Python 测试：`C:/flash-attention-v100-25.11/python-3.12.10/python.exe -m pytest -q`。
- 前端类型检查：进入 `web` 用 `pnpm exec tsc --noEmit`。
- 需要时运行完整构建：`pnpm build`；不打包由用户单独确认。
- 针对 V100 的专项检查：
  - GPU 选择 UUID / PCI / 序号在设置、总览、工作台、服务页保持一致；
  - 两个 V100 预设在非 `E:\models` 模型根下生成裸文件名并能校验通过；
  - ComfyUI 根目录、ComfyUI/models、软链接三配置扫描结果一致；
  - `--spectral` 出现在生成命令、预期与校验均通过；
  - 工作台常驻进程与服务页端口一致；
  - 预览静帧恢复与 `nodownload` 不影响 V100 布局。

## 7. 下一步

按上表 P0 顺序执行，先从回环代理绕过、预览恢复、SelfLift 进度与图片尺寸后缀修复开始；每一项都单独验证，避免把 0.14.0 极简生成或 0.15.0 鉴权重构夹带进来。

## 8. 升级执行记录（2026-12-22）

- 升级前已全量备份：`D:\26-无限画布\口播\v0.8.2\TelaDesktop-源码-V100-backup-20261222-010000`；旧备份 `...-20261220-170332` 已删除。
- 备份校验：`app`、`web/src`、`tests`、`docs`、`installer`、`resources` 文件数与关键文件 SHA256 与源目录一致；总数差异仅来自 `web/node_modules` 与 `build/pytest-baseline-ok` 的符号链接被复制展开。
- P0 四项已全部回移并逐项验证，详见上表状态。
- 全量后端测试：`1235 passed, 3 failed`；3 个失败为 `test_substitute.py`（2）与 `test_pathalias.py`（1）的默认命名模板 `i2v_42_{time}` 预期差异，已在升级前备份目录复现，属既有失败，与本次升级无关。
- 前端 `tsc --noEmit`：0 error。
- 未执行打包。

### P1 执行记录（2026-12-22）

- P1-1 输出语言（0.13.1）：SAFE/NEW 文件从上游 tag 直接提取；`llm_local.py` / `server.py` / `types.ts` / `styles.css` / `ModelFiles.tsx` 手工合并保留 V100 定制。
- P1-2 三套主题（0.13.2）：`theme.ts` / `useTheme.ts` / `theme-init.js` 新增；`styles.css` 用三方合并叠加令牌（零冲突，V100 样式完整保留）；`BasicSettings.tsx` 三方合并保留 GPU 卡片；`App.tsx` / 顶栏 / `ui.ts` / `types.ts` 接入。
- P1-3 素材交互（0.15.0）：新增 `native_drop.py` + WebView2 桥，`main.py` 只挂 `NativeDropBridge`（未带鉴权）；4 个 lib + 3 个组件整取；`AssetSlots.tsx` / `PromptEditor.tsx` 三方合并；`App.tsx` 接 `installNativeDrop`；`Storyboard.tsx` 回退二级页面改动（保留 `#/tools`）。
- 明确未引入：极简生成页面/API、局域网鉴权（`auth.py` / `access.ts`）、故事板二级页面、0.15.0 的 server 鉴权中间件。
- 验证：全量后端 `1270 passed, 3 failed`（3 个既有命名模板失败，升级前备份已复现）；前端 `tsc --noEmit` 0 error；`vite build` 通过（1787 modules，CSS 113.13 kB / JS 882.51 kB）。
- 未执行 PyInstaller 打包，未替换 `dist` 客户端。
