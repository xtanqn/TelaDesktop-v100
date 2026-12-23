import { AlertTriangle, Plus, RotateCcw, Trash2 } from "lucide-react";
import { useMemo, type Dispatch, type SetStateAction } from "react";
import { useModels } from "../../lib/queries";
import type { LoraMode, ModelCatalog, ModelEntry, Spec, SpecLora } from "../../lib/types";
import { Badge, Button, IconButton, Input, Select, Tooltip } from "../ui";

/** One row of the checkpoint `<select>`: the value the engine gets, plus a label. */
export interface CheckpointOption {
  value: string;
  label: string;
  /** DiT the engine's loader cannot open (`adaln_t_table` missing). */
  broken: boolean;
}

/**
 * Checkpoint options for a diffusion model catalog.
 *
 * This is a deliberate copy of the private `toOptions` helper in
 * `web/src/components/workbench/ParamsPanel.tsx`, not a re-derivation: the value
 * written into `model.checkpoint` must be byte-identical to what the workbench
 * writes, or a model picked here could fail to load even though it renders from
 * `#/generate`. If that rule changes there, change it here too.
 *
 * The value has to be something the engine can resolve: it searches top-level
 * role files under every configured root (TELA_MODELS / COMFYUI_MODELS) but
 * never recurses, so only a file sitting directly in a role directory may keep
 * its bare name. Nested files use an absolute path, which the engine accepts
 * for `--checkpoint`.
 *
 * `relPath` includes the role directory (`diffusion_models/x.safetensors`), so
 * the compare is against the path relative to that directory.
 */
export function diffusionOptions(catalog: ModelCatalog | undefined): CheckpointOption[] {
  return roleOptions(catalog, "diffusion");
}

/**
 * Options for one model role. Same resolution rule as `diffusionOptions`, plus
 * the DiT-only "engine cannot load it" flag — a LoRA is never inspected that
 * way, so it always reports `broken: false`.
 */
export function roleOptions(catalog: ModelCatalog | undefined, role: string): CheckpointOption[] {
  if (!catalog) return [];
  const primaryRoot = catalog.root ?? "";
  return (catalog.roles[role] ?? []).map((entry: ModelEntry) => {
    const sameRoot = !primaryRoot || entry.root === primaryRoot;
    const cut = entry.relPath.indexOf("/");
    const inner = cut >= 0 ? entry.relPath.slice(cut + 1) : entry.name;
    const bareName = sameRoot && inner === entry.name;
    const value = bareName ? entry.name : entry.path;
    const where = sameRoot ? "" : " · 外部目录";
    // A checkpoint no tela release can load (partial ComfyUI export) still
    // shows up in the scan; say so in the label. An *unpruned* Comfy-Org file
    // is loadable from 0.5.21 and gets its own marker.
    const unpruned = entry.role === "diffusion" && entry.ditLayout === "unpruned";
    const broken = entry.role === "diffusion" && entry.engineLoadable === false;
    const warn = broken ? " · 引擎无法加载" : unpruned ? " · 未剪枝" : "";
    const label = bareName ? `${entry.name}${where}${warn}` : `${inner}${where}${warn}`;
    return { value, label, broken };
  });
}

/**
 * Keep a selected value visible even when the scan no longer returns it (e.g. the
 * file moved): otherwise the `<select>` silently shows the first item while the
 * spec still holds the old value. Same wording as the workbench panel.
 */
function withCurrent(options: CheckpointOption[], current: string): CheckpointOption[] {
  const value = (current || "").trim();
  if (!value || options.some((item) => item.value === value)) return options;
  // A draft may still hold the bare filename of a nested or external file. The
  // engine cannot resolve that (which is why options now carry a full path), so
  // keep the value — silently rewriting the draft would hide the change — but
  // label it with the real entry and ask for a re-pick.
  const stem = value.split(/[\\/]/).pop() ?? value;
  const sameFile = options.find((item) => item.value.split(/[\\/]/).pop() === stem);
  if (sameFile) {
    return [{ value, label: `${sameFile.label}（旧值，请重选）`, broken: sameFile.broken }, ...options];
  }
  return [{ value, label: `${value}（未在模型目录中）`, broken: false }, ...options];
}

/**
 * The 模型 card of the storyboard editor.
 *
 * `MODE_META["storyboard"].requires` includes `"checkpoint"`, so without one the
 * preflight reports `V22_MODEL_MISSING` forever and 渲染整板 can never enable.
 * The editor therefore needs its own checkpoint control: the workbench's
 * ParamsPanel owns the `#/generate` spec, not this page's local one.
 *
 * Both controls write through the page's own `setSpec`, exactly like the global
 * frames input, so the preflight, the autosave signature and the saved board all
 * see the same state.
 */
export function ModelCard({
  spec,
  onChange,
  onNavigate,
  supportsUnpruned = true,
}: {
  spec: Spec;
  onChange: Dispatch<SetStateAction<Spec>>;
  onNavigate: (hash: string) => void;
  /** tela 0.5.21+ loads unpruned Comfy-Org checkpoints. */
  supportsUnpruned?: boolean;
}) {
  const modelsQuery = useModels();
  const catalog = modelsQuery.data?.models;
  const options = useMemo(() => diffusionOptions(catalog), [catalog]);
  const loraOptions = useMemo(() => roleOptions(catalog, "lora"), [catalog]);
  const diffusion = catalog?.roles.diffusion ?? [];
  const loras = spec.model?.loras ?? [];
  const checkpoint = (spec.model?.checkpoint ?? "").trim();
  const selectedUnpruned =
    diffusion.find((item) => item.name === checkpoint || item.path === checkpoint)?.ditLayout ===
    "unpruned";
  const preset = (spec.model?.preset ?? "").trim();
  // A preset also satisfies the backend requirement (`missing_models` in
  // app/models.py), so the hint must not claim a hard block in that case.
  const missing = !checkpoint;

  const setCheckpoint = (value: string) =>
    onChange((prev) => ({
      ...prev,
      model: { ...(prev.model ?? {}), checkpoint: value } as unknown as Spec["model"],
    }));

  const setPreset = (value: string) =>
    onChange((prev) => ({
      ...prev,
      model: { ...(prev.model ?? {}), preset: value } as unknown as Spec["model"],
    }));

  /** Replace one LoRA row; `patch` of `null` removes it. */
  const setLora = (index: number, patch: Partial<SpecLora> | null) =>
    onChange((prev) => {
      const next = [...((prev.model?.loras ?? []) as SpecLora[])];
      if (patch === null) next.splice(index, 1);
      else next[index] = { ...next[index], ...patch };
      return { ...prev, model: { ...(prev.model ?? {}), loras: next } as unknown as Spec["model"] };
    });

  const addLora = () => {
    // Seed with a real file: the backend drops an entry with an empty path, so
    // pushing `{ path: "" }` made the row vanish until the user picked twice.
    const first = loraOptions.find((option) => !option.broken)?.value ?? "";
    onChange((prev) => ({
      ...prev,
      model: {
        ...(prev.model ?? {}),
        loras: [...((prev.model?.loras ?? []) as SpecLora[]), { path: first, strength: 1 }],
      } as unknown as Spec["model"],
    }));
  };

  return (
    <section className="form-block">
      <div className="form-block-head">
        <h4>模型</h4>
        <Tooltip content="重新扫描模型根">
          <IconButton label="刷新模型列表" onClick={() => void modelsQuery.refetch()}>
            <RotateCcw size={13} />
          </IconButton>
        </Tooltip>
      </div>

      <div className="field" data-field="model.checkpoint">
        <label className="field-label" htmlFor="storyboard-checkpoint">
          checkpoint
          {catalog && !catalog.exists && <Badge tone="warn">模型根不存在</Badge>}
        </label>
        <Select
          id="storyboard-checkpoint"
          className="mono"
          value={spec.model?.checkpoint ?? ""}
          onChange={(event) => setCheckpoint(event.target.value)}
          aria-describedby="storyboard-checkpoint-hint"
        >
          <option value="">
            {options.length === 0 ? "（diffusion_models 里没有模型）" : "（未选择）"}
          </option>
          {withCurrent(options, spec.model?.checkpoint ?? "").map((item) => (
            <option key={item.value} value={item.value}>
              {item.label}
            </option>
          ))}
        </Select>
        <span className="field-hint" id="storyboard-checkpoint-hint">
          {catalog
            ? `diffusion_models · ${diffusion.length} 个 · 根目录 ${catalog.root}` +
              (catalog.roots.length > 1 ? `（另含 ${catalog.roots.length - 1} 个只读目录）` : "")
            : modelsQuery.isError
              ? "模型扫描失败，可到设置里确认模型根。"
              : "扫描中…"}
          {selectedUnpruned && (
            <Badge tone={supportsUnpruned ? "neutral" : "warn"}>
              {supportsUnpruned ? "未剪枝 · 加载时投影 AdaLN" : "未剪枝需 tela 0.5.21+"}
            </Badge>
          )}
        </span>
      </div>

      <label className="field" data-field="model.preset">
        <span className="field-label">preset（可空）</span>
        <Input
          value={spec.model?.preset ?? ""}
          onChange={(event) => setPreset(event.target.value)}
          placeholder="（可空）"
          spellCheck={false}
        />
      </label>

      <div className="field" data-field="model.loras">
        <div className="field-head">
          <span className="field-label">LoRA 与适配器</span>
          <Button
            variant="ghost"
            size="sm"
            icon={<Plus size={13} />}
            onClick={addLora}
            disabled={loraOptions.length === 0}
          >
            添加
          </Button>
        </div>
        {loras.length === 0 ? (
          <span className="field-hint">
            {loraOptions.length === 0
              ? "loras 目录里没有可用模型，先在设置里确认模型根。"
              : `未挂载 LoRA（loras 目录里 ${loraOptions.length} 个）。INT4 / NVFP4 checkpoint 会自动加 :branch。`}
          </span>
        ) : (
          <div className="lora-list">
            {loras.map((lora, index) => (
              <div key={index} className="lora-row" data-field={`model.loras.${index}.path`}>
                <Select
                  className="mono"
                  value={lora.path}
                  onChange={(event) => setLora(index, { path: event.target.value })}
                  aria-label={`LoRA ${index + 1} 路径`}
                >
                  <option value="">（未选择）</option>
                  <option value="none">none（不挂载）</option>
                  {withCurrent(loraOptions, lora.path)
                    .filter((item) => item.value !== "none")
                    .map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                </Select>
                <Input
                  type="number"
                  step="0.05"
                  value={lora.strength ?? 1}
                  onChange={(event) => {
                    const value = Number(event.target.value);
                    setLora(index, { strength: Number.isFinite(value) ? value : 1 });
                  }}
                  aria-label={`LoRA ${index + 1} 强度`}
                />
                <Select
                  value={lora.mode ?? ""}
                  onChange={(event) => {
                    const mode = event.target.value;
                    if (mode) setLora(index, { mode: mode as LoraMode });
                    else setLora(index, { mode: undefined });
                  }}
                  aria-label={`LoRA ${index + 1} 模式`}
                >
                  <option value="">默认</option>
                  <option value="fold">fold</option>
                  <option value="branch">branch</option>
                  <option value="ref">ref</option>
                  <option value="none">none</option>
                </Select>
                <IconButton label={`移除 LoRA ${index + 1}`} tone="danger" onClick={() => setLora(index, null)}>
                  <Trash2 size={13} />
                </IconButton>
              </div>
            ))}
          </div>
        )}
      </div>

      {missing && (
        <p className="warn-text small row gap-1" role="status">
          <AlertTriangle size={12} />
          <span>
            {preset
              ? "没有选 checkpoint；后端只在你填了 preset 时才放行，多数情况下仍要选一个模型。"
              : "还没有选 checkpoint，校验会判为阻断、无法渲染整板。"}
            请在下拉框里挑一个 diffusion 模型，或到设置里确认模型路径。
            <button type="button" className="link-btn" onClick={() => onNavigate("#/settings/paths")}>
              去设置模型路径
            </button>
          </span>
        </p>
      )}
    </section>
  );
}
