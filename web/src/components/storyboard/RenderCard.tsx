import { useMemo, type Dispatch, type SetStateAction } from "react";
import { ASPECTS, MEGAPIXEL_PRESETS, aspectLabel, dimensionsFor } from "../../lib/spec";
import type { Spec } from "../../lib/types";
import { Input, Select } from "../ui";

/** Step bounds the engine accepts (`--steps`); the batch dialog clamps to 100 too. */
const MIN_STEPS = 1;
const MAX_STEPS = 100;

/**
 * 采样与画幅 card of the storyboard editor.
 *
 * A storyboard render is one `tela render` call, so these are global values the
 * engine applies to every shot — there is no per-shot resolution or step count
 * in `--shots`. That is why they live here and not on the shot cards.
 *
 * Resolution is expressed as aspect ratio + megapixel budget (the same pair the
 * workbench uses) and the width/height written into the spec are derived from
 * them; the engine needs concrete dimensions, but the user thinks in framing.
 */
export function RenderCard({
  spec,
  onChange,
}: {
  spec: Spec;
  onChange: Dispatch<SetStateAction<Spec>>;
}) {
  const steps = Number(spec.sampling?.steps ?? 0);
  const aspect = (spec.output?.aspect ?? "").trim();
  const megapixels = Number.isFinite(Number(spec.output?.megapixels))
    ? Number(spec.output?.megapixels)
    : null;

  // Keep a value the presets no longer list visible instead of silently
  // snapping the select to its first option.
  const mpOptions = useMemo(() => {
    const values: number[] = [...MEGAPIXEL_PRESETS];
    if (megapixels !== null && !values.includes(megapixels)) values.push(megapixels);
    return values.sort((a, b) => a - b);
  }, [megapixels]);

  const derived =
    aspect && megapixels ? dimensionsFor(aspect, megapixels) : null;
  const width = spec.output?.width ?? derived?.width;
  const height = spec.output?.height ?? derived?.height;

  const setSteps = (raw: string) => {
    const value = Math.round(Number(raw));
    const next = Number.isFinite(value) ? Math.min(Math.max(value, MIN_STEPS), MAX_STEPS) : MIN_STEPS;
    onChange((prev) => ({ ...prev, sampling: { ...(prev.sampling ?? {}), steps: next } as Spec["sampling"] }));
  };

  /**
   * Write the geometry as a pair. Dropping `size` matters: `prepare_spec`
   * derives width/height from aspect+megapixels and a leftover legacy `size`
   * expression would otherwise win on the way to argv.
   */
  const applyGeometry = (nextAspect: string, nextMegapixels: number) => {
    const dims = dimensionsFor(nextAspect, nextMegapixels);
    onChange((prev) => {
      const output = {
        ...(prev.output ?? {}),
        aspect: nextAspect,
        megapixels: nextMegapixels,
      } as Spec["output"];
      delete (output as { size?: string }).size;
      if (dims) {
        output.width = dims.width;
        output.height = dims.height;
      }
      return { ...prev, output };
    });
  };

  return (
    <section className="form-block">
      <div className="form-block-head">
        <h4>采样与画幅</h4>
      </div>

      <label className="field" data-field="sampling.steps">
        <span className="field-label">采样步数</span>
        <Input
          type="number"
          min={MIN_STEPS}
          max={MAX_STEPS}
          value={Number.isFinite(steps) && steps > 0 ? steps : MIN_STEPS}
          onChange={(event) => setSteps(event.target.value)}
          aria-describedby="storyboard-steps-hint"
        />
        <span className="field-hint" id="storyboard-steps-hint">
          整板一次渲染，所有镜头共用这一个步数（<code className="mono">--steps</code>）。
        </span>
      </label>

      <div className="form-grid-2">
        <label className="field" data-field="output.aspect">
          <span className="field-label">画幅比例</span>
          <Select
            value={aspect}
            onChange={(event) => applyGeometry(event.target.value, megapixels ?? 0.92)}
            aria-label="画幅比例"
          >
            {!aspect && <option value="">（未设置）</option>}
            {ASPECTS.map((item) => (
              <option key={item} value={item}>
                {item}（{aspectLabel(item)}）
              </option>
            ))}
          </Select>
        </label>

        <label className="field" data-field="output.megapixels">
          <span className="field-label">分辨率预算</span>
          <Select
            value={megapixels === null ? "" : String(megapixels)}
            onChange={(event) => {
              const value = Number(event.target.value);
              if (Number.isFinite(value) && value > 0) applyGeometry(aspect || "16:9", value);
            }}
            aria-label="分辨率预算"
          >
            {megapixels === null && <option value="">（未设置）</option>}
            {mpOptions.map((value) => (
              <option key={value} value={String(value)}>
                {value} MP
              </option>
            ))}
          </Select>
        </label>
      </div>

      <span className="field-hint">
        {width && height ? (
          <>
            实际输出 <code className="mono">{width}×{height}</code>（宽高按 32 的倍数吸附）。
          </>
        ) : (
          "选一个画幅比例与分辨率预算，宽高会据此推导。"
        )}
      </span>
    </section>
  );
}
