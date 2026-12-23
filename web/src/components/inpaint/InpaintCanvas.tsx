import { ImageOff } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../lib/api";
import { maskPreviewDataUrl, type MaskKind, type MaskModifiers } from "../../lib/mask";
import { EmptyState } from "../ui";

function baseName(path: string): string {
  const parts = (path || "").split(/[\\/]/);
  return parts[parts.length - 1] || path;
}

/**
 * Canvas stage for `#/tools/inpaint`: renders the image / video being edited and
 * overlays the (approximate, browser-side) mask preview. Image masks are
 * downscaled + grayscale-previewed through `maskPreviewDataUrl`; MP4 masks are
 * kept in sync with the base video instead of being processed pixel-wise.
 */
export function InpaintCanvas({
  canvasPath,
  canvasKind,
  maskPath,
  maskKind,
  modifiers,
}: {
  canvasPath: string;
  canvasKind: "image" | "video" | "";
  maskPath: string;
  maskKind: MaskKind;
  modifiers: MaskModifiers;
}) {
  const [preview, setPreview] = useState("");
  const generation = useRef(0);
  const baseVideoRef = useRef<HTMLVideoElement | null>(null);
  const maskVideoRef = useRef<HTMLVideoElement | null>(null);
  const { invert, grow, feather } = modifiers;

  // Debounce-free generation flag: only the newest request may write `preview`.
  // The dependency list is the modifier *values*, not the object identity, so an
  // unrelated spec edit does not re-render the mask.
  useEffect(() => {
    if (!maskPath || maskKind !== "image") {
      setPreview("");
      return;
    }
    const current = generation.current + 1;
    generation.current = current;
    let cancelled = false;
    setPreview("");
    maskPreviewDataUrl(api.mediaUrl(maskPath), { invert, grow, feather })
      .then((url) => {
        if (!cancelled && generation.current === current) setPreview(url);
      })
      .catch(() => {
        if (!cancelled && generation.current === current) setPreview("");
      });
    return () => {
      cancelled = true;
    };
  }, [maskPath, maskKind, invert, grow, feather]);

  /**
   * Mirror the base video onto the mask overlay video. Time is always aligned;
   * play / pause only when asked (and only once the mask can actually play).
   * `readyState` guards avoid setting `currentTime` before metadata exists.
   */
  const syncMaskVideo = useCallback((mirrorPlayback: boolean) => {
    const base = baseVideoRef.current;
    const mask = maskVideoRef.current;
    if (!base || !mask) return;
    if (mask.readyState < 1) return;
    if (Math.abs(mask.currentTime - base.currentTime) > 0.12) {
      mask.currentTime = base.currentTime;
    }
    if (!mirrorPlayback || mask.readyState < 2) return;
    if (base.paused) {
      if (!mask.paused) mask.pause();
    } else if (mask.paused) {
      void mask.play().catch(() => undefined);
    }
  }, []);

  if (!canvasPath) {
    return (
      <EmptyState
        compact
        icon={<ImageOff size={24} />}
        title="还没有画布"
        description="选择一张图片或一段视频作为重绘底图。"
      />
    );
  }

  const canvasIsVideo = canvasKind === "video";
  const showImageMask = maskKind === "image" && Boolean(maskPath) && Boolean(preview);
  const showVideoMask = canvasIsVideo && maskKind === "video" && Boolean(maskPath);
  const maskLabel = !maskPath ? "未添加" : maskKind === "image" ? "图片" : maskKind === "video" ? "视频" : "未知";

  return (
    <div className="wb-stack">
      <div className="inpaint-frame">
        {canvasIsVideo ? (
          <video
            ref={baseVideoRef}
            className="inpaint-canvas-video"
            src={api.mediaUrl(canvasPath)}
            controls
            // Canvas videos are already local; the native menu's 「下载」 would
            // only produce a duplicate through the WebView download bubble.
            controlsList="nodownload"
            muted
            playsInline
            preload="metadata"
            onLoadedMetadata={() => syncMaskVideo(true)}
            onPlay={() => syncMaskVideo(true)}
            onPause={() => syncMaskVideo(true)}
            onSeeked={() => syncMaskVideo(true)}
            onTimeUpdate={() => syncMaskVideo(false)}
          />
        ) : (
          <img src={api.mediaUrl(canvasPath)} alt="" />
        )}
        {showImageMask && <img className="inpaint-mask-overlay" src={preview} alt="" />}
        {showVideoMask && (
          <video
            ref={maskVideoRef}
            className="inpaint-mask-overlay"
            src={api.mediaUrl(maskPath)}
            muted
            playsInline
            preload="metadata"
            onLoadedMetadata={() => {
              // The base video may already be playing when the mask finishes
              // loading late: align the clock and mirror playback if possible.
              const base = baseVideoRef.current;
              const mask = maskVideoRef.current;
              if (!base || !mask || mask.readyState < 1) return;
              if (Math.abs(mask.currentTime - base.currentTime) > 0.05) {
                mask.currentTime = base.currentTime;
              }
              if (!base.paused && mask.readyState >= 2) {
                void mask.play().catch(() => undefined);
              }
            }}
          />
        )}
      </div>
      <div className="row gap-2 muted small">
        <span className="mono">{baseName(canvasPath)}</span>
        <span>·</span>
        <span>遮罩：{maskLabel}</span>
      </div>
      {!canvasIsVideo && maskKind === "video" && (
        <p className="muted small">视频遮罩只对视频画布生效；当前画布是图片，遮罩不会叠加到画面上。</p>
      )}
    </div>
  );
}
