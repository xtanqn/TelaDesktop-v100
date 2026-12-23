import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import {
  ChevronDown,
  ChevronRight,
  Cpu,
  Dices,
  Gauge,
  HardDrive,
  Layers,
  Plus,
  RotateCcw,
  SlidersHorizontal,
  Trash2,
  TriangleAlert,
  Zap,
} from "lucide-react";
import { useMemo, useState } from "react";
import { api, ApiError } from "../../lib/api";
import { compareVersion } from "../../lib/format";
import { useSettings } from "../../lib/queries";
import type { ModelEntry, Spec } from "../../lib/types";
import {
  ASPECTS,
  DURATION_MAX,
  DURATION_MIN,
  MEGAPIXEL_PRESETS,
  aspectLabel,
  dimensionsFor,
  durationBoundsFor,
  durationFromFrames,
  formatFrames,
  framesForDuration,
  isFrameGridValid,
} from "../../lib/spec";
import { useWorkbench } from "../../stores/workbench";
import { toast } from "../../stores/toasts";
import { PathPicker } from "../PathPicker";
import { Badge, Button, IconButton, Input, Select, Switch, Tooltip } from "../ui";

const QUANT_PARTS = ["dit", "attn", "attn-dense", "attn-sparse", "vae-video-enc", "vae-video-dec", "text"] as const;
// Each part takes a different value set; offering "w4a4" for a VAE (or "fp16"
// for the DiT) only produces an engine-side argument error.
const QUANT_OPTIONS: Record<(typeof QUANT_PARTS)[number], string[]> = {
  dit: ["", "int8", "w4a8", "w4a4", "nvfp4", "nvfp4a8", "bf16"],
  attn: ["", "fp8", "fp4", "int8"],
  "attn-dense": ["", "f16", "fp8", "fp4", "int8", "sol"],
  "attn-sparse": ["", "fp8", "fp4", "int8"],
  "vae-video-enc": ["", "int8", "fp16"],
  "vae-video-dec": ["", "int8", "int8:bf16", "int4", "fp16"],
  // `int4` is deliberately absent: 0.5.22 routes it to the prebuilt W4A8
  // checkpoint, so the explicit names are the only honest choices.
  text: ["", "auto", "int8", "w4a8", "w4a16", "nvfp4", "nvfp4a8", "bf16"],
};
// `text=w4a16` is new in 0.5.22; older engines reject it as an unknown type.
const W4A16_MIN_ENGINE = "0.5.22";
// `--spectral speed` arrived in 0.5.24; plain `on` exists since 0.5.23.
const SPECTRAL_SPEED_MIN_ENGINE = "0.5.24";
// Unpruned Comfy-Org H3 checkpoints need 0.5.21's load-time AdaLN projection.
const UNPRUNED_MIN_ENGINE = "0.5.21";
// Checkpoint family -> the `quant.dit` the engine expects. Presets hardcode
// w4a8 for the INT4 pack, so picking an INT8/BF16 file must realign it.
const DIT_FOR_PRECISION: Record<string, string> = {
  int4: "w4a8",
  w4a8: "w4a8",
  w4a4: "w4a4",
  int8: "int8",
  bf16: "bf16",
  nvfp4: "nvfp4",
  nvfp4a8: "nvfp4a8",
};
const VAE_DECODE_FOR_PRECISION: Record<string, string> = {
  fp16: "fp16",
  int8: "int8",
  int4: "int4",
};
// `--latent-upscaler` is accepted from 0.5.20 but deliberately absent from
// `tela render --help`, so the flag set cannot be used as the capability gate.
const LATENT_MIN_ENGINE = "0.5.20";
const LATENT_SCALES = [2, 3, 4] as const;
const LATENT_WEIGHTS_URL =
  "https://huggingface.co/LBH-123-AI/Minimax_h3_latent_Upscaler/tree/main/minimax_h3_latent_upscaler_3d_conv_v1";
const LATENT_BLOCKED_MODES = new Set([
  "dub",
  "refmod",
  "quantize",
  "replay",
  "storyboard",
  "long-video",
]);
type LatentUpscale = NonNullable<Spec["latentUpscale"]>;
const EMPTY_LATENT: LatentUpscale = {
  enabled: false,
  model: "",
  stage1Steps: 0,
  scale: 2,
  targetWidth: 0,
  targetHeight: 0,
  splitSigma: null,
};
// Full 0.5.22 enum. Older rollback engines advertise fewer values, so the
// Select narrows to `caps.samplers` once the capability probe answers.
const SAMPLERS = [
  "lcm",
  "euler",
  "piflow",
  "res_multistep",
  "res_2s",
  "er_sde",
  "euler_ancestral",
  "dpmpp_2m",
  "dpmpp_2m_sde",
  "dpmpp_3m_sde",
];
const PIX_FMTS = ["yuv420p", "yuv444p", "rgb24"];
const AUDIO_MODES = [
  { value: "forced", label: "沿用 guide 音轨（forced）" },
  { value: "generate", label: "生成语音（generate）" },
  { value: "none", label: "无音频（none）" },
  { value: "file", label: "外部音频文件（file）" },
];
const VRAM_BUDGETS = ["auto", "6gb", "8gb", "12gb", "16gb", "24gb"];

function num(value: string, fallback: number): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

export function ParamsPanel({
  spec,
  onChange,
  recommended,
  onRestoreRecommended,
}: {
  spec: Spec;
  onChange: (spec: Spec) => void;
  recommended: Spec | null;
  onRestoreRecommended: () => void;
}) {
  const modelsQuery = useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: 10_000 });
  const refmodsQuery = useQuery({ queryKey: ["refmods"], queryFn: api.refmods, staleTime: 5_000 });
  const settingsQuery = useSettings();
  // Precision choices follow the active engine: `text=w4a16` only exists from
  // 0.5.22, and picking it on an older build fails at argument parsing.
  const capabilitiesQuery = useQuery({
    queryKey: ["capabilities", "active"],
    queryFn: () => api.capabilities(),
    staleTime: 60_000,
  });
  const caps = capabilitiesQuery.data?.capabilities;
  const v100ProfilesQuery = useQuery({
    queryKey: ["v100-profiles"],
    queryFn: () => api.v100Profiles(),
    staleTime: 5 * 60_000,
  });
  // Prefer the engine's own enum: a rolled-back 0.5.18 build rejects
  // `res_2s` / `dpmpp_*` at argument parsing.
  const samplerOptions = caps?.samplers?.length ? caps.samplers : SAMPLERS;
  // Prefer the probed help text: a build can report 0.5.22 without listing
  // `text=w4a16` (custom/forked build), and older caches have no field yet.
  const supportsW4a16 = caps?.textQuant
    ? caps.textQuant.includes("w4a16")
    : compareVersion(caps?.version, W4A16_MIN_ENGINE) >= 0;
  const supportsUnpruned =
    !caps ||
    caps.unprunedCheckpoints === true ||
    (caps.unprunedCheckpoints === undefined &&
      compareVersion(caps.version, UNPRUNED_MIN_ENGINE) >= 0);
  // Unknown capabilities (still loading) show the controls; once the probe
  // lands, an older engine hides the ones it would reject.
  const supportsGuidance = !caps || (caps.flags ?? []).includes("--guidance");
  const supportsSlg = !caps || (caps.flags ?? []).includes("--slg");
  const supportsDials = !caps || (caps.flags ?? []).includes("--dial");
  const supportsExtend = !caps || (caps.flags ?? []).includes("--extend");
  const supportsSpectral = !caps || (caps.flags ?? []).includes("--spectral");
  const supportsSpectralSpeed =
    supportsSpectral && (!caps || !caps.version || compareVersion(caps.version, SPECTRAL_SPEED_MIN_ENGINE) >= 0);
  const spectralValue =
    spec.sampling.spectral === "speed" && !supportsSpectralSpeed
      ? "on"
      : spec.sampling.spectral || "off";
  const supportsLatent =
    !caps ||
    caps.latentUpscaler === true ||
    (caps.latentUpscaler === undefined &&
      compareVersion(caps.version, LATENT_MIN_ENGINE) >= 0);
  const latentModeOk = !LATENT_BLOCKED_MODES.has(spec.mode) && !spec.mode.startsWith("image");
  const dialOptions = modelsQuery.data?.models.dials ?? [];
  // "加速与显存" starts expanded: it holds the knobs users reach for first
  // (vram-budget, cuda-graph, ref-cache) plus audio and long-video window
  // settings. "专家模式" stays collapsed — it is raw key=value overrides.
  const [showAccel, setShowAccel] = useState(true);
  const [showExpert, setShowExpert] = useState(false);

  const diffusion = modelsQuery.data?.models.roles.diffusion ?? [];
  const loras = modelsQuery.data?.models.roles.lora ?? [];
  const vaes = modelsQuery.data?.models.roles.vae ?? [];
  const textEncoders = modelsQuery.data?.models.roles.text_encoder ?? [];

  const frames = spec.output.frames;
  const framesValid = isFrameGridValid(frames);

  // -- output geometry -------------------------------------------------
  const isImageMode = spec.mode.startsWith("image");
  const aspect = spec.output.aspect ?? null;
  const megapixels = Number.isFinite(spec.output.megapixels) ? (spec.output.megapixels as number) : null;
  // The backend owns width/height; when a draft predates the aspect control we
  // fall back to a local preview so the read-only pair is still meaningful.
  const previewGeometry =
    aspect && megapixels ? dimensionsFor(aspect, megapixels) : null;
  const actualSize =
    spec.output.width && spec.output.height
      ? { width: spec.output.width, height: spec.output.height }
      : previewGeometry;
  const width = actualSize?.width;
  const height = actualSize?.height;
  const latent = spec.latentUpscale ?? EMPTY_LATENT;
  const latentStage2 = (spec.sampling.steps || 0) - latent.stage1Steps;
  const latentTarget =
    latent.targetWidth > 0 && latent.targetHeight > 0
      ? { width: latent.targetWidth, height: latent.targetHeight }
      : width && height
        ? {
            width: Math.max(32, Math.round((width * latent.scale) / 32) * 32),
            height: Math.max(32, Math.round((height * latent.scale) / 32) * 32),
          }
        : null;

  const mpOptions = useMemo(() => {
    const values: number[] = [...MEGAPIXEL_PRESETS];
    if (megapixels !== null && !values.includes(megapixels)) values.push(megapixels);
    return values.sort((a, b) => a - b);
  }, [megapixels]);

  const durationOptions = useMemo(
    () => Array.from({ length: DURATION_MAX - DURATION_MIN + 1 }, (_, index) => DURATION_MIN + index),
    [],
  );
  // 长视频 accepts a typed clip length; every other mode keeps the short preset
  // list. Both bounds and the frame derivation come from one place so the value
  // shown here matches what the backend clamps to.
  const durationBounds = durationBoundsFor(spec.mode);
  const freeDuration = durationBounds.max > DURATION_MAX;
  // durationS is authoritative when present; older drafts only stored frames.
  const duration =
    spec.output.durationS !== undefined
      ? Math.round(spec.output.durationS)
      : durationFromFrames(frames, durationBounds.max);
  // Free-form entry keeps a local draft so clearing the field mid-typing does not
  // snap back to the last committed value. Committed on blur.
  const [durationDraft, setDurationDraft] = useState<string | null>(null);
  const shownDuration = durationDraft ?? String(duration);

  const setDuration = (seconds: number) => {
    const clamped = Math.min(Math.max(Math.round(seconds), durationBounds.min), durationBounds.max);
    patch((draft) => {
      draft.output.durationS = clamped;
      // The backend derives frames; mirror it so the preview and the queued
      // command agree before the round-trip lands.
      draft.output.frames = framesForDuration(clamped, durationBounds.max);
    });
  };
  const commitDurationDraft = () => {
    const parsed = Number(durationDraft);
    if (durationDraft !== null && Number.isFinite(parsed) && parsed >= durationBounds.min) {
      setDuration(parsed);
    }
    setDurationDraft(null);
  };

  const applyGeometry = (nextAspect: string, nextMegapixels: number | null) => {    if (!nextAspect || nextMegapixels === null) return;
    patch((draft) => {
      draft.output.aspect = nextAspect;
      draft.output.megapixels = nextMegapixels;
      // Drop the legacy expression so the backend derives from aspect+MP.
      delete draft.output.size;
      const dims = dimensionsFor(nextAspect, nextMegapixels);
      if (dims) {
        draft.output.width = dims.width;
        draft.output.height = dims.height;
      }
    });
  };

  // Every edit must be applied to the *current* spec, not the one captured when
  // this render was created. Two controls changed in the same tick (or one edit
  // while a validation response is being adopted) used to overwrite each other,
  // which is why a control sometimes needed several clicks to stick.
  const patch = (mutate: (draft: Spec) => void) => {
    const base: Spec = useWorkbench.getState().spec ?? spec;
    const next = JSON.parse(JSON.stringify(base)) as Spec;
    mutate(next);
    onChange(next);
  };

  const setModel = (key: keyof Spec["model"], value: unknown) =>
    patch((draft) => {
      (draft.model as unknown as Record<string, unknown>)[key] = value;
    });

  // Selecting a checkpoint also realigns the DiT compute format: mode presets
  // ship `dit=w4a8` for the INT4 pack, which an INT8/BF16 file (the unpruned
  // Comfy-Org set) would otherwise inherit. The user can still edit it after;
  // any remaining mismatch is surfaced by validation.
  const chooseCheckpoint = (value: string) => {
    patch((draft) => {
      draft.model.checkpoint = value;
      if (!value) return;
      const entry = diffusion.find((item) => item.name === value || item.path === value);
      const expected = DIT_FOR_PRECISION[(entry?.precision || "").toLowerCase()];
      if (!expected) return;
      draft.quant = { ...(draft.quant ?? {}), dit: expected };
    });
  };

  // Selecting a video VAE decoder realigns the decode precision so a manual
  // pick (e.g. SolVAE fp16) works without also hunting for the quant dropdown.
  const chooseVideoVaeDecode = (value: string) => {
    patch((draft) => {
      draft.model.videoVaeDecode = value;
      const next = { ...(draft.quant ?? {}) };
      const entry = value
        ? vaes.find((item) => item.name === value || item.path === value)
        : undefined;
      const expected = VAE_DECODE_FOR_PRECISION[(entry?.precision || "").toLowerCase()];
      if (value && expected) next["vae-video-dec"] = expected;
      else delete next["vae-video-dec"];
      draft.quant = next;
    });
  };

  const setOutput = (key: keyof Spec["output"], value: unknown) =>
    patch((draft) => {
      (draft.output as unknown as Record<string, unknown>)[key] = value;
    });

  const setSampling = (key: keyof Spec["sampling"], value: unknown) =>
    patch((draft) => {
      (draft.sampling as unknown as Record<string, unknown>)[key] = value;
    });

  const setAccel = (key: string, value: unknown) =>
    patch((draft) => {
      draft.accel = { ...draft.accel, [key]: value };
    });

  const EXTEND_FILTERS = [{ label: "视频 / 音频", pattern: "*.mp4;*.mov;*.mkv;*.webm;*.wav;*.mp3;*.flac" }];

  const chooseExtend = async (index: number) => {
    try {
      const result = await api.pick({ kind: "file", title: "选择续写源", filters: EXTEND_FILTERS });
      const path = result.paths[0];
      if (!path) return;
      patch((draft) => {
        draft.extend = [...(draft.extend ?? [])];
        draft.extend[index] = { ...draft.extend[index], path };
      });
    } catch (err) {
      toast.error("无法选择续写源", err instanceof ApiError ? err.message : String(err));
    }
  };

  const addExtend = async () => {
    try {
      const result = await api.pick({ kind: "file", title: "选择续写源", filters: EXTEND_FILTERS });
      const path = result.paths[0];
      if (!path) return;
      // Seed with the picked path, not an empty row: normalize drops entries
      // without a path, which made the row flash and disappear on first click.
      patch((draft) => {
        draft.extend = [...(draft.extend ?? []), { path }];
      });
    } catch (err) {
      toast.error("无法选择续写源", err instanceof ApiError ? err.message : String(err));
    }
  };

  const setMemory = (key: string, value: unknown) =>
    patch((draft) => {
      draft.memory = { ...draft.memory, [key]: value };
    });

  const setQuant = (part: string, value: string) =>
    patch((draft) => {
      const next = { ...draft.quant };
      if (value) next[part] = value;
      else delete next[part];
      draft.quant = next;
    });

  // Each picker must only offer files from its own model directory. Mixing all
  // roles into one list let a user select a LoRA as the checkpoint.
  //
  // The value has to be something the engine can resolve. It searches
  // top-level role files under every configured root (TELA_MODELS and
  // COMFYUI_MODELS) but never recurses, so only a file sitting directly in a
  // role directory may keep its bare name. Nested files are passed as an
  // absolute path, which the engine accepts for the path-valued flags.
  //
  // `relPath` includes the role directory (`diffusion_models/x.safetensors`),
  // so compare against the path relative to that directory, not the raw value.
  const toOptions = (entries: ModelEntry[], primaryRoot: string) =>
    entries.map((entry) => {
      const sameRoot = !primaryRoot || entry.root === primaryRoot;
      const cut = entry.relPath.indexOf("/");
      const inner = cut >= 0 ? entry.relPath.slice(cut + 1) : entry.name;
      const bareName = sameRoot && inner === entry.name;
      const value = bareName ? entry.name : entry.path;
      const where = sameRoot ? "" : " · 外部目录";
      // A checkpoint no release can load (wrong tensor layout, e.g. a partial
      // ComfyUI export) still shows up in the scan. Say so in the label instead
      // of letting the user discover it from a failed job. An unpruned file is
      // loadable from tela 0.5.21 and says so, including when the active
      // (rolled-back) engine is too old.
      const layout = entry.role === "diffusion" ? entry.ditLayout : undefined;
      const unpruned = layout === "unpruned";
      const broken = entry.role === "diffusion" && entry.engineLoadable === false;
      const warn = broken
        ? " · 引擎无法加载"
        : unpruned && !supportsUnpruned
          ? " · 未剪枝（需 tela 0.5.21+）"
          : unpruned
            ? " · 未剪枝（加载时投影）"
            : "";
      const label = bareName
        ? `${entry.name}${where}${warn}`
        : `${inner}${where}${warn}`;
      return { value, label, broken, bareName: inner === entry.name };
    });

  const primaryRoot = modelsQuery.data?.models.root ?? "";
  const selectedDiffusion = diffusion.find(
    (item) => item.name === spec.model.checkpoint || item.path === spec.model.checkpoint,
  );
  const selectedUnpruned = selectedDiffusion?.ditLayout === "unpruned";
  const checkpointOptions = useMemo(
    () => toOptions(diffusion, primaryRoot),
    [diffusion, primaryRoot, supportsUnpruned],
  );
  const loraOptions = useMemo(() => toOptions(loras, primaryRoot), [loras, primaryRoot]);
  const vaeOptions = useMemo(() => toOptions(vaes, primaryRoot), [vaes, primaryRoot]);
  const textEncoderOptions = useMemo(() => toOptions(textEncoders, primaryRoot), [textEncoders, primaryRoot]);

  // Asset defaults are stored as absolute paths, while the engine accepts a
  // bare filename for top-level files in the primary model root. Map a saved
  // / current value back to the corresponding select option so the panel shows
  // the same entry the dropdown offers instead of a duplicate "当前路径" item.
  const resolveModelValue = (
    raw: string | undefined,
    entries: ModelEntry[],
    options: { value: string; label: string; bareName?: boolean }[],
  ): string => {
    const value = (raw ?? "").trim();
    if (!value) return "";
    if (options.some((item) => item.value === value)) return value;
    const normalized = value.replace(/\\/g, "/").toLowerCase();
    const stem = value.split(/[\\/]/).pop() ?? "";
    const entry = entries.find((item) => {
      const entryPath = item.path.replace(/\\/g, "/").toLowerCase();
      const relPath = (item.relPath || "").replace(/\\/g, "/").toLowerCase();
      const name = (item.name || "").toLowerCase();
      return (
        entryPath === normalized ||
        relPath === normalized ||
        name === value.toLowerCase() ||
        (stem && name === stem.toLowerCase())
      );
    });
    if (!entry) return value;
    return (
      options.find((item) => item.value === entry.name || item.value === entry.path)?.value ??
      value
    );
  };
  const latentModels = modelsQuery.data?.models.roles.latent_upscaler ?? [];
  const latentOptions = useMemo(() => toOptions(latentModels, primaryRoot), [latentModels, primaryRoot]);
  const setLatent = (key: keyof LatentUpscale, value: unknown) =>
    patch((draft) => {
      draft.latentUpscale = {
        ...(draft.latentUpscale ?? EMPTY_LATENT),
        [key]: value,
      } as LatentUpscale;
    });

  const toggleLatent = (enabled: boolean) =>
    patch((draft) => {
      const current = draft.latentUpscale ?? EMPTY_LATENT;
      const steps = Math.max(1, draft.sampling.steps || 1);
      const defaultStage1 = Math.max(1, steps - Math.max(1, Math.round(steps * 0.25)));
      draft.latentUpscale = {
        ...current,
        enabled,
        model: current.model || latentOptions[0]?.value || "",
        stage1Steps:
          current.stage1Steps > 0
            ? current.stage1Steps
            : enabled
              ? defaultStage1
              : 0,
      };
    });
  const refmodOptions = useMemo(
    () =>
      (refmodsQuery.data?.refmods ?? []).map((item) => ({
        value: item.path,
        label: `${item.title || item.name}${item.dtype ? ` · ${item.dtype}` : ""}`,
      })),
    [refmodsQuery.data],
  );
  const showRefmods = spec.mode !== "refmod" && spec.mode !== "quantize";

  // Keep a selected value visible even when the scan no longer returns it
  // (e.g. the file moved): otherwise the <select> silently shows the first item
  // while the spec still holds the old value.
  const withCurrent = (
    options: { value: string; label: string; bareName?: boolean }[],
    current: string,
  ) => {
    const value = (current || "").trim();
    if (!value || options.some((item) => item.value === value)) return options;
    // Migrated V100 drafts store a bare filename. If that entry lives
    // top-level in any searchable model root (bareName true), the engine can
    // resolve it directly, so show it as the selected option without warning.
    const stem = value.split(/[\\/]/).pop() ?? value;
    const sameIndex = options.findIndex((item) => item.value.split(/[\\/]/).pop() === stem);
    if (sameIndex >= 0) {
      const sameFile = options[sameIndex];
      const isAbsolute = /^[A-Za-z]:[\\/]/.test(value) || value.startsWith("\\\\") || value.startsWith("/");
      if (!isAbsolute && sameFile.bareName) {
        return options.map((item, index) =>
          index === sameIndex ? { ...item, value, label: item.label } : item,
        );
      }
      if (isAbsolute) {
        return [{ value, label: `${sameFile.label}（当前路径）` }, ...options];
      }
      return [{ value, label: `${sameFile.label}（旧值，请重选）` }, ...options];
    }
    return [{ value, label: `${value}（未在模型目录中）` }, ...options];
  };

  return (
    <div className="wb-stack">
      <section className="wb-card">
        <header className="wb-card-head">
          <HardDrive size={15} />
          <h3>模型</h3>
          <span className="spacer" />
          <Tooltip content="重新扫描模型根">
            <IconButton label="刷新模型列表" onClick={() => void modelsQuery.refetch()}>
              <RotateCcw size={13} />
            </IconButton>
          </Tooltip>
        </header>
        <div className="wb-card-body">
          <label className="field" data-field="model.profile">
            <span className="field-label">V100 运行预设</span>
            <Select
              className="mono"
              value={spec.model.profile ?? ""}
              onChange={(event) => {
                const profile = event.target.value;
                patch((draft) => {
                  draft.model.profile = profile;
                  if (!profile) {
                    // Official mode follows the Assets page defaults. Keep the
                    // checkpoint / LoRA / sampling choices already on screen;
                    // only the four component pickers hand control back to the
                    // asset defaults (or the engine's fixed names when unset).
                    const defaults = settingsQuery.data?.settings.modelDefaults;
                    draft.model.textEncoder = resolveModelValue(
                      defaults?.text_encoder,
                      textEncoders,
                      textEncoderOptions,
                    );
                    draft.model.videoVae = resolveModelValue(defaults?.vae, vaes, vaeOptions);
                    draft.model.videoVaeDecode = resolveModelValue(
                      defaults?.videoVaeDecode,
                      vaes,
                      vaeOptions,
                    );
                    draft.model.audioVae = resolveModelValue(defaults?.audioVae, vaes, vaeOptions);
                    return;
                  }
                  const tpl = v100ProfilesQuery.data?.profiles?.[profile];
                  draft.sampling = {
                    ...draft.sampling,
                    ...(tpl?.sampling ?? { sampler: "euler", steps: 4, cfg: 1, shift: "12/3" }),
                  };
                  draft.quant = {
                    ...draft.quant,
                    ...(tpl?.quant ?? {
                      text: "w4a8",
                      dit: "bf16",
                      "attn-dense": "sol",
                      "vae-video-dec": "fp16",
                    }),
                  };
                  if (tpl) {
                    draft.model.checkpoint = tpl.checkpoint;
                    draft.model.textEncoder = tpl.textEncoder;
                    draft.model.videoVae = tpl.videoVae;
                    draft.model.videoVaeDecode = tpl.videoVaeDecode;
                    draft.model.audioVae = tpl.audioVae;
                    draft.model.loras = [
                      { path: tpl.loraPath, strength: tpl.loraStrength, mode: "fold" },
                    ];
                  }
                  draft.memory = { ...draft.memory, vramBudget: tpl?.vramBudget ?? "16gb" };
                  draft.accel = { ...draft.accel, spark: tpl?.spark ?? false };
                  // The preset drives the visible geometry/duration as well.
                  // After this one-shot fill, every panel edit stays authoritative.
                  draft.output = {
                    ...draft.output,
                    aspect: "16:9",
                    megapixels: 0.4,
                    width: 864,
                    height: 480,
                    durationS: 3,
                    frames: 73,
                  };
                  // Audio mode is a user decision in the workbench. A V100
                  // preset fills model/quant/sampling only; it must not reset
                  // a mode such as 文生视频+语音 back to `none`.
                });
              }}
              aria-label="V100 运行预设"
            >
              <option value="">（标准 / 官方引擎）</option>
              <option value="v100-h3-fp8-turbo-4step">V100 · FP8 · turbo 4步</option>
              <option value="v100-h3-int8-turbo-4step">V100 · INT8 · turbo 4步</option>
              <option value="v100-h3-int8-native-turbo-4step">V100 · INT8 原生 · turbo 4步</option>
            </Select>
            <span className="field-hint">
              选择 V100 预设会填入对应模型、量化、采样与显存预算；官方预设读取资产页「设为默认」的组件模型。
            </span>
          </label>

          <label className="field" data-field="model.checkpoint">
            <span className="field-label">
              checkpoint
              {modelsQuery.data && !modelsQuery.data.models.exists && <Badge tone="warn">模型根不存在</Badge>}
            </span>
            <div className="row gap-1">
              <Select
                className="mono"
                value={spec.model.checkpoint}
                onChange={(event) => chooseCheckpoint(event.target.value)}
                aria-label="checkpoint"
              >
                <option value="">
                  {checkpointOptions.length === 0 ? "（diffusion_models 里没有模型）" : "（未选择）"}
                </option>
                {withCurrent(checkpointOptions, spec.model.checkpoint).map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </div>
            <span className="field-hint">
              {modelsQuery.data
                ? `diffusion_models · ${diffusion.length} 个 · 根目录 ${modelsQuery.data.models.root}` +
                  (modelsQuery.data.models.roots.length > 1
                    ? `（另含 ${modelsQuery.data.models.roots.length - 1} 个只读目录）`
                    : "")
                : "扫描中…"}
              {selectedUnpruned && (
                <Badge tone={supportsUnpruned ? "neutral" : "warn"}>
                  {supportsUnpruned ? "未剪枝 · 加载时投影 AdaLN" : "未剪枝需 tela 0.5.21+"}
                </Badge>
              )}
            </span>
          </label>

          <div className="form-grid-2">
            <label className="field" data-field="model.textEncoder">
              <span className="field-label">text encoder</span>
              <Select
                className="mono"
                value={resolveModelValue(
                  spec.model.textEncoder,
                  textEncoders,
                  textEncoderOptions,
                )}
                onChange={(event) => setModel("textEncoder", event.target.value)}
                aria-label="text encoder"
              >
                <option value="">（未指定 / 引擎默认）</option>
                {withCurrent(
                  textEncoderOptions,
                  resolveModelValue(spec.model.textEncoder, textEncoders, textEncoderOptions),
                ).map((item) => (
                  <option key={item.value} value={item.value}>{item.label}</option>
                ))}
              </Select>
            </label>
            <label className="field" data-field="model.videoVae">
              <span className="field-label">video VAE（编码）</span>
              <Select
                className="mono"
                value={resolveModelValue(spec.model.videoVae, vaes, vaeOptions)}
                onChange={(event) => setModel("videoVae", event.target.value)}
                aria-label="video VAE"
              >
                <option value="">（未指定 / 引擎默认）</option>
                {withCurrent(
                  vaeOptions,
                  resolveModelValue(spec.model.videoVae, vaes, vaeOptions),
                ).map((item) => (
                  <option key={item.value} value={item.value}>{item.label}</option>
                ))}
              </Select>
            </label>
            <label className="field" data-field="model.videoVaeDecode">
              <span className="field-label">video VAE decode</span>
              <Select
                className="mono"
                value={resolveModelValue(spec.model.videoVaeDecode, vaes, vaeOptions)}
                onChange={(event) => chooseVideoVaeDecode(event.target.value)}
                aria-label="video VAE decode"
              >
                <option value="">（未指定 / 引擎默认）</option>
                {withCurrent(
                  vaeOptions,
                  resolveModelValue(spec.model.videoVaeDecode, vaes, vaeOptions),
                ).map((item) => (
                  <option key={item.value} value={item.value}>{item.label}</option>
                ))}
              </Select>
              <span className="field-hint">选择 fp16 模型会自动同步 vae-video-dec=fp16。</span>
            </label>
            <label className="field" data-field="model.audioVae">
              <span className="field-label">audio VAE</span>
              <Select
                className="mono"
                value={resolveModelValue(spec.model.audioVae, vaes, vaeOptions)}
                onChange={(event) => setModel("audioVae", event.target.value)}
                aria-label="audio VAE"
              >
                <option value="">（未指定 / 引擎默认）</option>
                {withCurrent(
                  vaeOptions,
                  resolveModelValue(spec.model.audioVae, vaes, vaeOptions),
                ).map((item) => (
                  <option key={item.value} value={item.value}>{item.label}</option>
                ))}
              </Select>
            </label>
            <span className="field-hint" style={{ gridColumn: "1 / -1", margin: 0 }}>
              默认模型取自资产页「设为默认」；未指定时由引擎按官方固定文件名读取。
            </span>
          </div>

          <div className="form-grid-2">
            <label className="field" data-field="model.preset">
              <span className="field-label">preset</span>
              <Input value={spec.model.preset} onChange={(event) => setModel("preset", event.target.value)} placeholder="（可空）" spellCheck={false} />
            </label>
            <label className="field" data-field="model.imageVae">
              <span className="field-label">image-vae</span>
              <Select
                className="mono"
                value={spec.model.imageVae}
                onChange={(event) => setModel("imageVae", event.target.value)}
                aria-label="image-vae"
              >
                <option value="">（未选择）</option>
                <option value="auto">auto</option>
                <option value="off">off</option>
                {withCurrent(vaeOptions, spec.model.imageVae).map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
              <span className="field-hint">vae 目录 · {vaes.length} 个</span>
            </label>
          </div>

          <div className="field" data-field="model.loras">
            <div className="field-head">
              <span className="field-label">LoRA 与适配器</span>
              <Button
                variant="ghost"
                size="sm"
                icon={<Plus size={13} />}
                onClick={() =>
                  patch((draft) => {
                    // Seed the row with a real file when one is available: the
                    // backend drops LoRA entries with an empty path, so pushing
                    // `{ path: "" }` made the row vanish until a second click.
                    const first = loraOptions[0]?.value ?? "";
                    draft.model.loras.push({ path: first, strength: 1 });
                  })
                }
                disabled={loraOptions.length === 0}
              >
                添加
              </Button>
            </div>
            {spec.model.loras.length === 0 ? (
              <p className="muted small">
                {loraOptions.length === 0
                  ? "loras 目录里没有可用模型，先在设置里确认模型根。"
                  : `未挂载 LoRA（loras 目录里 ${loras.length} 个）。INT4 / NVFP4 checkpoint 会自动加 :branch。`}
              </p>
            ) : (
              <div className="lora-list">
                {spec.model.loras.map((lora, index) => (
                  <div key={index} className="lora-row" data-field={`model.loras.${index}.path`}>
                    <Select
                      className="mono"
                      value={lora.path}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.model.loras[index].path = event.target.value;
                        })
                      }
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
                      className="input-sm"
                      type="number"
                      step="0.05"
                      value={lora.strength ?? 1}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.model.loras[index].strength = num(event.target.value, 1);
                        })
                      }
                      aria-label={`LoRA ${index + 1} 强度`}
                    />
                    <Select
                      value={lora.mode ?? ""}
                      onChange={(event) =>
                        patch((draft) => {
                          const mode = event.target.value;
                          if (mode) draft.model.loras[index].mode = mode as NonNullable<typeof lora.mode>;
                          else delete draft.model.loras[index].mode;
                        })
                      }
                      aria-label={`LoRA ${index + 1} 模式`}
                    >
                      <option value="">默认</option>
                      <option value="fold">fold</option>
                      <option value="branch">branch</option>
                      <option value="ref">ref</option>
                      <option value="none">none</option>
                    </Select>
                    <IconButton
                      label="移除 LoRA"
                      tone="danger"
                      onClick={() => patch((draft) => void draft.model.loras.splice(index, 1))}
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </div>
                ))}
              </div>
            )}
            <label className="field mt-2" data-field="model.dwdAdapter">
              <span className="field-label">dwd-adapter</span>
              <Input value={spec.model.dwdAdapter} onChange={(event) => setModel("dwdAdapter", event.target.value)} placeholder="pi-H3 DWD 适配器（可空）" spellCheck={false} />
            </label>
          </div>
        </div>
      </section>

      {showRefmods && (
        <section className="wb-card" data-field="refmods">
          <header className="wb-card-head">
            <Layers size={15} />
            <h3>RefMod</h3>
            <span className="spacer" />
            {spec.refmods.length > 0 && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() =>
                  patch((draft) => {
                    draft.refmods = [];
                  })
                }
              >
                清空
              </Button>
            )}
            <Tooltip
              content={
                refmodOptions.length === 0
                  ? "还没有可用的 RefMod，先到工具页构建一个"
                  : "把预先编码的参考潜变量挂到本次渲染"
              }
            >
              <span>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Plus size={13} />}
                  disabled={refmodOptions.length === 0}
                  onClick={() =>
                    patch((draft) => {
                      draft.refmods.push({ ref: refmodOptions[0].value, strength: 1, copies: 1 });
                    })
                  }
                >
                  添加
                </Button>
              </span>
            </Tooltip>
          </header>
          <div className="wb-card-body">
            {spec.refmods.length === 0 ? (
              <p className="muted small">
                未挂载 RefMod。
                {refmodOptions.length === 0
                  ? " 还没有可用的 .safetensors；先到「工具 → RefMod 构建」生成一个。"
                  : ` refmods/ 里已有 ${refmodOptions.length} 个；挂载后按 --refmod <路径>:<strength>:<copies> 提交。`}
              </p>
            ) : (
              <div className="lora-list">
                {spec.refmods.map((item, index) => (
                  <div key={index} className="lora-row" data-field={`refmods.${index}.ref`}>
                    <Select
                      className="mono"
                      value={item.ref}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.refmods[index].ref = event.target.value;
                        })
                      }
                      aria-label={`RefMod ${index + 1} 路径`}
                    >
                      <option value="">（未选择）</option>
                      {withCurrent(refmodOptions, item.ref).map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </Select>
                    <Input
                      className="input-sm"
                      type="number"
                      min={0}
                      max={1}
                      step={0.05}
                      value={item.strength ?? 1}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.refmods[index].strength = Math.min(1, Math.max(0, num(event.target.value, 1)));
                        })
                      }
                      aria-label={`RefMod ${index + 1} 强度`}
                      title="strength 0–1"
                    />
                    <Input
                      className="input-sm"
                      type="number"
                      min={1}
                      max={10}
                      step={1}
                      value={item.copies ?? 1}
                      onChange={(event) =>
                        patch((draft) => {
                          draft.refmods[index].copies = Math.min(
                            10,
                            Math.max(1, Math.round(num(event.target.value, 1))),
                          );
                        })
                      }
                      aria-label={`RefMod ${index + 1} 副本数`}
                      title="copies 1–10"
                    />
                    <IconButton
                      label="移除 RefMod"
                      tone="danger"
                      onClick={() => patch((draft) => void draft.refmods.splice(index, 1))}
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </div>
                ))}
                <p className="muted small">
                  strength 0–1 控制参考强度，copies 1–10 控制重复次数；多个 RefMod 会按顺序叠加。
                </p>
              </div>
            )}
          </div>
        </section>
      )}

      <section className="wb-card">
        <header className="wb-card-head">
          <SlidersHorizontal size={15} />
          <h3>采样</h3>
          <span className="spacer" />
          <Tooltip content={recommended ? "回到该模式的推荐采样参数" : "暂无推荐值"}>
            <span>
              <Button variant="ghost" size="sm" icon={<RotateCcw size={13} />} onClick={onRestoreRecommended} disabled={!recommended}>
                恢复推荐
              </Button>
            </span>
          </Tooltip>
        </header>
        <div className="wb-card-body">
          <div className="form-grid-2">
            <label className="field" data-field="sampling.sampler">
              <span className="field-label">sampler</span>
              <Select value={spec.sampling.sampler} onChange={(event) => setSampling("sampler", event.target.value)}>
                {samplerOptions.includes(spec.sampling.sampler) ? null : <option value={spec.sampling.sampler}>{spec.sampling.sampler}</option>}
                {samplerOptions.map((sampler) => (
                  <option key={sampler} value={sampler}>
                    {sampler}
                  </option>
                ))}
              </Select>
            </label>
            <label className="field" data-field="sampling.shift">
              <span className="field-label">shift（V/A）</span>
              <Input value={spec.sampling.shift} onChange={(event) => setSampling("shift", event.target.value)} placeholder="12/3" spellCheck={false} />
            </label>
            <label className="field" data-field="sampling.steps">
              <span className="field-label">steps</span>
              <Input
                type="number"
                min={1}
                value={spec.sampling.steps}
                onChange={(event) => setSampling("steps", num(event.target.value, 1))}
              />
            </label>
            <label className="field" data-field="sampling.cfg">
              <span className="field-label">cfg</span>
              <Input
                type="number"
                step="0.1"
                min={0}
                value={spec.sampling.cfg}
                onChange={(event) => setSampling("cfg", num(event.target.value, 1))}
              />
            </label>
          </div>
          <label className="field" data-field="sampling.knots">
            <span className="field-label">knots</span>
            <Input value={spec.sampling.knots} onChange={(event) => setSampling("knots", event.target.value)} placeholder="（可空）" spellCheck={false} />
          </label>
          {supportsSpectral && (
            <label className="field" data-field="sampling.spectral">
              <span className="field-label">Spectral Tracing（立即生效）</span>
              <Select
                value={spectralValue}
                onChange={(event) => setSampling("spectral", event.target.value === "off" ? "" : event.target.value)}
              >
                <option value="off">off · 关闭</option>
                <option value="on">on · 粗到细扩散，DiT 省约 1.4–1.6 倍</option>
                {supportsSpectralSpeed && (
                  <option value="speed">speed · 更激进，粗阶段同步缩小参考图</option>
                )}
              </Select>
              <span className="field-hint">
                对应 --spectral，tela 0.5.23 起支持（speed 需 0.5.24+）。请求级参数，改了不用重启。早期步只算低频、后期补高频，显存不变；步数太少（≤4）时高频来不及补，脸部可能偏糊。与 --extend / SelfLift / 局部重绘 / 窗口模式互斥。
              </span>
            </label>
          )}
        </div>
      </section>

      <section className="wb-card">
        <header className="wb-card-head">
          <Gauge size={15} />
          <h3>输出</h3>
        </header>
        <div className="wb-card-body">
          <div className="form-grid-2">
            {/* Resolution: aspect ratio + megapixel budget, ComfyUI style. */}
            <label className="field" data-field="output.aspect">
              <span className="field-label">宽高比</span>
              <Select
                value={aspect ?? ""}
                onChange={(event) => applyGeometry(event.target.value, megapixels ?? 0.92)}
                aria-label="宽高比"
              >
                {!aspect && <option value="">（自定义 size）</option>}
                {ASPECTS.map((item) => (
                  <option key={item} value={item}>
                    {item} · {aspectLabel(item)}
                  </option>
                ))}
              </Select>
              <span className="field-hint">换比例会按当前百万像素重算宽高。</span>
            </label>
            <label className="field" data-field="output.megapixels">
              <span className="field-label">像素预算</span>
              <Select
                value={megapixels !== null ? String(megapixels) : ""}
                onChange={(event) => applyGeometry(aspect ?? "16:9", Number(event.target.value))}
                aria-label="像素预算"
              >
                {megapixels === null && <option value="">（自定义 size）</option>}
                {mpOptions.map((value) => (
                  <option key={value} value={String(value)}>
                    {value} MP
                  </option>
                ))}
              </Select>
              <span className="field-hint">
                {actualSize ? `实际 ${actualSize.width}×${actualSize.height} · ${((actualSize.width * actualSize.height) / (1024 * 1024)).toFixed(2)} MP` : "选择比例后计算"}
              </span>
            </label>
          </div>

          <div className="form-grid-2">
            <label className="field" data-field="output.frames">
              <span className="field-label">时长</span>
              {freeDuration ? (
                <div className="row gap-1">
                  <Input
                    type="number"
                    className="input-sm mono"
                    min={durationBounds.min}
                    max={durationBounds.max}
                    step={1}
                    value={shownDuration}
                    placeholder="30"
                    onChange={(event) => setDurationDraft(event.target.value)}
                    onBlur={commitDurationDraft}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") event.currentTarget.blur();
                    }}
                    aria-label="时长（秒）"
                    disabled={isImageMode}
                  />
                  <span className="muted small">秒</span>
                </div>
              ) : (
                <Select
                  value={String(duration)}
                  onChange={(event) => setDuration(num(event.target.value, 3))}
                  aria-label="时长（秒）"
                  disabled={isImageMode}
                >
                  {durationOptions.map((seconds) => (
                    <option key={seconds} value={String(seconds)}>
                      {seconds} 秒 · {framesForDuration(seconds, durationBounds.max)} 帧
                    </option>
                  ))}
                </Select>
              )}
              <span className={clsx("field-hint", !framesValid && "warn-text")}>
                {isImageMode
                  ? "图片模式固定 1 帧"
                  : freeDuration
                    ? `${formatFrames(frames)} · 可输入 ${durationBounds.min}–${durationBounds.max} 秒`
                    : formatFrames(frames)}
              </span>
            </label>
            <div className="field" data-field="output.dimensions">
              <span className="field-label">宽 × 高</span>
              <div className="row gap-1">
                <Input
                  className="input-sm mono"
                  value={width ?? ""}
                  placeholder="—"
                  readOnly
                  aria-label="宽度（只读）"
                  tabIndex={-1}
                />
                <Input
                  className="input-sm mono"
                  value={height ?? ""}
                  placeholder="—"
                  readOnly
                  aria-label="高度（只读）"
                  tabIndex={-1}
                />
              </div>
              <span className="field-hint">
                {width && height ? `由宽高比与像素预算算出，均为 32 的倍数` : "尚未确定尺寸"}
              </span>
            </div>
          </div>

          <div className="form-grid-2">
            <label className="field" data-field="output.seed">
              <span className="field-label">seed</span>
              <div className="row gap-1">
                <Input
                  type="number"
                  value={spec.output.seed}
                  onChange={(event) => setOutput("seed", num(event.target.value, -1))}
                />
                <Tooltip content="随机 seed">
                  <IconButton
                    label="随机 seed"
                    onClick={() => setOutput("seed", Math.floor(Math.random() * 2_147_483_647))}
                  >
                    <Dices size={14} />
                  </IconButton>
                </Tooltip>
              </div>
              <span className="field-hint">-1 随机；0 仅对静图有意义。</span>
            </label>
            <label className="field" data-field="output.crf">
              <span className="field-label">crf / pix-fmt</span>
              <div className="row gap-1">
                <Input
                  type="number"
                  min={0}
                  max={51}
                  value={spec.output.crf}
                  onChange={(event) => setOutput("crf", num(event.target.value, 16))}
                />
                <Select value={spec.output.pixFmt} onChange={(event) => setOutput("pixFmt", event.target.value)}>
                  {PIX_FMTS.map((fmt) => (
                    <option key={fmt} value={fmt}>
                      {fmt}
                    </option>
                  ))}
                </Select>
              </div>
            </label>
            <label className="field" data-field="output.metadata">
              <span className="field-label">渲染元数据</span>
              <Select
                value={spec.output.metadata ?? "embed"}
                onChange={(event) => setOutput("metadata", event.target.value)}
              >
                <option value="embed">写入（支持 1:1 复现）</option>
                <option value="none">不写入（干净输出）</option>
              </Select>
              <span className="field-hint">写入后可在作品库「载入内嵌参数」或「1:1 回放」。</span>
            </label>
          </div>

          <div className="field" data-field="output.dir">
            <span className="field-label">输出目录</span>
            <PathPicker value={spec.output.dir} onChange={(value) => setOutput("dir", value)} hint="留空使用设置里的默认输出目录" />
          </div>
          <label className="field" data-field="output.name">
            <span className="field-label">文件名</span>
            <Input value={spec.output.name} onChange={(event) => setOutput("name", event.target.value)} placeholder="留空自动命名" spellCheck={false} />
          </label>
        </div>
      </section>

      {spec.latentUpscale?.enabled && (!supportsLatent || !latentModeOk) && (
        <section className="wb-card">
          <div className="wb-card-body">
            <div className="asset-empty">
              <TriangleAlert size={16} />
              <span>
                {!supportsLatent
                  ? "当前引擎不支持 --latent-upscaler（需 0.5.20+）。已保留的两段式设置会阻断入队。"
                  : `${spec.mode} 模式不支持两段式潜空间放大。已保留的设置会阻断入队。`}
              </span>
              <Button
                variant="ghost"
                size="sm"
                icon={<Trash2 size={13} />}
                onClick={() =>
                  patch((draft) => {
                    draft.latentUpscale = {
                      ...(draft.latentUpscale ?? EMPTY_LATENT),
                      enabled: false,
                      stage1Steps: 0,
                    };
                  })
                }
              >
                关闭 SelfLift
              </Button>
            </div>
          </div>
        </section>
      )}

      {supportsLatent && latentModeOk && (
        <section className="wb-card">
          <header className="wb-card-head">
            <Layers size={15} />
            <h3>SelfLift 潜空间放大</h3>
            <span className="muted small">两段式 · 省时间不省显存</span>
          </header>
          <div className="wb-card-body">
            <div data-field="latentUpscale.enabled">
              <Switch
                checked={latent.enabled}
                onCheckedChange={toggleLatent}
                label="启用 --latent-upscaler"
                description="首段在 output 尺寸采样，提升 latent 后到目标尺寸收尾。"
              />
            </div>
            {latent.enabled && (
              <>
                <label className="field" data-field="latentUpscale.model">
                  <span className="field-label">潜空间放大模型</span>
                  <Select value={latent.model} onChange={(event) => setLatent("model", event.target.value)}>
                    <option value="">
                      {latentOptions.length === 0
                        ? "（未找到 latent_upscale_models 里的模型）"
                        : "（选择 latent_upscale_models 里的模型）"}
                    </option>
                    {latentOptions.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                    {latent.model && !latentOptions.some((item) => item.value === latent.model) && (
                      <option value={latent.model}>{latent.model}（当前）</option>
                    )}
                  </Select>
                </label>
                <span className="field-hint">
                  放在 &lt;模型根&gt;/latent_upscale_models/；
                  <button
                    type="button"
                    className="link-btn"
                    onClick={() => void api.openExternal(LATENT_WEIGHTS_URL)}
                  >
                    下载 BF16 权重（691 MB）
                  </button>
                </span>
                <div className="form-grid-2">
                  <label className="field" data-field="latentUpscale.stage1Steps">
                    <span className="field-label">首段步数（S1）</span>
                    <Input
                      type="number"
                      min={1}
                      max={Math.max(1, spec.sampling.steps - 1)}
                      value={latent.stage1Steps}
                      onChange={(event) => setLatent("stage1Steps", num(event.target.value, 0))}
                    />
                    <span className="field-hint">第二段 = 总步数 − S1 = {latentStage2} 步。</span>
                  </label>
                  <label className="field" data-field="latentUpscale.scale">
                    <span className="field-label">目标倍率</span>
                    <Select value={String(latent.scale)} onChange={(event) => setLatent("scale", Number(event.target.value))}>
                      {LATENT_SCALES.includes(latent.scale as (typeof LATENT_SCALES)[number]) ? null : (
                        <option value={String(latent.scale)}>{latent.scale}×（当前）</option>
                      )}
                      {LATENT_SCALES.map((scale) => (
                        <option key={scale} value={String(scale)}>
                          {scale}×
                        </option>
                      ))}
                    </Select>
                  </label>
                </div>
                <div className="form-grid-2">
                  <label className="field" data-field="latentUpscale.targetWidth">
                    <span className="field-label">目标宽（可空）</span>
                    <Input
                      type="number"
                      min={32}
                      step={32}
                      value={latent.targetWidth || ""}
                      placeholder="自动"
                      onChange={(event) => setLatent("targetWidth", num(event.target.value, 0))}
                    />
                  </label>
                  <label className="field" data-field="latentUpscale.targetHeight">
                    <span className="field-label">目标高（可空）</span>
                    <Input
                      type="number"
                      min={32}
                      step={32}
                      value={latent.targetHeight || ""}
                      placeholder="自动"
                      onChange={(event) => setLatent("targetHeight", num(event.target.value, 0))}
                    />
                  </label>
                </div>
                <span className="field-hint">
                  首段 {width ?? "—"}×{height ?? "—"} → 成片{" "}
                  {latentTarget ? `${latentTarget.width}×${latentTarget.height}` : "—"}；总步数{" "}
                  {spec.sampling.steps}（S1 必须小于总步数）。
                </span>
                {(latent.stage1Steps <= 0 || latentStage2 <= 0) && (
                  <span className="field-hint">
                    {latent.stage1Steps <= 0
                      ? "首段步数必须至少为 1，入队会被规则 33 阻断。"
                      : "当前 S1 不小于总步数，入队会被规则 33 阻断。"}
                  </span>
                )}
                {latent.splitSigma !== null && (
                  <span className="field-hint">
                    已恢复 split={latent.splitSigma}（覆盖引擎默认的分段 sigma）；
                    <button type="button" className="link-btn" onClick={() => setLatent("splitSigma", null)}>
                      清除
                    </button>
                  </span>
                )}
              </>
            )}
          </div>
        </section>
      )}

      <section className="wb-card">
        <header className="wb-card-head">
          <Cpu size={15} />
          <h3>精度</h3>
          <span className="muted small">按需分部件量化</span>
        </header>
        <div className="wb-card-body">
          <div className="quant-grid">
            {QUANT_PARTS.map((part) => {
              const current = spec.quant[part] ?? "";
              const options = QUANT_OPTIONS[part].filter((value) => value !== "w4a16" || supportsW4a16);
              // Keep a value from an old draft (or an older engine) visible
              // instead of rendering a blank select while still submitting it.
              const values = current && !options.includes(current) ? [...options, current] : options;
              return (
                <label key={part} className="field" data-field={`quant.${part}`}>
                  <span className="field-label mono">{part}</span>
                  <Select value={current} onChange={(event) => setQuant(part, event.target.value)}>
                    {values.map((value) => (
                      <option key={value || "default"} value={value}>
                        {value
                          ? options.includes(value)
                            ? value
                            : `${value}（当前）`
                          : "默认"}
                      </option>
                    ))}
                  </Select>
                </label>
              );
            })}
          </div>
        </div>
      </section>

      <section className="wb-card">
        <header className="wb-card-head">
          <Zap size={15} />
          <h3>加速与显存</h3>
          <span className="spacer" />
          <button type="button" className="wb-collapse" onClick={() => setShowAccel((value) => !value)} aria-expanded={showAccel}>
            {showAccel ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            {showAccel ? "收起" : "展开"}
          </button>
        </header>
        {showAccel && (
          <div className="wb-card-body">
            <div className="form-grid-2">
              <label className="field" data-field="memory.vramBudget">
                <span className="field-label">vram-budget</span>
                <Select value={String(spec.memory.vramBudget ?? "auto")} onChange={(event) => setMemory("vramBudget", event.target.value)}>
                  {VRAM_BUDGETS.map((budget) => (
                    <option key={budget} value={budget}>
                      {budget}
                    </option>
                  ))}
                </Select>
              </label>
              <label className="field" data-field="audio.mode">
                <span className="field-label">audio</span>
                <Select
                  value={spec.audio.mode}
                  onChange={(event) =>
                    patch((draft) => {
                      draft.audio.mode = event.target.value as Spec["audio"]["mode"];
                    })
                  }
                >
                  {AUDIO_MODES.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              </label>
              {spec.audio.mode === "file" && (
                <label className="field" data-field="audio.path">
                  <span className="field-label">外部音频</span>
                  <PathPicker
                    kind="file"
                    value={spec.audio.path}
                    onChange={(value) =>
                      patch((draft) => {
                        draft.audio.path = value;
                      })
                    }
                    filters={[{ label: "音频", pattern: "*.wav;*.mp3;*.flac;*.m4a" }]}
                  />
                </label>
              )}
            </div>
            <div className="form-grid-2">
              {[
                ["windowFrames", "window-frames"],
                ["windowOverlap", "window-overlap"],
                ["windowBlend", "window-blend"],
                ["windowRope", "window-rope"],
              ].map(([key, label]) => (
                <label key={key} className="field" data-field={`memory.${key}`}>
                  <span className="field-label mono">{label}</span>
                  <Input
                    value={String(spec.memory[key] ?? "")}
                    onChange={(event) => setMemory(key, event.target.value || undefined)}
                    placeholder="（可空）"
                    spellCheck={false}
                  />
                </label>
              ))}
            </div>
            <div className="form-grid-2">
              {[
                ["refTokens", "ref-tokens"],
                ["qkvChunk", "qkv-chunk"],
                ["refVlmDrop", "ref-vlm-drop"],
                ["refMask", "ref-mask"],
              ].map(([key, label]) => (
                <label key={key} className="field" data-field={`accel.${key}`}>
                  <span className="field-label mono">{label}</span>
                  <Input
                    value={String(spec.accel[key] ?? "")}
                    onChange={(event) => setAccel(key, event.target.value || undefined)}
                    placeholder="（可空）"
                    spellCheck={false}
                  />
                </label>
              ))}
            </div>
            <Switch
              checked={spec.accel.cudaGraph === true}
              onCheckedChange={(value) => setAccel("cudaGraph", value ? true : undefined)}
              label="CUDA Graph"
              description="固定形状时更快，改尺寸或帧数后首次会重建。"
            />
            <Switch
              checked={spec.accel.refCache === true}
              onCheckedChange={(value) => setAccel("refCache", value ? true : undefined)}
              label="参考缓存（ref-cache）"
              description="多任务复用同一参考编码结果。"
            />
          </div>
        )}
      </section>

      <section className="wb-card">
        <header className="wb-card-head">
          <span className="wb-collapse-title">专家模式</span>
          <span className="spacer" />
          <button type="button" className="wb-collapse" onClick={() => setShowExpert((value) => !value)} aria-expanded={showExpert}>
            {showExpert ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            {showExpert ? "收起" : "展开"}
          </button>
        </header>
        {showExpert && (
          <div className="wb-card-body">
            {supportsExtend && (
              <div className="field" data-field="extend">
                <span className="field-label">续写（--extend）</span>
                {(spec.extend ?? []).map((item, index) => (
                  <div className="row gap-2 wrap" key={`extend-${index}`}>
                    <Input
                      value={item.path}
                      placeholder="源视频 / 音频路径"
                      onChange={(event) =>
                        patch((draft) => {
                          draft.extend = [...(draft.extend ?? [])];
                          draft.extend[index] = { ...draft.extend[index], path: event.target.value };
                        })
                      }
                      spellCheck={false}
                    />
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => void chooseExtend(index)}
                    >
                      选择
                    </Button>
                    <Input
                      type="number"
                      min={1}
                      placeholder="帧数（可空）"
                      value={item.frames ?? ""}
                      onChange={(event) => {
                        const raw = event.target.value.trim();
                        patch((draft) => {
                          draft.extend = [...(draft.extend ?? [])];
                          draft.extend[index] = { ...draft.extend[index] };
                          if (!raw) delete draft.extend[index].frames;
                          else draft.extend[index].frames = Number(raw);
                        });
                      }}
                    />
                    <Input
                      type="number"
                      min={-1}
                      placeholder="at（0）"
                      value={item.at ?? ""}
                      onChange={(event) => {
                        const raw = event.target.value.trim();
                        patch((draft) => {
                          draft.extend = [...(draft.extend ?? [])];
                          draft.extend[index] = { ...draft.extend[index] };
                          if (!raw) delete draft.extend[index].at;
                          else draft.extend[index].at = Number(raw);
                        });
                      }}
                    />
                    <label className="row gap-1 small" title="不复制源片段音轨">
                      <input
                        type="checkbox"
                        checked={Boolean(item.noAudio)}
                        onChange={(event) =>
                          patch((draft) => {
                            draft.extend = [...(draft.extend ?? [])];
                            draft.extend[index] = {
                              ...draft.extend[index],
                              noAudio: event.target.checked || undefined,
                            };
                          })
                        }
                      />
                      no-audio
                    </label>
                    <label className="row gap-1 small" title="允许任意帧数，跳过锁定边界">
                      <input
                        type="checkbox"
                        checked={Boolean(item.soft)}
                        onChange={(event) =>
                          patch((draft) => {
                            draft.extend = [...(draft.extend ?? [])];
                            draft.extend[index] = {
                              ...draft.extend[index],
                              soft: event.target.checked || undefined,
                            };
                          })
                        }
                      />
                      soft
                    </label>
                    <IconButton
                      label="移除续写源"
                      onClick={() =>
                        patch((draft) => {
                          draft.extend = (draft.extend ?? []).filter((_item, at) => at !== index);
                        })
                      }
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </div>
                ))}
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Plus size={12} />}
                  onClick={() => void addExtend()}
                >
                  添加续写源
                </Button>
                <Switch
                  checked={spec.extendFollowSource === true}
                  onCheckedChange={(value) =>
                    patch((draft) => {
                      draft.extendFollowSource = value;
                    })
                  }
                  label="跟随源片段尺寸"
                  description="勾选后不写 --width / --height / --size，让引擎继承源片段。"
                />
              </div>
            )}
            {supportsGuidance && (
              <label className="field" data-field="sampling.guidance">
                <span className="field-label">guidance</span>
                <Input
                  value={spec.sampling.guidance ?? ""}
                  onChange={(event) => setSampling("guidance", event.target.value)}
                  placeholder="off / linear / zero-star,tcfg,norm=1.0"
                  spellCheck={false}
                />
                <span className="field-hint">非 off / linear 时要求 cfg &gt; 1.0。</span>
              </label>
            )}
            {supportsSlg && (
              <label className="field" data-field="sampling.slg">
                <span className="field-label">slg</span>
                <Input
                  value={spec.sampling.slg ?? ""}
                  onChange={(event) => setSampling("slg", event.target.value)}
                  placeholder="off / 7..9:scale=3.0"
                  spellCheck={false}
                />
                <span className="field-hint">块索引 0..49，可带 scale / range / rescale。</span>
              </label>
            )}
            {supportsDials && (
              <div className="field" data-field="dials">
                <span className="field-label">dials（steering vectors）</span>
                <datalist id="dial-options">
                  {dialOptions.map((dial) => (
                    <option key={dial.path} value={dial.name} />
                  ))}
                </datalist>
                {(spec.dials ?? []).map((dial, index) => (
                  <div className="row gap-2" key={`dial-${index}`}>
                    <Input
                      value={dial.ref}
                      list="dial-options"
                      placeholder="name / path"
                      onChange={(event) =>
                        patch((draft) => {
                          draft.dials = [...(draft.dials ?? [])];
                          draft.dials[index] = { ...draft.dials[index], ref: event.target.value };
                        })
                      }
                      spellCheck={false}
                    />
                    <Input
                      type="number"
                      step="0.1"
                      min={0}
                      max={10}
                      value={dial.strength ?? ""}
                      placeholder="1.0"
                      onChange={(event) => {
                        const raw = event.target.value.trim();
                        patch((draft) => {
                          draft.dials = [...(draft.dials ?? [])];
                          draft.dials[index] = { ...draft.dials[index] };
                          if (!raw || !Number.isFinite(Number(raw))) delete draft.dials[index].strength;
                          else draft.dials[index].strength = Number(raw);
                        });
                      }}
                    />
                    <label className="row gap-1 small" title="正交化其他 dial">
                      <input
                        type="checkbox"
                        checked={Boolean(dial.hold)}
                        onChange={(event) =>
                          patch((draft) => {
                            draft.dials = [...(draft.dials ?? [])];
                            draft.dials[index] = { ...draft.dials[index], hold: event.target.checked || undefined };
                          })
                        }
                      />
                      hold
                    </label>
                    <IconButton
                      label="移除 dial"
                      onClick={() =>
                        patch((draft) => {
                          draft.dials = (draft.dials ?? []).filter((_item, at) => at !== index);
                        })
                      }
                    >
                      <Trash2 size={13} />
                    </IconButton>
                  </div>
                ))}
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Plus size={12} />}
                  onClick={() =>
                    patch((draft) => {
                      draft.dials = [...(draft.dials ?? []), { ref: "" }];
                    })
                  }
                >
                  添加 dial
                </Button>
              </div>
            )}
            <label className="field" data-field="advanced.extraArgs">
              <span className="field-label">附加参数（每行一个）</span>
              <textarea
                className="input textarea mono"
                value={spec.advanced.extraArgs.join("\n")}
                onChange={(event) =>
                  patch((draft) => {
                    draft.advanced.extraArgs = event.target.value
                      .split(/\r?\n/)
                      .map((line) => line.trim())
                      .filter(Boolean);
                  })
                }
                placeholder="--spark on"
                spellCheck={false}
                rows={4}
              />
              <span className="field-hint">原样追加到 argv 末尾；未知 flag 会被校验规则 27 拦下。</span>
            </label>
          </div>
        )}
      </section>
    </div>
  );
}

export function modelName(entry: ModelEntry): string {
  return entry.relPath || entry.name;
}
