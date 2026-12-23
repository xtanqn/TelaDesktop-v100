import { Download, Play, ImageOff } from "lucide-react";
import { useState } from "react";
import { api } from "../../lib/api";
import type { LibraryItem } from "../../lib/types";
import { Badge } from "../ui";

/** Image or video preview that degrades to a hint when the codec is missing. */
export function MediaPreview({ item, compact = false }: { item: LibraryItem; compact?: boolean }) {
  const [broken, setBroken] = useState(false);
  const isVideo = item.kind === "video";
  const isImage = item.kind === "image";

  if (!item.exists) {
    return (
      <div className="media-preview is-missing">
        <ImageOff size={20} />
        <span className="muted small">文件已不存在</span>
      </div>
    );
  }

  if (broken) {
    return (
      <div className="media-preview is-missing">
        <Play size={20} />
        <span className="muted small">无法在应用内预览，请用系统播放器打开</span>
      </div>
    );
  }

  if (isImage) {
    return (
      <img
        className={compact ? "media-thumb" : "media-full"}
        src={api.fileStreamUrl(item.path)}
        alt={item.name}
        loading="lazy"
        onError={() => setBroken(true)}
      />
    );
  }

  if (isVideo) {
    return (
      <video
        className={compact ? "media-thumb" : "media-full"}
        src={api.fileStreamUrl(item.path)}
        // Same cached frame as the grid; ignored by the browser when ffmpeg is
        // unavailable (the endpoint then answers 415) so playback still works.
        poster={api.fileThumbUrl(item.path, 512)}
        controls={!compact}
        // The work is already on disk; hide the native menu's 「下载」 so the
        // player cannot quietly save a second copy through the WebView.
        controlsList="nodownload"
        muted={compact}
        preload={compact ? "metadata" : "metadata"}
        onError={() => setBroken(true)}
      >
        <track kind="captions" />
      </video>
    );
  }

  return (
    <div className="media-preview is-missing">
      <Badge tone="neutral">{item.kind || "文件"}</Badge>
      <span className="muted small">该类型没有内置预览</span>
      <a className="btn btn-ghost btn-sm" href={api.fileStreamUrl(item.path)} download>
        <Download size={13} /> 下载
      </a>
    </div>
  );
}

/** Grid card used by the library page. */
export function LibraryCard({
  item,
  active,
  onSelect,
}: {
  item: LibraryItem;
  active: boolean;
  onSelect: () => void;
}) {
  const meta = [
    item.width && item.height ? `${item.width}×${item.height}` : "",
    item.durationS ? `${item.durationS.toFixed(1)}s` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const isVideo = item.kind === "video";
  // Images always have a GDI+ thumbnail; videos only do when ffmpeg is
  // available. A 415 (or any decode failure) falls back to the placeholder
  // instead of leaving a blank tile.
  const wantsThumb = item.kind === "image" || isVideo;
  const [thumbFailed, setThumbFailed] = useState(false);

  return (
    <button
      type="button"
      className={active ? "library-card is-active" : "library-card"}
      onClick={onSelect}
      aria-pressed={active}
    >
      <span className="library-card-media">
        {wantsThumb && !thumbFailed ? (
          <img
            src={api.fileThumbUrl(item.path, 512)}
            alt={item.name}
            loading="lazy"
            onError={() => setThumbFailed(true)}
          />
        ) : (
          <span className="library-card-video">
            {item.kind === "image" ? <ImageOff size={20} /> : <Play size={22} />}
          </span>
        )}
        {isVideo && wantsThumb && !thumbFailed && (
          <span className="library-card-play" aria-hidden="true">
            <Play size={12} />
          </span>
        )}
        {item.source === "input" && <span className="library-card-source">素材</span>}
        {item.favorite && <span className="library-card-fav">★</span>}
      </span>
      <span className="library-card-body">
        <span className="library-card-name" title={item.path}>
          {item.name}
        </span>
        <span className="library-card-meta muted small">{meta || item.kind}</span>
        {item.prompt && <span className="library-card-prompt">{item.prompt}</span>}
      </span>
    </button>
  );
}
