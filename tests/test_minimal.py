from __future__ import annotations

from pathlib import Path

from app.command import build_args
from app.minimal import (
    AUDIO_VAE_NAME,
    CHECKPOINT_EXPECTED,
    LATENT_NAME,
    LORA_FL2VA_NAME,
    LORA_REF2VA_NAME,
    build_minimal_profile,
    build_minimal_spec,
)


def _entry(
    name: str,
    role: str,
    root: Path,
    *,
    is_primary: bool = True,
    engine_resolvable: bool = True,
    dit_layout: str | None = None,
) -> dict:
    rel_dir = {
        "diffusion": "diffusion_models",
        "lora": "loras",
        "latent_upscaler": "latent_upscale_models",
        "text_encoder": "text_encoders",
        "vae": "vae",
    }[role]
    entry = {
        "name": name,
        "relPath": f"{rel_dir}/{name}",
        "path": str(root / rel_dir / name),
        "root": str(root),
        "isPrimary": is_primary,
        "engineResolvable": is_primary and engine_resolvable,
        "role": role,
        "sizeBytes": 1,
        "precision": "int8" if "int8" in name else "",
        "quant": "",
    }
    if role == "diffusion":
        layout = dit_layout or "pruned"
        entry["ditLayout"] = layout
        entry["engineLoadable"] = layout != "unsupported"
    return entry


def _catalog(tmp_path: Path, *, checkpoint: str = "Minimax-h3_Singularity_ref2va_v3_int8.safetensors") -> dict:
    return {
        "root": str(tmp_path / "models"),
        "roots": [str(tmp_path / "models")],
        "exists": True,
        "roles": {
            "diffusion": [_entry("other_int8.safetensors", "diffusion", tmp_path / "models"), _entry(checkpoint, "diffusion", tmp_path / "models")],
            "lora": [
                _entry(LORA_REF2VA_NAME, "lora", tmp_path / "models"),
                _entry(LORA_FL2VA_NAME, "lora", tmp_path / "models"),
            ],
            "latent_upscaler": [_entry(LATENT_NAME, "latent_upscaler", tmp_path / "models")],
            "text_encoder": [
                _entry("qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "text_encoder", tmp_path / "models")
            ],
            "vae": [
                _entry("minimax_h3_video_vae_int8_convrot.safetensors", "vae", tmp_path / "models"),
                _entry(AUDIO_VAE_NAME, "vae", tmp_path / "models"),
            ],
        },
    }


def test_profile_pins_defaults_and_selflift(tmp_path: Path) -> None:
    payload = build_minimal_profile("ref2va-multi", _catalog(tmp_path))
    spec = payload["spec"]

    assert payload["profile"]["defaultMode"] == "ref2va-multi"
    assert spec["mode"] == "ref2va-multi"
    assert spec["sampling"]["sampler"] == "euler"
    assert spec["sampling"]["steps"] == 8
    assert spec["latentUpscale"] == {
        "enabled": True,
        "model": LATENT_NAME,
        "stage1Steps": 5,
        "scale": 2.0,
        "targetWidth": 0,
        "targetHeight": 0,
        "splitSigma": None,
    }
    assert spec["quant"] == {"dit": "int8"}
    assert spec["output"]["megapixels"] == 0.5
    assert spec["output"]["aspect"] == "16:9"
    assert spec["output"]["durationS"] == 5
    assert spec["output"]["frames"] == 124
    # 0.5 MP at 16:9, snapped to the 32 grid.
    assert (spec["output"]["width"], spec["output"]["height"]) == (960, 544)


def test_profile_uses_first_checkpoint_containing_singularity(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    catalog["roles"]["diffusion"] = [
        _entry("zzz_singularity_late.safetensors", "diffusion", tmp_path / "models"),
        _entry("aaa_singularity_early.safetensors", "diffusion", tmp_path / "models"),
    ]
    payload = build_minimal_profile("t2v", catalog)
    assert payload["spec"]["model"]["checkpoint"] == "zzz_singularity_late.safetensors"
    assert payload["profile"]["dependencies"][0]["name"] == "zzz_singularity_late.safetensors"


def test_profile_fixes_lora_to_branch(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    fl2va = build_minimal_profile("i2v", catalog)["spec"]
    assert fl2va["model"]["loras"] == [
        {"path": LORA_FL2VA_NAME, "strength": 1.0, "mode": "branch"}
    ]
    ref2va = build_minimal_profile("ref2va-multi", catalog)["spec"]
    assert ref2va["model"]["loras"] == [
        {"path": LORA_REF2VA_NAME, "strength": 1.0, "mode": "branch"}
    ]


def test_profile_lists_and_selects_checkpoints(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    other = catalog["roles"]["diffusion"][0]
    other["quant"] = "w4a8"
    payload = build_minimal_profile("t2v", catalog, "other_int8.safetensors")

    assert payload["spec"]["model"]["checkpoint"] == "other_int8.safetensors"
    assert payload["spec"]["quant"] == {"dit": "w4a8"}
    deps = {item["key"]: item for item in payload["profile"]["dependencies"]}
    assert deps["checkpoint"]["name"] == "other_int8.safetensors"
    options = {item["name"]: item for item in payload["profile"]["checkpoints"]}
    assert set(options) == {"other_int8.safetensors", "Minimax-h3_Singularity_ref2va_v3_int8.safetensors"}
    assert options["other_int8.safetensors"]["selected"] is True
    assert options["other_int8.safetensors"]["quant"] == "w4a8"
    assert payload["profile"]["defaultCheckpoint"] == "other_int8.safetensors"


def test_profile_default_checkpoint_prefers_singularity(tmp_path: Path) -> None:
    payload = build_minimal_profile("t2v", _catalog(tmp_path))
    assert payload["spec"]["model"]["checkpoint"] == "Minimax-h3_Singularity_ref2va_v3_int8.safetensors"
    assert payload["profile"]["defaultCheckpoint"] == "Minimax-h3_Singularity_ref2va_v3_int8.safetensors"


def test_profile_reports_missing_checkpoint_and_audio_vae(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    catalog["roles"]["diffusion"] = []
    catalog["roles"]["vae"] = [
        _entry("minimax_h3_video_vae_int8_convrot.safetensors", "vae", tmp_path / "models")
    ]

    payload = build_minimal_profile("t2v", catalog)
    deps = {item["key"]: item for item in payload["profile"]["dependencies"]}
    assert deps["checkpoint"]["state"] == "missing"
    assert payload["spec"]["model"]["checkpoint"] == CHECKPOINT_EXPECTED
    assert deps["audioVae"]["state"] == "missing"
    assert deps["audioVae"]["required"] is True


def test_profile_keeps_unsupported_checkpoint_visible(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    catalog["roles"]["diffusion"] = [
        _entry("Singularity_broken.safetensors", "diffusion", tmp_path / "models", dit_layout="unsupported")
    ]
    payload = build_minimal_profile("t2v", catalog)
    dep = payload["profile"]["dependencies"][0]
    assert dep["state"] == "unsupported"
    assert dep["name"] == "Singularity_broken.safetensors"


def test_minimal_command_contains_fixed_flags(tmp_path: Path) -> None:
    spec = build_minimal_spec("ref2va-multi", _catalog(tmp_path))
    spec["prompt"]["text"] = "a cat"
    spec["refs"] = [{"id": "r1", "kind": "image", "path": "D:/cat.png", "sizeExpr": "max"}]
    argv = build_args(spec, prompt_path="prompt.txt")

    assert argv[argv.index("--sampler") + 1] == "euler"
    assert argv[argv.index("--steps") + 1] == "8"
    assert argv[argv.index("--lora") + 1] == f"{LORA_REF2VA_NAME}:1:branch"
    assert argv[argv.index("--latent-upscaler") + 1] == f"{LATENT_NAME}:5+3:x2"
    assert argv[argv.index("--quant") + 1] == "dit=int8"
    assert argv[argv.index("--ref") + 1] == "D:/cat.png:max"


def test_lora_dependency_marks_only_the_mode_variant_as_required(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    ref2va = {item["key"]: item for item in build_minimal_profile("ref2va-multi", catalog)["profile"]["dependencies"]}
    assert ref2va["lora"]["required"] is True
    assert ref2va["loraFl2va"]["required"] is False

    fl2va = {item["key"]: item for item in build_minimal_profile("t2v", catalog)["profile"]["dependencies"]}
    assert fl2va["lora"]["required"] is False
    assert fl2va["loraFl2va"]["required"] is True


def test_v100_defaults_override_models_and_keep_eight_step_selflift(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    roles = catalog["roles"]
    defaults = {
        "diffusion": roles["diffusion"][0]["path"],
        "text_encoder": roles["text_encoder"][0]["path"],
        "vae": roles["vae"][0]["path"],
        "videoVaeDecode": roles["vae"][0]["path"],
        "audioVae": AUDIO_VAE_NAME,
        "lora": LORA_FL2VA_NAME,
        "latent_upscaler": LATENT_NAME,
    }
    payload = build_minimal_profile("t2v", catalog, v100=True, defaults=defaults)
    spec = payload["spec"]
    profile = payload["profile"]
    assert profile["preset"] == "v100"
    assert all(dep["state"] == "ok" for dep in profile["dependencies"])
    assert spec["model"]["checkpoint"] == "other_int8.safetensors"
    assert spec["model"]["textEncoder"] == roles["text_encoder"][0]["name"]
    assert spec["model"]["videoVae"] == roles["vae"][0]["name"]
    assert spec["model"]["videoVaeDecode"] == roles["vae"][0]["name"]
    assert spec["model"]["loras"] == [
        {"path": LORA_FL2VA_NAME, "strength": 0.75, "mode": "fold"}
    ]
    # V100 takes the preset's sampling/quant/LoRA params, but keeps the
    # original 8-step (5+3) SelfLift schedule.
    assert spec["sampling"]["steps"] == 8
    assert spec["sampling"]["sampler"] == "euler"
    assert spec["sampling"]["cfg"] == 1.0
    assert spec["sampling"]["shift"] == "12/3"
    assert spec["latentUpscale"]["stage1Steps"] == 5
    assert spec["latentUpscale"]["enabled"] is True
    assert spec["quant"] == {
        "dit": "bf16",
        "text": "w4a8",
        "attn-dense": "sol",
        "vae-video-dec": "fp16",
    }
    assert spec["memory"]["vramBudget"] == "16gb"
    assert spec["accel"]["spark"] is False
