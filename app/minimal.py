"""Fixed-parameter "minimal render" profile.

The page deliberately exposes only material, prompt, aspect/resolution and clip
length. Everything else is pinned here so the workbench's full Spec surface
cannot drift from what the page claims to run.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import ENGINE_FIXED_ASSETS, ROLE_DIRS
from .spec import default_spec, frames_for_duration, prepare_spec

# The page/route is called 极简生成. Keep the ids identical to ``MODE_IDS`` so
# the normalizer and command builder need no special cases.
MINIMAL_MODES: tuple[dict[str, Any], ...] = (
    {
        "id": "t2v",
        "label": "文生视频",
        "description": "只写提示词，直接生成带语音的视频。",
        "inputs": [],
    },
    {
        "id": "i2v",
        "label": "首帧生视频",
        "description": "用一张首帧图驱动生成。",
        "inputs": ["frames"],
        "frames": ["firstFrame"],
    },
    {
        "id": "fl2va-keyframes",
        "label": "首尾帧生视频",
        "description": "首帧与尾帧约束生成过程。",
        "inputs": ["frames"],
        "frames": ["firstFrame", "lastFrame"],
    },
    {
        "id": "ref2va-multi",
        "label": "全能参考",
        "description": "人物、道具、场景多图参考合成。",
        "inputs": ["refs"],
    },
)
MINIMAL_MODE_IDS = tuple(item["id"] for item in MINIMAL_MODES)
DEFAULT_MODE = "ref2va-multi"

CHECKPOINT_MATCH = "Singularity"
CHECKPOINT_EXPECTED = "Minimax-h3_Singularity_ref2va_v3_int8.safetensors"
LORA_REF2VA_NAME = "pika_h3_flex_turbo_8step_hd_ref2va.safetensors"
LORA_FL2VA_NAME = "pika_h3_flex_turbo_8step_hd_fl2va.safetensors"
LORA_MODE = "branch"
LORA_STRENGTH = 1.0
LATENT_NAME = "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors"
AUDIO_VAE_NAME = "minimax_h3_audio_vae_fp32.safetensors"

SAMPLER = "euler"
STEPS = 8
STAGE1_STEPS = 5
LATENT_SCALE = 2.0
QUANT_DIT = "int8"
# ``:max`` is the requested default. If the engine rejects it, change only this
# constant (the candidate fallback is ``match``).
REF_SIZE_EXPR = "max"

DEFAULT_ASPECT = "16:9"
DEFAULT_MEGAPIXELS = 0.5
MIN_MEGAPIXELS = 0.2
MAX_MEGAPIXELS = 1.0
MEGAPIXEL_STEP = 0.1
DEFAULT_DURATION_S = 5

_FIXED_ASSET_LABELS = {
    "text_encoder": "文本编码器",
    "vae": "视频 VAE",
}


def _entry_value(entry: dict[str, Any] | None) -> str:
    """Engine-facing model value for a catalog entry.

    The engine resolves bare names only from the primary root's top-level role
    directory; everything else has to be an absolute path.
    """
    if not entry:
        return ""
    name = str(entry.get("name") or "")
    # The V100 branch engine searches TELA_MODELS and COMFYUI_MODELS for
    # top-level role files, so any engineResolvable entry can keep its bare
    # name. Non-resolvable (nested) entries use the absolute path.
    if entry.get("engineResolvable") or entry.get("isPrimary"):
        return name if entry.get("engineResolvable") else str(entry.get("path") or name)
    return str(entry.get("path") or name)


def _find_exact(entries: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    lowered = name.casefold()
    for entry in entries:
        if str(entry.get("name") or "").casefold() == lowered:
            return entry
    return None


def _find_containing(entries: list[dict[str, Any]], needle: str) -> dict[str, Any] | None:
    lowered = needle.casefold()
    for entry in entries:
        if lowered in str(entry.get("name") or "").casefold():
            return entry
    return None


def _default_value(defaults: dict[str, Any] | None, key: str) -> str:
    return str((defaults or {}).get(key) or "").strip()


def _lookup_entry(entries: list[dict[str, Any]], value: str) -> dict[str, Any] | None:
    """Find a catalog entry by name, path, relPath, engine value or resolved path."""
    text = str(value or "").strip()
    if not text:
        return None
    low = text.casefold()
    for entry in entries:
        if any(
            str(entry.get(key) or "").casefold() == low
            for key in ("name", "path", "relPath")
        ) or _entry_value(entry).casefold() == low:
            return entry
    try:
        target = Path(text).expanduser().resolve()
    except OSError:
        target = None
    if target is not None:
        for entry in entries:
            path = str(entry.get("path") or "")
            if not path:
                continue
            try:
                if Path(path).expanduser().resolve() == target:
                    return entry
            except OSError:
                continue
    return None


def _entry_quant(entry: dict[str, Any] | None, *, v100: bool = False) -> str:
    quant = str((entry or {}).get("quant") or "")
    precision = str((entry or {}).get("precision") or "")
    if quant in {"int8", "w4a8", "nvfp4"}:
        mapped = quant
    elif precision in {"int4", "w4a8"}:
        mapped = "w4a8"
    elif precision in {"nvfp4", "nvfp4a8"}:
        mapped = "nvfp4"
    else:
        mapped = QUANT_DIT
    # V100 sm70 has no native INT8 GEMM (the kernel loads INT8 checkpoints as
    # bf16 via dequantization); V100 presets use dit=bf16.
    if v100 and mapped == "int8":
        return "bf16"
    return mapped


def _checkpoint_choice(
    diffusion: list[dict[str, Any]], requested: str = "", default_value: str = ""
) -> tuple[dict[str, Any] | None, str]:
    """Resolve the checkpoint from explicit selection, Assets default, then fallback."""
    if requested:
        found = _lookup_entry(diffusion, requested)
        if found is not None:
            return found, _entry_value(found)
        # Unknown explicit value: keep the upstream fallback (Singularity/first).
        found = _select_checkpoint(diffusion)
        return found, _entry_value(found) if found else requested
    if default_value:
        found = _lookup_entry(diffusion, default_value)
        return found, (_entry_value(found) if found else default_value)
    found = _select_checkpoint(diffusion)
    return found, _entry_value(found) if found else CHECKPOINT_EXPECTED


def _select_checkpoint(
    diffusion: list[dict[str, Any]], value: str = ""
) -> dict[str, Any] | None:
    """Resolve a requested checkpoint, then fall back to the default model."""
    if value:
        found = _lookup_entry(diffusion, value)
        if found is not None:
            return found
    return _find_containing(diffusion, CHECKPOINT_MATCH) or (diffusion[0] if diffusion else None)


def _checkpoints(
    catalog: dict[str, Any] | None, selected: dict[str, Any] | None, *, v100: bool = False
) -> list[dict[str, Any]]:
    """List selectable diffusion checkpoints with engine-facing values."""
    roles = (catalog or {}).get("roles") or {}
    entries = list(roles.get("diffusion") or [])
    selected_value = _entry_value(selected)
    options: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("engineLoadable") is False:
            continue
        name = str(entry.get("name") or "")
        options.append(
            {
                "name": name,
                "value": _entry_value(entry),
                "path": str(entry.get("path") or ""),
                "quant": _entry_quant(entry, v100=v100),
                "precision": str(entry.get("precision") or ""),
                "ditLayout": entry.get("ditLayout"),
                "experimental": "singularity" not in name.casefold(),
                "selected": bool(selected_value and _entry_value(entry) == selected_value),
            }
        )
    return options


def _dependency(
    *,
    key: str,
    label: str,
    role: str,
    expected: str,
    entry: dict[str, Any] | None,
    required: bool = True,
    strict_primary: bool = False,
    note: str = "",
    configured_value: str = "",
) -> dict[str, Any]:
    """Describe one model dependency without hiding an unusable file."""
    dirs = ROLE_DIRS.get(role) or ()
    raw = str(configured_value or "")
    state = "ok"
    detail = note
    if entry is None:
        state = "missing"
    elif strict_primary and not entry.get("engineResolvable"):
        state = "unreachable"
        detail = detail or f"文件不在 {dirs[0] + '/' if dirs else role} 顶层，引擎不会递归查找"
    elif role == "diffusion" and entry.get("engineLoadable") is False:
        state = "unsupported"
        detail = detail or "checkpoint 布局不受当前引擎支持"
    elif role == "diffusion" and entry.get("engineLoadable") is None:
        detail = detail or "无法读取 checkpoint 头部，布局未知"

    value = _entry_value(entry) if entry else raw
    return {
        "key": key,
        "label": label,
        "role": role,
        "dir": dirs[0] if dirs else role,
        "expected": expected,
        "required": bool(required),
        "state": state,
        "found": entry is not None,
        "name": str((entry or {}).get("name") or (Path(raw).name if raw else "")),
        "value": value,
        "relPath": str((entry or {}).get("relPath") or raw),
        "path": str((entry or {}).get("path") or raw),
        "sizeBytes": int((entry or {}).get("sizeBytes") or 0),
        "precision": str((entry or {}).get("precision") or ""),
        "quant": str((entry or {}).get("quant") or ""),
        "ditLayout": (entry or {}).get("ditLayout"),
        "note": detail,
    }


def _dependencies(
    catalog: dict[str, Any] | None,
    mode: str = DEFAULT_MODE,
    checkpoint: dict[str, Any] | None = None,
    *,
    defaults: dict[str, Any] | None = None,
    checkpoint_value: str = "",
) -> list[dict[str, Any]]:
    roles = (catalog or {}).get("roles") or {}
    diffusion = list(roles.get("diffusion") or [])
    loras = list(roles.get("lora") or [])
    latent = list(roles.get("latent_upscaler") or [])
    text_encoders = list(roles.get("text_encoder") or [])
    vaes = list(roles.get("vae") or [])

    video_vae_name = (ENGINE_FIXED_ASSETS.get("vae") or ("",))[0]
    text_encoder_name = (ENGINE_FIXED_ASSETS.get("text_encoder") or ("",))[0]
    use_ref2va_lora = mode == "ref2va-multi"
    if checkpoint is None and not checkpoint_value:
        checkpoint, checkpoint_value = _checkpoint_choice(
            diffusion, "", _default_value(defaults, "diffusion")
        )
    elif checkpoint is not None and not checkpoint_value:
        checkpoint_value = _entry_value(checkpoint)

    def resolve(
        entries: list[dict[str, Any]], default_key: str, fallback_name: str
    ) -> tuple[dict[str, Any] | None, str, bool]:
        dv = _default_value(defaults, default_key)
        if dv:
            found = _lookup_entry(entries, dv)
            return found, (_entry_value(found) if found else dv), True
        found = _find_exact(entries, fallback_name) if fallback_name else None
        return found, (_entry_value(found) if found else fallback_name), False

    # A single default LoRA can serve all modes (V100 turbo LoRA does). Without
    # a default keep the upstream mode-specific fixed filenames.
    lora_default = _default_value(defaults, "lora")
    if lora_default:
        l_entry = _lookup_entry(loras, lora_default)
        l_val = _entry_value(l_entry) if l_entry else lora_default
        lora_dep = (l_entry, l_val, True)
        lora_fl_dep = (l_entry, l_val, True)
    else:
        lora_dep = resolve(loras, "__none__", LORA_REF2VA_NAME)
        lora_fl_dep = resolve(loras, "__none__", LORA_FL2VA_NAME)

    latent_dep = resolve(latent, "latent_upscaler", LATENT_NAME)
    te_dep = resolve(text_encoders, "text_encoder", text_encoder_name)
    video_dep = resolve(vaes, "vae", video_vae_name)
    video_dec_dep = resolve(vaes, "videoVaeDecode", video_vae_name)
    audio_dep = resolve(vaes, "audioVae", AUDIO_VAE_NAME)

    return [
        _dependency(
            key="checkpoint",
            label="主模型",
            role="diffusion",
            expected=(
                f"当前选择：{Path(checkpoint_value).name}"
                if checkpoint_value
                else f"名称包含 {CHECKPOINT_MATCH} 的第一个文件"
            ),
            entry=checkpoint,
            configured_value=checkpoint_value,
        ),
        _dependency(
            key="lora",
            label="加速 LoRA（Ref2VA）",
            role="lora",
            expected=lora_dep[1] or LORA_REF2VA_NAME,
            entry=lora_dep[0],
            required=use_ref2va_lora,
            configured_value=lora_dep[1],
            note=(
                "默认 LoRA，跟随参数预设" if lora_default else ("固定使用 branch 模式" if use_ref2va_lora else "当前模式不使用")
            ),
        ),
        _dependency(
            key="loraFl2va",
            label="加速 LoRA（FL2VA）",
            role="lora",
            expected=lora_fl_dep[1] or LORA_FL2VA_NAME,
            entry=lora_fl_dep[0],
            required=not use_ref2va_lora,
            configured_value=lora_fl_dep[1],
            note=(
                "默认 LoRA，跟随参数预设" if lora_default else ("固定使用 branch 模式" if not use_ref2va_lora else "当前模式不使用")
            ),
        ),
        _dependency(
            key="latentUpscaler",
            label="SelfLift 放大模型",
            role="latent_upscaler",
            expected=latent_dep[1] or LATENT_NAME,
            entry=latent_dep[0],
            configured_value=latent_dep[1],
        ),
        _dependency(
            key="textEncoder",
            label=_FIXED_ASSET_LABELS["text_encoder"],
            role="text_encoder",
            expected=te_dep[1] or text_encoder_name,
            entry=te_dep[0],
            strict_primary=not te_dep[2],
            configured_value=te_dep[1],
        ),
        _dependency(
            key="videoVae",
            label="视频 VAE（编码）",
            role="vae",
            expected=video_dep[1] or video_vae_name,
            entry=video_dep[0],
            strict_primary=not video_dep[2],
            configured_value=video_dep[1],
        ),
        _dependency(
            key="videoVaeDecode",
            label="视频 VAE（解码）",
            role="vae",
            expected=video_dec_dep[1] or video_vae_name,
            entry=video_dec_dep[0],
            strict_primary=not video_dec_dep[2],
            configured_value=video_dec_dep[1],
        ),
        _dependency(
            key="audioVae",
            label="音频 VAE",
            role="vae",
            expected=audio_dep[1] or AUDIO_VAE_NAME,
            entry=audio_dep[0],
            strict_primary=not audio_dep[2],
            configured_value=audio_dep[1],
            note="默认生成语音；音频设为「无」时不需要",
        ),
    ]


def _by_key(dependencies: list[dict[str, Any]], key: str) -> dict[str, Any]:
    return next(item for item in dependencies if item["key"] == key)


def _minimal_params(v100: bool, checkpoint: dict[str, Any]) -> dict[str, Any]:
    """Parameters applied to minimal generation.

    Official keeps the upstream 8-step profile. V100 inherits only the
    non-model parameters of the workbench preset (sampling/quant/LoRA strength/
    VRAM); steps stay 8 (5+3 SelfLift) per the V100 minimal requirement.
    """
    if not v100:
        return {
            "sampler": SAMPLER,
            "cfg": 1.0,
            "shift": "",
            "quant": {"dit": _entry_quant(checkpoint, v100=False)},
            "loraStrength": LORA_STRENGTH,
            "loraMode": LORA_MODE,
            "vramBudget": "",
            "spark": False,
        }
    from .v100_profile import parameter_preset

    params = parameter_preset("v100-h3-int8-turbo-4step")
    quant = dict(params.get("quant") or {})
    if not quant.get("dit"):
        quant["dit"] = _entry_quant(checkpoint, v100=True)
    params["quant"] = quant
    return params


def build_minimal_spec(
    mode: str,
    catalog: dict[str, Any] | None,
    dependencies: list[dict[str, Any]] | None = None,
    *,
    v100: bool = False,
    defaults: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Default Spec for the page, with defaults and fixed fields injected."""
    if mode not in MINIMAL_MODE_IDS:
        raise ValueError(f"unsupported minimal mode: {mode}")

    deps = dependencies if dependencies is not None else _dependencies(catalog, mode, defaults=defaults)
    checkpoint = _by_key(deps, "checkpoint")
    lora = _by_key(deps, "lora" if mode == "ref2va-multi" else "loraFl2va")
    latent = _by_key(deps, "latentUpscaler")
    text_encoder = _by_key(deps, "textEncoder")
    video_vae = _by_key(deps, "videoVae")
    video_vae_dec = _by_key(deps, "videoVaeDecode")
    audio_vae = _by_key(deps, "audioVae")
    params = _minimal_params(v100, checkpoint)

    spec = default_spec(mode)
    spec["model"]["checkpoint"] = checkpoint["value"] or CHECKPOINT_EXPECTED
    spec["model"]["preset"] = ""
    spec["model"]["dwdAdapter"] = ""
    spec["model"]["textEncoder"] = text_encoder["value"]
    spec["model"]["videoVae"] = video_vae["value"]
    spec["model"]["videoVaeDecode"] = video_vae_dec["value"]
    spec["model"]["audioVae"] = audio_vae["value"]
    spec["model"]["loras"] = [
        {
            "path": lora["value"] or (LORA_REF2VA_NAME if mode == "ref2va-multi" else LORA_FL2VA_NAME),
            "strength": params.get("loraStrength", LORA_STRENGTH),
            "mode": params.get("loraMode", LORA_MODE),
        }
    ]
    spec["sampling"] = {
        **spec["sampling"],
        "sampler": params.get("sampler", SAMPLER),
        "steps": STEPS,
        "cfg": params.get("cfg", 1.0),
        "guidance": "",
        "slg": "",
        "knots": "",
    }
    if params.get("shift"):
        spec["sampling"]["shift"] = params["shift"]
    spec["latentUpscale"] = {
        "enabled": True,
        "model": latent["value"] or LATENT_NAME,
        "stage1Steps": STAGE1_STEPS,
        "scale": LATENT_SCALE,
        "targetWidth": 0,
        "targetHeight": 0,
        "splitSigma": None,
    }
    spec["quant"] = dict(params.get("quant") or {"dit": _entry_quant(checkpoint, v100=v100)})
    if params.get("vramBudget"):
        spec["memory"] = {**spec.get("memory", {}), "vramBudget": str(params["vramBudget"])}
    spec["accel"] = {**spec.get("accel", {}), "spark": bool(params.get("spark", False))}
    spec["output"].update(
        {
            "aspect": DEFAULT_ASPECT,
            "megapixels": DEFAULT_MEGAPIXELS,
            "durationS": DEFAULT_DURATION_S,
            "frames": frames_for_duration(DEFAULT_DURATION_S),
            "size": "",
        }
    )
    spec["refs"] = []
    spec["firstFrame"] = ""
    spec["lastFrame"] = ""
    spec["prompt"] = {"text": "", "negative": "", "fileMode": True}
    normalized, _issues = prepare_spec(spec)
    return normalized


def build_minimal_profile(
    mode: str,
    catalog: dict[str, Any] | None,
    checkpoint_value: str = "",
    *,
    v100: bool = False,
    defaults: dict[str, Any] | None = None,
) -> dict[str, Any]:
    roles = (catalog or {}).get("roles") or {}
    diffusion = list(roles.get("diffusion") or [])
    selected_checkpoint, checkpoint_value_out = _checkpoint_choice(
        diffusion, checkpoint_value, _default_value(defaults, "diffusion")
    )
    dependencies = _dependencies(
        catalog,
        mode,
        selected_checkpoint,
        defaults=defaults,
        checkpoint_value=checkpoint_value_out,
    )
    spec = build_minimal_spec(mode, catalog, dependencies, v100=v100)
    checkpoints = _checkpoints(catalog, selected_checkpoint, v100=v100)
    selected_value = checkpoint_value_out or _entry_value(selected_checkpoint)
    deps = {item["key"]: item for item in dependencies}
    params = _minimal_params(v100, deps["checkpoint"])
    selected_lora = deps["lora" if mode == "ref2va-multi" else "loraFl2va"]["value"]
    preset = "v100" if v100 else "official"
    preset_label = "V100 · turbo 参数（保持 8 步二采）" if v100 else "官方极简 · 8 步"
    return {
        "profile": {
            "version": 1,
            "defaultMode": DEFAULT_MODE,
            "modes": [dict(item) for item in MINIMAL_MODES],
            "checkpoints": checkpoints,
            "defaultCheckpoint": selected_value,
            "preset": preset,
            "presetLabel": preset_label,
            "fixed": {
                "checkpointMatch": CHECKPOINT_MATCH,
                "checkpointExpected": CHECKPOINT_EXPECTED,
                "lora": selected_lora or (LORA_REF2VA_NAME if mode == "ref2va-multi" else LORA_FL2VA_NAME),
                "loraRef2va": deps["lora"]["value"] or LORA_REF2VA_NAME,
                "loraFl2va": deps["loraFl2va"]["value"] or LORA_FL2VA_NAME,
                "loraMode": params.get("loraMode", LORA_MODE),
                "loraStrength": params.get("loraStrength", LORA_STRENGTH),
                "latentUpscaler": deps["latentUpscaler"]["value"] or LATENT_NAME,
                "sampler": spec["sampling"]["sampler"],
                "steps": STEPS,
                "stage1Steps": STAGE1_STEPS,
                "stage2Steps": STEPS - STAGE1_STEPS,
                "scale": LATENT_SCALE,
                "quantDit": str(spec["quant"].get("dit") or _entry_quant(deps["checkpoint"], v100=v100)),
                "refSizeExpr": REF_SIZE_EXPR,
                "aspect": DEFAULT_ASPECT,
                "megapixels": DEFAULT_MEGAPIXELS,
                "megapixelsMin": MIN_MEGAPIXELS,
                "megapixelsMax": MAX_MEGAPIXELS,
                "megapixelsStep": MEGAPIXEL_STEP,
                "durationS": DEFAULT_DURATION_S,
            },
            "modelsRoot": str((catalog or {}).get("root") or ""),
            "dependencies": dependencies,
        },
        "spec": spec,
    }
