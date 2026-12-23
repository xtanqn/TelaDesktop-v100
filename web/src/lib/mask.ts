/**
 * Mask helpers for localized inpainting / FaceFix.
 *
 * Engine contract (tela `--mask`): the mask is a grayscale image evaluated by
 * luminance `0.299R + 0.587G + 0.114B`; the alpha channel is ignored. White
 * (255) means "edit here", black (0) means "keep", and intermediate gray values
 * feather the boundary and enable Differential Diffusion. `invert` flips the
 * polarity, `grow` dilates the active area (max filter), `feather` softens the
 * edge (box blur).
 *
 * The preview produced here is only *approximate*: the image is downscaled to
 * at most `maxSide` px and the grow / feather radii are emulated in screen
 * space, so the engine's pixel-exact result may differ. Never use the preview
 * as the value that is uploaded — the upload path (`imageToLuminancePng`) keeps
 * the full natural resolution.
 */

export type MaskKind = "image" | "video" | "";

export interface MaskModifiers {
  invert: boolean;
  grow: number;
  feather: number;
}

const IMAGE_EXTS = ["png", "jpg", "jpeg", "webp", "bmp"];
const VIDEO_EXTS = ["mp4", "mov", "mkv", "webm"];

/** Lower-cased file suffix without the dot, ignoring query / fragment tails. */
function suffixOf(path: string): string {
  const clean = (path || "").split(/[?#]/)[0];
  const base = clean.split(/[\\/]/).pop() ?? "";
  const dot = base.lastIndexOf(".");
  return dot >= 0 ? base.slice(dot + 1).toLowerCase() : "";
}

/** Image / video / unknown by suffix only (no I/O, same rule as the backend). */
export function kindFromPath(path: string): MaskKind {
  const suffix = suffixOf(path);
  if (IMAGE_EXTS.includes(suffix)) return "image";
  if (VIDEO_EXTS.includes(suffix)) return "video";
  return "";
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

function createCanvas(width: number, height: number): {
  canvas: HTMLCanvasElement;
  ctx: CanvasRenderingContext2D;
} {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) throw new Error("无法创建画布");
  return { canvas, ctx };
}

/** Encode a canvas as raw base64 PNG (no `data:` prefix). */
export function canvasToPngBase64(canvas: HTMLCanvasElement): Promise<string> {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (!blob) {
        reject(new Error("无法编码遮罩"));
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        const result = typeof reader.result === "string" ? reader.result : "";
        const comma = result.indexOf(",");
        resolve(comma >= 0 ? result.slice(comma + 1) : result);
      };
      reader.onerror = () => reject(new Error("无法读取遮罩数据"));
      reader.readAsDataURL(blob);
    }, "image/png");
  });
}

/**
 * Decode an image and re-encode it as an opaque grayscale PNG at its natural
 * size — exactly what the engine reads: luminance on r=g=b, alpha forced to 255.
 * Returns the PNG as base64 (without the data-URL prefix) for upload.
 */
export async function imageToLuminancePng(
  src: string,
): Promise<{ png: string; width: number; height: number }> {
  const image = await loadImage(src);
  const width = image.naturalWidth;
  const height = image.naturalHeight;
  if (!width || !height) throw new Error("无法读取图片");

  const { canvas, ctx } = createCanvas(width, height);
  ctx.drawImage(image, 0, 0, width, height);
  const frame = ctx.getImageData(0, 0, width, height);
  const pixels = frame.data;
  for (let index = 0; index < pixels.length; index += 4) {
    const value = Math.round(
      0.299 * pixels[index] + 0.587 * pixels[index + 1] + 0.114 * pixels[index + 2],
    );
    pixels[index] = value;
    pixels[index + 1] = value;
    pixels[index + 2] = value;
    pixels[index + 3] = 255;
  }
  ctx.putImageData(frame, 0, 0);

  return { png: await canvasToPngBase64(canvas), width, height };
}

/**
 * Horizontal + vertical max filter (dilation), edges clamped. Two passes keep
 * it separable: rows first, then columns. `radius <= 0` returns the input.
 */
function maxFilter(
  source: Uint8ClampedArray,
  width: number,
  height: number,
  radius: number,
): Uint8ClampedArray {
  if (radius <= 0 || width <= 0 || height <= 0) return source;
  const horizontal = new Uint8ClampedArray(source.length);
  for (let y = 0; y < height; y += 1) {
    const row = y * width;
    for (let x = 0; x < width; x += 1) {
      let value = 0;
      const start = Math.max(0, x - radius);
      const end = Math.min(width - 1, x + radius);
      for (let sx = start; sx <= end; sx += 1) {
        const candidate = source[row + sx];
        if (candidate > value) value = candidate;
      }
      horizontal[row + x] = value;
    }
  }
  const output = new Uint8ClampedArray(source.length);
  for (let y = 0; y < height; y += 1) {
    const start = Math.max(0, y - radius);
    const end = Math.min(height - 1, y + radius);
    for (let x = 0; x < width; x += 1) {
      let value = 0;
      for (let sy = start; sy <= end; sy += 1) {
        const candidate = horizontal[sy * width + x];
        if (candidate > value) value = candidate;
      }
      output[y * width + x] = value;
    }
  }
  return output;
}

/**
 * Horizontal + vertical box blur (mean), edges clamped by averaging over the
 * in-bounds part of the window. Separable, so rows then columns. `radius <= 0`
 * returns the input unchanged.
 */
function boxBlur(
  source: Uint8ClampedArray,
  width: number,
  height: number,
  radius: number,
): Uint8ClampedArray {
  if (radius <= 0 || width <= 0 || height <= 0) return source;
  const horizontal = new Float32Array(source.length);
  for (let y = 0; y < height; y += 1) {
    const row = y * width;
    for (let x = 0; x < width; x += 1) {
      const start = Math.max(0, x - radius);
      const end = Math.min(width - 1, x + radius);
      let sum = 0;
      for (let sx = start; sx <= end; sx += 1) sum += source[row + sx];
      horizontal[row + x] = sum / (end - start + 1);
    }
  }
  const output = new Uint8ClampedArray(source.length);
  for (let y = 0; y < height; y += 1) {
    const start = Math.max(0, y - radius);
    const end = Math.min(height - 1, y + radius);
    for (let x = 0; x < width; x += 1) {
      let sum = 0;
      for (let sy = start; sy <= end; sy += 1) sum += horizontal[sy * width + x];
      output[y * width + x] = Math.round(sum / (end - start + 1));
    }
  }
  return output;
}

/**
 * Approximate preview of a mask: downscale to `maxSide`, grayscale, optional
 * invert, then dilate (`grow`) and soften (`feather`) with radii scaled by the
 * downscale factor. Returns a data URL, or `""` for a zero-size image. Errors
 * from decoding propagate to the caller.
 */
export async function maskPreviewDataUrl(
  src: string,
  mods: MaskModifiers,
  maxSide = 512,
): Promise<string> {
  const image = await loadImage(src);
  const naturalWidth = image.naturalWidth;
  const naturalHeight = image.naturalHeight;
  if (!naturalWidth || !naturalHeight) return "";

  const scale = Math.min(1, maxSide / Math.max(naturalWidth, naturalHeight));
  const width = Math.max(1, Math.round(naturalWidth * scale));
  const height = Math.max(1, Math.round(naturalHeight * scale));

  const { canvas, ctx } = createCanvas(width, height);
  ctx.drawImage(image, 0, 0, width, height);
  const frame = ctx.getImageData(0, 0, width, height);
  const pixels = frame.data;

  let gray = new Uint8ClampedArray(width * height);
  for (let index = 0, pixel = 0; index < pixels.length; index += 4, pixel += 1) {
    const value = Math.round(
      0.299 * pixels[index] + 0.587 * pixels[index + 1] + 0.114 * pixels[index + 2],
    );
    gray[pixel] = mods.invert ? 255 - value : value;
  }

  const grow = Math.max(0, Math.round(mods.grow || 0));
  if (grow > 0) gray = maxFilter(gray, width, height, Math.max(1, Math.round(grow * scale)));

  const feather = Math.max(0, Math.round(mods.feather || 0));
  if (feather > 0) gray = boxBlur(gray, width, height, Math.max(1, Math.round(feather * scale)));

  for (let pixel = 0; pixel < gray.length; pixel += 1) {
    const offset = pixel * 4;
    const value = gray[pixel];
    pixels[offset] = value;
    pixels[offset + 1] = value;
    pixels[offset + 2] = value;
    pixels[offset + 3] = 255;
  }
  ctx.putImageData(frame, 0, 0);

  return canvas.toDataURL("image/png");
}
