"""V100-specific profiles shared by the workbench and the serve page.

A V100 profile is a visible configuration template, not a background injection.
The workbench expands it into a render Spec; the serve page uses it to fill its
own form. Both keep the same paths and quant/sampling values, but neither starts
a process implicitly.
"""

from __future__ import annotations

from typing import Any

FP8_CHECKPOINT = "minimax_h3_hybrid_fl2va_ref2va_b25-49-fp8_scaled.safetensors"
INT8_CHECKPOINT = "minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors"
TEXT_ENCODER = "qwen3vl_32b_minimax_h3_int4_convrot.safetensors"
# SolVAE contains the exact same encoder tensors as the standard fp16 VAE
# (verified tensor-for-tensor) while its 24-layer decoder is the V100 default.
# Unify both encode and decode on SolVAE; the standard fp16 VAE is optional.
SOL_VAE = "minimax_h3_sol_vae_fp16.safetensors"
VIDEO_VAE = SOL_VAE
VIDEO_VAE_DECODE = SOL_VAE
AUDIO_VAE = "minimax_h3_audio_vae_fp32.safetensors"
TURBO_LORA = "minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors"

# Old builds shipped absolute E:/models paths in presets. Migrate those exact
# defaults to portable bare filenames; engine resolves them against the
# configured TELA_MODELS / COMFYUI_MODELS roots.
_LEGACY_PREFIX = "e:/models/"
_MODEL_ROLES = (
    ("checkpoint", "diffusion", "diffusion_models"),
    ("textEncoder", "text_encoder", "text_encoders"),
    ("videoVae", "vae", "vae"),
    ("videoVaeDecode", "vae", "vae"),
    ("audioVae", "vae", "vae"),
)

PROFILE_IDS = (
    "v100-h3-fp8-turbo-4step",
    "v100-h3-int8-turbo-4step",
    "v100-h3-int8-native-turbo-4step",
)

# The current Spec uses aspect + megapixels, not the legacy ``--size`` token.
# These megapixel values reproduce the V100 matrix dimensions on the 32 grid.
_SIZES = ("0.4mp", "0.5mp", "0.6mp", "0.9mp")
_SIZE_GEOMETRY = {
    "0.4mp": {"aspect": "16:9", "megapixels": 0.4, "width": 864, "height": 480},
    "0.5mp": {"aspect": "16:9", "megapixels": 0.5, "width": 960, "height": 544},
    "0.6mp": {"aspect": "16:9", "megapixels": 0.6, "width": 1056, "height": 608},
    "0.9mp": {"aspect": "16:9", "megapixels": 0.9, "width": 1280, "height": 736},
}
_FRAMES = (124, 240, 360)


def _profile(*, profile_id: str, title: str, checkpoint: str, vae_video_dec: str, dit: str = "bf16") -> dict[str, Any]:
    return {
        "id": profile_id,
        "title": title,
        "checkpoint": checkpoint,
        "loraPath": TURBO_LORA,
        "loraStrength": 0.75,
        "textEncoder": TEXT_ENCODER,
        "videoVae": VIDEO_VAE,
        "videoVaeDecode": VIDEO_VAE_DECODE,
        "audioVae": AUDIO_VAE,
        "quant": {
            "text": "w4a8",
            "dit": dit,
            "attn-dense": "sol",
            "vae-video-dec": vae_video_dec,
        },
        "sampling": {"sampler": "euler", "steps": 4, "cfg": 1.0, "shift": "12/3"},
        # 0.5.25 on V100 defaults dense/sparse attention to Sol; --spark is
        # bypassed with a warning and the real sm70 Spark path is software-
        # emulated INT8 MMA, so keep it off for the V100 presets.
        "spark": False,
        "audio": "none",
        "vramBudget": "16gb",
        "sizes": _SIZES,
        "sizeGeometry": _SIZE_GEOMETRY,
        "frames": _FRAMES,
        "defaultFrame": 73,
        "seed": 666,
    }


PROFILES: dict[str, dict[str, Any]] = {
    "v100-h3-fp8-turbo-4step": _profile(
        profile_id="v100-h3-fp8-turbo-4step",
        title="V100 · FP8 · turbo 4步",
        checkpoint=FP8_CHECKPOINT,
        vae_video_dec="fp16",
    ),
    "v100-h3-int8-turbo-4step": _profile(
        profile_id="v100-h3-int8-turbo-4step",
        title="V100 · INT8 · turbo 4步",
        checkpoint=INT8_CHECKPOINT,
        vae_video_dec="fp16",
    ),
    "v100-h3-int8-native-turbo-4step": _profile(
        profile_id="v100-h3-int8-native-turbo-4step",
        title="V100 · INT8 原生 · turbo 4步",
        checkpoint=INT8_CHECKPOINT,
        vae_video_dec="fp16",
        dit="int8",
    ),
}


def get(profile_id: str | None) -> dict[str, Any] | None:
    """Return a copy of a known profile, or None when profile is disabled."""
    if not profile_id:
        return None
    item = PROFILES.get(str(profile_id))
    return dict(item) if item else None


def profile_id_from_spec(spec: dict[str, Any] | None) -> str:
    return str((spec or {}).get("model", {}).get("profile") or "")


def _migrate_legacy_path(value: Any, filename: str, role_dir: str) -> Any:
    text = str(value or "").strip().replace("\\", "/")
    if text.lower() == f"{_LEGACY_PREFIX}{role_dir}/{filename}".lower():
        return filename
    return value


def apply_to_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Backfill empty V100 components, migrate legacy E:/models paths, sync spark.

    A V100 profile is a template. The frontend writes it into the Spec when the
    user selects it. After selection, user edits (sampler, steps, quant, VRAM,
    LoRA, frames, seed, audio) are authoritative. This function prevents an
    old/partial draft from losing its selected profile's model paths, migrates
    the old hardcoded E:/models preset defaults to bare filenames resolvable
    from any configured model root, and keeps ``accel.spark`` aligned with the
    profile (disabled on V100 / 0.5.25+ where Sol owns the sparse route).
    """
    profile = get(profile_id_from_spec(spec))
    if profile is None:
        return spec
    model = spec.setdefault("model", {})
    if not str(model.get("checkpoint") or "").strip():
        model["checkpoint"] = profile["checkpoint"]
    if not model.get("loras"):
        model["loras"] = [
            {"path": profile["loraPath"], "strength": profile["loraStrength"], "mode": "fold"}
        ]
    for key in ("textEncoder", "videoVae", "videoVaeDecode", "audioVae"):
        if not str(model.get(key) or "").strip():
            model[key] = profile[key]
    for key, _role, role_dir in _MODEL_ROLES:
        if model.get(key):
            model[key] = _migrate_legacy_path(model.get(key), profile[key], role_dir)
    for lora in model.get("loras") or []:
        if isinstance(lora, dict) and lora.get("path"):
            lora["path"] = _migrate_legacy_path(lora.get("path"), profile["loraPath"], "loras")
    accel = spec.setdefault("accel", {})
    accel["spark"] = bool(profile.get("spark"))
    return spec


def append_args(spec: dict[str, Any], argv: list[str]) -> list[str]:
    """Append explicit component paths to a render argv whenever present.

    The component fields exist on every Spec (V100 profile, minimal generation
    using modelDefaults, etc.). Passing them explicitly lets the engine load
    non-fixed filenames (int4 text encoder, SolVAE, explicit VAE decode) without
    relying on hardcoded catalog names. Empty fields stay omitted.
    """
    model = spec.get("model") or {}
    for flag, key in (
        ("--text-encoder", "textEncoder"),
        ("--video-vae", "videoVae"),
        ("--video-vae-decode", "videoVaeDecode"),
        ("--audio-vae", "audioVae"),
    ):
        value = str(model.get(key) or "").strip()
        if value:
            argv.extend([flag, value])
    return argv


def parameter_preset(profile_id: str | None = None) -> dict[str, Any]:
    """Return the parameter-only part of a V100 profile.

    Minimal generation uses this so defaults come from Assets while sampling,
    quant and LoRA strength still follow the workbench V100 preset. Model paths
    are deliberately excluded; ``steps`` is also excluded because minimal keeps
    its original 8-step (5+3) SelfLift schedule.
    """
    profile = get(profile_id) or PROFILES.get("v100-h3-int8-turbo-4step") or {}
    sampling = dict(profile.get("sampling") or {})
    return {
        "sampler": sampling.get("sampler", "euler"),
        "cfg": sampling.get("cfg", 1.0),
        "shift": sampling.get("shift", "12/3"),
        "quant": dict(profile.get("quant") or {}),
        "loraStrength": profile.get("loraStrength", 0.75),
        "loraMode": "fold",
        "vramBudget": profile.get("vramBudget", "16gb"),
        "spark": bool(profile.get("spark", False)),
    }


def _catalog_value(catalog: dict[str, Any] | None, filename: str, role: str, *, absolute: bool) -> str:
    if not catalog:
        return filename
    entries = list((catalog.get("roles") or {}).get(role) or [])
    matches = [entry for entry in entries if str(entry.get("name") or "") == filename]
    if not matches:
        return filename
    chosen = (
        next((e for e in matches if e.get("isPrimary") and e.get("engineResolvable")), None)
        or next((e for e in matches if e.get("isPrimary")), None)
        or next((e for e in matches if e.get("engineResolvable")), None)
        or matches[0]
    )
    if absolute or not (chosen.get("isPrimary") and chosen.get("engineResolvable")):
        return str(chosen.get("path") or filename)
    return filename


def resolve_profile(profile_id: str, catalog: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the profile with paths matched to the current model catalog.

    Workbench dropdown values are bare filenames for top-level files and
    absolute paths for borrowed/nested entries; resolving here keeps preset
    fills consistent with those options instead of shipping a fixed drive path.
    """
    profile = get(profile_id)
    if profile is None:
        return None
    out = dict(profile)
    for key, role, _role_dir in _MODEL_ROLES:
        out[key] = _catalog_value(catalog, str(profile[key]), role, absolute=False)
    out["loraPath"] = _catalog_value(catalog, str(profile["loraPath"]), "lora", absolute=False)
    return out


def resolved_profiles(catalog: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    return {profile_id: resolve_profile(profile_id, catalog) or {} for profile_id in PROFILE_IDS}


def serve_template(profile_id: str, catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return visible form values for the serve page; never starts anything.

    With a catalog, paths are resolved to the exact option values the serve
    form renders (absolute paths, since ServeManager validates real files).
    """
    profile = get(profile_id)
    if profile is None:
        return {}
    checkpoint = _catalog_value(catalog, str(profile["checkpoint"]), "diffusion", absolute=True)
    text_encoder = _catalog_value(catalog, str(profile["textEncoder"]), "text_encoder", absolute=True)
    video_vae = _catalog_value(catalog, str(profile["videoVae"]), "vae", absolute=True)
    video_vae_decode = _catalog_value(catalog, str(profile["videoVaeDecode"]), "vae", absolute=True)
    audio_vae = _catalog_value(catalog, str(profile["audioVae"]), "vae", absolute=True)
    lora_path = _catalog_value(catalog, str(profile["loraPath"]), "lora", absolute=True)
    extra_args: list[str] = []
    if profile.get("spark"):
        extra_args.extend(["--spark", "on"])
    extra_args.extend(["--vram-budget", profile["vramBudget"], "--audio", profile["audio"]])
    return {
        "checkpoint": checkpoint,
        "quant": ",".join(f"{key}={value}" for key, value in profile["quant"].items()),
        "textEncoder": text_encoder,
        "videoVae": video_vae,
        "videoVaeDecode": video_vae_decode,
        "audioVae": audio_vae,
        "loraPath": lora_path,
        "loraStrength": profile["loraStrength"],
        "extraArgs": extra_args,
    }
