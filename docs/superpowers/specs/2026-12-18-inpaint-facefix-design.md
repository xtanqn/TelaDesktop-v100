# 局部重绘 / FaceFix 设计

> 状态：设计稿，待评审。日期：2026-12-18。基线：Tela Desktop 0.12.2，受管引擎 tela 0.5.22（abi v5）。
> 引擎契约来自 upstream tela 的 `docs/cli.md`（“Localized Inpainting & FaceFix”和“Incompatible Flags Matrix”）以及本机 `tela render --help`；实现前用真机复核附录 A 的校准项。

## 摘要

- 新增独立工具页 `#/tools/inpaint`，承载画布、遮罩、FaceFix、保留音轨和结果对比；`inpaint` 从工作台模式选择器移除，Spec 模式与后端能力保留，旧快照、队列回放、API 调用不受影响。
- 后端把 `spec.inpaint` 从透传字典改成 typed、可校验的字段，新增 `followCanvas`（沿用画布的几何与时长，不传 `--size` / `--frames`）、规则 **34** 和一个遮罩归一化上传端点。
- 图片遮罩（PNG / JPG / WebP）在浏览器里按引擎契约归一成**忽略 alpha、按 RGB 亮度计算的灰度 PNG**，落到 `data_root()/inpaint/<session>/mask-<时间>-<随机>.png` 的不可变文件里；MP4 遮罩直接透传。每次上传都用新文件名，排队中的任务不会因为用户再次改遮罩而读到新内容。
- 视频画布默认把 `audio.mode` 设为 `file`、`audio.path` 设为画布路径，相当于 `--audio <canvas.mp4>`；开关可关。
- 结果对比留在工具页内：提交后页面不跳走，任务完成后显示原画 / 结果的滑动对比，视频同步播放。
- 本次交付覆盖 `features.md` H01、H02、H03、H05、H06、H07（P1）；H04 画刷绘制按 P2 排期，但保存机制与组件边界在本设计中预留。

## 1. 现状与目标

### 1.1 现状

- `app/command.py` 已经能生成 `--canvas`、`--mask`（含 `:invert:grow=:feather=`，顺序固定）、`--denoise`、`--diff-diffusion`、`--facefix`，`tests/test_command.py` 有黄金用例。
- `app/validate.py` 只有 3 条相关规则：8（mask 无 canvas）、9（FaceFix 缺 canvas / mask）、10（denoise < 1 无 canvas）。规则 33 会拦截两段式潜空间放大与 canvas / mask / facefix 同用。
- `app/pathalias.py` 已把 `inpaint.canvas` / `inpaint.mask` 纳入 `engine_paths()` 和改写逻辑；`app/server.py` 的 `_spec_asset_paths()` 也已把两者纳入素材白名单（草稿引用时可预览）。
- 前端**没有**局部重绘控件：`web/src/lib/types.ts` 里 `Spec.inpaint` 只是 `Record<string, unknown>`，工作台 `ParamsPanel`、`ModePicker` 都没有它；`features.md` 里“参数面板里能填”的说法与代码不符。`web/src/pages/Tools.tsx` 只有禁用卡片。
- 工具页的 `#/tools` 是故事板、提示词助手、RefMod、配音的入口；`#/tools/dub` 是“单视频 + 提示词”专用页的现有范式。

### 1.2 目标

- 让用户在应用内完成一次完整的局部重绘：选画布 → 选 / 归一遮罩 → 调遮罩参数 → 选 FaceFix / 保留音轨 → 写提示词 → 入队 → 对比结果。
- 校验、命令预览、错误信息、显存 / 耗时预估复用现有 Spec → `/api/validate` → `/api/command/preview` → `/api/jobs` 管线，不引入旁路渲染。
- 保持“单 GPU 独占、用户路径不受限、中文路径由别名层处理、没有新运行时依赖”等仓库不变量。

### 1.3 非目标

- 不做自动人脸检测、自动生成 FaceFix 遮罩；FaceFix 只按用户提供的遮罩取并集包围盒。
- 不做 latent `.safetensors` 画布的 UI（引擎支持，API 仍可透传；校验放行但页面不提供入口）。
- 不做视频逐帧 / 关键帧遮罩绘制（H04 的后续增量）。
- 不把 `inpaint` 塞回工作台表单；不新增 Web 服务器或端口。

## 2. 引擎契约

以下每条都必须在 Task 0 用真机 / 真实小素材复核后写进 `docs/usage.md`，实现以校准结果为准。

| 能力 | 契约 |
|---|---|
| `--canvas <image\|video\|latent.safetensors>` | 在 latent 空间编辑已有静帧或视频；未遮罩 token 锁定在 clean anchor `0.999`。 |
| `--mask <path>[:invert\|:grow=<px>\|:feather=<px>]` | PNG 或 MP4；按 RGB 亮度（`0.299R + 0.587G + 0.114B`）计算并**忽略 alpha**。白=重绘、黑=保留、灰=羽化并自动启用 Differential Diffusion。 |
| `--denoise <0..1>` | 默认 `1.0`；`< 1.0` 必须带 `--canvas`。`0.55–0.75` 保留更多原有结构。 |
| `--diff-diffusion auto\|on\|off` | 默认 `auto`（遮罩存在中间灰阶时激活）。 |
| `--facefix` | 需要 canvas + mask；取所有帧活动遮罩像素的并集包围盒，带上下文裁剪、放大后用 `--size` 或至少 `0.26 MP` 渲染，再羽化贴回。 |
| 视频编辑保留音轨 | 传 `--audio <canvas.mp4>`；画面由 canvas 锁定。不保留时传 `--audio none`（省略会生成新音频）。无音轨画布不能传 `--audio <canvas>`（实测报 `has no audio`）。 |
| canvas 继承 | 上游示例与实测（附录 A.1）都表明：视频画布省略 `--size` / `--frames` 时继承帧数，几何按 32 对齐；静帧画布显式 `--frames 1`。显式 `--size` 必须是 32 的倍数。 |
| 互斥 | `--facefix` 与 `--remake`、`--first-frame` / `--last-frame`、`--pins` 互斥；`--controlnet` 拒绝 `--canvas` / `--mask` / `--facefix`；`--spectral` 拒绝 `--canvas` / `--mask` / `--facefix`；两段式潜空间放大的互斥由应用规则 33 处理。 |
| 版本 | 本机 0.5.22 的 `tela render --help` 含上述全部 flag；引擎能力的 `capabilities.flags` 会驱动现有规则 27。 |

## 3. 关键决策

### D1：独立工具页 `#/tools/inpaint`，不在工作台里塞模式表单

- 理由：画布 / 遮罩需要大预览区、取帧、叠层与结果对比；工作台的两栏表单放不下。故事板、RefMod 已经按“需要专用编辑器就走独立页面”的方式处理。
- 影响：`web/src/components/workbench/ModePicker.tsx` 的“专业工具”组删除 `inpaint`；`#/tools` 卡片启用并跳到 `#/tools/inpaint`；`MODE_META["inpaint"]`、Spec 模式、API、队列、`default_spec("inpaint")` 全部保留。
- 旧草稿兜底：`DraftBar` 过滤掉 `mode === "inpaint"` 的草稿，避免在工作台选到没有编辑器的模式；这类草稿仍可由工具页按固定 id 读取（见 D2）。若工作台当前载入的草稿（如 `main`）正好是 `inpaint` 模式，`Generate.tsx` 在表单顶部显示“局部重绘已迁移到工具页”的提示和跳转按钮，不渲染那份无法编辑的旧表单。

### D2：编辑状态复用既有草稿，不新建存储

- 工具页把 Spec 自动保存为草稿 id **`inpaint`**，标题“局部重绘”，走现有 `PUT /api/specs/{id}`。
- 好处：`_draft_references()` 因此自动放行画布 / 已导入遮罩的 `/api/media/preview`；重新打开可恢复；作品库 / 队列 / 配方复用同一份 Spec；不增加 `config/` 下的新目录与扫描逻辑。
- 代价：草稿选择器里会多一条记录（已由 DraftBar 过滤）；上一次任务结果不随草稿持久化（结果在队列和作品库里）。

### D3：遮罩归一化后作为不可变文件保存

- 图片遮罩在浏览器解码后按引擎亮度公式转灰度、alpha 置为不透明，编码 PNG，通过 `POST /api/inpaint/mask` 保存；JPG / WebP 因此也能用，且导入预览与引擎看到的是同一份像素。
- MP4 遮罩不转码，直接把用户路径写进 Spec。
- 文件落在 `data_root()/inpaint/<session>/mask-<UTC 时间戳>-<随机>.png`；**每次上传都是新路径、不覆盖**。否则，用户改遮罩后排队任务运行时引用同一路径会读到新遮罩，形成“提交值与执行值不一致”。
- 用 `data_root()` 还顺带满足媒体预览白名单（`ctx.settings.output_dir()` / `models_dir()` / `data_root()`），且路径别名层会照常处理非 ASCII 数据根。
- 旧遮罩暂不自动清理；文件名很小，后续可做孤儿清理，但不能删除仍被草稿或任意任务快照引用的文件。

### D4：`followCanvas` 决定是否继承画布几何

- 新增 `inpaint.followCanvas`，inpaint 模式下默认 `true`。为真且 `mode == "inpaint"`、`canvas` 非空时：
  - 不发 `--width` / `--height` / `--size`；
  - 图片画布显式发 `--frames 1`（保证输出仍是静帧，且 `default_output_path` 得到 `.png`）；视频画布不发 `--frames`，由画布决定长度；
  - 输出路径后缀按画布类型取 `.png` / `.mp4`，不只看 `output.frames`。
- 为假时回到现有逻辑：显式发 `--size`（或宽高）和 `--frames`。这样既可以在“跟随画布”与“显式尺寸”之间切换，也不强迫 FaceFix 用户永远继承画布尺寸。
- 归一化时若发现图片画布 + `followCanvas`，把 `output.frames` 置为 `1`，避免 API 调用者拿到扩展名与引擎产物不一致的路径。

### D5：音轨保留直接写进 `audio`，不另设布尔字段

- 工具页选中视频画布时：`audio = { mode: "file", path: canvas }`；用户关闭“保留原音轨”、换成图片画布，或探测到画布**没有音轨**时：`audio = { mode: "none", path: "" }`（实测：省略 `--audio` 会生成新音频，所以“不保留”必须显式 `none`）。
- 命令构建器已有的 `--audio <path>` 分支直接生效，`pathalias.engine_paths()` 已把 `audio.path` 纳入别名；回放与导入的 Spec 也自带这个决定，不需要再推断“用户是不是默认值”。
- 不在后端归一化里自动推导：无法区分“显式关掉”和“从未设置”。

### D6：提交后留在工具页，任务完成后就地对比

- 提交成功后停留在页面，记录本次 `jobId`，用现有 `useJob()` 轮询状态；完成后取 `job.artifacts`，与原画比对。页面给出“在队列中打开 / 查看日志”的链接。
- 对比的“前”取**提交时快照**里的 `inpaint.canvas`，不取当前表单值——用户提交后继续改表单不能改掉结果卡的原画。
- 不做 JobDetail 里的对比入口，也不持久化 `jobId`；重开页面后结果仍在队列 / 作品库。

### D7：遮罩参数预览在浏览器里近似，引擎参数不近似

- `invert` / `grow` / `feather` 的实际语义由引擎执行；浏览器只做近似预览（降采样长边 ≤ 512 的离屏 canvas：反相、可分离 max filter 近似膨胀、可分离 box blur 近似羽化）。预览文案标注“预览仅供对照，以引擎结果为准”；MP4 遮罩不提供近似修饰预览。
- `denoise` / `diff-diffusion` 不入预览像素，只显示数值与取值提示。

## 4. 数据与命令契约

### 4.1 `Spec.inpaint`

`app/spec.py` 与 `web/src/lib/types.ts` 同步为：

| 字段 | 类型 | inpaint 模式默认 | 映射 |
|---|---|---|---|
| `canvas` | `string` | `""` | `--canvas` |
| `mask` | `string` | `""` | `--mask`（只含路径，修饰另算） |
| `invert` | `boolean` | `false` | `--mask ...:invert` |
| `grow` | `number`（整数） | `0` | `:grow=N`，仅 `> 0` |
| `feather` | `number`（整数） | `0` | `:feather=N`，仅 `> 0` |
| `denoise` | `number`（0–1） | `1.0` | `--denoise`，仅 `< 1.0` |
| `diffDiffusion` | `"auto" \| "on" \| "off"` | `"auto"` | `--diff-diffusion`，仅非 `auto` |
| `facefix` | `boolean` | `false` | `--facefix` |
| `followCanvas` | `boolean` | `true` | 见 D4 |

- **只有 `mode == "inpaint"` 时补全以上默认值并做 typed 归一化**。其他模式下 `inpaint` 维持原来的透传字典（仍经 `_json_safe`），保证现有 t2v / ref2va 等命令与对抗性透传测试不变。
- 归一化：`invert` / `facefix` / `followCanvas` 转 bool；`grow` / `feather` 转为非负整数（无法解析时回落到默认，不用非法的 `"abc"` 进入 argv）；`denoise` 夹取到 0–1；`diffDiffusion` 非法值回落 `auto`；路径去空白。畸形输入不抛异常。
- `format_mask()` 调整为：`invert` → `grow > 0` → `feather > 0`，顺序固定；`None`、0、负数、非数字都不产出修饰符（避免 `:grow=0` 噪声）。
- 命令构建器对上述默认值“等价省略”：`denoise == 1.0` 不发 `--denoise`，`diffDiffusion == "auto"` 不发 `--diff-diffusion`。显式 `--denoise 1` 和不发等价，但默认路径更短、测试更稳定。

### 4.2 `inpaint` 模式的默认 Spec

`default_spec("inpaint")` 在 Common 默认之上：

```python
spec["output"].update({"frames": 73, "durationS": 3})
spec["sampling"].update({"sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3"})
spec["quant"] = {"dit": "w4a8"}
spec["audio"] = {"mode": "none", "path": ""}   # 选到视频画布后由工具页改成 file
spec["inpaint"] = dict(INPAINT_DEFAULTS)        # 上表；复制，避免共享可变字典
```

不自动选 checkpoint、不写提示词、不预设画布；页面加载后用 `api.defaults("inpaint")` 的结果作为新会话起点。`inpaint` 从 `ModePicker` 移除以后，这只影响工具页与直接 API 调用者。

### 4.3 示例

Spec 片段（视频、描脸、FaceFix、保留音轨）：

```json
{
  "mode": "inpaint",
  "model": { "checkpoint": "minimax_h3_ref2va_pruned_int8_convrot.safetensors" },
  "prompt": { "text": "Sharp natural eyes, lips, and skin texture matching the same person." },
  "sampling": { "sampler": "euler", "steps": 25, "cfg": 1.0, "shift": "6/3" },
  "output": { "frames": 73, "durationS": 3, "seed": 42 },
  "audio": { "mode": "file", "path": "D:/media/base.mp4" },
  "inpaint": {
    "canvas": "D:/media/base.mp4",
    "mask": "C:/Users/me/AppData/Local/TelaDesktop/inpaint/inpaint/mask-20261218T020304-ab12cd.png",
    "invert": false,
    "grow": 8,
    "feather": 12,
    "denoise": 0.65,
    "diffDiffusion": "auto",
    "facefix": true,
    "followCanvas": true
  }
}
```

对应 argv（固定顺序见 `design.md` §6.6.2；此处只列关键段）：

```text
tela render --checkpoint ... --canvas D:/media/base.mp4 \
  --mask <mask>:grow=8:feather=12 --denoise 0.65 --facefix \
  --prompt @<jobDir>/assets/prompt.txt --sampler euler --steps 25 --cfg 1 \
  --shift 6/3 ... --audio D:/media/base.mp4 -o <out>.mp4
```

- 不发 `--size` / `--frames`（`followCanvas` + 视频画布）。
- `diffDiffusion` 是 `auto`，所以不发 `--diff-diffusion`。
- `denoise 1.0` 时不发 `--denoise`。

### 4.4 输出路径

`default_output_path()` 在 `mode == "inpaint"`、`followCanvas` 且画布可识别时，按画布类型决定后缀：图片 → `.png`，视频 → `.mp4`；其他情况维持“`output.frames == 1` → `.png`，否则 `.mp4`”。`{frames}` 这样的名字模板在图片画布下得到 1，在视频画布下继续用 `output.frames`（仅用于文件名，不代表实际帧数；文档说明）。

## 5. 后端设计

### 5.1 新文件 `app/inpaint.py`

放共享的、无 I/O 副作用的规则与遮罩保存：

```python
INPAINT_DEFAULTS = {
    "canvas": "", "mask": "", "invert": False, "grow": 0, "feather": 0,
    "denoise": 1.0, "diffDiffusion": "auto", "facefix": False, "followCanvas": True,
}
MASK_SUFFIXES = {".png", ".mp4"}
CANVAS_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".mp4", ".mov", ".mkv", ".webm", ".safetensors"}
MAX_MASK_BYTES = 32 * 1024 * 1024
SESSION_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")

def follows_canvas(spec: dict) -> bool: ...
def canvas_is_image(path: str) -> bool: ...       # 只按扩展名，避免每帧 I/O
def save_mask_png(png: bytes, *, session: str, root: Path) -> dict:
    """校验 PNG 头与体积、按 data_root/inpaint/<session>/ 原子写入，返回 path/width/height/bytes。"""
def inpaint_conflicts(spec: dict) -> list[str]: ...     # 供规则 34 使用，见 5.4
```

- 常量同时被 `command.py` 与 `validate.py` 引用，避免“命令里允许、校验里拦住”的漂移。
- `save_mask_png` 先校验 PNG 魔数 `\x89PNG\r\n\x1a\n` 与解码后体积上限，再用 `media.read_image_size()` 读宽高；不引入 Pillow 或新的运行时依赖。
- session 走白名单正则，路径不接收客户端传的目录片段；唯一文件名由服务端生成。
- 创建目录和写入都失败时抛出让路由转成 400 / 500 的异常；不吞掉原因。

### 5.2 `app/spec.py`

- 加入 `_normalize_inpaint(raw)`；只在 `mode == "inpaint"` 时调用并补全默认值，其他模式保持现有 `spec["inpaint"] = _as_dict(...)` 透传（仍经 `_json_safe`），不动旧行为。
- `default_spec("inpaint")` 增加 4.2 的默认值分支。
- `_base_spec()` 保持 `"inpaint": {}`，避免所有模式的 Spec 多出一堆无关键，也避免全局 argv 变化。
- 图片画布 + `followCanvas` 时把 `output.frames` 归一到 `1`（模块内用扩展名判断，不读文件）。

### 5.3 `app/command.py`

- `format_mask()`：按 4.1 只输出有效修饰符。
- `_render_argv()` 的画布 / 采样尾部：
  - 计算 `follow_canvas = follows_canvas(spec)`；
  - `--width/--height/--size` 仅当 `not follow_source and not follow_canvas` 才发；
  - `--frames`：`follow_canvas` 且画布为图片时发 `--frames 1`；`follow_canvas` 且画布为视频时省略；其余沿用现状；
  - inpaint 块只发有效值：`--canvas`、`--mask`、`--denoise <1.0`、`--diff-diffusion`（非 auto）、`--facefix`。
  - `--dub` 分支保持原样（`is_dub` 时不走进 inpaint / viggle / 扩展块）。
- `default_output_path()`：增加 4.4 的画布类型后缀覆盖。

### 5.4 `app/validate.py`：规则 34

在 `validate_spec()` 注册 `_rule_inpaint(spec, ctx, issues)`，与 `_rule_mask_canvas` 相邻。规则号 34（当前最高为 33）：

| code | 级别 | 触发 | field |
|---|---|---|---|
| `V34_INPAINT_CANVAS_REQUIRED` | block | `mode == "inpaint"` 且 `canvas` 为空 | `inpaint.canvas` |
| `V34_INPAINT_CANVAS_MISSING` | block | `canvas` 非空但文件不存在 | `inpaint.canvas` |
| `V34_INPAINT_CANVAS_KIND` | block | 扩展名不在 `CANVAS_SUFFIXES` | `inpaint.canvas` |
| `V34_INPAINT_MASK_REQUIRED` | block | `mode == "inpaint"` 且 `mask` 为空 | `inpaint.mask` |
| `V34_INPAINT_MASK_MISSING` | block | `mask` 非空但文件不存在 | `inpaint.mask` |
| `V34_INPAINT_MASK_KIND` | block | 扩展名不在 `MASK_SUFFIXES`（提示 JPG / WebP 需先归一成 PNG） | `inpaint.mask` |
| `V34_INPAINT_CONFLICT` | block | `facefix` 与 `viggle.remake`、`viggle.pins`、`firstFrame`、`lastFrame` 同用；或 canvas / mask / facefix 与 `advanced.extraArgs` 里的 `--controlnet` / `--spectral` 同用 | 对应 `inpaint.facefix` 或 `advanced.extraArgs` |

- 原始规则 8 / 9 / 10 保留（仍覆盖非 inpaint 模式里手工放 `mask` / `facefix` / `denoise` 的情况）。
- 文件存在性检查只 `Path.is_file()`；不探测像素尺寸，避免校验路径触发 ffprobe。尺寸不匹配留给引擎 / 页面提示。
- 不新增引擎版本门：`--canvas`、`--facefix` 等是否受支持已由现有规则 27 通过 `capabilities.flags` 判定；页面另做同样判断来禁用开关。
- 规则 33 的潜空间放大互斥保持现状。规则 34 不替代它。

### 5.5 `app/server.py`：`POST /api/inpaint/mask`

- 请求体 Pydantic 模型：`{ "session": "inpaint", "png": "<base64>" }`（`session` 默认 `inpaint`，可省略）。
- 校验：base64 严格解码；拒绝超过 `MAX_MASK_BYTES` 的 PNG；PNG 头与宽高校验；`session` 匹配正则。失败返回 400 / 413 与中文 `detail`（沿用现有 media / fs 端点的 HTTPException 风格）。
- 成功：`{ "path": "...", "width": 1024, "height": 768, "bytes": 12345 }`；不返回 base64，不写日志里的内容。
- 写到 `paths.data_root() / "inpaint" / session`，用唯一临时文件原子落盘。若与正在运行的任务产生垃圾文件，见 D3 的取舍。
- 该端点走现有会话 Cookie / Origin / CSP 中间件，不需要新的鉴权逻辑；同步读写用 `run_in_threadpool`。
- 其他后端不改：`pathalias.py`、`media.py`、`jobs.py`、`runner.py` 现有能力已覆盖。

## 6. 前端设计

### 6.1 路由与入口

- `web/src/lib/router.ts`：路由类型加入 `{ name: "inpaint" }`，解析 `#/tools/inpaint`，导出 `inpaintHash()`。
- `web/src/App.tsx`：渲染 `InpaintPage`。
- `web/src/pages/Tools.tsx`：卡片改为可用，按钮跳到 `#/tools/inpaint`，去掉 `is-disabled` / `Lock`。
- `web/src/pages/Overview.tsx`：从“后续里程碑”列表移除局部重绘 · FaceFix。
- `web/src/components/workbench/ModePicker.tsx`：专业工具组移除 `inpaint`（保留 `viggle-remake`、`quantize`）。
- `web/src/components/workbench/DraftBar.tsx`：草稿下拉过滤 `mode === "inpaint"`。
- `web/src/pages/Generate.tsx`：当前草稿为 `inpaint` 模式时显示迁移提示与“打开局部重绘”按钮（跳 `#/tools/inpaint`），不渲染旧表单。

### 6.2 页面布局

`Inpaint.tsx` 用现有 `Card` / `CardBody` / `Button` / `Badge` 组件，布局：

```
┌ 头：局部重绘 · FaceFix   [草稿状态：已保存/保存中]  [打开队列]
├ 左（预览列）
│  画布卡：未选 → 选择图片/视频、从作品库选；已选 → 取帧预览 + 尺寸/时长 + 更换/清除
│  遮罩卡：选择 PNG/JPG/WebP/MP4、从作品库选；遮罩叠层；清除；契约说明
│  遮罩参数：invert / grow / feather / denoise / diff-diffusion + 近似预览
│  FaceFix 卡：开关、说明、denoise 0.55–0.75 提示、0.26 MP 提示
├ 右（设置列）
│  模型卡（checkpoint；复用现有 diffusion 选项来源）
│  提示词（复用 PromptEditor）
│  参考素材（复用 AssetSlots，mode="inpaint" 的 inputs 是 refs）
│  音轨（仅视频画布）：保留原音轨
│  输出（折叠）：followCanvas、seed、输出目录 / 名称等
├ 底部操作
│  IssueSummary / 校验、命令预览、开始生成（block > 0 时禁用）
└ 结果卡（本次提交后出现）：状态、查看队列 / 日志、原画 vs 结果对比
```

- 组件拆分：
  - `web/src/pages/Inpaint.tsx`：加载 / 自动保存草稿、Spec 修改、校验 / 命令预览、提交。
  - `web/src/components/inpaint/InpaintCanvas.tsx`：渲染画布帧与遮罩叠层；视频通过隐藏 `<video>` 取当前帧到 `<canvas>`，遮罩 MP4 用第二个 `<video>` 同步取帧。
  - `web/src/components/inpaint/MaskControls.tsx`：invert / grow / feather / denoise / diff-diffusion 控件与近似预览状态。
  - `web/src/components/inpaint/BeforeAfterCompare.tsx`：图片 / 视频滑动对比。
  - `web/src/lib/mask.ts`：解码、灰度化、PNG 编码、近似 grow / feather、base64。
- 样式只新增少量类（画布舞台、对比滑块）；遵循 `styles.css` 的设计令牌，不引入新 UI 库。

### 6.3 状态与流程

1. 挂载：`api.draft("inpaint")`；404 则 `api.defaults("inpaint")`。加载后把缺失的 `inpaint` 键补成 4.1 默认值（旧草稿兼容）。
2. 任意 Spec 修改后做 500–800 ms 防抖保存（`api.saveDraft("inpaint", spec, "局部重绘")`），显示保存中 / 已保存 / 保存失败；保存失败只 toast，不丢内存状态。`dirty` 判定沿用现有模式。
3. 画布选择（`api.pick` 原生文件框或 `LibraryPickerDialog` 单选）：
   - 用 `/api/media/probe`（`api.probeAssets([path])`）取 `kind / width / height / durationS`；
   - 写 `inpaint.canvas`；图片 → `inpaint.followCanvas = true`、`output.frames = 1`、清 `durationS`；视频 → 保留当前 `output.frames` 作占位；
   - 音轨：视频 → `audio = {mode:"file", path: canvas}`；图片 → `{mode:"none", path:""}`；
   - 换了画布会影响预览与 audio.path，必须同一次 `setSpec` 内改完。
4. 遮罩选择：
   - 扩展名是图片（PNG/JPG/JPEG/WebP）→ 浏览器解码、灰度化、编码 PNG、`POST /api/inpaint/mask` → 把返回 `path` 写入 `inpaint.mask`；预览图也用返回路径；
   - `.mp4` → 直接写路径；
   - 其他扩展名 → 不写入并 toast 说明支持的类型。
5. 选择遮罩不自动清空 `invert` / `grow` / `feather`；这些是用户对同一张脸的持续调整。
6. 提交前调用现有 `useValidation`（防抖 300 ms，保留上一结果避免闪烁，与 Dub 页同理）；`block > 0` 禁用提交。提交调用 `api.createJob(spec, "局部重绘 · <画布文件名>")`。

### 6.4 遮罩契约提示

- 固定文案：“白 = 重绘，黑 = 保留，灰 = 羽化；透明通道会被忽略，按 RGB 亮度计算。JPG / WebP 导入后会自动转成灰度 PNG。”
- 若画布与遮罩可读出尺寸且不一致（图片画布 + 图片遮罩 / 上传结果返回宽高），显示非阻断提示“遮罩尺寸与画布不同，通常需要一致；以引擎结果为准”。不在后端规则 34 里阻断。
- FaceFix 提示：“按遮罩在所有帧上的并集包围盒裁剪放大后重绘并羽化贴回；渲染更快，仍需要遮罩。批量 / 宽画幅下远处人脸建议 denoise 0.55–0.75。裁剪渲染尺寸取 `--size` 或至少 0.26 MP。”

### 6.5 引擎能力与降级

- `useEngine()` 的 `capabilities.flags` 不含 `--canvas` 时页面顶部显示警告，禁用画布入口；不含 `--facefix` 时禁用 FaceFix 开关并标明原因。规则 27 仍会兜底拦截。
- FaceFix 缺失时页面仍可做普通局部重绘（只要 `--canvas` / `--mask` 存在）。
- 引擎未安装 / 未就绪时沿用现有校验的阻断信息，页面不另造错误。

### 6.6 结果对比

- 提交成功后 `activeJobId` 记在组件 state；`useJob(activeJobId)` 显示状态；成功后取 `job.artifacts` 中第一个图片或视频产物。
- 前 = 提交快照的 `inpaint.canvas`，后 = 产物路径；两者都用 `api.mediaUrl()`。
- 图片：两层 `<img>`，上层用 `clip-path: inset(0 0 0 X%)` 或等价遮罩，`<input type="range">` 控制 0–100，带“原画 / 结果”标签。
- 视频：两层 `<video muted playsInline>`，同步 `currentTime` 与 play / pause（一层驱动另一层，seek 时两边都停再对齐），滑动条同时控制擦除线；时间轴与播放按钮共享。时长不同时以较短的为准并夹取。
- 对比卡带键盘可达的滑块和按钮；不自动播放有声视频，默认静音。
- 失败任务显示失败消息与“查看日志”链接；不显示空白对比。

## 7. 校验规则 34 汇总

- 新规则号 34，代码见 5.4；`features.md` 规则表、`AGENTS.md` 的“33 条硬约束”描述、`README.md` 与 `design.md` 的规则数说明同步为 34。
- 核心 info / hint 文案：
  - Canvas 缺失：“局部重绘需要画布；请选择图片或视频。”
  - Mask 缺失：“局部重绘需要遮罩；白色编辑、黑色保留。”
  - Mask 类型：“遮罩仅支持 PNG 或 MP4；JPG / WebP 在工具页会自动转成 PNG。”
  - 冲突：“FaceFix 不能与 Remake / 首尾帧 / pins 同时使用” / “局部重绘不能与 ControlNet / Spectral 同时使用”。

## 8. API 文档

- `docs/api.md` 新增 `POST /api/inpaint/mask`：请求 / 成功响应 / 400 / 413 形状，示例。
- 不新增其他端点；`inpaint` 的规范继续由 `/api/validate`、`/api/command/preview`、`/api/jobs` 承载。
- 新增校验码 `V34_*` 不改变错误信封。

## 9. 边界、风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 假定“视频画布省略 `--size` / `--frames` 就会继承”不成立 | 输出尺寸 / 时长错误 | Task 0 先验证；不成立则把 `followCanvas` 默认改 false，页面用探测值填 frames / 宽高，并更新 4.4 与命令测试。 |
| 静态 PNG 遮罩配视频画布可能只作用于首帧 | 视频后半段不受遮罩控制 | Task 0 验证；只作用于首帧时，规则 34 对视频画布要求遮罩为 MP4（或页面给出阻断提示），文档说明。 |
| 无音轨视频 + `--audio <canvas>` 被引擎拒绝 | 首次提交失败 | Task 0 验证；需要时扩展 `probe_video` 报 `hasAudio`，无音轨时禁用保留音轨并设 `audio.mode = none`。 |
| 遮罩与画布尺寸不一致 | 引擎缩放或报错不确定 | 页面非阻断提示；校准后如引擎要求一致，可升级为规则 34 的 warn / block。 |
| 中文路径（画布 / 遮罩 / 音频 / 输出） | 引擎 ffprobe / ffmpeg 失败 | 既有 `pathalias` 已覆盖 canvas / mask / audio；验收必须用中文路径真跑一次；不得声称导出脚本也可用。 |
| 遮罩被后续修改导致排队任务读到新值 | 结果与提交不一致 | D3：每次上传新文件名、不覆盖；回归测试证明旧文件仍存在。 |
| 大遮罩 base64 上传 | 内存 / 请求体过大 | 32 MiB 原始 PNG 上限，超限 413；前端 canvas 只在必要分辨率导出；错误提示具体。 |
| WebView2 自动播放限制 | 对比视频不播 | `muted` + `playsInline`，显式用户点击播放；取帧同步在 `seeked` 后再绘制。 |
| 旧引擎回滚 | 不支持 flag | 规则 27 + 页面 `capabilities.flags` 双重判定；回滚后页面禁用相关入口。 |
| 画刷绘制（P2）写坏遮罩 | 任务失败或误改 | 绘制仅写浏览器离屏 canvas，只有“保存遮罩”才上传新不可变 PNG；保留撤销历史；不直接覆盖旧文件。 |
| 旧草稿 / 队列导入的 `inpaint` 字段形状各异 | 校验崩溃 | 归一化容忍畸形输入；`format_mask` 丢弃非法修饰符；新增回归用例覆盖字符串型数字、null、越界值。 |

## 10. 测试与验收

### 10.1 自动化

- `tests/test_command.py`
  - `format_mask` 跳过 0 / 负数 / 非数字；`invert:grow:feather` 顺序不变。
  - inpaint 黄金 argv：视频画布（无 `--size` / `--frames`）、图片画布（`--frames 1`）、`denoise 0.65`、`diff-diffusion on`、`facefix`、`--audio <canvas>`。
  - 默认值等价省略：`denoise 1.0` / `diffDiffusion auto` 不发 flag。
  - 非 inpaint 模式的 argv 与改动前逐字节一致（现有黄金用例直接回归）。
  - `default_output_path`：图片画布 `.png`、视频画布 `.mp4`。
- `tests/test_spec.py`
  - `default_spec("inpaint")` 形状；归一化夹取 / 枚举 / 畸形输入；图片画布 `followCanvas` → `output.frames == 1`；其他模式 `inpaint` 仍为 `{}`。
- `tests/test_validate.py`
  - 规则 34 各 code（canvas 空 / 缺文件 / 类型；mask 空 / 缺文件 / 类型；FaceFix 与 remake、pins、firstFrame、lastFrame；与 ControlNet / Spectral）。断言 level、field、hint。
  - 原有 V08 / V09 / V10 仍在；不回归。
- `tests/test_inpaint.py`（新）
  - `save_mask_png`：合法 PNG 写入并返回宽高 / 字节数；PNG 魔数错、非 base64、超过上限、坏 session 拒绝；写入是原子且同名不覆盖（两次调用得到两个路径）。
  - `follows_canvas` 的判定组合。
- `tests/test_server.py`
  - `POST /api/inpaint/mask` 的成功响应、鉴权要求、400 / 413、返回路径能被 `/api/media/preview` 读取（`data_root` 白名单）。
- 既有回归：`python -m pytest -q`（沙箱下按 AGENTS 用 `.tmp/aclfix` 与 `--basetemp .tmp\pt`）；`pnpm exec tsc --noEmit`；完整环境 `pnpm build`。
- 不新增前端单测框架；不声称 ESLint / Vitest 已通过。

### 10.2 真机校准与手工矩阵（Task 0 + 交付前）

- 引擎 0.5.22、真实 GPU、模型：小素材即可（17 / 73 帧视频、一张图、一张遮罩 PNG、一个遮罩 MP4）。
- 必测：
  1. 视频 canvas + 正常遮罩：省略 `--size` / `--frames` 时输出帧数 / 尺寸是否继承画布；是否必须带 `--frames`。
  2. 静帧 canvas + `--frames 1`：扩展名与尺寸；`followCanvas` 为假时显式尺寸是否生效。
  3. 静态 PNG 遮罩配视频画布是否全帧生效；MP4 遮罩行为。
  4. JPG / WebP 遮罩直接传给引擎的表现（验证必须归一为 PNG）。
  5. 遮罩的 alpha 被忽略、RGB 亮度生效（半透明白与半透明灰的差别）。
  6. FaceFix：遮罩 bbox 过小 / 整幅 / 多帧不同 bbox；`--size` 与 0.26 MP 下限；卷积羽化贴回。
  7. `--audio <canvas.mp4>` 保留原音轨；无音轨视频；关闭后输出无音轨 / 生成音轨。
  8. 中文路径（画布 / 遮罩 / 音频 / 输出目录）全链路；确认 pathalias 实际生效。
  9. 遮罩与画布尺寸不一致时的引擎行为。
  10. 10–30 秒视频的显存 / 耗时预估是否仍与校验面板一致（如不一致，在 `docs/usage.md` 记录差异，不改估算器）。
- 结果写入 `docs/usage.md` 与 `docs/history.md`；发现与本文假定冲突时按 9 的风险表调整后再进入前端实现。

### 10.3 文档与版本

- 实现完成后更新：`docs/api.md`、`docs/usage.md`（新章节）、`features.md`（H 节、C01）、`design.md`（§6.6.1 数据模型、里程碑 / 状态注记）、`README.md`、`AGENTS.md`（当前状态、路由、目录地图、规则数）、`docs/history.md`（交付记录）。
- 版本号升到 `0.13.0`：`app/__init__.py`、`web/package.json`、`build.ps1` 默认值、`installer/installer.nsi` 的 `APP_VERSION` / `APP_VERSION4` 四处一致；打包后验证产物文件名与版本资源。
- 无新增运行时依赖，`TelaDesktop.spec` 不需要 hidden imports；`build.ps1` 与 `installer.nsi` 的 UTF-8 BOM 保持。

## 11. 实施顺序

### Task 0：引擎校准（先做，产出结论）

- 用真机跑 10.2 的矩阵，记录命令、结果、日志；确认可省略项与必须项。
- 产出：`docs/usage.md` 的引擎局部重绘章节草稿 + 对 §4/§6 的修正（如有）。不改业务代码。

### Phase A · 后端

1. **`app/inpaint.py` + `app/spec.py`**
   - 新增常量 / 类型化归一化 / `default_spec("inpaint")` 分支。
   - 测试：`tests/test_spec.py` 的默认值、夹取、畸形输入、`followCanvas` 图片帧数。
2. **`app/command.py`**
   - `format_mask` 0 值处理、inpaint argv、`followCanvas`、输出后缀；bump `CAPABILITY_PROBE_VERSION` 不需要（不改 help 解析）。
   - 测试：`tests/test_command.py` 黄金用例与输出路径。
3. **`app/validate.py` 规则 34**
   - `_rule_inpaint` 与注册；`tests/test_validate.py` 全 code 覆盖。
4. **`app/server.py` + `app/inpaint.save_mask_png`**
   - `POST /api/inpaint/mask` 与输入校验；`tests/test_inpaint.py` / `tests/test_server.py`；确认预览白名单可读。
   - 完成后跑一遍后端 pytest。

### Phase A · 前端

5. **类型与 API 层**
   - `types.ts` 的 `InpaintSpec`；`api.ts` 加 `saveInpaintMask`；`router.ts` + `App.tsx` 路由；`Tools.tsx` 启用；`ModePicker` / `DraftBar` 的移除与过滤；`Generate.tsx` 的旧草稿迁移提示。
6. **`Inpaint.tsx` 骨架与草稿**
   - 草稿加载 / 自动保存；校验 / 命令预览 / 提交；画布与模型 / 提示词 / 输出的最小可用表单。
7. **画布与遮罩舞台**
   - `lib/mask.ts`（灰度化、PNG 编码、base64、近似修饰）；`InpaintCanvas.tsx`；图片 / 视频取帧与遮罩叠层；遮罩选择 / 归一化上传。
   - 验收：导入 JPG 遮罩后在 `data_root/inpaint/...` 生成 PNG 并被引擎参数引用；预览可见。
8. **参数与 FaceFix / 音轨**
   - `MaskControls.tsx`；`invert/grow/feather/denoise/diff-diffusion` 写 Spec；FaceFix 开关、提示与冲突展示；视频“保留原音轨”映射 `audio`。
9. **提交与对比**
   - 提交后 `useJob` 状态、结果卡、`BeforeAfterCompare.tsx`（图片滑块 / 视频同步）；失败与无产物分支。
   - 在完整环境跑 `pnpm exec tsc --noEmit` 与 `pnpm build`。
10. **文档与版本 + 打包**
    - 10.3 的文档与版本；`python -m pytest -q`；完整 `.\build.ps1` 后按仓库惯例验证安装包与冒烟健康检查。

### Phase B（后续，H04 画刷）

11. 在 `InpaintCanvas.tsx` 的 mask 层上加绘制工具：画刷 / 橡皮 / 矩形 / 填充、撤销重做、清空；图片画布全分辨率导出，经 `/api/inpaint/mask` 上传新不可变 PNG。
12. 视频：先支持“对当前帧绘制并应用到所有帧”的静态 PNG 遮罩；逐帧 / 关键帧遮罩与 MP4 导出单列，需要 ffmpeg 转码与引擎侧校准后再说。
13. 更新 `features.md` H04、`docs/usage.md`，补手工验证。

## 12. 验收清单（Phase A）

- [ ] `#/tools` 卡片可用，点击进入 `#/tools/inpaint`；工作台模式列表不再有 `inpaint`，旧草稿不崩。
- [ ] 选择图片或视频画布后，显示类型 / 尺寸 / 时长；视频可取帧预览；`data_root()/inpaint/inpaint/` 下能看到归一化遮罩 PNG。
- [ ] 导入 PNG / JPG / WebP / MP4 遮罩；JPG / WebP 被转成 PNG；遮罩叠层与契约说明可见。
- [ ] `invert` / `grow` / `feather` / `denoise` / `diff-diffusion` 的预览近似、命令预览精确；`facefix` 仅在 canvas + mask 时可开。
- [ ] 视频画布默认 `--audio <canvas>`，可关闭；图片画布不会出现该选项。
- [ ] 规则 34 的阻断 / 提示在界面可见，修复按钮 / 定位字段可用；引擎缺 flag 时页面禁用并解释。
- [ ] 提交后任务完成，页面出现原画 / 结果对比；视频对比可同步播放；失败时能看到日志入口。
- [ ] 中文路径画布 / 遮罩 / 音频 / 输出目录真机出片成功（或明确记录为引擎限制，不谎称已解决）。
- [ ] 原有 pytest 全绿（记录实际数量）；`tsc --noEmit` 与 `pnpm build` 通过；无新增运行时依赖。

## 13. 明确不做与后续

- 不做自动人脸检测 / 自动人脸遮罩；不做多遮罩层或 mask 版本历史（只保留不可变文件）。
- 不做 `.safetensors` latent canvas 的 UI、不做视频逐帧遮罩绘制（Phase B 之后单列）。
- 不做 JobDetail 的历史对比、不做对比结果持久化、不做结果自动入作品库（产物仍由现有 runner / library 管线处理）。
- 不把 `inpaint` 重新塞进工作台模式选择器；不改 Storyboard / RefMod / Serve 的控制台。
- 旧遮罩清理、`hasAudio` 探测、尺寸不一致的强校验：视 Task 0 结果与后续需求再加。

## 附录 A：Task 0 校准问题清单

1. 视频 canvas 省略 `--size` / `--frames` 是否继承源几何与帧数？带 `--frames` 时以谁为准？
2. 图片 canvas 的正确调用是 `--frames 1` 还是省略？`-o .png` 与 `--frames 1` 是否都必需？
3. 静态 PNG 遮罩 + 视频 canvas：全帧生效，还是只作用首帧？MP4 遮罩的时间对齐规则？
4. JPG / WebP 遮罩是否被接受？alpha 与亮度契约的实际表现？
5. 遮罩与 canvas 尺寸不同时是缩放、报错还是裁切？
6. FaceFix 的 bbox 计算是否只统计白 / 灰像素？bbox 为空、过小、覆盖整幅时的行为？
7. FaceFix 与 `--audio`、`--denoise < 1`、`--diff-diffusion` 的组合是否都允许？
8. 无音轨视频 + `--audio <canvas.mp4>` 的行为；关闭音轨时输出是否仍带静音轨？
9. 中文路径在 canvas / mask / audio / `-o` 上是否都由别名层兜住？现有限制是否仍成立？
10. 0.5.18 / 0.5.19 等回滚引擎的 `render --help` 是否缺这些 flag（决定能力门与文档措辞）？

## 附录 A.1：校准结果（2026-12-18，tela 0.5.22，RTX 5090）

素材：320×240 的 73 帧测试片（带 / 不带音轨）、静态 PNG 图、320×240 白块遮罩（PNG/MP4/JPG/50% alpha）、中文目录副本。checkpoint `minimax_h3_hybrid_fl2va_ref2va_b25-49-int4`，`--quant dit=w4a8 text=int8 vae-video-dec=int8`。

| 项 | 命令要点 | 结果 |
|---|---|---|
| C1 | 视频 canvas，省略 `--size` / `--frames` | **通过**。输出 320×256 / 73 帧 / 3.04 s；画布 320×240 被引擎吸附到 32 的倍数 256。原音轨被自动带入（`audio_refs count=1 mode=forced`，输出含音频）。 |
| C2 | 视频 canvas + `--size 320x240` | **失败**：`canvas output size 320x240 must be a positive multiple of 32`。显式尺寸必须是 32 倍数（应用归一化已吸附，符合）。 |
| C12 | 视频 canvas + `--size 320x256 --frames 73` | **通过**。显式几何路径可用。 |
| C3 | 视频 canvas + 静态 PNG 遮罩 | **通过**。73 帧输出；静态遮罩按全帧生效（引擎侧 union bbox 按帧计算）。 |
| C3b | 视频 canvas + MP4 遮罩 | **通过**。 |
| C4 | 视频 canvas + MP4 遮罩 + `--facefix` | **通过**。日志 `facefix full=320x256 crop=32,0 256x256 render=512x512`；bbox 取遮罩并集并外扩，裁剪渲染 512×512 后贴回。 |
| C5 | 图片 canvas + `--frames 1` | **通过**。输出 PNG 320×256（32 吸附），自动改用 `ostris_h3_image_vae_fp16`。 |
| C6 | 视频 canvas + `--audio <canvas>` | **通过**。输出含音轨。 |
| C7 | **无音轨**视频 canvas + `--audio <canvas>` | **失败**：`tela: media: … has no audio`。**必须探测 `hasAudio`**，静音画布不能发 `audio.mode=file`。 |
| C10 | 无音轨视频 canvas，**不带** `--audio` | 通过，但输出带**新生成**的音频（97 帧 AAC）。若要“无音轨”必须显式 `--audio none`。 |
| C11 | 视频 canvas + `--audio none` | **通过**，输出**无音轨**。“保留原音轨”开关可映射为 file / none。 |
| C8a | JPG 遮罩直接给引擎 | 通过（引擎接受 JPG）。UI 仍按契约归一为灰度 PNG。 |
| C8b | 50% alpha 遮罩 | 通过；输出与不透明遮罩不同，符合“忽略 alpha、按 RGB 亮度”的说明。 |
| C9 | 中文 canvas / 遮罩（ASCII 输出） | **通过**（0.5.22 实测可用）。 |
| C9b | 中文 `-o` 输出目录 | **通过**，产物落在中文目录。 |
| C13 | 图片 canvas + `--frames 73` | **失败**：`tela: inpaint: canvas has 1 frames, 73 needed`。图片画布只能单帧，应用必须无条件归一到 1（已实现，规则 34 追加 `V34_INPAINT_IMAGE_FRAMES` 兜底）。 |
| C14 | 图片 canvas + `--width 320 --height 256 --frames 1` | **通过**。显式几何 + 单帧可用于“图片画布 + `followCanvas=false`”路径。 |

结论与对设计的影响：

1. `followCanvas` 假定成立：视频省略 `--size` / `--frames` 继承帧数、几何按 32 对齐；图片 `--frames 1` 输出单帧。保留 D4。
2. **新增必需能力：探测画布是否含音轨**。`audio.mode=file` 仅在有音轨时默认开启；无音轨默认 `audio.mode=none`，页面提示“该视频没有音轨，无法保留原音频”。实现落在 `app/media.probe_video()` 增加 `hasAudio` 与 `app/server.py` 的 `/api/media/probe` 响应（见计划 Task 5b）。
3. 保留 D5 的映射，但补充：“不保留原音轨”用 `--audio none`，不能用默认省略（默认省略会生成新音频）。
4. 显式几何（`followCanvas=false`）必须发 32 对齐的宽高；归一化已保证，测试补一条 320×256 正例。
5. 中文路径在 0.5.22 上实测可用（canvas / mask / 输出）；仍保留 `pathalias` 兜底，不用它来判断“已解决”。
6. JPG / WebP 遮罩引擎其实接受；UI 仍归一化，理由是与契约、alpha 语义和不可变文件一致。

## 附录 B：参考

- upstream tela CLI 文档：<https://github.com/sfumato-ai/tela/blob/main/docs/cli.md>（“Localized Inpainting & FaceFix”一节、“Incompatible Flags Matrix”）。
- 本机安装：`F:\Workspace\tela-windows-x86_64-cu134-0.5.22\bin\tela.exe`（`tela render --help`）。
- 仓库规范：`AGENTS.md` §5 / §6 / §7；`design.md` §6.6；`features.md` §H；`docs/api.md`。
