import { useState } from "react";
import { Gauge } from "lucide-react";
import type { AudioMode, MinimalFixed, Spec } from "../../lib/types";
import {
  ASPECTS,
  DURATION_MAX,
  DURATION_MIN,
  aspectLabel,
  dimensionsFor,
  formatFrames,
  framesForDuration,
} from "../../lib/spec";
import { Input, Select } from "../ui";

/**
 * The only editable output fields on 极简生成: aspect, megapixel budget and
 * clip length. Everything else is pinned by the server profile.
 */
export function MinimalOutputFields({
  spec,
  fixed,
  onChange,
}: {
  spec: Spec;
  fixed: MinimalFixed;
  onChange: (spec: Spec) => void;
}) {
  const aspect = spec.output.aspect ?? fixed.aspect;
  const megapixels = spec.output.megapixels ?? fixed.megapixels;
  const duration = spec.output.durationS ?? fixed.durationS;
  const preview = dimensionsFor(aspect, megapixels);
  const width = spec.output.width ?? preview?.width;
  const height = spec.output.height ?? preview?.height;
  const audioMode: AudioMode = spec.audio?.mode ?? "generate";

  const applyGeometry = (nextAspect: string, nextMegapixels: number) => {
    const mp = clampMegapixels(nextMegapixels, fixed);
    const dims = dimensionsFor(nextAspect, mp);
    const output = { ...spec.output, aspect: nextAspect, megapixels: mp };
    delete output.size;
    if (dims) {
      output.width = dims.width;
      output.height = dims.height;
    }
    onChange({ ...spec, output });
  };

  const setDuration = (seconds: number) => {
    const clamped = Math.min(DURATION_MAX, Math.max(DURATION_MIN, Math.round(seconds)));
    onChange({
      ...spec,
      output: {
        ...spec.output,
        durationS: clamped,
        frames: framesForDuration(clamped),
      },
    });
  };

  const setAudioMode = (mode: AudioMode) => {
    onChange({ ...spec, audio: { ...spec.audio, mode } });
  };

  return (
    <section className="wb-card" aria-label="基础信息">
      <header className="wb-card-head">
        <Gauge size={15} />
        <h3>基础信息</h3>
        <span className="muted small">宽高比 · 分辨率 · 时长 · 音频</span>
      </header>
      <div className="wb-card-body minimal-output-body">
        <div className="minimal-output-grid">
          <label className="field" data-field="output.aspect">
            <span className="field-label">宽高比</span>
            <Select
              value={aspect}
              onChange={(event) => applyGeometry(event.target.value, megapixels)}
              aria-label="宽高比"
            >
              {ASPECTS.map((item) => (
                <option key={item} value={item}>
                  {item} · {aspectLabel(item)}
                </option>
              ))}
            </Select>
          </label>

          <label className="field" data-field="output.megapixels">
            <span className="field-label">分辨率（MP）</span>
            <MegapixelInput
              value={megapixels}
              fixed={fixed}
              onCommit={(value) => applyGeometry(aspect, value)}
            />
            <span className="field-hint">
              {width && height
                ? `${width}×${height} · ${((width * height) / 1_000_000).toFixed(2)} MP`
                : "由宽高比计算"}
            </span>
          </label>

          <label className="field" data-field="output.frames">
            <span className="field-label">时长</span>
            <Select
              value={String(duration)}
              onChange={(event) => setDuration(Number(event.target.value))}
              aria-label="时长（秒）"
            >
              {Array.from({ length: DURATION_MAX - DURATION_MIN + 1 }, (_, index) => DURATION_MIN + index).map(
                (seconds) => (
                  <option key={seconds} value={String(seconds)}>
                    {seconds} 秒 · {framesForDuration(seconds)} 帧
                  </option>
                ),
              )}
            </Select>
            <span className="field-hint">{formatFrames(spec.output.frames)}</span>
          </label>

          <label className="field" data-field="audio.mode">
            <span className="field-label">音频</span>
            <Select
              value={audioMode}
              onChange={(event) => setAudioMode(event.target.value as AudioMode)}
              aria-label="音频模式"
            >
              <option value="generate">生成</option>
              <option value="forced">沿用</option>
              <option value="none">无</option>
            </Select>
            <span className="field-hint">默认生成</span>
          </label>
        </div>
      </div>
    </section>
  );
}

function clampMegapixels(value: number, fixed: MinimalFixed): number {
  const step = fixed.megapixelsStep > 0 ? fixed.megapixelsStep : 0.1;
  const bounded = Math.min(fixed.megapixelsMax, Math.max(fixed.megapixelsMin, value));
  const snapped = Math.round(bounded / step) * step;
  return Number(snapped.toFixed(4));
}

/**
 * Numeric input with a local draft so typing "0." or clearing the field does
 * not immediately snap to the minimum on every keystroke.
 */
function MegapixelInput({
  value,
  fixed,
  onCommit,
}: {
  value: number;
  fixed: MinimalFixed;
  onCommit: (value: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const shown = draft ?? value.toFixed(2);

  const commit = () => {
    if (draft === null) return;
    const parsed = Number(draft);
    if (Number.isFinite(parsed)) onCommit(clampMegapixels(parsed, fixed));
    setDraft(null);
  };

  return (
    <Input
      type="number"
      min={fixed.megapixelsMin}
      max={fixed.megapixelsMax}
      step={fixed.megapixelsStep}
      value={shown}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === "Enter") event.currentTarget.blur();
      }}
      aria-label="分辨率（百万像素）"
    />
  );
}
