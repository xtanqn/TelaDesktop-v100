# Tela Desktop 0.10.1（补丁）

> 发布日期：2026-12-15
>
> `0.10.0` → `0.10.1`：任务详情新增**采样过程预览**，并修正预览控件的水平居中。
> 本版不改变引擎、模型目录或用户数据结构，属于可直接覆盖安装的体验补丁。

## 亮点

- **运行中能看到采样画面**：把 tela 的 ANSI 半块 HUD 解码成低清 PNG，按采样步更新到任务详情。
- **预览控件居中**：预览图与说明改为纵向排列并水平居中，不再偏在卡片左侧。
- **可控、可关闭**：设置页可开关预览、切换标准/高清；关闭后仍保留 `step n/m` 进度。

## 新增与改进

### 任务详情采样预览

- `render` 任务运行时，runner 把 tela 的 ANSI truecolor 半块 HUD 解码成 PNG，
  每个采样步最多更新一帧，写入 `<jobDir>/preview.png`。
- 任务详情显示“第 n / m 步”和尺寸；标准档约 `90×90`，高清档约 `120×120`。
- 预览来自终端 HUD，是**降噪缩略图**，不是最终画质；运行中显示，失败/取消保留最后一帧，
  成功后隐藏并以产物卡片为准。
- `refmod` / `quantize` 没有预览；引擎没有 `--preview` 能力时自动降级为无图，不影响渲染。
- 新增 `job.preview` SSE 事件与 `GET /api/jobs/{id}/preview` PNG 端点；图片走独立 HTTP，
  不把 base64 塞进 SSE，像素数据也不进入 `run.log`。

### 设置与界面

- 「设置 → 通用 → 任务详情显示采样预览」默认开启，可关闭；关闭后引擎仍以最小
  `--preview-scale` 输出进度，避免长任务产生无用的预览数据。
- 「采样预览清晰度」：标准（scale 3）/ 高清（scale 4）。
- 预览卡片的图片与说明改为纵向、水平居中；小屏下保持响应式尺寸。
- 前端新增 `JobPreview` 类型、`jobPreviewUrl()`、`job.preview` 的局部缓存 patch。

### 兼容与版本

- 版本号同步 `app/__init__.py`、`web/package.json`、`build.ps1` 默认值、
  `installer/installer.nsi` 的 `APP_VERSION` / `APP_VERSION4`（`0.10.1.0`）。
- 设置新增字段通过深合并写入，旧 `settings.json` 无需手动迁移。
- 不修改 `config / jobs / library` 的目录布局；覆盖安装不会删除用户数据。

## 升级说明

- 直接覆盖安装即可；安装目录身份仍为 `TelaStudio`，草稿、队列、作品库与设置保留。
- 运行中的旧任务不补生成历史预览；新任务开始采样后才会出现预览。
- 预览默认开启。若长任务不需要画面预览，可在设置中关闭；关闭不影响进度显示与产物。
- 自更新检查按版本号比较，`0.10.1` 可以正常识别为比 `0.10.0` 更新。

## 验证

- `pytest` **943 passed**（新增 12 条采样预览相关测试）。
- `tsc --noEmit` 通过；Vite build 通过（`index-DE6Lk1Dx.js` 701.48 kB /
  `index-YlSV8sKL.css` 85.73 kB）。
- 真实 tela `0.5.18` + RTX 5090：320×320 / 5 帧 / 2 步经 JobRunner 跑通，
  按采样步产出 `90×90` 预览，最终 PNG 正常落盘，`run.log` 不含 HUD。
- `build.ps1 -SkipWeb` 通过；PyInstaller 应用 + 冒烟 health + NSIS 安装包均成功，
  exe / 安装包版本均为 `0.10.1`。

## Release 附件

- `TelaDesktop-Setup-0.10.1.exe` —— NSIS 安装包
  - 大小：22,730,619 字节（21.7 MB）
  - SHA256：`83AB6124629372E97710C55996661F1494CF69CB30EEB81BEA6952B90AD44B0D`

> Release 只上传安装包；免安装目录版仅作为本地构建产物，不随 Release 发布。

发布副本：`F:\TelaStudio-发布\TelaDesktop-Setup-0.10.1.exe`（与构建产物哈希一致）。

## 已知边界

- 预览是 `90–120px` 的低清缩略图，不提供全清/高帧率实时预览。
- 每个任务只保留最新一帧，不保存逐步历史或动画；预览能力依赖 tela 的终端 HUD 输出。
- `refmod` / `quantize` 任务没有采样预览。
- 预览图不进入作品库索引，也不进入 `run.log`；它只是任务运行期的辅助画面。
- 其余未完成项不变：局部重绘 · FaceFix、模型离线 zip 导入、`tela quantize` 向导、
  serve 在线试调、独立示例工程。
