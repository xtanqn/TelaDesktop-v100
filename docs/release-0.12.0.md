# Tela Desktop 0.12.0

> 2026-12-16 · 相对 `0.11.0` · 引擎仍为 **tela 0.5.22**
>
> 本版主题：**SelfLift 潜空间放大**。接入 tela 0.5.20+ 的 `--latent-upscaler`
> 两段式生成：首段在输出尺寸采样，3D latent 提升后在目标尺寸收尾。
> 默认关闭；关闭时旧 Spec / 旧 argv 逐字节不变。

## 下载

| 文件 | 大小 | SHA256 |
| --- | --- | --- |
| `TelaDesktop-Setup-0.12.0.exe` | 22,830,138 B | `B06B7B07FD56B0EF99C2CB2228926992EF1561886A2AD51A16A22D0E3E437B69` |

## 本版亮点

- **SelfLift 两段式**：工作台新增独立卡片，可配模型、首段步数 `S1`、目标倍率
  2× / 3× / 4× 或目标宽高；第二段步数自动等于 `总步数 − S1`。
- **规则 33 `V33_LATENT_*`**：把旧引擎、不兼容模式、步数/knots、模型缺失、目标尺寸
  与全部已知冲突挡在入队前。
- **模型资产**：新增 `latent_upscale_models/`「潜空间放大器」角色，资产页可见，
  工作台下拉可直接选。
- **估算 / 回放**：两段分辨率加权估算耗时与峰值显存；成品 RenderSpec 可回填
  `latentUpscale`，再渲染不丢设置。

## 新功能

### 工作台「SelfLift 潜空间放大」

```text
首段（S1 步，output 尺寸）→ 3D latent 提升 → 目标阶段（S2 步，目标尺寸）
```

- 生成参数：`--latent-upscaler <model>:<S1>+<S2>[:size=WxH|:x<scale>][:split=<sigma>]`。
- `sampling.steps` 仍是总步数；`S1` 必须 ≥ 1 且小于总步数。
- 目标倍率默认 2×；自定义目标宽高必须是 32 的倍数且大于首段。
- 输出文件名模板中的 `{size}` 使用**成片目标尺寸**，不再写首段尺寸。
- 支持从 RenderSpec 回填 `:xN` / `:size=WxH` / `:split=σ`；恢复的 `split` 在界面上
  只读显示，可一键清除。

### 模型资产

- 新增角色目录 `<模型根>/latent_upscale_models/`，资产页标签「潜空间放大器」。
- 推荐权重：`minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors`
  （约 691 MB，Apache-2.0）。
- 工作台提供下载入口；下载中心暂未内置该权重，需手动放到模型根。

### 校验规则 33

| 场景 | 结果 |
| --- | --- |
| 引擎 `< 0.5.20` | block（含音频建议 0.5.22+） |
| 故事板 / 长视频 / 配音 / 静图 | block |
| `S1 <= 0` 或 `S1 >= 总步数` | block |
| `--knots` 数量不等于「总步数 + 1」 | block |
| 模型为空 / 文件缺失 / 相对路径引擎不可达 | block |
| 目标宽高非 32 倍数 / 小于首段 / 只填一边 | block |
| window / denoise `< 1` / dwd / remake / dub / canvas / mask / facefix | block |
| 像素域 `--upscaler` / `--spectral` / controlnet / stop/resume | block |
| `--extend` 源未勾选 `:soft` | block |
| guidance / slg 与 SelfLift 组合 | warn（未真机验证） |

### 估算、回放与 UI 防呆

- 估算按 `S1 × 首段 MP + S2 × 目标 MP` 加权；峰值按目标分辨率并加 0.7 GB
  upscaler 权重，明确提示「省时间不省显存」。
- 成品 RenderSpec 的 `options` 会写 `latent-upscaler=...`；缺 `steps=` 时用
  `S1+S2` 推导总步数，避免回填后变成错误的 `6+19`。
- 回滚引擎、或在故事板 / 长视频 / 配音 / 静图模式打开旧草稿时，卡片变为警告，
  可点「关闭 SelfLift」清除残留设置，不需要重置草稿。
- 恢复的分数倍率（如 `2.5×`）显示为「当前」选项，不会被空白下拉吞掉。

## 行为变化与兼容性

- **默认关闭**：`latentUpscale.enabled=false` 时 argv 与 0.11.0 完全一致，
  现有草稿、配方、批量任务不受影响。
- **引擎门槛**：`--latent-upscaler` 需要 tela **0.5.20+**；含音频的 H3 建议
  **0.5.22+**（0.5.22 修复 split 跨段音频连续性）。
- 这个 flag **不在** `tela render --help` 里，应用按 `capabilities.latentUpscaler`
  （版本 `>= 0.5.20`）判断，不能用 help flag 探测。
- **只支持单段视频**：故事板、长视频、配音、静图暂不开放 SelfLift。
- **不替代像素超分**：`--latent-upscaler` 是潜空间两段式，和像素域 `--upscaler`
  是两套能力，互斥。
- **不省显存**：峰值仍在目标分辨率阶段；24 GB 卡不要直接把 960×544 拉到 4K。

## 修复与收紧

- `V33_LATENT_KNOTS` 按引擎实际语义校验：knots 是 sigma 边界，
  **数量 = 总步数 + 1**（8 步需要 9 个值）。
- 目标尺寸校验兼容旧草稿的 `output.size`（`WxH`），不只读 `width/height`；
  `extendFollowSource` 时跳过「目标必须大于首段」。
- RenderSpec 解析按**最右侧** `:S1+S2` 切分，Windows 盘符 / 路径中的冒号不再误判；
  `off` / `none` 不再报「格式不支持」。
- 手写 JSON 中的非数值 `scale`、`10**400` 等异常值不会让估算或 argv 抛异常。
- `extraArgs` 的 `--canvas=...` / `--mask=...` / `--facefix=...` 等 `=` 形式也会
  被规则 33 拦下。
- 校验规则总数 **32 → 33**；`README` / `AGENTS` / `docs/api.md` / `docs/usage.md`
  的规则数与 API 字段表同步更新。

## 升级注意

1. 先确认引擎是 **0.5.20+**；含音频的 H3 建议升级到 **0.5.22**。
2. 把 upscaler 权重放到 `<模型根>/latent_upscale_models/`，再在工作台选择。
3. `S1` 必须小于总步数；自定义目标宽高必须是 32 的倍数且大于首段。
4. 旧的 `0.11.0` 产物仍保留在 `dist\` 仅作历史对照，不要误当当前版本。
5. 不要把 `selflift` 加进采样器：`--sampler selflift` 仍会被引擎拒绝。

## 验证

```text
pytest         1067 passed
tsc --noEmit   通过
pnpm build     通过（index--bUQnp6M.js 749.37 kB / index-ChyrkYro.css 92.89 kB）
build.ps1      完整流水线通过（应用 + 冒烟 health + NSIS）
```

真机（RTX 5090 / tela 0.5.22 cu134 / abi v5）：

- SelfLift `256x256、5 帧、1+1`：`exit=0`，`latent_upscaler src=256x256 dst=512x512`，
  upscale 565 ms，总耗时 17.3 s。
- 成品 RenderSpec 的 options 同时含 `steps=2` 与
  `latent-upscaler=...:1+1:x2`；应用回填后再生成 token 一致，规则 33 校验 0 block。
- 既有 t2v / Ref2VA / 中文 `--shots` / RefMod / `tela serve` / 引擎安装回滚回归
  均未受本版影响。

## 已知限制 / 未验证

- **73 帧 8 步 A/B 未跑**：桌面浏览器占用约 30 GiB 显存，引擎预检只剩 1.1 GiB 空闲；
  属于环境限制，不是代码失败。
- **`:size=WxH` 只验证到引擎参数解析与规则**，真机只跑了 `:x2`。
- 故事板 / 长视频 / 配音 / 静图暂不支持；下载中心清单暂未加入 upscaler。
- 恢复的 `:split=σ` 只做只读展示与清除，未在 UI 中编辑。
- 目标宽高输入仍是逐键写 Spec，受后端 350 ms 防抖与 32 对齐影响；后续可改为
  blur 提交的本地草稿。
- 版本仍面向本机单用户；真实自更新闭环（0.11.0 → 0.12.0）未实跑。

## 构建信息

- 应用版本：`0.12.0`（`app/__init__.py` / `web/package.json` / `build.ps1` /
  `installer/installer.nsi` 一致）。
- 安装包：`dist\TelaDesktop-Setup-0.12.0.exe`（22,830,138 B，
  SHA256 `B06B7B07FD56B0EF99C2CB2228926992EF1561886A2AD51A16A22D0E3E437B69`）。
- 发布副本：`F:\TelaStudio-发布\TelaDesktop-Setup-0.12.0.exe`。
- 构建提交：`dcd5776 chore(release): 0.12.0`。
