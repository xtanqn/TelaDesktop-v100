import { Pause, Play } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { Button } from "../ui";

type Side = "before" | "after";

/**
 * Wipe comparison for the inpaint result card.
 *
 * Both URLs are already `api.mediaUrl(...)` values. Images use two stacked
 * `<img>` layers with the result clipped from the left; videos use two muted,
 * non-autoplaying `<video>` elements with a shared play/pause button, a shared
 * time slider and a second slider for the wipe position. Video playback always
 * clamps to the shorter of the two durations, and the two elements are nudged
 * back in sync whenever they drift by more than 50 ms.
 */
export function BeforeAfterCompare({
  before,
  after,
  kind,
}: {
  before: string;
  after: string;
  kind: "image" | "video";
}) {
  const [position, setPosition] = useState(50);
  const [time, setTime] = useState(0);
  const [durations, setDurations] = useState<Record<Side, number | null>>({
    before: null,
    after: null,
  });
  const [playing, setPlaying] = useState(false);
  const [failed, setFailed] = useState<Record<Side, boolean>>({ before: false, after: false });
  const beforeVideo = useRef<HTMLVideoElement | null>(null);
  const afterVideo = useRef<HTMLVideoElement | null>(null);

  const maxTime = useMemo(() => {
    const values = [durations.before, durations.after].filter(
      (value): value is number => typeof value === "number" && Number.isFinite(value) && value > 0,
    );
    return values.length > 0 ? Math.min(...values) : 0;
  }, [durations]);

  const failureText = [failed.before ? "原画" : "", failed.after ? "结果" : ""].filter(Boolean).join(" / ");

  const readDuration = (side: Side, element: HTMLVideoElement) => {
    const value =
      Number.isFinite(element.duration) && element.duration > 0 ? element.duration : null;
    setDurations((current) => (current[side] === value ? current : { ...current, [side]: value }));
  };

  const syncFrom = (source: HTMLVideoElement | null, other: HTMLVideoElement | null) => {
    if (!source) return;
    const next = maxTime > 0 ? Math.min(source.currentTime, maxTime) : source.currentTime;
    setTime(next);
    if (other && other.readyState >= 1 && Math.abs(other.currentTime - next) > 0.05) {
      try {
        other.currentTime = next;
      } catch {
        /* metadata not ready yet */
      }
    }
  };

  const seek = (value: number) => {
    const next = maxTime > 0 ? Math.min(value, maxTime) : Math.max(0, value);
    setTime(next);
    for (const element of [beforeVideo.current, afterVideo.current]) {
      if (!element || element.readyState < 1) continue;
      const limit =
        Number.isFinite(element.duration) && element.duration > 0 ? element.duration : next;
      try {
        element.currentTime = Math.min(next, limit);
      } catch {
        /* seeking before metadata is harmless */
      }
    }
  };

  const pauseBoth = () => {
    beforeVideo.current?.pause();
    afterVideo.current?.pause();
    setPlaying(false);
  };

  const togglePlay = async () => {
    const first = beforeVideo.current;
    const second = afterVideo.current;
    if (!first || !second) return;
    if (!first.paused || !second.paused) {
      pauseBoth();
      return;
    }
    if (maxTime > 0 && time >= maxTime - 0.02) seek(0);
    try {
      await Promise.all([first.play(), second.play()]);
      setPlaying(true);
    } catch {
      // A layer that failed to load cannot play; keep the button in the paused
      // state instead of showing a play triangle while nothing moves.
      pauseBoth();
    }
  };

  if (kind === "image") {
    return (
      <div className="inpaint-compare">
        <div className="inpaint-compare-frame">
          <img
            className="inpaint-compare-media"
            src={before}
            alt="原画"
            onError={() => setFailed((current) => ({ ...current, before: true }))}
          />
          <img
            className="inpaint-compare-media is-top"
            src={after}
            alt="结果"
            style={{ clipPath: `inset(0 0 0 ${position}%)` }}
            onError={() => setFailed((current) => ({ ...current, after: true }))}
          />
          <span className="inpaint-compare-tag is-left">原画</span>
          <span className="inpaint-compare-tag is-right">结果</span>
          {failureText && <div className="inpaint-compare-error">无法加载：{failureText}</div>}
        </div>
        <div className="inpaint-compare-controls">
          <span className="muted small">对比位置</span>
          <input
            className="inpaint-range"
            type="range"
            min={0}
            max={100}
            step={1}
            value={position}
            onChange={(event) => setPosition(Number(event.target.value))}
            aria-label="对比位置"
          />
          <span className="mono small">{Math.round(position)}%</span>
        </div>
        <p className="muted small inpaint-compare-hint">
          拖动滑块从原画擦到结果；右侧为本次生成产物。
        </p>
      </div>
    );
  }

  return (
    <div className="inpaint-compare">
      <div className="inpaint-compare-frame">
        <video
          ref={beforeVideo}
          className="inpaint-compare-media"
          src={before}
          muted
          playsInline
          preload="metadata"
          aria-label="原画视频"
          onLoadedMetadata={(event) => readDuration("before", event.currentTarget)}
          onTimeUpdate={(event) => syncFrom(event.currentTarget, afterVideo.current)}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onSeeked={(event) => syncFrom(event.currentTarget, afterVideo.current)}
          onEnded={pauseBoth}
          onError={() => setFailed((current) => ({ ...current, before: true }))}
        />
        <video
          ref={afterVideo}
          className="inpaint-compare-media is-top"
          src={after}
          muted
          playsInline
          preload="metadata"
          aria-label="结果视频"
          style={{ clipPath: `inset(0 0 0 ${position}%)` }}
          onLoadedMetadata={(event) => readDuration("after", event.currentTarget)}
          onTimeUpdate={(event) => syncFrom(event.currentTarget, beforeVideo.current)}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onSeeked={(event) => syncFrom(event.currentTarget, beforeVideo.current)}
          onEnded={pauseBoth}
          onError={() => setFailed((current) => ({ ...current, after: true }))}
        />
        <span className="inpaint-compare-tag is-left">原画</span>
        <span className="inpaint-compare-tag is-right">结果</span>
        {failureText && <div className="inpaint-compare-error">无法加载：{failureText}</div>}
      </div>

      <div className="inpaint-compare-controls">
        <Button
          variant="secondary"
          size="sm"
          icon={playing ? <Pause size={13} /> : <Play size={13} />}
          onClick={() => void togglePlay()}
          aria-label={playing ? "暂停对比视频" : "播放对比视频"}
        >
          {playing ? "暂停" : "播放"}
        </Button>
        <input
          className="inpaint-range"
          type="range"
          min={0}
          max={maxTime > 0 ? maxTime : 0}
          step={0.05}
          value={Math.min(time, maxTime > 0 ? maxTime : 0)}
          disabled={maxTime <= 0}
          onChange={(event) => seek(Number(event.target.value))}
          aria-label="播放时间"
        />
        <span className="mono small">
          {time.toFixed(2)} / {maxTime > 0 ? maxTime.toFixed(2) : "—"} s
        </span>
      </div>

      <div className="inpaint-compare-controls">
        <span className="muted small">对比位置</span>
        <input
          className="inpaint-range"
          type="range"
          min={0}
          max={100}
          step={1}
          value={position}
          onChange={(event) => setPosition(Number(event.target.value))}
          aria-label="对比位置"
        />
        <span className="mono small">{Math.round(position)}%</span>
      </div>
      <p className="muted small inpaint-compare-hint">
        时间轴与擦除线分别控制；播放会同步两侧，并夹取到较短的时长。
      </p>
    </div>
  );
}
