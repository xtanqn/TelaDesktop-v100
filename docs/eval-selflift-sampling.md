# 评估：把采样替换为 SelfLift 的可行性与改造成本

- 评估日期：2026-12-16
- 基线：应用 `0.11.0`，受管引擎 **tela 0.5.22**（`bin\tela.exe`，abi v5）
- 结论口径：本仓库是 **tela 的 GUI**（`app/` + `web/`），本身不跑采样，只把 `spec.sampling` 翻译成
  `--sampler/--steps/--knots/...` 交给 `tela.exe` 子进程。因此「替换采样」不是一个 GUI 改动，
  而是一个**引擎改动**（或换后端）。

> **2026-12-16 更正**：tela **0.5.20** 已经把 SelfLift 做成
> `--latent-upscaler` 的 `<S1>+<S2>` split，**不是** `--sampler selflift`
> （该采样器值至今仍被拒绝）。本文 §2.4 的“引擎今天会拒绝”只适用于采样器值；
> `--latent-upscaler` 的接入方案与任务拆分见
> `docs/superpowers/plans/2026-12-16-selflift-latent-upscaler.md`。

---

## 0. 结论（TL;DR）

| 层面 | 可行性 | 成本 | 判断 |
| --- | --- | --- | --- |
| GUI 层（加一个采样器值 / 参数面板） | 高 | 约 **1 人周**（含测试与文档） | 但**今天做不了**：引擎会硬拒，见 §2.4 |
| 引擎层（在 tela 的 C++/CUDA 采样器里实现 SelfLift） | 中低 | 约 **10–17 人周**（1 名熟手 2.5–4 个月），且 H3 适配是论文未覆盖的研究项 | **不建议** |
| 后端层（换成 ComfyUI + comfyui-SelfLift） | 低 | **3–5 人月**起，等于重写产品 | **不可行** |
| 旁路（GUI 编排「低分辨率首采 → latent 放大 → 低去噪二采」） | 待验证 | spike **1–2 天**；可行则 GUI **3–5 人日** | **推荐先做这个** |

一句话：**「替换采样为 SelfLift」在本仓库没有便宜的落点**——引擎不接受 `selflift` 这个采样器值，
SelfLift 走的是另一条路：tela **0.5.20** 的 `--latent-upscaler` 两段式 split（见文首更正）。
采样器层面的成本在 tela 引擎里，而 SelfLift 的 H3 音视频适配目前只有 ComfyUI 社区实验件
（作者自述 research prototype），论文本身只在 rectified-flow **图像**模型
（FLUX.2-Klein / Z-Image-Turbo）上验证过。

建议动作：先做一个 1–2 天的可行性 spike（§3 路径 C），把「提速」需求用**已有的**
latent 放大 + 二采满足；同时在 GUI 里补上目前完全没接的 `--upscaler`（§5 建议 ②）。
「引擎内实现 SelfLift」上游 tela 0.5.20 已以 `--latent-upscaler` 提供（见文首更正），
不需要自己 fork，按文首计划接入即可。

---

## 1. SelfLift 是什么，它要求引擎交出什么

SelfLift（[arXiv 2609.02036](https://arxiv.org/abs/2609.02036)，[中文摘要](https://www.shaqiu.cn/tracking/research%3Aarxiv%3A2609.02036)）
是**渐进分辨率采样**：前 k 步在低分辨率 latent 上跑，把结果「提升」到全分辨率，再在全分辨率上收尾。

- **SelfLift-zero**：训练无关。用「直接插值提升的 latent」与「提升后过一遍 VAE 解码→重编码得到的 latent」
  之差，作为**局部伪影风险信号**与**模型本征修正方向**，在 transition sigma 处重新加噪后续跑。
  收益：FLUX.2-Klein / Z-Image-Turbo 端到端延迟 −41.5% / −44.1%。
- **SelfLift-rich**：需要同策略自恢复蒸馏（要训练），论文里是「与时间步蒸馏叠加」的加速路线。

对引擎的硬性要求（不是 CLI 层面能绕过的）：

1. 能在第 k 步**中途取出 latent**，并以同一 seed / 同一 schedule 续跑；
2. 能做 **latent 空间重采样**（空间 ×0.5 / ×2，视频还要处理时间维）；
3. 能做 **一次全分辨率 VAE 解码 + 重编码往返**（风险图与修正方向都来自这个往返）；
4. 能在任意 sigma 处**加噪**（不是「从干净图重新 img2img」）；
5. 确定性：同一 seed 下 A/B 可复现；
6. H3 特有：视频 latent + **音频 latent 双流**，音轨怎么处理论文没写。

H3 侧的社区适配（[comfyui-SelfLift](https://github.com/facok/comfyui-SelfLift)）明确写着：
图像路径「最成熟」，**H3 音视频路径是论文未验证的实验件**，还需要额外移植 TST 时间注意力修正；
采样器只接受标准 `euler` + 模型默认 scheduler（其它采样器被拒）。
这些都说明：**H3 上的 SelfLift 还不是能进产品的状态**。

---

## 2. 本仓库的「采样」事实基线

### 2.1 Spec 与 argv

- `app/spec.py:526` 起：`sampling = {sampler, steps, cfg, shift, knots, guidance, slg}`。
  基础默认是 `lcm / 6 步`，但 `default_spec()` 里多数视频模式（i2v / t2v / ref2va-multi / dub /
  long-video）会覆盖成 `euler / 25`；图像 `euler / 25`，`pih3-fast` 用 `piflow / 4`。
- `app/command.py:317-327`：把上面 5 个键直接映射成 `--sampler/--steps/--cfg/--shift/--knots`。
  GUI 对采样器的理解到此为止——**一个字符串**。

### 2.2 前端只有一个三选下拉

`web/src/components/workbench/ParamsPanel.tsx:55`：`const SAMPLERS = ["lcm", "euler", "piflow"]`。
引擎 0.5.22 实际接受 10 个（`lcm euler piflow res_multistep res_2s er_sde euler_ancestral
dpmpp_2m dpmpp_2m_sde dpmpp_3m_sde`），但界面只暴露 3 个。加一个值的界面成本接近于零。

### 2.3 校验与能力探测

- `app/validate.py:461-486`（`V14_LCM_NO_LORA`）：唯一一条按采样器分支的规则。
- `app/engine.py:390-425`：能力用 `tela --help` 文本探测（`flags` 集合 + `textQuant` 值级特例），
  前端据此隐藏旧引擎会拒绝的控件（`ParamsPanel` 的 `supportsW4a16` 等）。
  **这套机制可以直接复用**给任何新增采样参数。

### 2.4 硬证据：`--sampler selflift` 引擎今天会拒绝

```
tela: sampler=selflift: must be one of lcm euler piflow res_multistep res_2s er_sde
      euler_ancestral dpmpp_2m dpmpp_2m_sde dpmpp_3m_sde
```

（`bin\tela.exe render --sampler selflift ...`，退出码 1，参数解析阶段即失败。）

这条拒绝只针对**采样器值**。tela 0.5.20 的 SelfLift 是 `--latent-upscaler <model>:<S1>+<S2>...`
的两段式 split：它有意不写进 `tela render --help`，也没有把 `selflift` 加进采样器列表。
`--latent-upscaler` 已在应用里按引擎版本 `>= 0.5.20` 接入，和这里的采样器拒绝是两回事
（见文首更正）。

也就是说：**GUI 里先放一个 `selflift` 选项、等引擎以后支持**这种「占位」做法不可行——
用户会拿到一个跑到一半才失败的队列任务，而不是一条校验错误。

### 2.5 引擎是外部依赖，不是本仓库的代码

- `app/engine.py:52`：`GITHUB_REPO = "sfumato-ai/tela"`；安装/升级走上游 Release 资产
  （`tela-windows-x86_64-cu134.zip` / `-cu128.zip` + `SHA256SUMS.txt`）。
- 引擎源码在 `native/`（C++20 + CUDA）：采样循环 `models/h3/dit_sampler.cpp`（约 71 KB）、
  编排 `models/h3/pipeline.cpp`（约 76 KB）、长视频窗口 `dit_windowed.cpp`（约 69 KB）、
  已有 3D latent 放大器 `latent_upscaler.cpp`（约 34 KB）、VAE 编码 `video_vae_encode.cpp`（约 28 KB）。
- 许可：**BUSL-1.1**（4 年后转 Apache-2.0）。允许修改与再分发，但每一份修改副本都携带 BUSL 义务；
  自建 fork 还要自建 Release 通道（应用默认只认上游仓库与资产命名）。

---

## 3. 三条路径与成本

### 路径 A：在引擎里实现（上游 PR 或自维护 fork）—— 10–17 人周

| 阶段 | 内容 | 人周 |
| --- | --- | --- |
| M1 对齐 | 读 `dit_sampler/pipeline/dit_windowed/cache`，在 0.5.22 上建可复现基线（3 条片 × 3 采样器，记录耗时/显存/质量） | 1–2 |
| M2 最小可行 | 低分辨率前缀 + 直接 latent 提升 + transition sigma 重新加噪 + 全分辨率收尾（**不做**伪影修正） | 2–3 |
| M3 伪影感知修正 | VAE 往返风险图 + 加权修正方向（SelfLift-zero 的核心，实验量最大） | 2–3 |
| M4 H3 音视频适配 | 音频 latent 是否降采样/冻结、口型与时间一致性；很可能需要 TST 类修正 | 2–4 |
| M5 与既有特性磨合 | windowed 长视频（`window-blend` / pin / carry）、spark 稀疏注意力与 `--spark-reblock-reuse` / `--ref-cache` 等跨步缓存（它们假设采样轨迹连续）、量化路径（w4a8/nvfp4）、`--preview` HUD 步号、seed 确定性 | 2–3 |
| M6 回归与发布 | 三档 GPU × cu128/cu134、`SHA256SUMS`、`--version` 冒烟、与 0.5.x 上游同步 | 1–2 |

风险（按严重度）：

1. **质量不确定**：H3 是音视频双流，低分辨率前缀可能牺牲口型精度与运动连贯；社区件自称实验性。
2. **显存不降**：峰值仍出现在全分辨率那一段（外加一次全分辨率 VAE 解码/编码），
   对本应用「6–24 GB 显存预算 + w4a8 + 窗口」的定位几乎没有帮助，收益只在耗时。
3. **与窗口长视频正交性差**：30 s 模式的 `warmup:4:5` 混合、pin 段与「前 k 步低分辨率」很难同时成立。
4. **fork 维护成本**：tela 处于 beta、0.5.x 迭代很快（0.5.18 → 0.5.22 已跨 4 个版本，
   且中间夹着 1113 编码缺陷），自维护采样补丁每次升级都要重放。
5. **许可**：BUSL-1.1，分发修改版要随附许可并满足 Additional Use Grant。

### 路径 B：换后端到 ComfyUI —— 3–5 人月，不建议

`comfyui-SelfLift` 现成，但代价是把整个产品重写一遍：`app/command.py`（Spec→argv，955 行）、
`runner.py`（子进程 + Job Object + 取消兜底）、`jobprobe.py`（进度行解析）、`preview.py`
（ANSI HUD → PNG）、`diagnose.py`、`engine.py`（安装/回滚/doctor）、`serve.py`、
`renderspec.py`、`refmods.py`、`storyboard`/`extend`/`dub` 的 argv 构造全部只对 tela CLI 成立。
ComfyUI 侧的进度要换成 WebSocket/`/history`，预览要换成它的 latent preview。这不是「替换采样」，
是「换一个产品内核」。

### 路径 C：GUI 编排「两段式」—— 先 spike，通再做

tela 已经有两个可用的积木：

- `--upscaler <name|path|off>[:x<scale>][:vae=…][:quant=…][:detail=…][:interval=…]`：内含
  `latent_upscaler.cpp`（3D、带时间分块与显存分层），另有 seedvr2 / relayvsr 两档超分；
- `--denoise <0..1>` + `--from <png|json|mp4|safetensors>`：从既有结果做低去噪二采。
  注意应用侧 `V10_DENOISE_WITHOUT_CANVAS`（`app/validate.py:386-402`）目前**只在有 canvas 时**
  放行 `denoise < 1`，走这条路要新增一个「二采」分支，而不是放宽这条规则——放宽会让普通模式
  也能提交无意义的低去噪任务。

社区已有等价人工流程被验证可用（首采 → 3D latent 放大 → Euler 3 步、denoise 0.25 精修，
音轨沿用首采，[实测记录](https://lcz.me/topic/3735#2)）。这条路的画质不如 SelfLift
（没有伪影感知修正），但**零引擎改动**，且能用上 tela 已经调优过的 3D latent 放大器。

**未验证的关键点**（spike 要回答的）：CLI 是否允许「渲染到第 k 步后把 latent 落盘」。
`--request request.safetensors -o latent.safetensors` 这条用法在 `--help` 里存在但语义没写清楚，
`--from safetensors` 是否接受普通渲染的中间 latent 也未知。若两者都不行，路径 C 退化为
「首采成品 mp4 → `--from` 低去噪二采」，收益只剩重绘细节，没有低分辨率前缀的省时效果。

**如果 spike 通过**，GUI 侧工作量：新 `spec` 段（`progressive`）+ 2–3 个 argv 参数 + 一条校验
（二采 denoise 与 steps 的组合）+ 二次任务编排（`jobs`/`runner` 里的链式执行与产物命名）+
进度/预览对两次渲染的合并显示 + 1 个配方示例，约 **3–5 人日**。

---

## 4. 万一引擎真加了 `--sampler selflift`：GUI 改造成本明细

| 文件 | 改动 | 人日 |
| --- | --- | --- |
| `app/spec.py` | `sampling` 增字段（`selflift: {enabled, transition, scale, rho}`）+ `normalize` 白名单 | 0.5 |
| `app/command.py` | 新参数拼装（或按 sampler 值分派） | 0.5 |
| `app/validate.py` | 3–4 条规则：`transition < steps`、`scale` 与 32 像素/时间对齐、与 `window`/`upscaler`/`refmod` 冲突、与 `lcm`/`piflow` 组合的告警 | 1 |
| `app/engine.py` | 能力探测加 `--selflift` flag（复用 `flags` 集合） | 0.25 |
| `app/estimate.py` | 耗时按「前 k 步 × scale²」折算（`75` 行现在是 `steps × frames × MP` 线性） | 0.5 |
| `app/renderspec.py` | 写入/回放新字段，保证「1:1 回放」不丢设置 | 0.5 |
| `web/.../ParamsPanel.tsx` + `lib/types.ts` + `lib/spec.ts` | 开关 + 三个数值控件 + 默认值同步 | 1 |
| `tests/` | 默认值、argv 黄金用例、规则分支、估算折算、回放往返 | 1.5 |
| 文档 | `docs/api.md`（无新端点，但 `renderspec` 字段）、`docs/usage.md`、`README.md`、`docs/history.md` | 0.5 |

合计约 **6 人日（≈1.2 周）**，含评审。注意这不包含 §3 路径 A 的引擎工作，也不包含
「预览 HUD 步号语义变化」的排查——如果引擎把 `step n/m` 改成「有效 NFE」，`jobprobe.py`
与 `runner.py:837-942` 的「每采样步最多一帧」逻辑要一起改。

---

## 5. 建议

**不做「替换采样」，先做这三件低成本的事：**

1. **（1–2 天）路径 C 的 spike**：用 0.5.22 实测 `--request` / `--from safetensors` / `--denoise`
   能否串成「首采 → latent 放大 → 二采」。结论写回本文件。
2. **（2–3 天）把 `--upscaler` 接进工作台**：目前 GUI **完全没有**暴露它（`app/command.py` 里没有
   `--upscaler`，`spec.py` 也没有对应段）。这是现成的、已调优的高清路径，比改采样器便宜两个数量级。
3. **（0.5 天）把采样器下拉补全到引擎支持的 10 个**，并用 `capabilities.flags` 门控旧引擎——
   顺带验证「加一个采样器值」的完整成本，为将来上游真加 SelfLift 铺路。

**不做**：fork tela 实现 SelfLift；换 ComfyUI 后端。

**重新评估的触发条件**（任一成立再看）：
- 上游 tela 自己发了渐进分辨率 / 两段式采样的 flag（那时 GUI 成本就是 §4 的 1 周）；
- 我们需要 4K 长视频且 `--upscaler` 已不够用（那时优先做「超分 + 二采」编排，而不是改采样器）；
- 有人愿意承担 §3 路径 A 的 10–17 人周，并且先在 ComfyUI 上拿到 ≥25% 端到端提速 + 质量不降的证据。

**验收门（任何实现方案都必须先过）**：
- 质量：人脸特写 / 快速运动 / 长镜头（含口型与音频）三类各 3 条，A/B 与现有采样器对比，
  SSIM/LPIPS + 人工盲评；
- 速度：**端到端**（含 VAE 往返与二次解码）≥25% 才值得；
- 稳定性：10 个采样器 × 3 档尺寸 × 2 档量化的回归不退化；`--preview` 预览、进度、耗时估算不产生误导。

---

## 参考

- SelfLift 论文与摘要：<https://arxiv.org/abs/2609.02036>、<https://www.shaqiu.cn/tracking/research%3Aarxiv%3A2609.02036>
- ComfyUI 实现（含 H3 实验适配与限制）：<https://github.com/facok/comfyui-SelfLift>
- 解除 euler 限制的社区变体：<https://github.com/demon820308/ComfyUI-SelfLift-Any>
- tela 引擎（源码、CLI、许可）：<https://github.com/sfumato-ai/tela>
- 首采 → latent 放大 → 二采的人工流程实测：<https://lcz.me/topic/3735#2>
