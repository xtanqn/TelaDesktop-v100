# Tela Desktop 0.8.0

> 2026-12-15 · 应用 `0.7.1` → `0.8.0`。本轮给桌面客户端本身加上了**更新提醒**与
> **一键更新**：启动时检查 GitHub Release，顶栏提示新版本，弹窗展示发布说明，
> 下载并校验安装包后自动重启、静默安装、重新打开。

## 新增

- **启动时检查客户端更新。** 默认开启，可在「设置 → 通用 → 启动时检查客户端更新」关闭。
  后端检查 `mailzwj/TelaDesktop` 的 GitHub Release，30 分钟内存缓存；发现新版本时
  顶栏出现「客户端 x.y.z 可更新」，并弹一次应用内提示。与引擎更新检查互相独立。
- **总览与设置入口。** 总览「运行时」卡片的应用版本旁显示可更新徽标，底部新增
  「检查客户端更新」；设置 → 关于新增「应用更新」卡片（当前 / 最新版本、检查时间、
  更新按钮）。
- **更新弹窗。** 展示版本号、发布时间、安装包大小、SHA256 与完整发布说明；
  可选「发布页」。主按钮「下载并安装」= 一键更新：下载 → SHA256 校验 → 自动重启安装。
- **后台下载与 SSE 进度。** `POST /api/app/update/download` 在后台线程下载到
  `<数据目录>\updates\<版本>\`，进度通过 `app.update.state` 推送；可随时取消。
  安装包按 GitHub 资产 `digest`（`sha256:`）校验，校验失败删除半成品。
- **安全安装流程。** `POST /api/app/update/install` 写一个 UTF-8 BOM 的 PowerShell 助手，
  以分离进程启动：等待本进程退出 → `TelaDesktop-Setup-<版本>.exe /S`（按用户安装，
  无需管理员）→ 自动重新启动应用。草稿、队列、作品库、设置、引擎与模型均保留。
- **安装前保护。** 有任务正在渲染或排队、或引擎正在更新时，安装返回
  `409 UPDATE_BUSY`；安装前会取消进行中的提示词请求并停止本地 `llama-server`。
- **安装范围判定。** 仅当进程是冻结版且 `HKCU\Software\TelaStudio\InstallDir` 与当前
  程序目录一致时才允许自动安装；源码运行 / 免安装目录版返回 `400 UPDATE_UNSUPPORTED`，
  弹窗说明原因并提供「发布页」手动下载，避免把更新装到另一个目录却看起来成功了。
- **文档与 API。** `docs/api.md` 新增 §3.3 与 7 个 SSE 事件；`docs/usage.md` 新增
  「客户端自更新」；README 功能表同步。

## 后端

- `app/updater.py`（新）：Release 解析与版本比较、安装包资产选择、下载与校验、
  安装判定、PowerShell 助手生成与分离启动。
- `app/updateservice.py`（新）：单飞下载状态机（`idle` / `running` / `succeeded` /
  `failed` / `cancelled` / `installing`）、SSE 广播、安装编排。
- `app/server.py`：5 条 `/api/app/update*` 端点、`UpdateError` 映射、`exit_callback`
  接线；有任务 / 引擎忙时阻止安装。
- `app/main.py`：窗口模式把 `window.destroy` 作为优雅退出回调；`--no-window` /
  `--browser` 用 `ctx.shutting_down` 结束服务循环。
- `app/paths.py`：新增 `updates_dir()`；`app/config.py`：新增
  `ui.checkAppUpdate`（默认 `true`）。

## 验证

- `pytest`：**913 passed**（新增 20 条：Release 解析 / 资产选择 / 缓存 / SHA256 校验 /
  半成品清理 / 助手脚本转义与 BOM / 5 条端点 / 有任务时阻止安装 / 无下载与无退出回调）。
- `tsc --noEmit`：通过。
- `pnpm build`：通过（`index-dEYe9xlX.js` 662.48 kB / `index-Nk4EgqLt.css` 81.26 kB）。
- `build.ps1 -SkipWeb`：PyInstaller + 冒烟 + NSIS 全部通过；冒烟 health 通过，
  `TelaDesktop.exe` 的 FileVersion / ProductVersion 均为 `0.8.0`。
- 打包产物：应用目录 **45.2 MB**；安装包 **21.63 MB（22,682,482 字节）**。
- **仍需发布前实跑**：用两个相邻版本（例如 0.8.0 → 0.8.1）走一遍
  「检查 → 下载 → 重启安装 → 自动打开」闭环；本机只验证了打包与冒烟，尚未制造第二个
  Release 做真实自更新。

## 产物

- `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（45.2 MB）。
- `dist\TelaDesktop-Setup-0.8.0.exe` —— NSIS 安装包（22,682,482 字节）。
- `F:\TelaStudio-发布\TelaDesktop-Setup-0.8.0.exe` —— 工作区外的发布副本。
- SHA256：`A930E358E0941FC430C486BAEBABE2A64A16001E5C03575D3FEF4204948CEF7D`

## 已知限制

- 安装包未做 Authenticode 签名，SmartScreen 可能首次拦截。
- 更新是「原地覆盖安装」，没有应用级回滚；失败时旧版本仍可能可用，但安装器已替换
  部分文件，遇到问题请重新运行安装包。
- 安装助手依赖 Windows PowerShell 5.1（Windows 10/11 自带）。
- 自动更新只支持安装版；便携目录版与源码运行只提醒、不自动安装。
- 安装前不会保存未提交的界面状态，但工作台草稿有自动保存，队列 / 设置均落盘。
