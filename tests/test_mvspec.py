from __future__ import annotations

from app import mvspec


def _project(prompt: str = "subject_definitions:\n<Picture 1> is the singer.") -> dict:
    return {
        "inputs": {"imagePath": "C:/media/singer.png"},
        "render": {
            "checkpoint": "custom-ref2va-int8.safetensors",
            "quantDit": "w4a8",
            "aspect": "9:16",
            "megapixels": 0.3,
            "lora": "turbo.safetensors",
            "sampler": "euler",
            "steps": 8,
            "selfLift": {"enabled": False, "stage1Steps": 5, "scale": 2.0},
        },
        "shots": [],
    }


def _shot(prompt: str, *, duration: float = 7.54, **overrides) -> dict:
    data = {
        "index": 1,
        "durationS": duration,
        "prompt": prompt,
        "audioPath": "C:/media/seg.wav",
        "outputDir": "C:/media/shots/shot_001",
        "outputName": "shot_001",
        "genFrames": 192,
        "keepFrames": 181,
    }
    data.update(overrides)
    return data


def test_spec_contains_image_and_audio_refs() -> None:
    prompt = "subject_definitions:\n<Subject 1> is the singer in <Picture 1>."
    spec, _issues = mvspec.build_shot_spec(_project(), _shot(prompt), catalog={})
    assert [ref["kind"] for ref in spec["refs"]] == ["image", "audio"]
    assert spec["refs"][0]["sizeExpr"] == "max"
    assert spec["refs"][1]["path"] == "C:/media/seg.wav"
    assert spec["audio"] == {"mode": "forced", "path": ""}
    assert spec["output"]["frames"] == 192
    assert "durationS" not in spec["output"]
    assert spec["output"]["aspect"] == "9:16"
    assert spec["output"]["megapixels"] == 0.3
    assert spec["model"]["checkpoint"] == "custom-ref2va-int8.safetensors"
    assert spec["quant"]["dit"] == "w4a8"
    assert spec["latentUpscale"]["enabled"] is False
    assert spec["refs"][0]["path"] == "C:/media/singer.png"


def test_spec_enables_self_lift_by_default() -> None:
    project = _project()
    project["render"].pop("selfLift")
    spec, _issues = mvspec.build_shot_spec(project, _shot("subject_definitions:\n<Audio 1>"), catalog={})
    assert spec["latentUpscale"]["enabled"] is True
    assert spec["latentUpscale"]["stage1Steps"] == 5
    assert spec["latentUpscale"]["scale"] == 2.0


def test_spec_without_picture_has_only_audio() -> None:
    prompt = "subject_definitions:\n<Audio 1> is the song. summary: ..."
    spec, _issues = mvspec.build_shot_spec(_project(), _shot(prompt), catalog={})
    assert [ref["kind"] for ref in spec["refs"]] == ["audio"]
    assert spec["audio"]["mode"] == "forced"


def test_spec_raises_when_generation_frames_are_short() -> None:
    prompt = "<Picture 1> and <Audio 1>"
    spec, _issues = mvspec.build_shot_spec(
        _project(),
        _shot(prompt, genFrames=100, keepFrames=181),
        catalog={},
    )
    assert spec["output"]["frames"] >= 181


def test_spec_requires_audio_segment() -> None:
    prompt = "<Audio 1>"
    shot = _shot(prompt, audioPath="")
    try:
        mvspec.build_shot_spec(_project(), shot, catalog={})
    except Exception as exc:  # noqa: BLE001 - assert the domain code
        assert getattr(exc, "code", "") == "MV_SHOT_AUDIO_MISSING"
    else:
        raise AssertionError("expected MV_SHOT_AUDIO_MISSING")
