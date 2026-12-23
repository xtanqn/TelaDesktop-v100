/**
 * Pure helpers for the paint-mask editor (`MaskPaintDialog`).
 *
 * Engine contract (same as `lib/mask.ts`): the uploaded mask is an opaque
 * grayscale PNG evaluated by luminance; white (255) means "repaint here",
 * black (0) means "keep", and alpha is ignored. This module therefore only
 * ever writes pure black / white into the mask canvas — edge softening stays
 * an engine-side `feather` parameter.
 *
 * Everything here is expressed in **natural canvas pixels**; the dialog maps
 * pointer coordinates back to that space before calling in. Keep this module
 * free of DOM APIs other than the `CanvasRenderingContext2D` / `DOMRect` types
 * so the operation model stays testable.
 */

export type PaintTool = "brush" | "eraser" | "rect";

export type MaskOp =
  | { kind: "stroke"; tool: "brush" | "eraser"; size: number; points: { x: number; y: number }[] }
  | { kind: "rect"; erase: boolean; x0: number; y0: number; x1: number; y1: number }
  | { kind: "fill"; value: 0 | 255 };

/** Same order of magnitude as the engine's ~16.82 MP canvas limit. */
export const MAX_MASK_PIXELS = 16 * 1024 * 1024;
export const MIN_BRUSH = 4;
export const MAX_BRUSH = 200;
/** Undo history is op-based, so a generous limit stays cheap. */
export const UNDO_LIMIT = 60;

/** Minimum distance (natural px) between two recorded stroke samples. */
const MIN_POINT_DISTANCE = 2;

const BRUSH_COLOR = "#fff";
const ERASE_COLOR = "#000";

/** Clamp a brush diameter to whole pixels inside `MIN_BRUSH..MAX_BRUSH`. */
export function clampBrush(value: number): number {
  if (!Number.isFinite(value)) return MIN_BRUSH;
  return Math.min(MAX_BRUSH, Math.max(MIN_BRUSH, Math.round(value)));
}

/**
 * Map a client-space pointer position onto the natural pixel grid.
 *
 * Only `getBoundingClientRect()` + the natural / rendered ratio is used (never
 * `offsetX` / `layerX`), which keeps the mapping correct under zoom, scrolling
 * and device-pixel-ratio scaling. The result is clamped to the canvas bounds.
 */
export function toNaturalPoint(
  rect: DOMRect,
  naturalW: number,
  naturalH: number,
  clientX: number,
  clientY: number,
): { x: number; y: number } {
  const width = rect.width > 0 ? rect.width : 1;
  const height = rect.height > 0 ? rect.height : 1;
  const x = ((clientX - rect.left) / width) * naturalW;
  const y = ((clientY - rect.top) / height) * naturalH;
  return {
    x: Math.min(naturalW, Math.max(0, x)),
    y: Math.min(naturalH, Math.max(0, y)),
  };
}

/**
 * Append a stroke sample unless it is closer than 2 natural px to the last
 * one. Thinning samples keeps both memory and undo replay cheap on large
 * canvases; it mutates `points` in place and returns nothing.
 */
export function appendPoint(
  points: { x: number; y: number }[],
  point: { x: number; y: number },
): void {
  const last = points[points.length - 1];
  if (last) {
    const dx = point.x - last.x;
    const dy = point.y - last.y;
    if (dx * dx + dy * dy < MIN_POINT_DISTANCE * MIN_POINT_DISTANCE) return;
  }
  points.push(point);
}

/** Normalized (non-negative) rectangle for a preview / committed rect op. */
function normalizeRect(op: Extract<MaskOp, { kind: "rect" }>): {
  x: number;
  y: number;
  w: number;
  h: number;
} {
  const x = Math.min(op.x0, op.x1);
  const y = Math.min(op.y0, op.y1);
  return { x, y, w: Math.abs(op.x1 - op.x0), h: Math.abs(op.y1 - op.y0) };
}

/**
 * Draw one operation into a mask context. Hard-edged, opaque black / white
 * only: brush = white, eraser = black, rect mirrors the eraser flag, fill
 * covers the whole canvas.
 */
export function drawOp(ctx: CanvasRenderingContext2D, op: MaskOp): void {
  if (op.kind === "fill") {
    ctx.save();
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = "source-over";
    ctx.fillStyle = op.value === 255 ? BRUSH_COLOR : ERASE_COLOR;
    ctx.fillRect(0, 0, ctx.canvas.width, ctx.canvas.height);
    ctx.restore();
    return;
  }

  if (op.kind === "rect") {
    const { x, y, w, h } = normalizeRect(op);
    if (w < 0.5 && h < 0.5) return;
    ctx.save();
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = "source-over";
    ctx.fillStyle = op.erase ? ERASE_COLOR : BRUSH_COLOR;
    ctx.fillRect(x, y, w, h);
    ctx.restore();
    return;
  }

  const points = op.points;
  if (points.length === 0) return;
  const color = op.tool === "brush" ? BRUSH_COLOR : ERASE_COLOR;
  ctx.save();
  ctx.globalAlpha = 1;
  ctx.globalCompositeOperation = "source-over";
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.lineWidth = Math.max(1, op.size);
  if (points.length === 1) {
    ctx.beginPath();
    ctx.arc(points[0].x, points[0].y, Math.max(0.5, op.size / 2), 0, Math.PI * 2);
    ctx.fill();
  } else {
    ctx.beginPath();
    ctx.moveTo(points[0].x, points[0].y);
    for (let index = 1; index < points.length; index += 1) {
      ctx.lineTo(points[index].x, points[index].y);
    }
    ctx.stroke();
  }
  ctx.restore();
}

/**
 * Rebuild the authoritative mask from scratch: black background, then the
 * optional base image stretched to the full canvas (the previous mask when
 * editing), then `ops[0..upto)`. Used for initial load, undo / redo and before
 * saving, so the canvas always equals the op list.
 */
export function replayMask(
  ctx: CanvasRenderingContext2D,
  base: HTMLImageElement | HTMLCanvasElement | null,
  ops: MaskOp[],
  upto: number,
): void {
  const { width, height } = ctx.canvas;
  ctx.save();
  ctx.globalAlpha = 1;
  ctx.globalCompositeOperation = "source-over";
  ctx.fillStyle = ERASE_COLOR;
  ctx.fillRect(0, 0, width, height);
  if (base && width > 0 && height > 0) {
    ctx.drawImage(base, 0, 0, width, height);
  }
  const limit = Math.max(0, Math.min(ops.length, Math.floor(upto)));
  for (let index = 0; index < limit; index += 1) {
    drawOp(ctx, ops[index]);
  }
  ctx.restore();
}

/**
 * Whether the mask paints anything at all: sample one pixel every 4 px in both
 * axes and treat any red channel above 8 as white. Sampling keeps this cheap
 * on multi-megapixel masks (it never copies the full frame).
 */
export function hasWhitePixels(ctx: CanvasRenderingContext2D): boolean {
  const { width, height } = ctx.canvas;
  if (width <= 0 || height <= 0) return false;
  const step = 4;
  try {
    for (let y = 0; y < height; y += step) {
      const row = ctx.getImageData(0, y, width, 1).data;
      for (let x = 0; x < width; x += step) {
        if (row[x * 4] > 8) return true;
      }
    }
  } catch {
    // A tainted canvas cannot be inspected by design; assume it has content so
    // the save path surfaces the real encode error instead of blocking.
    return true;
  }
  return false;
}
