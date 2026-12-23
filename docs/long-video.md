# 长视频运行方式与多段无缝衔接基线

本文记录两套不同但容易混淆的长视频机制：

1. **TelaDesktop V100 专版的 `long-video` 模式**：一次 `tela render`，在内核内部以 latent 窗口方式生成并混合。
2. **TELA-H3-Director 的多段无缝衔接**：每段单独运行 TELA，通过 `--context-latent` 传递上段尾部 latent，导出时裁掉重复 overlap 帧后 concat。

本文是后续继续深入开发这两类功能的基线文档。内容来自源码、测试、文档和本机 V100 内核帮助输出；未包含真实 V100 端到端出片验证结论。

---

## 1. TelaDesktop V100 专版的 long-video

### 1.1 总结论

TelaDesktop 的 `long-video` 不是新的引擎子命令，也不是“生成多段 mp4 再拼接”。

它是一个工作台模式：桌面端为长视频预置窗口参数，把 `--window-frames`、`--window-overlap`、`--window-blend`、`--window-rope` 传给普通 `tela render`。内核在一次 render 内部把长视频切成多个 latent 窗口，顺序 warm-up 与 joint blending 后统一解码成一条视频。

核心链路：

```text
工作台选择 long-video
  ↓
app/spec.py 生成 long-video 默认 Spec
  ↓
前端 / 后端校验窗口参数与提示词分窗
  ↓
app/command.py 生成普通 tela render 命令 + 窗口参数
  ↓
JobRunner 提交任务
  ↓
如果开了热启动：long-video 不在白名单，写日志后自动回退冷启动
  ↓
tela.exe render 内部进入 render_windowed
  ↓
窗口切分 → 每窗打包 latent 上下文 → warmup/joint blending → VAE 解码 → mp4
  ↓
Runner 收集产物、写日志、扫描作品库
```

---

### 1.2 默认参数

未套用 V100 预设时，long-video 默认 Spec 在：

- `app/spec.py:663-672`

| 项目 | 默认值 |
|---|---|
| 时长 | 30 秒 |
| 帧数 | 736 |
| 采样器 | euler |
| steps | 25 |
| cfg | 1.0 |
| shift | 6/3 |
| windowFrames | 141 |
| windowOverlap | 39 |
| windowBlend | warmup:4:5 |
| windowRope | 未显式设置，内核默认 local |
| audio | generate |
| quant.dit | w4a8 |

帧数 736 的来源：

```text
30 秒 × 24 fps = 720
吸附到 H3 的 5 + 17k 帧网格 → 736
```

窗口数计算：

```text
step = windowFrames - windowOverlap
     = 141 - 39
     = 102

windows = 1 + ceil((736 - 141) / 102)
        = 1 + ceil(595 / 102)
        = 7
```

所以默认 30 秒 long-video 会被切成 **7 个窗口**。

桌面端窗口计划实现：

- `app/validate.py:1408-1459`
- 前端镜像：`web/src/lib/spec.ts:210-223`

---

### 1.3 时长与校验

时长上限：

- `app/spec.py:17-27`
  - `DURATION_MAX = 15`
  - `DURATION_MAX_LONG = 300`
  - `LONG_DURATION_MODES = frozenset({"long-video"})`

只有 `long-video` 允许超过 15 秒，范围是 1–300 秒。

主要校验：

| 规则 | 位置 | 行为 |
|---|---|---|
| `V24_WINDOW_OVERLAP` | `app/validate.py:1366-1383` | overlap 必须小于 windowFrames，否则 block |
| `V25_LONG_VIDEO_VRAM` | `app/validate.py:1386-1405` | 长视频超过 209 帧但未开窗且 vramBudget 为 auto/空时警告 |
| `window_plan()` | `app/validate.py:1408-1459` | 计算窗口数、stepFrames、beats |
| `V28_WINDOW_PROMPT_BEATS` | `app/validate.py:1462-1507` | 提示词段数不等于窗口数时警告 |
| latent split 冲突 | `app/validate.py:2195-2209` | latent split 不能与 windowFrames 同用 |
| extend 冲突 | `app/validate.py:2381-2389` | extend 不能与 windowFrames 同用 |

测试：

- `tests/test_spec.py:121-149`
- `tests/test_validate.py:130-256`
- `tests/test_api_spec.py:75-97`

---

### 1.4 提示词分窗

long-video 提示词用 ` || ` 分隔每个窗口：

```text
窗口一提示词 || 窗口二提示词 || 窗口三提示词
```

相关实现：

- `web/src/components/workbench/PromptEditor.tsx:131-150`
- `web/src/lib/spec.ts:310-329`
- 内核侧切分：`native/src/models/h3/pack.cpp:1101-1139`

内核侧规则：

- ` || ` 两侧必须有空白。
- 单行文本也允许 ` | `。
- 段数多于窗口数时丢弃多余段。
- 段数少于窗口数时重复最后一段。
- 没有分隔符时所有窗口使用同一 prompt。

因此，如果只写一段普通提示词，7 个窗口会重复使用同一段提示词，长片后段容易出现画面循环或内容重复。

AI 提示词助手不支持 long-video 分窗批量生成，见 `docs/usage.md:345-349`。

---

### 1.5 命令构造

桌面端没有专门的 `long-video` 命令分支。`build_spec_args()` 只对 storyboard / replay / refmod 做特殊处理，long-video 走普通 `build_args()`：

- `app/command.py:582-612`

窗口参数构造：

- `app/command.py:440-448`

| Spec 字段 | CLI 参数 |
|---|---|
| `memory.windowFrames` | `--window-frames` |
| `memory.windowOverlap` | `--window-overlap` |
| `memory.windowBlend` | `--window-blend` |
| `memory.windowRope` | `--window-rope` |
| `output.frames` | `--frames` |
| `output.width/height` | `--width/--height` |
| `audio.mode/path` | `--audio` |
| `output.crf` | `--crf` |
| `output.pixFmt` | `--pix-fmt` |

代表性命令：

```bash
tela.exe render \
  --checkpoint "...int8.safetensors" \
  --lora "...turbo_v4...safetensors:0.75:fold" \
  --text-encoder "...convrot.safetensors" \
  --video-vae "...sol_vae_fp16.safetensors" \
  --video-vae-decode "...sol_vae_fp16.safetensors" \
  --audio-vae "...audio_vae_fp32.safetensors" \
  --prompt "@D:/job/assets/prompt.txt" \
  --sampler euler --steps 25 --cfg 1.0 --shift 6/3 \
  --quant dit=w4a8 \
  --vram-budget 16gb \
  --window-frames 141 \
  --window-overlap 39 \
  --window-blend warmup:4:5 \
  --audio generate \
  --width 1312 --height 736 \
  --frames 736 --seed -1 \
  --crf 16 --pix-fmt yuv420p \
  -o "D:/out/long-video_736_20260101-120000.mp4" \
  --spark on \
  --preview linear
```

---

### 1.6 内核侧实际运行

V100 `tela.exe 0.5.20` 顶层命令没有 `long-video` 子命令。参数解析位置：

- `native/src/models/h3/options.cpp:156-190`
- `native/src/models/h3/options.cpp:273-282`
- `native/src/models/h3/options.h:68-71`

窗口切分核心：

- `native/src/models/h3/pack.cpp:1030-1079`

内核不是按像素帧任意切，而是先把帧数吸附到 latent token：

- `snap_window_tokens()`：`pack.cpp:825-828`
- `choose_window_stride()`：`pack.cpp:877-885`

默认 `141/39` 的内核换算：

```text
141 帧 → 42 token → 141 帧
overlap 39 帧 → 约 11 token → clamp 后 stride 30 token → 102 帧
```

与桌面端 `stepFrames=102` 一致。

真正执行路径：

- `native/src/models/h3/pipeline.cpp:915-944`：选择 `render_windowed()`
- `native/src/models/h3/pack.cpp:1188-1217`：每个窗口单独 pack
- `native/src/models/h3/dit_windowed.cpp:728-759`：warm-up 阶段逐窗口顺序去噪
- `native/src/models/h3/dit_windowed.cpp:1035-1095`：joint 阶段多窗口 evaluate 并累加
- `native/src/models/h3/pack.cpp:863-873`：pyramid weights
- `native/src/models/h3/dit_windowed.cpp:1050-1055`：重叠区累加与归一化

准确表述：

> long-video 是在一次 render 内部，把多个 latent 窗口作为上下文分批去噪，并在潜空间按重叠权重融合，最后统一解码成一条视频。

不是：

> 生成 N 条短视频，再用 ffmpeg 拼起来。

---

### 1.7 windowBlend 语义

定义：

- `native/src/models/h3/stages.h:116-123`
- 文档：`native/docs/cli.md:603-611`

| 模式 | 含义 |
|---|---|
| `auto` | 默认；无 guide 的 T2V/I2V 选 pin，guided V2V 选 average |
| `pin[:carry]` | 所有步骤顺序执行，用上一窗口重叠帧作为干净历史 |
| `average` | 全程 joint MultiDiffusion pyramid-weighted averaging |
| `warmup:steps:carry` | 先顺序 warm-up 若干步，再用 joint averaging 完成剩余步骤 |

桌面默认 `warmup:4:5` 表示：

```text
前 4 步顺序 warm-up
carry 5 帧
后续步骤 joint blending
```

重要风险：

- long-video 模式默认 steps 是 25，`warmup:4:5` 合理。
- V100 预设是 4 步，见 `app/v100_profile.py:52`。
- 如果套用 V100 4 步预设后仍是 `warmup:4:5`，则 4 步全部用于 warm-up，没有 blended tail。
- 内核文档建议改成 `warmup:2:5` 或 bare `warmup`。

后续 V100 long-video 预设优化时必须核对命令预览中的 `steps` 与 `windowBlend` 组合。

---

### 1.8 热启动与回退

热启动白名单：

- `app/workbench_runtime.py:33-39`

```python
HOT_MODES = {"t2v", "i2v", "fl2va-keyframes", "ref2va-multi", "pih3-fast"}
```

long-video 不在白名单。

回退逻辑：

- `app/runner.py:869-893`

行为：

1. 用户开启“进程常驻（热启动）”。
2. 任务 mode 是 long-video。
3. `can_hot_start_mode()` 返回 false。
4. Runner 写日志：当前模式不支持常驻热启动，已自动改用冷启动 render 路径。
5. 继续走冷启动 `tela render`。

原因：热启动 `/v1/videos` payload 没有携带窗口参数：

- `app/workbench_runtime.py:120-169`

payload 中没有：

```text
windowFrames
windowOverlap
windowBlend
windowRope
```

因此直接把 long-video 接入热启动会丢失窗口语义。

后续如果要支持 long-video 热启动，必须先补齐 `/v1/videos` 的窗口参数协议，再放开白名单。

---

### 1.9 进度、日志、取消、产物

进度解析：

- `app/jobprobe.py:14-18`
- `app/jobprobe.py:62-89`

只解析：

```text
step n/m  → sampling
frame n/m → rendering
```

刻意忽略裸百分比，因为 HUD 重绘会产生伪百分比。

`done n/m` 也不当最终进度，因为长视频里它是按窗口计数，不是按整片帧数计数，见 `AGENTS.md:599`。

取消：

- `app/runner.py:426-466`

冷启动任务取消会优先用 Job Object 终止整棵进程树，否则 `process.terminate()`，再否则 `taskkill /T /F`。

产物收集：

- `app/runner.py:1255-1313`

成功后优先收 job 的 `outputPath`，并扫描近期输出文件，最多收 8 个。

---

### 1.10 已确认差异与限制

1. `--metadata none` 对 V100 0.5.20 不兼容。  
   桌面端在 `output.metadata=none` 时会发 `--metadata none`，但本机 V100 内核实测报：

   ```text
   tela: unknown option 'metadata'
   ```

   默认 `metadata=embed` 不发这个参数，所以正常路径不会触发。

2. 桌面端窗口数公式按像素帧算，内核按 latent token 吸附。  
   默认 `141/39` 两者一致；自定义任意值不保证完全一致。

3. 内核支持参考素材窗口作用域 `:w0` / `:w0-2`，但桌面端 `format_ref()` 没有生成该修饰符：

   - `app/command.py:85-93`

   所以桌面端目前不能把某张参考图限定到指定窗口。

4. 未找到 long-video 的真实 V100 端到端出片测试记录。  
   找到的是 Spec、校验、命令构造、API 与内核窗口调度测试。

---

## 2. TELA-H3-Director 的多段无缝衔接

项目路径：

`D:\26-无限画布\口播\v0.8.2\TELA-H3-Director`

注意该路径下有一个同名空目录：

`D:\26-无限画布\口播\v0.8.2\TELA-H3-Director\TELA-H3-Director`

真正程序在上一级根目录。

---

### 2.1 总结论

H3 Director 的“无缝”不是靠后期 crossfade，而是靠：

```text
上段 latent 尾部
  ↓
--context-latent 上段latent:overlap
  ↓
后段开头 overlap 帧被锁定为上段尾部画面
  ↓
导出时裁掉后段前 overlap 帧
  ↓
ffmpeg concat
```

核心是：

> 生成阶段让相邻段共享一段重复的 latent 上下文，导出阶段精确裁掉重复区。

这比“生成独立视频再叠化”更接近连续镜头，因为接缝两侧本来就是同一段连续画面。

---

### 2.2 项目结构

启动入口：

- `启动后端.bat:26-50`
- 默认打开：`http://127.0.0.1:8765`

前端：

| 文件 | 作用 |
|---|---|
| `modules/timeline.js` | 时间轴、分段、接帧、版本、失步校验、运行参数打包 |
| `modules/run_control.js` | 单段/批量执行、提交任务、导出整片 |
| `modules/prompt.js` | AI 导演提示词、首尾帧上下文 |
| `modules/media_rack.js` | 素材上传与引用 |
| `modules/settings_panel.js` | 模型、目录、引擎、二采参数 |

后端：

| 文件 | 作用 |
|---|---|
| `backend/server.py` | FastAPI、工程状态、命令构造、进程管理、接帧准备、导出 |
| `backend/ai_director.py` | AI 导演提示词生成 |
| `bin/tela.exe` | 实际生成引擎 |
| `bin/ffmpeg.exe` | 裁剪、探测、导出 |

---

### 2.3 每段状态字段

| 字段 | 作用 |
|---|---|
| `uuid` | 稳定片段 ID，结果回写和续跑主键 |
| `frames` | 本段总帧数 |
| `overlap` | 本段左侧接帧数，第一段强制为 0 |
| `seed / seedMode` | 固定 / 递增 / 递减 / 随机 |
| `sample1 / sample2` | 一采、二采各自版本列表 |
| `baseParentUuid` | 当前版本接的上段 UUID |
| `baseParentVer` | 当前版本接的上段版本 |
| `baseOverlapFingerprint` | 接帧时上段尾部真实指纹 |
| `netStartSec / netEndSec` | 时间轴位置 |

前端打包运行参数：

- `modules/timeline.js:2409-2472`

---

### 2.4 主接帧机制：`--context-latent`

关键代码：

- `backend/server.py:4143-4155`

当本段 `overlap > 0` 且上段有 latent 时生成：

```bash
--context-latent <上段latent路径>:<overlap帧数>
```

例如：

```bash
--context-latent "projects/测试2/latents/s1/segA_s1_v3.safetensors:22"
```

含义：

- 后段开头 22 帧不是随机生成。
- TELA 把上段尾部 latent 作为硬约束注入。
- 后段开头 22 帧与上段尾部 22 帧共享 latent 上下文。

这不是普通首帧图参考，也不是视频参考，而是直接传 latent。

---

### 2.5 反向接帧：`--context-latent-tail`

关键代码：

- `backend/server.py:4203-4222`

用途：

```text
后段已经生成好了
现在补跑中间段
让当前段末尾与后段开头对齐
```

生成：

```bash
--context-latent-tail <后段latent>:<后段overlap>
```

限制：

```text
当前段前接帧数 + 后段反接帧数 < 当前段总帧数
```

否则后端直接报错，见 `backend/server.py:4210-4218`。

---

### 2.6 二采接帧

二采不保存完整 latent，只保存边缘缓存：

```text
.cache_s2_tails/{videoStem}_tail.safetensors
```

保存逻辑：

- `backend/server.py:4535-4540`

二采前接：

- `backend/server.py:4252-4264`

```bash
--context-latent <上段尾缓存>:<overlap>:noaudio
```

二采反接：

- `backend/server.py:4274-4283`

```bash
--context-latent-tail <后段尾缓存>:<overlap>:noaudio
```

二采强制 `--audio forced`，通过 latent 沿用一采音轨，见 `backend/server.py:4469-4497`。

---

### 2.7 旧素材降级：canvas + mask

如果上段只有旧 MP4，没有 latent，项目会降级：

- `backend/server.py:4156-4188`
- `_prepare_seam_canvas_and_mask()`：`backend/server.py:3384-3491`

步骤：

1. 抽取上段尾部 overlap 帧，生成 canvas 视频。
2. 前 overlap 帧 mask 为黑色，后续为白色。
3. 当前段使用：

```bash
--canvas ...
--mask ...
--denoise 1.0
```

这是降级路径，不是主路径。项目 UI 会提示建议重跑上段以恢复 latent 接帧。

---

### 2.8 光影统计锁死

项目会缓存接缝区域的 head/tail 统计：

```text
.cache_seam_stats/{videoStem}.json
```

日志解析：

- `backend/server.py:817-821`

缓存写入：

- `backend/server.py:853-873`

下一次渲染时传入环境变量：

```text
TELA_SEAM_FRONT_RAW_STATS
TELA_SEAM_BACK_RAW_STATS
TELA_SEAM_SAVE_STATS_FILE
```

相关代码：

- `backend/server.py:4775-4814`

注释称这是为了“多段链式无累积漂移的接缝仿射光影锁死”。

注意：具体仿射算法在闭源 `bin/tela.exe` 内，项目源码只能确认它如何收集、缓存、传递统计，不能证明内部算法细节。

---

### 2.9 音频衔接

项目有三层音频机制：

#### 第一层：一采接帧区音频锁定

降级 canvas 路径会给 ffmpeg 传：

```bash
--audio forced:0ms-<overlap_ms>
```

见 `backend/server.py:4495-4501`。

#### 第二层：A2 时间轴音频注入

实现：

- `_prepare_a2_inject_audio()`：`backend/server.py:3494-3675`
- 调用：`backend/server.py:4503-4504`

它会计算接缝剪刀线：

```text
full_start + overlap / fps
```

然后裁出整段 32 kHz 立体声 WAV，并通过 `--audio-inject` 注入 Audio VAE。

这不是后期混音，而是在潜空间阶段让模型看到精确音频上下文。

#### 第三层：二采音频锁定

二采强制 `--audio forced`，通过 latent 沿用一采音轨。

---

### 2.10 导出时如何“无缝”

导出实现：

- `backend/server.py:2844-2983`

关键点：

1. 第一段 overlap 强制视为 0：

   - `backend/server.py:2866`

2. 每段裁掉后段前 `overlap` 帧：

   - `backend/server.py:2935-2953`

3. 用 ffmpeg concat：

   - `backend/server.py:2966`

```bash
concat=n=v=1:a=1
```

不是 xfade，不是 crossfade，不是 afade。

项目中未找到 `xfade`、`crossfade`、`blend`、`afade` 等交叉淡化实现。

实际工程样本：

```text
outputs/测试2/测试2_full_s2_20261215_114509.mp4
```

探测结果：

```text
1920×1088
24 fps
770 帧
32.084 秒
```

四段原始帧数：

```text
192 + 192 + 192 + 260
```

接帧数：

```text
0 / 5 / 22 / 39
```

导出后帧数：

```text
192 + (192-5) + (192-22) + (260-39)
= 770
```

这证明导出是按帧裁掉重复区，然后无叠化 concat。

---

### 2.11 提示词如何配合接缝

AI 导演会看前后段首尾帧，但首尾帧不是直接参与 TELA 渲染的硬接帧机制。

相关代码：

- `modules/prompt.js:754-758`
- `modules/prompt.js:1762-1792`
- `backend/ai_director.py:912-1024`

Skill 文档要求：

- 后段开头 `[0-overlap帧]` 只描述纯画面事实。
- 不写“承接上一段”这种元描述。
- 结尾 18–24 帧留白，避免新台词或大动作。
- 大跨度光影建议 overlap=22。
- 大幅度动作建议 overlap=39。

见：

- `skills/h3_director_default.md:94-97`
- `skills/h3_director_default.md:119`
- `projects/测试2/script.txt:8-25`

提示词负责让接帧区内容“合理”，真正锁住画面的是 latent context。

---

### 2.12 顺序、失败续跑、失步校验

生成顺序：

- 后端同一时刻只允许一个任务：`backend/server.py:999-1001`
- 前端批量按数组顺序运行：`modules/run_control.js:973-1005`
- 每段完成后等 300ms 再推进：`modules/run_control.js:1394-1404`

续跑粒度：

```text
整段重跑
```

没有“断点续推理”机制。

续跑方式：

- `fill_all`
- `fill_gap`
- `overwrite`

见 `modules/run_control.js:1017-1046`。

失步校验：

- `modules/timeline.js:2010-2134`

会检查：

- 上段帧数变了但没重跑
- 上段为空
- overlap 改了
- 指纹差异超过 0.035
- 前驱段被删除 / 插入 / 移动
- 上段版本切换

导出时如果失步，未强制确认会拒绝，见 `backend/server.py:2844-2851`。

---

### 2.13 代表性命令

项目没有把完整最终命令持久化，下面是根据 `backend/server.py:3892-4571` 还原的结构示意。

一采接帧：

```bash
bin/tela.exe render \
  --models models \
  --checkpoint <checkpoint> \
  --text-encoder <textEncoder> \
  --vram-budget auto \
  --width 960 --height 544 \
  --frames 192 \
  --seed <segmentSeed> \
  --sampler euler \
  --steps 6 \
  --cfg 1.0 \
  --shift 12/3 \
  --context-latent "projects/测试2/latents/s1/<上段uuid>_s1_vN.safetensors:22" \
  --audio generate \
  --prompt "@projects/测试2/.tmp_prompts/<当前uuid>.txt" \
  --preview on --preview-scale 1 \
  --save-latent "projects/测试2/latents/s1/<当前uuid>_s1_vN.safetensors" \
  -o "projects/测试2/videos/s1/<当前uuid>_s1_vN.mp4"
```

二采接帧：

```bash
bin/tela.exe render \
  --canvas <本段一采latent> \
  --latent-upscaler <放大模型>:size=1920x1088 \
  --denoise 0.25 \
  --context-latent "projects/测试2/.cache_s2_tails/<上段videoStem>_tail.safetensors:22:noaudio" \
  --audio forced \
  --save-tail-latent "projects/测试2/.cache_s2_tails/<当前videoStem>_tail.safetensors" \
  -o "projects/测试2/videos/s2/<当前uuid>_s2_vN.mp4"
```

---

## 3. 两套机制对比

| 维度 | TelaDesktop long-video | TELA-H3-Director 多段衔接 |
|---|---|---|
| 生成次数 | 一次 render | 每段一次 render |
| 切分位置 | 内核内部 latent 窗口 | 项目层手动分段 |
| 衔接机制 | window overlap + latent weighted blending | `--context-latent` / `--context-latent-tail` |
| 输出 | 直接输出一条 mp4 | 每段分别输出 mp4 + latent |
| 后期 | 无 concat | 裁掉重复 overlap 后 concat |
| 是否 crossfade | 否 | 否 |
| 提示词 | 用 `\|\|` 按窗口分段 | 每段独立提示词，首段 overlap 区写客观画面 |
| 音频 | 单次生成音频 | latent 锁定 + A2 音频注入 + 二采 forced |
| 状态管理 | JobStore + 单次任务 | 工程账本 + 版本 UUID + 指纹失步 |
| 失败恢复 | 整任务重跑 | 整段重跑 / 填空续跑 |
| 热启动 | 明确回退冷启动 | 项目自身 sequential Popen |

---

## 4. 后续开发基线

### 4.1 TelaDesktop long-video

后续继续开发时，优先方向：

1. 为 V100 预设校准 `steps` 与 `windowBlend`。  
   4 步预设下避免 `warmup:4:5` 吃掉全部 blended tail。

2. 为 long-video 建立真实 V100 端到端测试。  
   当前只有 Spec、校验、命令构造、API 与内核窗口调度测试。

3. 如果要支持 long-video 热启动，先扩展 `/v1/videos` payload。  
   至少补齐：
   - `windowFrames`
   - `windowOverlap`
   - `windowBlend`
   - `windowRope`

4. 如果桌面端要支持窗口级参考素材，补 `format_ref()` 的 `:w<spec>` 修饰符。  
   当前所有参考素材对所有窗口生效。

5. 复核 `metadata=none`。  
   V100 0.5.20 不接受 `--metadata`，桌面端命令构造需要按引擎能力裁剪。

### 4.2 如果要借鉴 H3 Director 的多段无缝

这不是简单加一个参数，而是一整套工程能力：

- segment UUID
- 段版本管理
- latent 缓存
- 二采尾缓存
- overlap 指纹
- 失步检测
- 前后双向接帧
- 按帧裁切导出
- 音频接缝注入
- 失败后整段续跑

如果要把它移植进 TelaDesktop，应作为独立大功能规划，不要和当前 `long-video` 窗口模式混在同一路径里。

### 4.3 判断原则

- 当前 `long-video`：**一次 render 多窗口融合**。
- Director 多段：**多次 render + latent 接帧 + 裁切 concat**。
- 两者都叫“长视频”，但状态模型、失败恢复、进度语义、热启动可行性完全不同。
- 后续任何改动都应先明确走哪条路线，避免把窗口参数、latent context、ffmpeg concat 混用。
