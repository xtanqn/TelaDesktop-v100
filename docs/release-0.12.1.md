# Tela Desktop 0.12.1

> 2026-12-17 · 相对 `0.12.0` · 引擎仍为 **tela 0.5.22**
>
> 本版主题：**任务详情 TAEH3 实时预览**。把采样预览从「每步一张半块缩略图」升级为
> tela 0.5.22 的 TAEH3 神经解码（约 4 fps，ANSI / Kitty 双通道），并补上解码器下载。
> 同版本重打包还修复了模型下载的代理 / 跨盘转存问题，补全采样器，订正默认安装目录，
> 并把预览画框改为 16:9。

## 下载

| 文件 | 大小 | SHA256 |
| --- | --- | --- |
| `TelaDesktop-Setup-0.12.1.exe` | 22,846,098 B | `D48DECAFF015F644F9D7D06074AE821E0BD6EF2C3A1F5C3D2E08AB1EC1A77E1C` |

## 本版亮点

- **TAEH3 实时预览**：渲染中约 4 帧/秒刷新，同一采样步内可多次出帧，不再是每步一张。
- **ANSI / Kitty 双通道**：默认 ANSI 半块；引擎支持且设置选 `kitty` 时走 Kitty APC，
  长边 256×scale，画面更清楚。
- **解码器可下载**：清单新增 `vae-taeh3-preview`（约 9.9 MB），设置页与资产页均可一键下载。
- **下载链路修复**：无 scheme 代理自动补 `http://`、内置 `socksio` 支持 SOCKS、
  跨盘转存回退为复制、失败原因不再只剩「下载过程异常」。
- **采样器补全**：按引擎 `--help` 补全 0.5.22 的 10 个采样器，旧引擎自动裁剪。
- **默认安装目录订正**：全新安装落到 `%LOCALAPPDATA%\TelaDesktop`；老用户按注册表
  原目录原地升级。
- **预览画框 16:9**：高度保持 240px，画面 `contain` 居中，不再上下留黑边。

## 新功能

### 任务详情「采样预览」

应用按能力与资产选择 `--preview` 的值，避免让渲染失败或中途联网下载：

| 条件 | `--preview` 取值 |
| --- | --- |
| 引擎支持 `vae` 且模型根存在 `vae_approx/taeh3*.safetensors` | `vae:fps=4` |
| 缺解码器 / 设置关闭预览 | `linear` |
| tela 0.5.18 / 0.5.19 | `on` |

- `vae` 在文件缺失时会让整次渲染失败，`on` 会在渲染中自行下载约 9.9 MB；因此只在前述
  文件存在时使用 `vae`，其余情况一律 `linear`。
- `job.preview` 事件带 `seq` / `step` / `total` / `width` / `height` / `source` /
  `transport` / `fps` / `at`，前端标注「TAEH3 实时 / 线性估算 / 引擎预览」，并预加载
  下一帧避免 4 fps 切换时闪空。
- Kitty APC（`ESC_G … ESC\`）不是 CSI：日志清洗会先 `strip_apc()`，base64 不会灌进
  `run.log`。
- 4 fps 下 `preview.png` 反复 `os.replace`，与 `FileResponse` 的 Windows 共享冲突用
  3 次 20ms 重试兜底。

### 采样器补全

- 能力探测新增 `capabilities.samplers`，从 `tela render --help` 的
  `--sampler <...>` 枚举解析。
- 0.5.22 的 10 个值全部可选：`lcm` / `euler` / `piflow` / `res_multistep` /
  `res_2s` / `er_sde` / `euler_ancestral` / `dpmpp_2m` / `dpmpp_2m_sde` /
  `dpmpp_3m_sde`。
- 回滚到 0.5.18 等旧引擎时，下拉只显示该引擎实际接受的值，不会选中后被参数解析拒绝。
- 缓存版本升到 `CAPABILITY_PROBE_VERSION=3`，旧能力缓存自动失效。

### 解码器与模型资产

- 清单条目 `vae-taeh3-preview`：`sfumato-ai/TAEH3` 的
  `taeh3_decoder_int8.safetensors`，写入模型根 `vae_approx/`，可选、约 9.9 MB。
- 设置页「采样预览」区显示 TAEH3 是否就绪，并可直接下载。
- 引擎自行回退（日志出现 `disabling TAE preview`）时，前端来源翻转为「线性估算」。

## 修复

- **代理地址**：`127.0.0.1:7890` 这类无 scheme 的写法自动补 `http://`，不再抛
  `ValueError: Unknown scheme`。
- **SOCKS 代理**：内置 `socksio`；缺依赖时明确提示，而不是落到「下载过程异常」。
- **跨盘转存**：下载目录在 `D:`、模型根在 `F:` 时，`os.replace` 的 `WinError 17`
  改为「复制到目标盘 `.incoming` → 同卷原子改名」；失败保留 `.part` 便于续传。
- **错误信息**：代理非法、未知异常都带真实类型与文本，前端 toast 优先显示 `detail`。
- **默认安装目录**：`InstallDir` 改为 `%LOCALAPPDATA%\TelaDesktop`；`APP_ID` 仍为
  `TelaStudio`，已安装用户由 `InstallDirRegKey` 沿用原目录，不迁移、不丢数据。
- **预览画框**：16:9（`240 × 16/9` ≈ 426.7px 宽）、高度 240px、`object-fit: contain`
  居中；窄屏按 16:9 等比缩放。

## 行为变化与兼容性

- 版本仍为 **`0.12.1`**（0.12.1 的同版本重打包），无需迁移草稿、配方或任务。
- 预览默认走 ANSI；`kitty` 需要引擎广告 Kitty、设置显式选择，且渲染子进程**不能带
  `NO_COLOR`**（`env_for_engine()` 按 transport 决定）。
- 没有 TAEH3 解码器时回退 `linear`，预览会明确标注「线性估算」，不会被说成实时。
- 回滚引擎到 0.5.18 / 0.5.19 时预览自动回 `on`，采样器列表按该引擎裁剪。
- 采样器规则 `V14` 仍只对 `lcm` + ≤6 步 + 无 LoRA 给警告，不影响其他采样器。

## 升级注意

1. 覆盖安装即可；老用户安装目录不变，新用户默认 `%LOCALAPPDATA%\TelaDesktop`。
2. 首次使用实时预览前，到「设置 → 采样预览」下载 TAEH3 解码器（约 9.9 MB）。
3. 若配置过代理，可直接填 `127.0.0.1:7890`；SOCKS 代理需使用本次构建（已内置 `socksio`）。
4. 旧的 `0.12.0` 产物仍保留在 `dist\` 仅作历史对照，不要误当当前版本。

## 验证

```text
pytest         1083 passed
tsc --noEmit   通过
pnpm build     通过（index-COuCjwcI.js 752.08 kB / index-ChyrkYro.css 92.89 kB）
build.ps1      完整流水线通过（应用 + 冒烟 health + NSIS）
```

打包后端到端实测：

- 可写模型根下下载 TAEH3 解码器：`complete`，9,902,232 字节。
- `socks5://` 指向不存在的服务：返回「下载中断」，不是 `ImportError`。
- `127.0.0.1:7890` 自动补 scheme 后可正常下载。
- 跨盘 `D:` → `F:` 转存走复制回退（单元测试覆盖 `EXDEV` / `WinError 17`）。

## 已知限制 / 未验证

- **真机 GUI 的 TAEH3 观感与 Kitty 端到端尚未实跑**：构建与单测通过，但尚未在 GUI
  里完成一次真实渲染观察。
- TAEH3 的显存 / 步时增量、低显存下引擎自行 `disabling TAE preview` 的触发阈值未测。
- ANSI 半块受 `fit_preview_grid()` 限制（scale 4、16:9 约 160×90），要更清楚只能 Kitty。
- 预览始终是采样中间帧，不是最终画质；任务结束后保留最后一帧并明确标注。
- 采样器列表来自引擎 `--help`；自定义构建若省略该行，界面回退到 0.5.22 的完整 10 项。

