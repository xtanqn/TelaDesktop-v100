import { Cpu } from "lucide-react";
import type { MinimalProfile, Spec } from "../../lib/types";
import { withSelfLift } from "../../lib/spec";
import { Select, Spinner, Switch } from "../ui";

/**
 * Model/sampling section for 极简生成. The page keeps sampling pinned; only the
 * main checkpoint and SelfLift are exposed, matching the "minimal" contract.
 */
export function MinimalModelFields({
  profile,
  spec,
  busyCheckpoint,
  onChange,
  onCheckpointChange,
}: {
  profile: MinimalProfile;
  spec: Spec;
  busyCheckpoint: string | null;
  onChange: (spec: Spec) => void;
  onCheckpointChange: (value: string) => void;
}) {
  const checkpoints = profile.checkpoints ?? [];
  const currentValue = spec.model.checkpoint ?? "";
  const selected =
    checkpoints.find((item) => item.value === currentValue) ?? checkpoints.find((item) => item.selected);
  const options =
    checkpoints.length > 0
      ? checkpoints
      : [
          {
            name: selected?.name || currentValue || profile.fixed.checkpointExpected,
            value: currentValue,
            quant: spec.quant.dit,
            precision: "",
            experimental: false,
            selected: true,
            path: "",
            ditLayout: null,
          },
        ];
  const selfLiftEnabled = spec.latentUpscale?.enabled ?? true;

  return (
    <section className="wb-card" aria-label="模型与采样">
      <header className="wb-card-head">
        <Cpu size={15} />
        <h3>模型与采样</h3>
        <span className="muted small">主模型 · SelfLift</span>
      </header>
      <div className="wb-card-body">
        <label className="field" data-field="model.checkpoint">
          <span className="field-label">主模型</span>
          <Select
            value={currentValue}
            onChange={(event) => onCheckpointChange(event.target.value)}
            disabled={Boolean(busyCheckpoint) || options.length === 0}
            aria-label="主模型"
          >
            {options.map((item) => (
              <option key={item.value || item.name} value={item.value}>
                {item.name}
                {item.experimental ? "（实验）" : ""}
              </option>
            ))}
          </Select>
          <span className="field-hint">
            {busyCheckpoint ? (
              <>
                <Spinner size={12} /> 正在切换模型…
              </>
            ) : selected ? (
              <>
                {selected.quant || spec.quant.dit} · {selected.precision || "精度未知"}
                {selected.ditLayout === "unpruned" ? " · 未剪枝" : ""}
              </>
            ) : (
              "选择用于生成的主模型"
            )}
            {profile.presetLabel ? ` · ${profile.presetLabel}` : ""}
          </span>
        </label>

        <Switch
          label="启用 SelfLift"
          description="两段式潜空间放大 5+3 / 2×；关闭后按单段采样"
          checked={selfLiftEnabled}
          onCheckedChange={(enabled) =>
            onChange({
              ...spec,
              latentUpscale: withSelfLift(spec, enabled),
            })
          }
        />
      </div>
    </section>
  );
}
