# 局部重绘 · 绘制遮罩（图像画布）设计

> 状态：**方案 B 已确认并实现 v1（2026-12-18，0.13.0 重打包）**。日期：2026-12-18。基线：0.13.0（重打包）。前序：[局部重绘 / FaceFix 设计](2026-12-18-inpaint-facefix-design.md)、[实施计划](../plans/2026-12-18-inpaint-facefix.md)。
> 实现：`web/src/lib/maskPaint.ts`、`web/src/components/inpaint/MaskPaintDialog.tsx`，入口在遮罩卡；保存仍走 `POST /api/inpaint/mask`。
> 范围：`features.md` H04 的第一阶段（图片画布的静态 PNG 遮罩绘制），不含视频画布底衬、视频逐帧 / 关键帧遮罩与 MP4 遮罩导出（均由“待确认 1”的方案 B 排除，留待 Phase 2）。

## 1. 现状与目标

- 遮罩入口目前只有两个：`选择遮罩`（原生文件框）与`从作品库选`。两者都要求用户先在外部工具里画好遮罩。
- 目标：在 **图片画布** 上直接涂出遮罩，保存为新的不可变灰度 PNG，并沿用现有 `POST /api/inpaint/mask`、媒体白名单、草稿与校验链路。
- 不做：视频画布逐帧绘制、自动人脸检测、遮罩自动分割、软边笔刷（边缘柔化继续由引擎 `feather` 参数负责）。

## 2. 交互设计

### 2.1 入口

`#/tools/inpaint` 的遮罩卡在「选择遮罩」「从作品库选」之后新增 **「绘制遮罩」**：

- 可用条件：有画布，且当前遮罩不是 MP4。
- 禁用提示：
  - 无画布 → 「先选择画布」；
  - 当前遮罩为 MP4 → 「MP4 遮罩无法编辑，请先清除或换一个图片遮罩」。
- 视频画布：若采用方案 A（见待确认 1），按钮可用，编辑器以视频帧为底衬并常驻警告「静态遮罩作用于全部帧」；若采用方案 B，按钮禁用并提示「视频画布请导入 MP4 遮罩」。
- 已有图片遮罩时，按钮文案为 **「编辑遮罩」**（图标 `PenLine`），打开时把现有遮罩作为底图继续编辑；没有遮罩时为「绘制遮罩」（图标 `Brush`）。

### 2.2 编辑器（Modal）

整屏大弹窗（沿用 `components/ui.tsx` 的 `Modal`，`size="full"` 或新增 `xl` 尺寸），三段式：

```
┌ 头部：绘制遮罩 · <画布文件名>   1024×1536 · 白=重绘 / 黑=保留       [关闭]
├ 工具栏：[画笔 B] [橡皮 E] [矩形 R]  笔刷 24px ────●────  [填充全部] [清空]  [撤销] [重做]
├ 画布舞台（fit 到可视区，深色底、棋盘格）
│   - 底层：画布图片（缩放到 100%，不改变像素）
│   - 上层：遮罩以白色 45% 透明度叠加（与页面上现有 .inpaint-mask-overlay 观感一致）
│   - 鼠标：白色圆形笔刷光标（半径随笔刷尺寸与缩放变化）
├ 底部：提示 + [取消] [保存为遮罩]
```

细节：

- **画笔 / 橡皮**：按住拖动连续绘制；画笔写白（255），橡皮写黑（0）。笔刷尺寸 4–200 px（按画布自然像素计），滑杆 + 数字。按下时 `setPointerCapture`，离开画布仍持续绘制；`pointerup` / `pointercancel` 结束一笔。
- **矩形**：拖拽预览（虚线框 + 半透明填充），松开后落笔为白色实心矩形；橡皮模式下为黑色。
- **填充全部**：整幅置白；**清空**：整幅置黑。
- **撤销 / 重做**：按“操作”回退/重做（含每一笔、每个矩形、填充、清空），快捷键 `Ctrl+Z` / `Ctrl+Shift+Z`，Mac 用 `Cmd`。
- **键盘**：`B` / `E` / `R` 切工具，`[` / `]` 调笔刷大小，`Esc` 关闭（有未保存内容时先确认）。
- **保存**：
  1. 以画布自然分辨率为准，把底图（灰度遮罩）与操作重放到离屏 canvas；
  2. 采样检查是否全黑：全黑时提示「遮罩全黑，不会重绘任何区域」，要求二次确认（避免白跑一次渲染）；
  3. `toBlob("image/png")` → base64 → `api.saveInpaintMask(png)`；
  4. 成功后写 `spec.inpaint.mask = 返回的 path`、`maskProbe = {width, height}`，toast「遮罩已保存」，关闭弹窗；失败保留弹窗内容并显示 `ApiError.message/detail`。
- **取消 / 关闭**：丢弃本次编辑，不改 Spec、不产生新文件。
- **只改遮罩，不改 `invert/grow/feather/denoise`**：这些仍是引擎参数（`MaskControls`），避免“画布上看到的形状”与“实际渲染参数”双份语义。

### 2.3 从现有遮罩继续编辑

- 若 `inpaint.mask` 是图片（PNG），编辑器加载它作为底图。加载时按画布尺寸拉伸（`drawImage` 铺满）；若尺寸不一致，弹窗顶部提示「原遮罩尺寸与画布不同，已按画布尺寸载入」。
- 若 `inpaint.mask` 为空 → 底图全黑（保留全部），用户画白。
- 若 `inpaint.mask` 是 MP4 → 按钮禁用（见 2.1）。

### 2.4 底衬：图片与视频分别是什么

**图片画布**：底衬就是画布原图本身（`api.mediaUrl(canvas)` 的原始像素），按 fit 尺寸显示，不裁剪、不重采样像素数据；笔刷坐标换算回**自然像素**后直接写进自然分辨率的遮罩 canvas。所以“看到哪就画到哪”，导出遮罩与画布同尺寸。

**视频画布**：底衬是**当前时间点的那一帧视频画面**（`<video>` 暂停 + `currentTime` seek），不是静态封面：

- 弹窗顶部多一个**帧滑杆 + 时间读数**（`12 / 73` 或 `0.50 / 3.04 s`），拖动即 `seek` 到该帧，底衬随之更新；
- 遮罩仍然画在一张**与视频同尺寸的静态 canvas** 上（引擎的静态 PNG 遮罩会作用到所有帧，这一点已在校准 C3 验证）；
- 因为静态遮罩对**运动主体**天然不准确，编辑器提供**多帧检查**：一键在 0% / 25% / 50% / 75% / 100%（或用户勾选的关键帧）上以“幽灵遮罩”叠加当前遮罩，让用户直接看到其他帧上是否偏移；偏移明显时提示改用 MP4 遮罩或等 Phase 2 的逐帧绘制；
- 顶部常驻警告：「静态遮罩会应用到全部帧；人物移动时请导入 MP4 遮罩」；
- 保存产物仍是 PNG（静态），不会偷偷转成 MP4。

真正的“逐帧准确”属于 Phase 2：

- 关键帧绘制 + 帧间插值导出 MP4 遮罩（ffmpeg 编码，遮罩与视频同帧率）；
- 或逐帧“复制上一帧遮罩再微调”；
- 两者都需要额外的引擎逐帧校准与转码依赖，不在本次范围。

### 2.5 绘制精度保障

1. **同尺寸约束**：遮罩 canvas 与画布/视频帧自然尺寸完全一致；编辑器不接受任何缩放后的导出。
2. **坐标换算**：只用 `getBoundingClientRect()` + `naturalW / rect.width` 换算，不读 `offsetX` / `layerX`，规避 DPR 与滚动误差；落点做 `clamp` 到画布边界。
3. **缩放 / 平移（精度关键）**：支持 100% / 200% / 400% 三档缩放 + 拖拽平移（空格拖动或中键拖动）；放大后按视口内坐标继续换算，笔刷尺寸仍按自然像素显示（光标直径 = `size × scale`）。小脸、眼角、嘴唇等细节在 200–400% 下才画得准。
4. **笔刷下限 4px、光标实时预览**：显示圆形笔刷轮廓与中心点；可选十字准星（`Ctrl` 按住时显示中心线）。
5. **可选像素网格**：200% 以上显示 1px 网格，帮助判断是否画到眼眶/鼻翼边界（默认关闭）。
6. **导出前缩略确认**：保存前在弹窗底部渲染一张 120px 缩略图（白色覆盖在画布缩略图上），让用户确认遮罩形状与覆盖范围；全黑时二次确认。
7. **不烘焙 invert / grow / feather**：这些仍是引擎参数，避免“画的时候是 A、渲染时是 B”。
8. **检查锚点**：图片画布固定显示画布原图；视频画布必须能逐帧 seek 检查（见 2.4），不允许只凭一帧下判断。


## 3. 技术设计

### 3.1 组件与文件

| 文件 | 责任 | 类型 |
| --- | --- | --- |
| `web/src/components/inpaint/MaskPaintDialog.tsx` | 编辑器：工具状态、指针交互、复合绘制、保存 | 新建 |
| `web/src/lib/maskPaint.ts` | 纯函数：坐标映射、笔刷/矩形操作模型、重放、全黑检测、尺寸限制 | 新建 |
| `web/src/pages/Inpaint.tsx` | 遮罩卡第三个按钮、打开弹窗、保存回调写 Spec | 修改 |
| `web/src/styles.css` | `.mask-paint-*` 布局与工具栏样式 | 修改 |

不新增后端端点、不改 Spec 结构：复用 `POST /api/inpaint/mask` 与 `api.saveInpaintMask`。

### 3.2 数据模型

```ts
// maskPaint.ts
export type PaintTool = "brush" | "eraser" | "rect";
export type MaskOp =
  | { kind: "stroke"; tool: "brush" | "eraser"; size: number; points: { x: number; y: number }[] }
  | { kind: "rect"; erase: boolean; x0: number; y0: number; x1: number; y1: number }
  | { kind: "fill"; value: 0 | 255 };

export interface PaintViewport {
  /** 画布像素 → 舞台 CSS 像素的比例。 */
  scale: number;
  width: number;   // 显示宽（css px）
  height: number;  // 显示高（css px）
}

export function fitViewport(naturalW: number, naturalH: number, maxW: number, maxH: number): PaintViewport;
export function toNatural(viewport: PaintViewport, clientX: number, clientY: number): { x: number; y: number };
export function replayMask(ctx: CanvasRenderingContext2D, ops: MaskOp[], upto: number): void;
export function hasWhitePixels(ctx: CanvasRenderingContext2D): boolean; // 每 4px 抽样，>0 即视为有内容
export const MAX_MASK_PIXELS = 16 * 1024 * 1024; // 与引擎 16.82 MP 上限同量级
```

- 遮罩用 `HTMLCanvasElement`（自然分辨率、`willReadFrequently`），只在离屏绘制；显示由第二个 canvas 每次交互后 `drawImage` 合成（或直接单 canvas 叠层，见 3.3）。
- 撤销/重做保存 **操作列表 + 当前索引**，撤销即 `replayMask(ctx, ops, index)`（先填黑，再重放 0..index）。不做像素快照，避免 16 MP 画布每笔拷贝几十 MB。
- 笔迹点抽稀：与上一点距离 < 2 自然像素时不追加，减少内存与重放成本。
- 橡皮通过 `globalCompositeOperation = "source-over"` 直接写黑（不用 `destination-out`，保证导出是不透明灰度 PNG）。

### 3.3 渲染与坐标

- 舞台 `<div>` 用 `fitViewport()` 算出显示尺寸（`maxW/maxH` 取可视区 80vh 与容器宽度），CSS 尺寸 = viewport.width/height；内部 canvas 的 backing store 用 `devicePixelRatio` 校正只影响显示清晰度，**绘制坐标始终换算成自然像素**：
  `natural = (client - rect.left) * (naturalW / rect.width)`。
- 叠层方案：
  1. 显示 canvas（viewport 尺寸）每帧重绘：
     `drawImage(canvasImage, fitRect)` → `globalAlpha=0.45; drawImage(maskCanvas)` → 恢复。
  2. 交互中只改 maskCanvas，然后 `requestAnimationFrame` 调度一次重绘，避免每个 `pointermove` 都同步合成大图。
- 笔刷光标：绝对定位的 `<span>`，`pointer-events: none`，直径 = `brushSize * viewport.scale`；进入画布时显示，离开隐藏。
- 大画布保护：`naturalW * naturalH > MAX_MASK_PIXELS` 时，编辑器仍以自然分辨率工作，但顶部提示「画布较大，绘制可能较慢」，并把撤销历史上限降到 30 步。不做降采样导出（遮罩必须与画布同尺寸）。

### 3.4 保存流程

1. `const out = document.createElement("canvas"); out.width = naturalW; out.height = naturalH;`
2. `replayMask(ctx, ops, ops.length)`（底图已在初始化时画入 maskCanvas；重放前先 `fillRect` 黑，再画底图，再重放）。
3. `out.toBlob(cb, "image/png")` → `FileReader` 读成 base64（复用 `mask.ts` 的 `canvasToBase64`，导出该函数或复制 8 行）。
4. `api.saveInpaintMask(base64)`；成功回调把 `saved.path` 写入 Spec。
5. 若 `saved.bytes > 32 MiB` 不可能（PNG 上限由服务端拒绝，前端显示 413 文案）。

### 3.5 与现有页面的衔接

- `Inpaint.tsx` 的遮罩卡：新增按钮，`onClick` 设置 `paintOpen=true`，并把 `inpaint.mask`（图片）传给弹窗作为初始底图。
- 保存回调：
  ```ts
  const applyPaintedMask = (saved: { path: string; width: number; height: number }) => {
    patch((draft) => {
      draft.inpaint = { ...inpaintOf(draft), mask: saved.path };
    });
    setMaskProbe({ width: saved.width, height: saved.height });
    setPaintOpen(false);
    toast.success("遮罩已保存", `${saved.width}×${saved.height}`);
  };
  ```
- 保存后照常触发 700 ms 自动保存；`V34` 与媒体预览白名单无需改动（文件在 `data_root()/inpaint/...`）。

## 4. 边界与风险

| 风险 | 对策 |
| --- | --- |
| 16 MP 画布上重放笔迹卡顿 | 点抽稀（2px）、`rAF` 合并重绘、撤销上限 30；实测后再决定是否降到“每 20 笔压缩一次基线”。 |
| 坐标偏移（DPR / CSS 缩放 / 滚动） | 只用 `getBoundingClientRect()` 换算，不读 `offsetX`；显示 canvas 的 backing store 与 CSS 尺寸分离。 |
| 用户画了全黑遮罩导致渲染白跑 | 保存前抽样检测并二次确认。 |
| 遮罩与画布尺寸不一致 | 编辑器统一按画布尺寸载入/导出；顶部提示原遮罩已被拉伸。 |
| 现有 MP4 遮罩被误编辑 | 按钮禁用并解释。 |
| WebView2 指针事件 | 用 Pointer Events（`pointerdown/move/up/cancel`）+ `setPointerCapture`；不支持触控笔压力，忽略 `pressure`。 |
| 大图导出慢 | `toBlob` 异步；保存按钮进入 loading，防重复提交。 |
| 误关弹窗丢工作 | 有未保存操作时 `ConfirmDialog` 二次确认。 |

## 5. 测试与验收

- 无前端测试框架，按仓库约定：`node ./node_modules/typescript/bin/tsc --noEmit` + `pnpm build`（完整权限环境）+ 手工清单。
- 纯函数（`fitViewport` / `toNatural` / `hasWhitePixels` / 笔迹抽稀）建议以独立模块实现，便于后续补 Vitest；本次不引入测试框架。
- 手工验收：
  1. 图片画布、无遮罩 → 绘制 → 保存 → 遮罩叠层出现、`inpaint.mask` 指向新文件、命令预览含 `--mask`；
  2. 已有 PNG 遮罩 → 编辑 → 加一笔 → 保存生成**新**文件，旧文件仍在（不可变约定）；
  3. 矩形 / 橡皮 / 填充 / 清空 / 撤销 / 重做各自正确；
  4. 全黑遮罩保存时出现二次确认；
  5. 视频画布时按钮禁用且提示正确；
  6. 关闭弹窗不产生文件、不改草稿；
  7. 高 DPI 缩放（125% / 150%）下笔刷落点与光标一致；
  8. 中文画布路径下保存、预览、入队正常（`pathalias` 兜底）。
- 不改后端：`pytest` 应保持 1203 passed（只跑一遍确认无副作用）。

## 6. 文档与版本

- `features.md` H04 标注「第一阶段已交付（静态 PNG 绘制）」并说明未做逐帧。
- `docs/usage.md`「局部重绘 / FaceFix」遮罩段补「绘制遮罩」用法与快捷键。
- `design.md` §6.6.1 与里程碑注记同步。
- `AGENTS.md` 当前状态 / 目录地图 / §9 边界；`docs/history.md` 记录交付。
- 版本：作为 `0.13.0`**重打包**（与近期几次修复一致），不单独升版本；构建后更新产物大小与 SHA256。

## 7. 工作量与顺序

| 步骤 | 内容 | 预估 |
| --- | --- | --- |
| 1 | `lib/maskPaint.ts` 纯函数 + 类型 | 0.5 h |
| 2 | `MaskPaintDialog.tsx`：图片底衬、舞台 / 工具 / 撤销 / 保存 | 2–3 h |
| 3 | 缩放 / 平移 + 笔刷光标 + 十字准星 + 缩略确认 | 1–1.5 h |
| 4 | 视频底衬：`<video>` seek 帧滑杆 + 多帧幽灵遮罩 + 警告 | 1–1.5 h |
| 5 | `Inpaint.tsx` 入口与保存回调、按钮禁用逻辑 | 0.5 h |
| 6 | CSS 与观感打磨（光标、棋盘格、工具栏） | 0.5 h |
| 7 | tsc / build / 手工验收 / 真机出片 | 1–2 h |
| 8 | 文档、重打包、提交 | 1 h |

合计约 8–10 h；若视频底衬与多帧检查不进 v1，可减 1.5 h。

## 8. 待确认（已定：方案 B）

1. **视频画布是否进 v1**：已选 **方案 B** —— v1 只做图片画布；视频画布按钮禁用并提示导入 MP4 遮罩，逐帧/关键帧绘制整体留到 Phase 2。
2. **Phase 2 的逐帧遮罩**：待定（关键帧绘制 + 插值导出 MP4 遮罩，或“逐帧复制上一帧再微调”）。
3. **软边笔刷**：v1 用硬边笔刷，边缘柔化继续靠 `feather` 参数。
4. **从现有遮罩继续编辑**：已支持（载入现有 PNG 拉伸到画布尺寸，导出新文件、不覆盖旧文件）。


