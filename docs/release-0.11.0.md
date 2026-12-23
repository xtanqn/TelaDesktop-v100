# Tela Desktop 0.11.0

> **引擎升级到 tela 0.5.22**，并把 0.5.20–0.5.22 暴露的新能力一次适配到应用：
> 故事板镜间串接、`:prompt` 参考、成品参数复现/回放、guidance / slg / dial、
> `--extend` 续写与 `--dub` 配音。本版同时包含引擎适配复核修复。

## 下载

| 文件 | 大小 | SHA256 |
| --- | --- | --- |
| `TelaDesktop-Setup-0.11.0.exe` | 22,802,915 B | `0E21F0F39DF3984BCE6C4B4DDACA10FD36B4D51F76290F4A857C4212AAE252B3` |

## 引擎升级

从 tela **0.5.18** 直接跨到 **0.5.22**（cu134 / CUDA 13.4 / abi v5）：

- 发布资产按驱动 CUDA 上限选择：`-cu134.zip` → `-cu128.zip` → legacy
  `windows-x86_64.zip`。
- `doctor()` 兼容 0.5.22 的对象型 `checkpoints` 与复数 `vaes` / `text_encoders`；
  修正视频 / 图像 VAE 文件名匹配与 `missing_components`。
- `nvidia-smi` UTF-8 兼容层收敛到 `< 0.5.20`；`JOB_SHOTS_PROMPT_CODEPAGE` 只在
  `< 0.5.19` 生效。
- 两段式 CUDA 版本比较改为 `cuda_key()`，修复 readiness 的 12.8 下限此前实际失效。
- 精度面板按部件拆分，新增 `text=w4a16`（仅 0.5.22+ 显示）。

## 新能力

### 故事板镜间串接与 per-shot 参考

0.5.22 的 `--shots` 从第 2 镜起默认 `chain: true`。应用改为**默认显式写 `chain: false`**，
保持旧版「每镜独立」；勾选「与上一镜衔接」后才串接。镜头卡片还支持本镜 `refs` / `refmods`
/ `cfg`；0.5.18 引擎隐藏这些控件，只写旧五键。

### `--ref ...:prompt`

素材槽新增「仅提示词」开关：参考只进提示词编码器，跳过 VAE / DiT 参考行，省显存、防抄图。
音频、`--pins` 固定槽与 Viggle Remake 会被 `V32` 阻断。

### 成品参数复现 / 1:1 回放

- 输出默认写入 RenderSpec（`--metadata embed`），可改为不写入。
- 作品库新增 **「载入内嵌参数」** 与 **「1:1 回放」**。
- `app/renderspec.py` 读取 PNG `tEXt`、MP4 `comment`、safetensors `metadata` 与 JSON；
  回放模式只发 `render --from <成品> -o <新文件>`，不补应用默认参数。

### guidance / slg / dial

专家模式新增 `--guidance`、`--slg` 与 `--dial`；模型根扫描 `dials/` 与
`loras/dials/`。`V32` 覆盖语法、范围与能力门：guidance 非 `off/linear` 需 CFG > 1.0，
slg 块索引 0–49，dial 强度 0–10。

### `--extend` 续写

接着已有视频 / 音频生成下一段。支持帧数锁定（`5+17k` / `39+51k`，`soft` 例外）、
`at`、`no-audio` 与「跟随源片段尺寸」；与 `--dub`、`--shots`、`--window-frames`、
`--spectral` 冲突时阻断。

### `--dub` 配音

新 `#/tools/dub` 页：单个源视频 + 提示词，只重生成音频。命令不写
`--frames/--width/--height/--size`，mp4 保留原画面（`-c:v copy`），支持
`wav` / `flac` / `mp3` 纯音频输出。默认采样 **25 步**，支持挂载多个 LoRA。

## 修复与收紧

- 引擎资产回退：cu128 主机不再越过 legacy 选 cu134。
- `doctor()` 驱动下限按 `build.cuda_toolkit` 推导，并新增 `GPU_DRIVER_UNSUPPORTED`。
- `w4a16` 改为通过 `--help` 探测，避免旧引擎误显示。
- 校验规则从 31 条扩到 32 条（V32：`:prompt`、RenderSpec/replay、guidance/slg/dial、
  extend、dub）。
- 配音任务产物收集支持 `.mp3`。

## 升级注意

1. **LoRA 应用方式**：预量化 INT4 检查点只能用 `:branch`，`:fold` 会被 0.5.22 拒绝。
2. **输出带元数据**：0.5.22 默认 `--metadata embed`；要干净输出选 `none`。
3. **显存更保守**：Windows WDDM 预留会让可用显存略降，极端尺寸可能需要下调一档。
4. **预览日志更大**：TAEH3 让 `--preview on` 的 ANSI 输出变大（73 帧约 3.6 MB）。
5. **Turing 仍未放开**：0.5.22 支持 `sm_75`，但应用硬件门槛仍按 `sm_86` 起判定。
6. `:prompt` / `--extend` / `--dub` 的真实出片尚未逐项跑完；当前由单元测试、黄金 argv
   与引擎 `--dry-run` 覆盖。

## 验证

```text
pytest        1020 passed
tsc --noEmit  通过
pnpm build    通过
build.ps1     完整流水线通过，smoke health = 0.11.0
```

真机（RTX 5090 / 0.5.22 cu134 / abi v5）：

- t2v 320×320 / 73 帧 / euler 8 步：30.4 s。
- Ref2VA，中文素材目录 + 中文输出名：30.8 s。
- 中文 `--shots` 13 字用例（UTF-8 / BOM / 转义 / ASCII）全部通过。
- 0.5.18 时代 RefMod 跨版本加载、0.5.22 新建 RefMod 均通过。
- `tela serve` 36.5 s ready，`POST /free` 回收 11,326 MB。
- 受管引擎 0.5.18 → 0.5.22 → rollback → forward 通过。
- 成品内嵌 RenderSpec 可读回；`--dub` / `--extend` dry-run 的 argv 被引擎正确解析。

