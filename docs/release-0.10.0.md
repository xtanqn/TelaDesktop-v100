# Tela Desktop 0.10.0

> 发布日期：2026-12-15
>
> 本版合并原 `0.9.0` 与 `0.10.0` 的变更，统一以 `0.10.0` 发布：包含 **`tela serve` 本地服务控制台**、**提示词库 C07** 与 **RefMod 批量创建 / 外部导入 F05**。

## 亮点

- **本地服务控制台（原 `0.9.0`）**：把 `tela serve` 从占位页变成可启动、观察、释放显存与停止的真实页面，并接进校验、引擎守卫与工作台互斥。
- **提示词库（C07）**：把常用片段或整段提示词存进本地库，按标签检索，一键追加或替换到当前提示词。
- **RefMod 批量与迁移（F05）**：一次选择多张参考图批量创建 RefMod，或把外部 `.safetensors` 安全导入模型根。

## 本地服务控制台（原 `0.9.0`）

### 启动与观察

- 启动 `tela serve`：checkpoint / preset 二选一，端口、CRF、像素格式、量化、LoRA、
  `--preload-codecs` 与高级参数（每行一个 token）。
- 状态卡：PID、端口、运行时长、显存 free / total / used、`jobs_queued` / `jobs_in_progress`、
  模型、ABI、GPU、`/health` 原始字段、子进程日志尾部（2 秒刷新）。
- **释放显存（不停止进程）**：调用 `POST /free`，显示释放前后与差值。
- 端点表：`/health`、`/v1/models`、`/v1/images/generations`、`/v1/images/edits`、
  `/v1/videos`、`/v1/videos/{id}`、`/free`；支持 curl 复制与 ComfyUI / 脚本接入说明。
- 局域网访问默认关闭；开启需确认风险，且**每次启动**都要重新确认；页面列出本机所有网卡地址。

### 可靠性

- 就绪判定按引擎真实行为校准：**加载权重期间 `/health` 也回 HTTP 200**，只有 `ready: true` 才算就绪；
  最长等待 120 秒。
- `degraded`：进程还在但 `/health` 连续失败；`failed`：进程退出并带引擎日志尾部。
- 停止：先 `/free`，再 Job Object 终止进程树（3 秒后强杀）；应用退出复用同一路径。
- 引擎安装 / 切换 / 回滚 / 删除与客户端更新在 serve 运行时被拒绝（`SERVE_BUSY`）；
  有渲染任务运行 / 排队时启动 serve 返回 `SERVE_RENDER_BUSY`。
- SSE 新增 `serve.state`。

### 与工作台互斥

- serve 运行时点「开始生成」会弹「停止 serve 并继续」确认框；批量生成直接提示先停服务。
- 规则 `V26_SERVE_RUNNING` 不再恒假，修复建议指向 `#/serve`。

## 提示词库（C07）

- 工作台提示词卡片新增「提示词库」：搜索标题 / 正文 / 标签，按标签筛选，追加到末尾或替换整段后插入。
- 支持保存当前整段、新建短片段、编辑用户条目与删除；用户条目存
  `config/prompts/<id>.json`，原子写、正文上限 64 KiB、标签最多 12 个。
- 导入 / 导出 JSON：导出只包含用户条目；导入逐条新建，坏条目跳过并计数。
- 内置 6 条只读模板：H3 三字段、Ref2VA 六段式、角色参考、单镜片段、台词片段、负面提示词。
- 台词模板同时包含中文与英文示例，使用 `<d>[Chinese] …</d>` / `<d>[English] …</d>` 标签。

## RefMod 批量与迁移（F05）

- **批量创建**：RefMod 页头一次多选图片（最多 50），一图一个 `tela refmod` 任务；共享
  concept / dtype / frames，逐个修改输出名；重名或目标已存在在入队前拦截。
- **外部导入**：多选 `.safetensors` 复制进主模型根 `refmods/`；只接受带 `refmod_meta`
  头的 RefMod 文件，同名默认拒绝，可勾选覆盖；一次最多 50 个。

## 界面与修复

- 提示词卡片的按钮顺序调整为「AI 优化 → 提示词库 → 插入骨架」。
- 生成页「生成模式」卡片移除 P0 徽标（后端 `p0` 元数据保留，不再显示）。
- 修正内置「台词片段 · 中英双语」只有英文台词的问题。

## 新增接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/serve` | serve 状态、端点与选项 |
| POST | `/api/serve/start` | 启动 serve |
| POST | `/api/serve/stop` | 停止 serve |
| POST | `/api/serve/free` | 释放显存 |
| GET | `/api/serve/log` | serve 日志尾部 |
| GET | `/api/prompts` | 提示词库列表与标签 |
| POST | `/api/prompts` | 新建或更新提示词 |
| DELETE | `/api/prompts/{id}` | 删除用户条目；内置模板只读 |
| POST | `/api/prompts/import` | 从 JSON 导入 |
| POST | `/api/prompts/export` | 导出用户条目 |
| POST | `/api/refmods/batch` | 批量创建 RefMod 任务 |
| POST | `/api/refmods/import` | 导入外部 RefMod 文件 |

完整字段与错误码见 `docs/api.md` §3.4、§4.2、§4.3。

## 升级说明

- 覆盖安装即可，`config / jobs / library / logs` 不会被删除；安装目录身份仍为 `TelaStudio`，
  老用户原地升级不丢草稿、队列与设置。
- 设置新增 `serve: { port, allowLan }`；老 `settings.json` 会用默认值深合并，无需手动迁移。
- `#/soon/serve` 仍然可用，会重定向到 `#/serve`。
- 新增 `config/prompts/` 目录用于提示词库，无需手动迁移。
- 内置模板由代码提供，会随版本更新；此前已「保存到提示词库」的副本是用户数据，不会被自动改写。
- RefMod 导入只接受带 `refmod_meta` 的文件；普通模型 `.safetensors` 会被拒绝。

## 验证

- `pytest` **931 passed**（覆盖 serve、C07、F05 及既有功能）。
- `tsc --noEmit` 通过；Vite build 通过（`index-Bo261dCC.js` 697.90 kB /
  `index-s8VFV-tP.css` 85.11 kB）。
- `build.ps1 -SkipWeb` 通过：PyInstaller 应用 + 冒烟 health + NSIS 安装包。
- 真实引擎 `0.5.18` 下已验证 `tela serve` 启动 → `/health` ready（约 13–25 秒）→ `/free`
  回收约 11.3 GB → 停止。
- **未验证**：局域网 `--listen 0.0.0.0` 的跨设备访问；RefMod 批量创建与外部导入在真实引擎上的逐项点验
  （目前由 fake 引擎测试覆盖）；打包后 WebView 界面的完整点击流程。

## Release 附件

- `TelaDesktop-Setup-0.10.0.exe` —— NSIS 安装包
  - 大小：22,718,998 字节
  - SHA256：`9A60D3DA234E3606AD336F6C6193F6F55DCDEE0856B1274A0F78971EC26D3716`

> 原 `0.9.0` 构建不再单独发布；其功能已包含在本版中，旧 `0.9.0` 安装包仅作历史对照。

## 已知边界

- 提示词库暂不提供版本历史、云端同步或按模式自动推荐。
- RefMod 导入不做跨盘移动 / 批量删除；批量创建的每个任务仍走串行队列。
- serve 的在线试调表单尚未实现（端点卡只给 curl 复制）。
- 其余未完成项不变：局部重绘 · FaceFix、模型离线 zip 导入、`tela quantize` 向导。
