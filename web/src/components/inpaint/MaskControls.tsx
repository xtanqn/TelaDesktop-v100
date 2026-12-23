import type { InpaintSpec } from "../../lib/types";
import { Input, Select, Switch } from "../ui";

/** Clamp a numeric field to whole pixels in the engine's accepted range. */
function clampPixels(raw: string): number {
  const value = Number(raw);
  if (!Number.isFinite(value)) return 0;
  return Math.min(4096, Math.max(0, Math.round(value)));
}

/** denoise is a 0.01–1 slider; keep two decimals so the readout matches the step. */
function clampDenoise(raw: string): number {
  const value = Number(raw);
  if (!Number.isFinite(value)) return 0.01;
  return Math.min(1, Math.max(0.01, Math.round(value * 100) / 100));
}

/**
 * Mask modifier controls for `#/tools/inpaint`.
 *
 * Every control is bound to the (normalized) `InpaintSpec` section and reports a
 * partial patch, so the page can apply it inside the same `structuredClone`
 * patch used for the rest of the spec. `invert` / `grow` / `feather` only change
 * the engine-side mask processing; the browser preview in `InpaintCanvas` is an
 * approximation.
 */
export function MaskControls({
  value,
  onChange,
}: {
  value: InpaintSpec;
  onChange: (patch: Partial<InpaintSpec>) => void;
}) {
  return (
    <section className="form-block inpaint-mask-controls" aria-label="遮罩参数" data-field="inpaint.invert">
      <div className="form-block-head">
        <h4>遮罩参数</h4>
        <span className="muted small">白 = 重绘 · 黑 = 保留 · 灰 = 羽化</span>
      </div>

      <Switch
        checked={value.invert}
        onCheckedChange={(invert) => onChange({ invert })}
        label="反相遮罩：白黑互换"
        description="开启后黑色区域变为重绘、白色区域变为保留。"
      />

      <div className="form-grid-2">
        <label className="field" data-field="inpaint.grow">
          <span className="field-label">grow（膨胀）</span>
          <Input
            type="number"
            min={0}
            max={4096}
            step={1}
            value={value.grow}
            onChange={(event) => onChange({ grow: clampPixels(event.target.value) })}
            aria-label="grow 膨胀像素"
          />
          <span className="field-hint">向外膨胀像素（包住边缘）。</span>
        </label>
        <label className="field" data-field="inpaint.feather">
          <span className="field-label">feather（羽化）</span>
          <Input
            type="number"
            min={0}
            max={4096}
            step={1}
            value={value.feather}
            onChange={(event) => onChange({ feather: clampPixels(event.target.value) })}
            aria-label="feather 羽化半径"
          />
          <span className="field-hint">羽化半径像素，越大过渡越软。</span>
        </label>
      </div>

      <div className="field" data-field="inpaint.denoise">
        <div className="field-head">
          <label className="field-label" htmlFor="inpaint-denoise">
            denoise（重绘强度）
          </label>
          <span className="mono small">{value.denoise.toFixed(2)}</span>
        </div>
        <input
          id="inpaint-denoise"
          className="inpaint-range"
          type="range"
          min={0.01}
          max={1}
          step={0.01}
          value={value.denoise}
          onChange={(event) => onChange({ denoise: clampDenoise(event.target.value) })}
          aria-label="denoise 重绘强度"
        />
        <span className="field-hint">FaceFix 建议 0.55–0.75；1.0 完全重绘。</span>
      </div>

      <label className="field" data-field="inpaint.diffDiffusion">
        <span className="field-label">差分扩散（diff-diffusion）</span>
        <Select
          value={value.diffDiffusion}
          onChange={(event) =>
            onChange({ diffDiffusion: event.target.value as InpaintSpec["diffDiffusion"] })
          }
        >
          <option value="auto">auto（自动）</option>
          <option value="on">on（启用）</option>
          <option value="off">off（关闭）</option>
        </Select>
        <span className="field-hint">auto：遮罩有灰阶时自动启用差分扩散。</span>
      </label>

      <p className="muted small inpaint-contract">
        白 = 重绘，黑 = 保留，灰 = 羽化；透明通道会被忽略，按 RGB 亮度计算。
      </p>
    </section>
  );
}
