import {
  Eraser,
  Hand,
  PaintBucket,
  Paintbrush,
  Redo2,
  Square,
  Trash2,
  Undo2,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { api, ApiError } from "../../lib/api";
import { canvasToPngBase64 } from "../../lib/mask";
import {
  appendPoint,
  clampBrush,
  drawOp,
  hasWhitePixels,
  MAX_BRUSH,
  MAX_MASK_PIXELS,
  MIN_BRUSH,
  replayMask,
  toNaturalPoint,
  UNDO_LIMIT,
  type MaskOp,
  type PaintTool,
} from "../../lib/maskPaint";
import {
  Button,
  ConfirmDialog,
  InlineAlert,
  Input,
  Modal,
  Spinner,
} from "../ui";

type UiTool = PaintTool | "pan";
type StrokeOp = Extract<MaskOp, { kind: "stroke" }>;
type RectOp = Extract<MaskOp, { kind: "rect" }>;

const TOOLS: { id: UiTool; label: string; shortcut: string; icon: ReactNode }[] = [
  { id: "brush", label: "画笔", shortcut: "B", icon: <Paintbrush size={14} /> },
  { id: "eraser", label: "橡皮", shortcut: "E", icon: <Eraser size={14} /> },
  { id: "rect", label: "矩形", shortcut: "R", icon: <Square size={14} /> },
  { id: "pan", label: "平移", shortcut: "H", icon: <Hand size={14} /> },
];

const ZOOM_LEVELS = [1, 2, 4] as const;
const DEFAULT_BRUSH = 40;
const THUMB_WIDTH = 120;

/** Last path segment for the dialog description; never used as a file API. */
function basename(path: string): string {
  const parts = (path || "").split(/[\\/]/);
  return parts[parts.length - 1] || path;
}

function errorText(error: unknown): string {
  return error instanceof ApiError
    ? [error.message, error.detail].filter(Boolean).join("：")
    : String(error);
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.decoding = "async";
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("无法读取图片"));
    image.src = src;
  });
}

/**
 * Paint-mask editor for image canvases (`#/tools/inpaint`).
 *
 * The authoritative mask lives in an offscreen canvas at the canvas' natural
 * resolution; the visible canvas is a composite of the canvas image and the
 * mask at 45% alpha, redrawn through `requestAnimationFrame` only. Undo is
 * op-based (`MaskOp[]` + applied index) and replays from the loaded base mask,
 * so no pixel snapshots are kept. Saving re-encodes the offscreen canvas as an
 * opaque grayscale PNG and uploads it through `api.saveInpaintMask`; the dialog
 * never mutates the Spec itself — the page writes the returned path.
 */
export function MaskPaintDialog({
  open,
  canvasPath,
  canvasWidth,
  canvasHeight,
  initialMaskPath,
  onClose,
  onSaved,
}: {
  open: boolean;
  canvasPath: string;
  canvasWidth: number;
  canvasHeight: number;
  initialMaskPath: string;
  onClose: () => void;
  onSaved: (saved: { path: string; width: number; height: number }) => void;
}) {
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [saveError, setSaveError] = useState("");
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [tool, setTool] = useState<UiTool>("brush");
  const [brushSize, setBrushSize] = useState(DEFAULT_BRUSH);
  const [zoom, setZoom] = useState(1);
  const [fitScale, setFitScale] = useState(0);
  const [history, setHistory] = useState({ length: 0, index: 0 });
  const [confirmBlack, setConfirmBlack] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);

  const stageRef = useRef<HTMLDivElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const canvasCtxRef = useRef<CanvasRenderingContext2D | null>(null);
  const maskCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const maskCtxRef = useRef<CanvasRenderingContext2D | null>(null);
  const canvasImageRef = useRef<HTMLImageElement | null>(null);
  const baseRef = useRef<HTMLImageElement | null>(null);
  const opsRef = useRef<MaskOp[]>([]);
  const indexRef = useRef(0);
  const strokeRef = useRef<StrokeOp | null>(null);
  const rectRef = useRef<RectOp | null>(null);
  const panRef = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const cursorRef = useRef<HTMLDivElement | null>(null);
  const thumbRef = useRef<HTMLCanvasElement | null>(null);
  const rafRef = useRef(0);
  const scaleRef = useRef(1);
  const generationRef = useRef(0);

  // 100% / 200% / 400% are zoom factors over the one-time fit scale, so "100%"
  // always means "fits the stage" and never upscales a small canvas.
  const scale = (fitScale > 0 ? fitScale : 1) * zoom;

  useEffect(() => {
    scaleRef.current = scale;
  }, [scale]);

  /** Compose canvas image + mask overlay (+ rect preview) into the visible canvas. */
  const drawThumb = useCallback(() => {
    const thumb = thumbRef.current;
    const image = canvasImageRef.current;
    const mask = maskCanvasRef.current;
    if (!thumb) return;
    const sourceWidth = mask?.width || image?.naturalWidth || 0;
    const sourceHeight = mask?.height || image?.naturalHeight || 0;
    if (sourceWidth <= 0 || sourceHeight <= 0) return;
    const width = THUMB_WIDTH;
    const height = Math.max(1, Math.round((width * sourceHeight) / sourceWidth));
    if (thumb.width !== width || thumb.height !== height) {
      thumb.width = width;
      thumb.height = height;
    }
    const ctx = thumb.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, width, height);
    if (image) ctx.drawImage(image, 0, 0, width, height);
    else {
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, width, height);
    }
    if (mask) {
      ctx.save();
      // Same 45% overlay feel as the stage, then a second pass so the white
      // (repaint) region stands out against the picture in the confirmation.
      ctx.globalAlpha = 0.45;
      ctx.drawImage(mask, 0, 0, width, height);
      ctx.globalAlpha = 0.35;
      ctx.drawImage(mask, 0, 0, width, height);
      ctx.restore();
    }
  }, []);

  const render = useCallback(() => {
    const canvas = canvasRef.current;
    const ctx = canvasCtxRef.current;
    if (!canvas || !ctx) return;
    const width = canvas.width;
    const height = canvas.height;
    ctx.clearRect(0, 0, width, height);
    const image = canvasImageRef.current;
    if (image) ctx.drawImage(image, 0, 0, width, height);
    else {
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, width, height);
    }
    const mask = maskCanvasRef.current;
    if (mask) {
      ctx.save();
      ctx.globalAlpha = 0.45;
      ctx.drawImage(mask, 0, 0, width, height);
      ctx.restore();
    }
    const preview = rectRef.current;
    if (preview) {
      const x = Math.min(preview.x0, preview.x1);
      const y = Math.min(preview.y0, preview.y1);
      const w = Math.abs(preview.x1 - preview.x0);
      const h = Math.abs(preview.y1 - preview.y0);
      const currentScale = Math.max(0.05, scaleRef.current);
      ctx.save();
      ctx.globalAlpha = 0.3;
      ctx.fillStyle = preview.erase ? "#000" : "#fff";
      ctx.fillRect(x, y, w, h);
      ctx.globalAlpha = 1;
      ctx.lineWidth = Math.max(1, 2 / currentScale);
      ctx.setLineDash([6 / currentScale, 4 / currentScale]);
      ctx.strokeStyle = "#000";
      ctx.strokeRect(x, y, w, h);
      // Offset the white dashes so the outline reads on both dark and light
      // picture areas.
      ctx.lineDashOffset = 10 / currentScale;
      ctx.strokeStyle = "#fff";
      ctx.strokeRect(x, y, w, h);
      ctx.restore();
    }
    drawThumb();
  }, [drawThumb]);

  const scheduleRender = useCallback(() => {
    if (rafRef.current) return;
    rafRef.current = window.requestAnimationFrame(() => {
      rafRef.current = 0;
      render();
    });
  }, [render]);

  // (Re)initialize whenever the dialog opens for another canvas or the base
  // mask changes. The stage is already mounted here, so its size can be
  // measured once for the fit scale.
  useEffect(() => {
    if (!open) return;
    const generation = generationRef.current + 1;
    generationRef.current = generation;
    let cancelled = false;

    opsRef.current = [];
    indexRef.current = 0;
    strokeRef.current = null;
    rectRef.current = null;
    panRef.current = null;
    baseRef.current = null;
    canvasImageRef.current = null;
    maskCanvasRef.current = null;
    maskCtxRef.current = null;
    canvasCtxRef.current = null;
    setHistory({ length: 0, index: 0 });
    setDirty(false);
    setSaveError("");
    setLoadError("");
    setSaving(false);
    setLoaded(false);
    setZoom(1);
    setTool("brush");
    setConfirmBlack(false);
    setConfirmDiscard(false);

    if (canvasWidth <= 0 || canvasHeight <= 0) {
      setLoadError("画布尺寸无效（0×0），无法绘制遮罩。");
      return;
    }

    const maskCanvas = document.createElement("canvas");
    maskCanvas.width = canvasWidth;
    maskCanvas.height = canvasHeight;
    const maskCtx = maskCanvas.getContext("2d", { willReadFrequently: true });
    if (!maskCtx) {
      setLoadError("无法创建遮罩画布。");
      return;
    }

    void (async () => {
      try {
        const image = await loadImage(api.mediaUrl(canvasPath));
        let base: HTMLImageElement | null = null;
        if (initialMaskPath) {
          // An unreadable previous mask must not block the editor: fall back to
          // an all-black base and let the user repaint.
          try {
            base = await loadImage(api.mediaUrl(initialMaskPath));
          } catch {
            base = null;
          }
        }
        if (cancelled || generationRef.current !== generation) return;
        canvasImageRef.current = image;
        baseRef.current = base;
        maskCanvasRef.current = maskCanvas;
        maskCtxRef.current = maskCtx;
        replayMask(maskCtx, base, [], 0);

        const stage = stageRef.current;
        let fit = 1;
        if (stage) {
          // clientWidth/Height are layout metrics: unaffected by the dialog
          // open animation's transform, and already include the stage padding.
          const availableWidth = Math.max(1, stage.clientWidth - 24);
          const availableHeight = Math.max(1, stage.clientHeight - 24);
          fit = Math.min(availableWidth / canvasWidth, availableHeight / canvasHeight, 1);
        }
        setFitScale(Math.max(0.02, fit));
        setLoaded(true);
      } catch (error) {
        if (cancelled || generationRef.current !== generation) return;
        setLoadError(errorText(error));
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [open, canvasPath, canvasWidth, canvasHeight, initialMaskPath]);

  // Grab the visible context once the canvas element exists, then compose.
  useEffect(() => {
    if (!loaded) return;
    canvasCtxRef.current = canvasRef.current?.getContext("2d") ?? null;
    scheduleRender();
  }, [loaded, scheduleRender]);

  // Discard everything when the dialog closes; the next open starts clean.
  useEffect(() => {
    if (open) return;
    opsRef.current = [];
    indexRef.current = 0;
    strokeRef.current = null;
    rectRef.current = null;
    panRef.current = null;
    baseRef.current = null;
    canvasImageRef.current = null;
    maskCanvasRef.current = null;
    maskCtxRef.current = null;
    canvasCtxRef.current = null;
    setHistory({ length: 0, index: 0 });
    setDirty(false);
    setSaving(false);
    setLoaded(false);
    setLoadError("");
    setSaveError("");
    setConfirmBlack(false);
    setConfirmDiscard(false);
    setZoom(1);
    setTool("brush");
    setFitScale(0);
    if (rafRef.current) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = 0;
    }
  }, [open]);

  useEffect(
    () => () => {
      if (rafRef.current) window.cancelAnimationFrame(rafRef.current);
    },
    [],
  );

  const commitOp = useCallback(
    (op: MaskOp) => {
      const ops = opsRef.current;
      // A new op after undo truncates the redo tail.
      if (indexRef.current < ops.length) ops.splice(indexRef.current);
      ops.push(op);
      while (ops.length > UNDO_LIMIT) ops.shift();
      indexRef.current = ops.length;
      setHistory({ length: ops.length, index: indexRef.current });
      setDirty(true);
      // Rebuild rather than trusting the incremental painting: the mask canvas
      // then always equals base + ops, which is what save and undo replay too.
      const ctx = maskCtxRef.current;
      if (ctx) replayMask(ctx, baseRef.current, ops, ops.length);
      scheduleRender();
    },
    [scheduleRender],
  );

  const undo = useCallback(() => {
    if (indexRef.current <= 0) return;
    indexRef.current -= 1;
    setHistory({ length: opsRef.current.length, index: indexRef.current });
    const ctx = maskCtxRef.current;
    if (ctx) replayMask(ctx, baseRef.current, opsRef.current, indexRef.current);
    setDirty(true);
    scheduleRender();
  }, [scheduleRender]);

  const redo = useCallback(() => {
    if (indexRef.current >= opsRef.current.length) return;
    indexRef.current += 1;
    setHistory({ length: opsRef.current.length, index: indexRef.current });
    const ctx = maskCtxRef.current;
    if (ctx) replayMask(ctx, baseRef.current, opsRef.current, indexRef.current);
    setDirty(true);
    scheduleRender();
  }, [scheduleRender]);

  const applyFill = (value: 0 | 255) => {
    if (!maskCtxRef.current) return;
    // The commit replay paints the full-canvas op.
    commitOp({ kind: "fill", value });
  };

  const performSave = useCallback(async () => {
    const maskCanvas = maskCanvasRef.current;
    const ctx = maskCtxRef.current;
    if (!maskCanvas || !ctx) return;
    setConfirmBlack(false);
    setSaving(true);
    setSaveError("");
    try {
      // The op list is authoritative: rebuild before encoding so an interrupted
      // interaction can never leak into the uploaded PNG.
      replayMask(ctx, baseRef.current, opsRef.current, indexRef.current);
      const png = await canvasToPngBase64(maskCanvas);
      const saved = await api.saveInpaintMask(png);
      onSaved({ path: saved.path, width: saved.width, height: saved.height });
      onClose();
    } catch (error) {
      setSaveError(errorText(error));
    } finally {
      setSaving(false);
    }
  }, [onClose, onSaved]);

  const requestSave = () => {
    const ctx = maskCtxRef.current;
    if (!ctx) return;
    replayMask(ctx, baseRef.current, opsRef.current, indexRef.current);
    if (!hasWhitePixels(ctx)) {
      setConfirmBlack(true);
      return;
    }
    void performSave();
  };

  const requestClose = useCallback(() => {
    if (saving) return;
    if (dirty) {
      setConfirmDiscard(true);
      return;
    }
    onClose();
  }, [dirty, onClose, saving]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (saving) return;
      const mod = event.ctrlKey || event.metaKey;
      if (mod && event.key.toLowerCase() === "z") {
        event.preventDefault();
        if (event.shiftKey) redo();
        else undo();
        return;
      }
      if (mod) return;
      const key = event.key.toLowerCase();
      if (key === "b" || key === "e" || key === "r" || key === "h") {
        setTool(key === "b" ? "brush" : key === "e" ? "eraser" : key === "r" ? "rect" : "pan");
      } else if (key === "[" || key === "]") {
        event.preventDefault();
        setBrushSize((current) => clampBrush(current + (key === "]" ? 4 : -4)));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, redo, saving, undo]);

  const updateCursor = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const cursor = cursorRef.current;
    const wrap = wrapRef.current;
    if (!cursor || !wrap) return;
    if (tool !== "brush" && tool !== "eraser") {
      cursor.style.display = "none";
      return;
    }
    const wrapRect = wrap.getBoundingClientRect();
    const size = Math.max(2, brushSize * scaleRef.current);
    cursor.style.display = "block";
    cursor.style.width = `${size}px`;
    cursor.style.height = `${size}px`;
    cursor.style.transform = `translate(${event.clientX - wrapRect.left - size / 2}px, ${
      event.clientY - wrapRect.top - size / 2
    }px)`;
  };

  const naturalPoint = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    return toNaturalPoint(
      canvas.getBoundingClientRect(),
      canvas.width,
      canvas.height,
      event.clientX,
      event.clientY,
    );
  };

  const onPointerDown = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    if (!loaded || saving) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    if (event.button === 1 || (tool === "pan" && event.button === 0)) {
      const stage = stageRef.current;
      if (!stage) return;
      event.preventDefault();
      panRef.current = {
        x: event.clientX,
        y: event.clientY,
        left: stage.scrollLeft,
        top: stage.scrollTop,
      };
      canvas.setPointerCapture(event.pointerId);
      return;
    }
    if (event.button !== 0) return;
    event.preventDefault();
    canvas.setPointerCapture(event.pointerId);
    const ctx = maskCtxRef.current;
    if (!ctx) return;
    const point = naturalPoint(event);
    if (tool === "rect") {
      rectRef.current = {
        kind: "rect",
        erase: false,
        x0: point.x,
        y0: point.y,
        x1: point.x,
        y1: point.y,
      };
      scheduleRender();
      return;
    }
    if (tool !== "brush" && tool !== "eraser") return;
    const stroke: StrokeOp = {
      kind: "stroke",
      tool,
      size: clampBrush(brushSize),
      points: [point],
    };
    strokeRef.current = stroke;
    // Paint incrementally while dragging; the op list stays authoritative.
    drawOp(ctx, stroke);
    scheduleRender();
  };

  const onPointerMove = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    updateCursor(event);
    if (panRef.current) {
      const stage = stageRef.current;
      if (!stage) return;
      const pan = panRef.current;
      stage.scrollLeft = pan.left - (event.clientX - pan.x);
      stage.scrollTop = pan.top - (event.clientY - pan.y);
      return;
    }
    const ctx = maskCtxRef.current;
    const rect = rectRef.current;
    if (rect) {
      const point = naturalPoint(event);
      rect.x1 = point.x;
      rect.y1 = point.y;
      scheduleRender();
      return;
    }
    const stroke = strokeRef.current;
    if (!stroke || !ctx) return;
    const point = naturalPoint(event);
    const previous = stroke.points[stroke.points.length - 1];
    const before = stroke.points.length;
    appendPoint(stroke.points, point);
    if (stroke.points.length === before) return;
    drawOp(ctx, {
      kind: "stroke",
      tool: stroke.tool,
      size: stroke.size,
      points: [previous, stroke.points[stroke.points.length - 1]],
    });
    scheduleRender();
  };

  const finishPointer = (event: ReactPointerEvent<HTMLCanvasElement>, cancelled: boolean) => {
    const canvas = canvasRef.current;
    if (canvas?.hasPointerCapture(event.pointerId)) {
      canvas.releasePointerCapture(event.pointerId);
    }
    if (panRef.current) {
      panRef.current = null;
      return;
    }
    const ctx = maskCtxRef.current;
    const rect = rectRef.current;
    if (rect) {
      rectRef.current = null;
      if (cancelled) {
        scheduleRender();
        return;
      }
      const width = Math.abs(rect.x1 - rect.x0);
      const height = Math.abs(rect.y1 - rect.y0);
      if (ctx && (width >= 1 || height >= 1)) {
        commitOp(rect);
      } else {
        scheduleRender();
      }
      return;
    }
    const stroke = strokeRef.current;
    strokeRef.current = null;
    if (!stroke) {
      scheduleRender();
      return;
    }
    if (cancelled) {
      // Drop the half-drawn stroke instead of leaving paint that no op backs:
      // rebuilding from the op list restores the last committed state.
      if (ctx) replayMask(ctx, baseRef.current, opsRef.current, indexRef.current);
      scheduleRender();
      return;
    }
    if (ctx) commitOp(stroke);
  };

  const toolCursor =
    tool === "pan" ? "grab" : tool === "rect" ? "crosshair" : "none";
  const oversized = canvasWidth * canvasHeight > MAX_MASK_PIXELS;
  const saveDisabled = saving || !loaded || (history.length === 0 && !initialMaskPath);

  return (
    <>
      <Modal
        open={open}
        onOpenChange={(next) => {
          if (!next) requestClose();
        }}
        title="绘制遮罩"
        description={
          <>
            <span className="mono">{basename(canvasPath)}</span> · {canvasWidth}×{canvasHeight} ·
            白=重绘 / 黑=保留；边缘柔化请用遮罩参数里的 feather
          </>
        }
        size="xl"
        preventClose={saving}
        footer={
          <>
            {loaded && (
              <canvas
                ref={thumbRef}
                className="mask-paint-thumb"
                aria-label="遮罩缩略图"
                title="遮罩缩略图：白色为将重绘的区域"
              />
            )}
            <span className="muted small">
              白色为将重绘的区域；保存后会写成与画布同尺寸的灰度 PNG。
            </span>
            <span className="spacer" />
            <Button variant="ghost" onClick={requestClose} disabled={saving}>
              取消
            </Button>
            <Button
              variant="primary"
              loading={saving}
              disabled={saveDisabled}
              title={
                saveDisabled && loaded && !saving
                  ? "先画一笔，或从现有遮罩继续编辑"
                  : undefined
              }
              onClick={requestSave}
            >
              保存为遮罩
            </Button>
          </>
        }
      >
        <div className="mask-paint-toolbar" role="toolbar" aria-label="绘制工具">
          <div className="row gap-1 wrap">
            {TOOLS.map((item) => (
              <Button
                key={item.id}
                variant={tool === item.id ? "primary" : "ghost"}
                size="sm"
                icon={item.icon}
                title={`${item.label}（${item.shortcut}）`}
                aria-pressed={tool === item.id}
                disabled={!loaded || saving}
                onClick={() => setTool(item.id)}
              >
                {item.label}
              </Button>
            ))}
          </div>
          <span className="mask-paint-divider" />
          <label className="mask-paint-size">
            <span className="muted small">笔刷</span>
            <input
              className="inpaint-range"
              type="range"
              min={MIN_BRUSH}
              max={MAX_BRUSH}
              step={1}
              value={brushSize}
              disabled={!loaded || saving}
              aria-label="笔刷大小"
              onChange={(event) => setBrushSize(clampBrush(Number(event.target.value)))}
            />
            <Input
              className="mask-paint-size-input"
              type="number"
              min={MIN_BRUSH}
              max={MAX_BRUSH}
              step={1}
              value={brushSize}
              disabled={!loaded || saving}
              aria-label="笔刷大小（像素）"
              onChange={(event) => setBrushSize(clampBrush(Number(event.target.value)))}
            />
            <span className="muted small">px</span>
          </label>
          <span className="mask-paint-divider" />
          <div className="row gap-1 wrap">
            <Button
              variant="ghost"
              size="sm"
              icon={<PaintBucket size={14} />}
              disabled={!loaded || saving}
              onClick={() => applyFill(255)}
            >
              填充全部
            </Button>
            <Button
              variant="ghost"
              size="sm"
              icon={<Trash2 size={14} />}
              disabled={!loaded || saving}
              onClick={() => applyFill(0)}
            >
              清空
            </Button>
            <Button
              variant="ghost"
              size="sm"
              icon={<Undo2 size={14} />}
              title="撤销（Ctrl/Cmd+Z）"
              disabled={!loaded || saving || history.index === 0}
              onClick={undo}
            >
              撤销
            </Button>
            <Button
              variant="ghost"
              size="sm"
              icon={<Redo2 size={14} />}
              title="重做（Ctrl/Cmd+Shift+Z）"
              disabled={!loaded || saving || history.index >= history.length}
              onClick={redo}
            >
              重做
            </Button>
          </div>
          <span className="spacer" />
          <div className="row gap-1" aria-label="缩放">
            {ZOOM_LEVELS.map((level) => (
              <Button
                key={level}
                variant={zoom === level ? "primary" : "ghost"}
                size="sm"
                disabled={!loaded || saving}
                aria-pressed={zoom === level}
                onClick={() => setZoom(level)}
              >
                {level * 100}%
              </Button>
            ))}
          </div>
        </div>

        {loadError ? (
          <InlineAlert tone="danger" title="无法载入画布">
            {loadError}
          </InlineAlert>
        ) : (
          <>
            {oversized && (
              <InlineAlert tone="warn" title="画布较大">
                画布超过 {Math.round(MAX_MASK_PIXELS / (1024 * 1024))} MP，绘制与撤销可能变慢；建议先用
                200% 放大检查细节。
              </InlineAlert>
            )}
            <div ref={stageRef} className="mask-paint-stage">
              {loaded ? (
                <div
                  ref={wrapRef}
                  className="mask-paint-canvas-wrap"
                  style={{ width: canvasWidth * scale, height: canvasHeight * scale }}
                >
                  <canvas
                    ref={canvasRef}
                    width={canvasWidth}
                    height={canvasHeight}
                    style={{
                      width: canvasWidth * scale,
                      height: canvasHeight * scale,
                      cursor: toolCursor,
                    }}
                    onPointerDown={onPointerDown}
                    onPointerMove={onPointerMove}
                    onPointerUp={(event) => finishPointer(event, false)}
                    onPointerCancel={(event) => finishPointer(event, true)}
                    onPointerLeave={() => {
                      if (cursorRef.current) cursorRef.current.style.display = "none";
                    }}
                    onContextMenu={(event) => event.preventDefault()}
                  />
                  {scale >= 2 && (
                    <div
                      className="mask-paint-grid"
                      style={{
                        // One 1px line per natural pixel, in CSS px. Drawn inline
                        // so the period follows the current scale exactly.
                        backgroundImage: [
                          `repeating-linear-gradient(to right, rgba(255,255,255,0.14) 0, rgba(255,255,255,0.14) 1px, transparent 1px, transparent ${scale}px)`,
                          `repeating-linear-gradient(to bottom, rgba(255,255,255,0.14) 0, rgba(255,255,255,0.14) 1px, transparent 1px, transparent ${scale}px)`,
                        ].join(","),
                      }}
                      aria-hidden
                    />
                  )}
                  <div
                    ref={cursorRef}
                    className="mask-paint-cursor"
                    style={{ display: "none", width: brushSize * scale, height: brushSize * scale }}
                    aria-hidden
                  />
                </div>
              ) : (
                <div className="mask-paint-placeholder">
                  <Spinner size={14} /> 正在载入画布…
                </div>
              )}
            </div>
            {saveError && (
              <InlineAlert tone="danger" title="保存失败">
                {saveError}
              </InlineAlert>
            )}
            <p className="muted small" style={{ margin: 0 }}>
              快捷键：B 画笔 / E 橡皮 / R 矩形 / H 平移，[ ] 调笔刷，Ctrl/Cmd+Z 撤销，
              Ctrl/Cmd+Shift+Z 重做；中键或平移工具可拖动画面。
            </p>
          </>
        )}
      </Modal>

      <ConfirmDialog
        open={confirmBlack}
        onOpenChange={(next) => {
          if (!next) setConfirmBlack(false);
        }}
        title="遮罩全黑，不会重绘任何区域"
        description="当前遮罩没有任何白色像素，渲染结果几乎等同于保留原图。仍要保存吗？"
        confirmLabel="仍然保存"
        cancelLabel="返回绘制"
        onConfirm={() => void performSave()}
      />

      <ConfirmDialog
        open={confirmDiscard}
        onOpenChange={(next) => {
          if (!next) setConfirmDiscard(false);
        }}
        title="放弃未保存的遮罩？"
        description="关闭后本次绘制的笔迹会丢失，草稿里的遮罩不会被修改。"
        confirmLabel="放弃"
        cancelLabel="继续绘制"
        tone="danger"
        onConfirm={() => {
          setConfirmDiscard(false);
          onClose();
        }}
      />
    </>
  );
}
