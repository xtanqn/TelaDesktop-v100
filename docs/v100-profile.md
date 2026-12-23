# TelaDesktop V100 专版说明

本分支已全量对齐 TelaDesktop 上游 `0.16.0`（应用版本 `0.16.0`），面向 Tesla V100 sm70 与本地 V100 专版 tela 内核（0.5.25 sm70 构建），并保留 V100 定制层。

## 运行口径

- 日常出片使用工作台 `#/generate`，每次任务启动独立的 `tela render` 子进程。
- 本地服务 `#/serve` 默认关闭。只有用户显式选择启动模板并点击“启动 tela serve”后，才会启动常驻 `tela serve` 子进程。
- 工作台和服务页共享同一份 V100 配置定义，但各自生成自己的 argv，不存在后台隐式注入。
- serve 与工作台渲染互斥，避免争抢同一张 V100 显存。

## 硬件支持

- `sm_70` 被识别为 `V100 专版模式`，readiness 为 `warn` 而非 `block`。
- 官方 RTX 架构 `sm_86 / sm_89 / sm_120 / sm_121` 保持原有行为。
- `sm_70` 禁止 `dit=int8`、`nvfp4` 与 `attn=fp4`；推荐使用 `dit=bf16` 的 FP8 或 INT8 hybrid 检查点。
- `tela doctor --json` 中 `support=untested` 被视为警告，不再阻断。

## V100 预设

### FP8

- checkpoint：`E:/models/diffusion_models/minimax_h3_hybrid_fl2va_ref2va_b25-49-fp8_scaled.safetensors`
- text encoder：`E:/models/text_encoders/qwen3vl_32b_minimax_h3_int4_convrot.safetensors`
- video VAE（编码 / 解码统一）：`E:/models/vae/minimax_h3_sol_vae_fp16.safetensors`（编码侧张量与标准 fp16 VAE 字节一致；A/B 73 帧视频帧 MD5 全一致、峰值显存均 15.19 GiB）
- audio VAE：`E:/models/vae/minimax_h3_audio_vae_fp32.safetensors`
- quant：`text=w4a8`、`dit=bf16`、`attn-dense=sol`、`vae-video-dec=fp16`
- LoRA：`E:/models/loras/minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors`，强度 `0.75`，`fold`
- 采样：`euler / 4 steps / cfg 1 / shift 12/3`
- 其他：`vram-budget 16gb`（音频模式由工作台模式/用户选择决定）；不启用 spark
  - 内核 0.5.25 在 V100 上默认 `dense=sol, sparse=sol`，`--spark on` 会被绕过并输出告警；V100 真正 Spark 路径为软件模拟 INT8 MMA，明显慢于 Sol。
  - 显式保留 `attn-dense=sol`，0.5.25 下与默认 Sol 成片一致，便于排查和兼容旧配置。
- 默认几何：`864x480`、`73 帧`、`seed 666`（历史矩阵常用 `124 帧`，可在工作台调整）

### INT8（兼容模式，`dit=bf16`）

- checkpoint：`E:/models/diffusion_models/minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors`
- 其余组件路径与采样固定值同 FP8 预设
- `dit=bf16`：加载时把 INT8 检查点预反量化为 BF16 主机堆（约 36 GiB），走 FP16Safe + FP16 Tensor Core；`vae-video-dec=fp16`（原生统一 FP16 VAE 路径；旧 INT8 矩阵中的 `bf16` 是历史口径）

### INT8 原生（W8A16，`dit=int8`）

- 预设 ID：`v100-h3-int8-native-turbo-4step`，标题「V100 · INT8 原生 · turbo 4步」；checkpoint、LoRA、CLIP、SolVAE、采样与显存预算同 INT8 兼容预设，唯一差异为 `dit=int8`
- 内核路径：1-byte INT8 权重常驻显存（约 18.1 GiB，resident 提升一倍以上），计算时在线 INT8→FP16 + `cuBLASLtMatmul(CUDA_R_16F, CUBLAS_COMPUTE_32F)` 打满 V100 FP16 Tensor Core；即 **V100 原生 INT8 = W8A16**，无需额外客户端开关
- 分块注意力：内核 `chunked.cu` 已适配 BSHD 布局的 sm70 Sol-Attn / 稠密 CSR 路径，支持 `qkv_chunk` 自动分块；`TELA_SM70_INT8_TC=0` 可回退旧 `dp4a`，`TELA_SM70_ATTN=off` 可回退旧分块路径
- 实测口径（864×480，turbo_v4:0.75 fold，4 步 euler，seed 666）：22f DiT 15.63s → **8.79s（-44%）**，DiT 主机内存 36906 MiB → **18506 MiB**；124f / 240f 长视频无速度收益（约 ±4%），但分块路径画面正常、旧路径逐位回归一致；画质与 `dit=bf16` 为 4 步 turbo 数值路径差异（PSNR 约 25 dB），与 `TELA_SM70_INT8_TC=0` 回退逐字节一致
- 客户端门禁：`validate.py` 已移除 `sm_70 + dit=int8` 阻断（V18），旧 `dit=bf16` 与 FP8 预设不受影响

## 工作台与服务页关系

| 项目 | 工作台 `#/generate` | 本地服务 `#/serve` |
|---|---|---|
| 目标 | 默认每次任务独立渲染；可显式开启“进程常驻（热启动）” | 常驻 HTTP 服务，供 ComfyUI / 脚本 / Agent 调用 |
| 命令 | 冷启动：`tela render ...`；热启动：内部 `tela serve` + `/v1/videos` | `tela serve ...` |
| 参数来源 | V100 预设填入 Spec，可编辑后提交 | 用户选择 V100 启动模板，仅填入可见表单，不自动启动 |
| 生命周期 | 冷启动任务结束退出；热启动由工作台开关控制，连续任务复用同一进程 | 用户点击启动，轮询 `/health`，可 `/free`，可停止 |
| 默认状态 | 主要使用方式；热启动默认关闭 | 关闭 |

## 已知限制

- V100 专版内核为 `0.5.25`（基于上游 tag `v0.5.25` 的 sm70 构建）。此前 `0.5.20` 的能力差距（如未剪枝 Comfy-Org 检查点 `0.5.21+`）已满足；局部重绘 / FaceFix、5.25 新模型入口等仍以能力探测和后续实机回归为准。
- `0.5.20` 已从客户端和 payload 中移除，不再保留引擎备份；当前只安装 `0.5.25`。
- `E:/models/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors` 已不在当前模型目录，预设改用实际存在的 hybrid INT8 检查点。
- 发布内置引擎时需要确认 `tela.exe` 能加载 CUDA 12 运行库 DLL（`cudart64_12.dll` / `cublasLt64_12.dll`，客户端根目录或系统 PATH 可用），否则 sm70 内核无法启动。

## 0.5.25 特性接入现状（后续待办）

完整交付记录与逐项状态见 `docs/history.md` 的「0.13.100 V100 分支：内置内核升级 tela 0.5.25（2026-12-20）」。当前**不能认为客户端已完成 0.5.25 全部能力**：

| 能力 | 客户端现状 | 后续方向 |
| --- | --- | --- |
| `--extend` 无缝续写 | 源码有旧入口，V100 0.5.25 未验收 | 实机验证 UI/入队/出片与帧数、音频连续性、冲突校验 |
| TAEH3 实时预览 | 能力探测已识别 `previewVae/Fps/Kitty`，CLI 已验，客户端任务详情未端到端验证；**仅冷启动 render 支持实时预览，热启动 serve 不支持**（serve 强制 `preview=off`，无预览帧接口） | 确认模型根下 `vae_approx/` 文件识别、设置页就绪状态、ANSI/Kitty 预览；若要热启动预览需先扩展内核 serve 预览通道 |
| `--spectral` / `--spectral speed` | 已接入采样面板下拉（off / on / speed）、`--spectral` 输出、热启动请求级 options、RenderSpec 回填与规则 36 冲突校验；V100 `on` 已验证，`speed` 待测 | 测 V100 `speed` 的耗时与 4 步 turbo 画质取舍 |
| LiteCa `--step-cache liteca` | 客户端未接入 Spec/命令/UI | 加 ≥10 步确定性 ODE 选项并做 V100 对比 |
| TaoMate-RefVSR 2K 放大 | 无模型角色/页面/命令 | 模型下载、放大工具页、显存与性能评估 |
| Ideogram4 masked inpaint / img2img | 局部重绘页面向 H3 / FaceFix，未接 Ideogram4 | 先评估 sm70 运行兼容与显存，再接模型族/UI |
| 可选 NVENC 输出 | 命令构造未暴露 `--video-codec` / `--video-preset` | 增加输出编码选项、硬件探测与 libx264 回退 |
| RenderSpec/`--from`、未剪枝检查点、`--dub`、`--guidance`/`--slg` | 能力门或旧入口已有，V100 0.5.25 未实机回归 | 逐项实机验收后再标为已支持 |

V100 特别口径：默认 `dense=sol, sparse=sol`，预设已关闭 Spark；真正 Spark 路径为 sm70 软件模拟 INT8 MMA，明显慢于 Sol；上游许多新优化/新模型面向 SM80+，不代表 V100 自动可用或更快。

## 工作台进程常驻（热启动）

- 工作台新增“进程常驻（热启动）”开关，默认关闭。
- 端口统一：服务页端口与工作台热启动共用 `settings.serve.port`（默认 8765）；服务页修改端口失焦即保存，启动服务前/成功后也会写回配置；工作台每次热启动动态读取该端口，端口变化会重启常驻 serve，无需重启客户端。旧的 `workbench.hotStartPort`（8766）已移除。
- 开启后，工作台任务通过内部 `tela serve` 的 `/v1/videos` 执行，连续任务复用同一引擎进程。
- 模型身份指纹包括：checkpoint、LoRA 路径与强度、`quant.dit`、`quant.text`、`quant.vae-video-dec`、text encoder / VAE 路径、`vram-budget`（V100 预设下 spark 恒为关闭，不再影响热启动参数）。
- 指纹不变时，只改 prompt / seed / 分辨率 / 帧数 / steps / sampler / cfg / shift 不重新加载 DiT。
- 指纹变化时，工作台自动停止旧常驻进程并按新配置启动。
- 工作台热启动与服务页手动 serve 互斥；同一时刻只允许一个常驻引擎进程。
- 故事板、RefMod、Replay 不走热启动，保留冷启动路径。

V100 0.5.20 真机验证（INT8 hybrid，864x480/73f）：

- 首个任务：`dit=64.23s`，总 `95.42s`
- 第二个任务（仅改 prompt/seed）：`dit=26.66s`，总 `39.36s`
- `dit_load` 日志计数始终为 1，确认第二个任务未重新加载 DiT 权重。

## 素材库与输出目录

- 应用默认输出目录为同目录下的 `output`，缓存目录为 `output/temp`；目录不存在时自动创建。
- 新增加 `input` 素材目录，素材库同时扫描 `input` 与 `output`：
  - `input`：上传素材与手动放入的参考素材，卡片标记“素材”。
  - `output`：生成完成的成品，卡片保持成品语义。
  - 成品仍可被工作台选为参考素材，但来源分类保留，便于区分素材与产物。
- 作品库页与工作台“从作品库选”均支持按来源筛选，默认按创建日期分组显示。
- 上传入口在作品库页顶部，文件直接保存到 `input` 目录并立即入库；工作台素材选择直接使用入库路径，不再复制素材文件。
- 冷启动默认输出名模板改为 `{mode}_{seed}_{time}`，避免同模式同 seed 重复渲染覆盖旧成品。

## 长视频与多段衔接

长视频窗口模式、H3 Director 多段 latent 接帧机制、两者差异与后续开发基线已单独整理到：

- `docs/long-video.md`

当前桌面端 `long-video` 走一次 `tela render` 内部多窗口融合；H3 Director 走每段一次 render、`--context-latent` 接帧、导出时裁掉 overlap 后 concat。两条路线不要混用。

## 作品库回放限制

- `0.5.25` 内核已支持 `--metadata embed` 与 `render --from`，桌面端按引擎能力探测启用；V100 上该入口的实机回归待补测。
- `0.5.20` 已移除，不再支持引擎回滚；历史 0.5.20 产物兼容性按需另行验证。


## 资产默认模型与极简生成（2026-12-22）

- 资产页「设为默认」写回 `settings.modelDefaults`：`diffusion`（扩散模型）、`text_encoder`、`vae`（默认视频 VAE · 编码）、`videoVaeDecode`（默认视频 VAE · 解码）、`audioVae`、`lora`、`latent_upscaler`。视频 VAE 的操作按钮是角色下拉，不会把同一个文件一次覆盖三个 VAE 角色。
- 极简生成 `GET /api/minimal/profile?mode=...` 优先读取这些默认模型（名称 / 相对路径 / 绝对路径 / 解析后路径均可匹配），未设置时才回退官方固定文件名；依赖清单包含 `videoVaeDecode`，支持模型多根。
- 工作台模型面板始终显示 `text encoder / video VAE（编码）/ video VAE decode / audio VAE` 四项（所有预设通用），每项带「（未指定 / 引擎默认）」选项；官方预设读取资产页默认模型（从 V100 切回官方时四项重置为 `modelDefaults`，`checkpoint` / LoRA 等保持当前 UI 选择），未指定时由引擎按官方固定文件名读取。
- V100 / `sm_70` 下极简生成套用 V100 预设的非模型参数：`euler / cfg 1 / shift 12/3`、`quant = text:w4a8, dit:bf16, attn-dense:sol, vae-video-dec:fp16`、LoRA 强度 `0.75` / `fold`、`vram-budget 16gb`、Spark 关闭；**保持 8 步 SelfLift 二采（5+3、scale 2）**，步数不跟工作台 4 步预设走，也不覆盖用户设置的默认模型。界面会显示「V100 · turbo 参数（保持 8 步二采）」。
- 命令构造会显式传递文本编码器 / 视频 VAE / 音频 VAE 路径；校验规则在显式组件路径存在时跳过对应固定文件名要求，并允许 `sm_70` 上的 INT8 检查点搭配 `dit=bf16`。
- V100 预设的编码与解码 VAE 统一为 `minimax_h3_sol_vae_fp16.safetensors`。A/B 测试（首帧图 / 0.4MP / 73 帧 / 4 步 / euler / cfg 1 / shift 12/3 / seed 666 / 15GB）中两组 73 帧 MD5 全一致，峰值显存均 15.19 GiB，墙钟 69s vs 72s（噪声范围）；内核无需修改。

## 0.16.0 上游对齐说明（2026-12-22）

- 已接入上游 0.16.0 的 MV 制作工作台（`#/generate/mv`）、极简生成主模型选择与 SelfLift 开关、分镜编辑/单镜重跑、提示词失焦校验。
- 同时补齐了之前未引入的 0.14 极简生成页面/API、局域网访问口令与首启向导访问步骤，以及 0.15 素材拖拽/`@` 引用和故事板二级页面。
- V100 适配：
  - `sm_70` 下极简生成 / MV 的 INT8 检查点自动使用 `dit=bf16`（不跑原生 int8 GEMM）；
  - 极简生成读取 `modelDefaults` 默认模型，V100 套用预设的非模型参数但保持 8 步（5+3）SelfLift 二采；
  - 两个 V100 预设的编码 / 解码 VAE 统一为 SolVAE；
  - 模型多根（`TELA_MODELS` + `COMFYUI_MODELS`）顶层固定资源在极简生成依赖检查中同样可用；
  - 工作台常驻 `<workbench>` 的 serve 不阻塞极简生成/工作台渲染（按 owner 区分）；
  - MV 制作使用 `sessionStorage` 草稿与上次项目路由记忆，切到设置/服务再返回不丢未保存内容与项目上下文。
- 提示词输入重复/UI 错乱修复：恢复上游 `.prompt-color-wrap/.prompt-color-layer/.prompt-color-input` 浮层 CSS，高亮层绝对定位、输入层透明文字 + `caret-color`，不再出现两层文字。
- 版本号统一为 `0.16.0`，构建脚本仍保留 V100 分支的 NSIS 移除与内核资产（assets/presets）完整复制校验。
