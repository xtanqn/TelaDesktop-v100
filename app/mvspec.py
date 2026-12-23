"""Compile one MV shot record into a normal ``ref2va-multi`` render spec.

The MV workbench deliberately does not add a new tela mode: every shot is a
regular Ref2VA render with an image reference (when the singer appears) and a
standalone audio reference forced as the final track.  ``build_minimal_spec``
supplies the fixed quality profile, then the project's render settings override
the few knobs the MV page exposes.
"""

from __future__ import annotations

from typing import Any

from .minimal import build_minimal_spec
from .mv import MvError, shot_frames
from .spec import prepare_spec


def build_shot_spec(
    project: dict[str, Any],
    shot: dict[str, Any],
    *,
    catalog: dict[str, Any] | None = None,
    v100: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return ``(prepared_spec, issues)`` for one shot."""
    inputs = project.get("inputs") if isinstance(project.get("inputs"), dict) else {}
    render = project.get("render") if isinstance(project.get("render"), dict) else {}
    prompt = str(shot.get("prompt") or "").strip()
    if not prompt:
        raise MvError("分镜提示词为空", "MV_SHOT_PROMPT_EMPTY")

    audio_path = str(shot.get("audioPath") or "").strip()
    if not audio_path:
        raise MvError("分镜音频切片尚未生成", "MV_SHOT_AUDIO_MISSING")
    image_path = str(inputs.get("imagePath") or "").strip()
    use_picture = "<Picture 1>" in prompt or "<Subject 1>" in prompt
    if use_picture and not image_path:
        raise MvError("分镜引用了歌手参考图，但项目没有歌手图", "MV_SINGER_IMAGE_REQUIRED")

    duration = float(shot.get("durationS") or 0)
    generation, keep = shot_frames(duration)
    # Keep the stored values authoritative when present, but never allow a
    # caller to send a frame count the trim step cannot satisfy.
    generation = max(int(shot.get("genFrames") or generation), keep)
    keep_frames = max(int(shot.get("keepFrames") or keep), keep)
    generation = max(generation, keep_frames)
    # ``prepare_spec`` snaps to the *nearest* 17k+5 value; round up here so a
    # stored frame count can never end up below the frames the trim step keeps.
    generation = max(5, generation)
    generation = generation + (5 - generation % 17) % 17

    spec = build_minimal_spec("ref2va-multi", catalog or {}, v100=v100)
    model = spec.setdefault("model", {})
    checkpoint = str(render.get("checkpoint") or "").strip()
    if checkpoint:
        model["checkpoint"] = checkpoint
    lora = str(render.get("lora") or "").strip()
    if lora:
        model["loras"] = [{"path": lora, "strength": 1.0, "mode": "branch"}]

    sampling = spec.setdefault("sampling", {})
    sampling["sampler"] = str(render.get("sampler") or "euler")
    sampling["steps"] = int(render.get("steps") or 8)
    sampling["cfg"] = 1.0
    sampling["guidance"] = ""
    sampling["slg"] = ""
    sampling["knots"] = ""

    quant = render.get("quantDit") or ("bf16" if v100 else "int8")
    if v100 and str(quant) == "int8":
        quant = "bf16"
    spec["quant"] = {"dit": str(quant)}

    self_lift = render.get("selfLift") if isinstance(render.get("selfLift"), dict) else {}
    latent = spec.setdefault("latentUpscale", {})
    latent["enabled"] = bool(self_lift.get("enabled", True))
    latent["stage1Steps"] = int(self_lift.get("stage1Steps") or 5)
    latent["scale"] = float(self_lift.get("scale") or 2.0)

    refs: list[dict[str, Any]] = []
    if use_picture:
        refs.append({"kind": "image", "path": image_path, "sizeExpr": "max"})
    refs.append({"kind": "audio", "path": audio_path})
    spec["refs"] = refs
    # ``--audio forced`` copies the standalone audio ref (``<Audio 1>``) as the
    # complete final track.  ``file`` would point at ``--audio <path>`` instead
    # and would not create the ``<Audio 1>`` label the prompt relies on.
    spec["audio"] = {"mode": "forced", "path": ""}
    spec["prompt"] = {"text": prompt, "negative": "", "fileMode": True}

    output = spec.setdefault("output", {})
    output.pop("durationS", None)
    output.pop("size", None)
    output["frames"] = generation
    output["aspect"] = str(render.get("aspect") or "16:9")
    output["megapixels"] = float(render.get("megapixels") or 0.5)
    output["dir"] = str(shot.get("outputDir") or "")
    output["name"] = str(shot.get("outputName") or f"shot_{int(shot.get('index') or 1):03d}")
    if not output["dir"]:
        raise MvError("分镜输出目录为空", "MV_SHOT_OUTPUT_MISSING")

    prepared, issues = prepare_spec(spec)
    return prepared, issues


def shot_keep_frames(shot: dict[str, Any]) -> int:
    duration = float(shot.get("durationS") or 0)
    _, keep = shot_frames(duration)
    return max(int(shot.get("keepFrames") or keep), keep)
