from __future__ import annotations

import base64
from pathlib import Path

import pytest

from app import assetvision, prompt_h3
from app.config import SettingsStore
from app.events import EventBus
from app.llm_common import ChatResult, LlmError
from app.prompts import PromptService
from app.secrets import SecretStore

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z1xkAAAAASUVORK5CYII="
)


class FakeCloud:
    def __init__(self, contents: list[str], finish_reasons: list[str] | None = None) -> None:
        self.contents = contents
        self.finish_reasons = list(finish_reasons or [])
        self.calls: list[tuple[list[dict], dict]] = []

    def configured(self) -> bool:
        return True

    def model(self) -> str:
        return "vision-model"

    def public(self) -> dict:
        return {
            "baseUrl": "https://example/v1",
            "model": "vision-model",
            "keySet": True,
            "envKey": False,
        }

    def chat(self, messages, **kwargs) -> ChatResult:
        self.calls.append((messages, kwargs))
        content = self.contents.pop(0)
        finish_reason = self.finish_reasons.pop(0) if self.finish_reasons else "stop"
        return ChatResult(content, "vision-model", finish_reason, 1, {})


class FakeLocal:
    def __init__(self, contents: list[str], *, use_mmproj: bool = True) -> None:
        self.contents = contents
        self.calls: list[tuple[list[dict], dict]] = []
        self.use_mmproj = use_mmproj

    def status(self) -> dict:
        return {
            "state": "stopped",
            "installed": True,
            "models": [{"path": "D:/llm/model.gguf", "mmproj": "D:/llm/mmproj.gguf"}],
            "modelLabel": "model",
            "visionReady": False,
            "useMmproj": self.use_mmproj,
            "mmprojAvailable": True,
            "error": None,
        }

    def chat(self, messages, **kwargs) -> ChatResult:
        self.calls.append((messages, kwargs))
        content = self.contents.pop(0)
        return ChatResult(content, "local", "stop", 1, {})


def _service_local(tmp_path: Path, local: FakeLocal) -> PromptService:
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "provider": "local",
                "local": {"useMmproj": True},
                "vision": {"enabled": True, "videoFrames": 6, "maxImageEdge": 1280},
            }
        }
    )
    return PromptService(
        settings,
        SecretStore(tmp_path / "secrets.json"),
        EventBus(),
        local=local,
        cache_dir=tmp_path / "cache",
    )


def _service(tmp_path: Path, cloud: FakeCloud) -> PromptService:
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "provider": "cloud",
                "cloud": {"baseUrl": "https://example/v1", "model": "m"},
                "vision": {
                    "enabled": True,
                    "model": "vision-model",
                    "videoFrames": 6,
                    "maxImageEdge": 1280,
                },
            }
        }
    )
    return PromptService(
        settings,
        SecretStore(tmp_path / "secrets.json"),
        EventBus(),
        cloud=cloud,
        cache_dir=tmp_path / "cache",
    )


def _image(tmp_path: Path) -> Path:
    path = tmp_path / "hero.png"
    path.write_bytes(PNG_1X1)
    return path


def test_reference_assets_ref2va_order() -> None:
    spec = {
        "mode": "ref2va-multi",
        "refs": [
            {"kind": "image", "path": "D:/a.png"},
            {"kind": "video", "path": "D:/b.mp4"},
            {"kind": "image", "path": "D:/c.png"},
            {"kind": "audio", "path": "D:/d.wav"},
        ],
    }
    assets = assetvision.reference_assets(spec, "Ref2VA")
    assert [item["label"] for item in assets] == [
        "<Picture 1>",
        "<Video 1>",
        "<Picture 2>",
        "<Audio 1>",
    ]
    assert [item["kind"] for item in assets] == ["image", "video", "image", "audio"]


def test_reference_assets_keyframes() -> None:
    spec = {"mode": "fl2va-keyframes", "firstFrame": "D:/first.png", "lastFrame": "D:/last.png"}
    assets = assetvision.reference_assets(spec, "FL2VA")
    assert [item["label"] for item in assets] == ["<Picture 1>", "<Picture 2>"]
    assert [item["source"] for item in assets] == ["firstFrame", "lastFrame"]


def test_frame_times_are_evenly_spaced_and_avoid_edges() -> None:
    times = assetvision.frame_times(6.0, 6)
    assert len(times) == 6
    assert all(0.0 < value < 6.0 for value in times)
    assert times == sorted(times)


def test_clamps() -> None:
    assert assetvision.clamp_video_frames(1) == 5
    assert assetvision.clamp_video_frames(99) == 10
    assert assetvision.clamp_image_edge(100) == 512
    assert assetvision.clamp_image_edge(99999) == 2048


def test_parse_understanding_json_and_plain_text() -> None:
    parsed = assetvision.parse_understanding(
        '```json\n{"summary":"A woman in a cafe.","subjects":["woman"]}\n```'
    )
    assert parsed["summary"] == "A woman in a cafe."
    assert parsed["json_valid"] is True
    plain = assetvision.parse_understanding("A simple factual paragraph.")
    assert plain["summary"] == "A simple factual paragraph."
    assert plain["json_valid"] is False
    with pytest.raises(LlmError) as excinfo:
        assetvision.parse_understanding("   ")
    assert excinfo.value.code == "ASSET_UNDERSTANDING_EMPTY"


def test_parse_understanding_salvages_summary_from_truncated_json() -> None:
    parsed = assetvision.parse_understanding(
        '{"summary": "A woman walks through a cafe.", "subjects": ["woman"]'
    )
    assert parsed["summary"] == "A woman walks through a cafe."
    assert parsed["json_valid"] is False
    without_summary = assetvision.parse_understanding('{"subjects": ["woman", "cafe"]')
    assert without_summary["summary"] == ""
    assert without_summary["json_valid"] is False


def test_prepare_image_passthrough(tmp_path: Path) -> None:
    path = _image(tmp_path)
    prepared = assetvision.prepare_asset(
        {"label": "<Picture 1>", "kind": "image", "path": str(path), "name": path.name},
        ffmpeg=None,
        max_edge=1280,
    )
    assert prepared.images[0]["mime"] == "image/png"
    assert prepared.images[0]["data"] == PNG_1X1


def test_prepare_image_converts_incompatible_format(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "hero.bmp"
    path.write_bytes(b"not-a-real-bmp")
    monkeypatch.setattr(
        assetvision,
        "_ffmpeg_jpeg",
        lambda *_args, **_kwargs: b"\xff\xd8\xff\xe0fake-jpeg",
    )
    prepared = assetvision.prepare_asset(
        {"label": "<Picture 1>", "kind": "image", "path": str(path), "name": path.name},
        ffmpeg="ffmpeg.exe",
        max_edge=1280,
    )
    assert prepared.images[0]["mime"] == "image/jpeg"
    assert prepared.meta["converted"] is True


def test_prepare_video_samples_frames(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"fake")
    monkeypatch.setattr(
        assetvision, "probe_video_info", lambda *_args, **_kwargs: {"durationS": 6.0}
    )
    monkeypatch.setattr(
        assetvision,
        "_ffmpeg_jpeg",
        lambda *_args, **_kwargs: b"\xff\xd8\xff\xe0frame",
    )
    prepared = assetvision.prepare_asset(
        {"label": "<Video 1>", "kind": "video", "path": str(path), "name": path.name},
        ffmpeg="ffmpeg.exe",
        max_edge=1280,
        video_frames=6,
    )
    assert len(prepared.images) == 6
    assert all(item["mime"] == "image/jpeg" for item in prepared.images)
    assert [round(item["at"], 1) for item in prepared.images] == [0.5, 1.5, 2.5, 3.5, 4.5, 5.5]


def test_prepare_video_requires_ffmpeg(tmp_path: Path) -> None:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"fake")
    with pytest.raises(LlmError) as excinfo:
        assetvision.prepare_asset(
            {"label": "<Video 1>", "kind": "video", "path": str(path), "name": path.name},
            ffmpeg=None,
        )
    assert excinfo.value.code == "ASSET_FFMPEG_MISSING"


def test_understand_video_retries_truncated_json(tmp_path: Path, monkeypatch) -> None:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake")
    monkeypatch.setattr(
        assetvision, "probe_video_info", lambda *_args, **_kwargs: {"durationS": 3.0}
    )
    monkeypatch.setattr(
        assetvision,
        "_ffmpeg_jpeg",
        lambda *_args, **_kwargs: b"\xff\xd8\xff\xe0frame",
    )
    cloud = FakeCloud(
        [
            '{"summary": "A woman walks through a cafe and sits down", "subjects": ["woman"',
            '{"summary":"A woman walks through a cafe and sits down.","subjects":["woman"]}',
        ],
        finish_reasons=["length", "stop"],
    )
    service = _service(tmp_path, cloud)
    result = service.understand_asset(
        {"mode": "ref2va-multi", "refs": [{"kind": "video", "path": str(video)}]},
        "<Video 1>",
        allowed=lambda _path: True,
        ffmpeg="ffmpeg.exe",
    )
    assert result["asset"]["text"] == "A woman walks through a cafe and sits down."
    assert len(cloud.calls) == 2
    assert cloud.calls[0][1]["max_tokens"] == assetvision.VISION_MAX_TOKENS
    assert cloud.calls[1][1]["max_tokens"] == assetvision.VISION_RETRY_MAX_TOKENS
    assert "首次返回的 JSON 被截断" in " ".join(result["asset"]["warnings"])
    assert "two keys" in cloud.calls[1][0][0]["content"]


def test_audio_description_is_metadata_only() -> None:
    text, warnings = assetvision.audio_description(
        {"name": "voice.wav"}, {"durationS": 8.4, "sample_rate": "44100", "channels": 2}
    )
    assert "8.4s" in text
    assert "no automatic content analysis" in text
    assert warnings
    assert assetvision.audio_description({"name": "voice.wav"}, {}, "女主配音") == (
        "女主配音",
        [],
    )


def test_sanitize_asset_briefs_filters_labels_and_caps() -> None:
    labels = [
        {"label": "<Picture 1>", "kind": "image", "note": "hero.png"},
        {"label": "<Picture 2>", "kind": "image", "note": "room.png"},
    ]
    briefs = [
        {"label": "<Picture 1>", "text": "  A   woman  "},
        {"label": "<Picture 9>", "text": "unknown label"},
        {"label": "<Picture 2>", "text": "x" * 2000},
    ]
    result, truncated = prompt_h3.sanitize_asset_briefs(briefs, labels)
    assert [item["label"] for item in result] == ["<Picture 1>", "<Picture 2>"]
    assert result[0]["text"] == "A woman"
    assert len(result[1]["text"]) <= prompt_h3.ASSET_BRIEF_MAX_CHARS
    assert truncated is True
    text = prompt_h3.format_asset_briefs(result)
    assert "REFERENCE ASSET UNDERSTANDING" in text
    assert "- <Picture 1> (image, hero.png):" in text


def test_build_messages_injects_asset_briefs() -> None:
    spec = {"mode": "ref2va-multi", "refs": [{"kind": "image", "path": "D:/hero.png"}]}
    labels = prompt_h3.labels_for(spec, "Ref2VA")
    messages = prompt_h3.build_messages(
        "Ref2VA",
        spec,
        "A woman walks",
        "draft",
        seconds=5,
        shots=1,
        labels=labels,
        asset_briefs=[
            {"label": "<Picture 1>", "kind": "image", "name": "hero.png", "text": "A woman in blue."}
        ],
    )
    assert "REFERENCE ASSET UNDERSTANDING" in messages[1]["content"]
    assert "A woman in blue." in messages[1]["content"]


def test_understanding_messages_follow_output_language() -> None:
    asset = {"label": "<Picture 1>", "kind": "image", "path": "D:/a.png", "name": "a.png"}
    images = [{"data": PNG_1X1, "mime": "image/png", "at": None}]
    zh = assetvision.build_understanding_messages(asset, images, output_language="zh")
    assert "Chinese factual paragraph" in zh[0]["content"]
    assert "Simplified Chinese" in zh[0]["content"]
    en = assetvision.build_understanding_messages(asset, images, output_language="en")
    assert "English factual paragraph" in en[0]["content"]
    assert "Simplified Chinese" not in en[0]["content"]
    compact = assetvision.build_understanding_messages(
        asset, images, compact=True, output_language="zh"
    )
    assert "Chinese factual paragraph" in compact[0]["content"]


def test_understand_asset_records_output_language(tmp_path: Path) -> None:
    image = _image(tmp_path)
    cloud = FakeCloud(['{"summary":"一位穿蓝色开衫的年轻女子。"}'])
    service = _service(tmp_path, cloud)
    spec = {"mode": "ref2va-multi", "refs": [{"kind": "image", "path": str(image)}]}
    result = service.understand_asset(
        spec, "<Picture 1>", allowed=lambda _path: True, output_language="zh"
    )
    assert result["asset"]["meta"]["outputLanguage"] == "zh"
    assert "Simplified Chinese" in cloud.calls[0][0][0]["content"]
    # A different output language must not reuse the other language's cache.
    cloud.contents.append('{"summary":"A young woman in a blue cardigan."}')
    other = service.understand_asset(spec, "<Picture 1>", allowed=lambda _path: True)
    assert other["asset"]["cached"] is False
    assert other["asset"]["text"].startswith("A young woman")


def test_understand_asset_uses_cache_and_force(tmp_path: Path) -> None:
    image = _image(tmp_path)
    cloud = FakeCloud(
        [
            '{"summary":"A young woman in a blue cardigan.","subjects":["woman"]}',
            '{"summary":"A refreshed description."}',
        ]
    )
    service = _service(tmp_path, cloud)
    spec = {
        "mode": "ref2va-multi",
        "refs": [{"kind": "image", "path": str(image)}],
        "output": {"frames": 121},
    }
    first = service.understand_asset(spec, "<Picture 1>", allowed=lambda _path: True)
    assert first["asset"]["text"].startswith("A young woman")
    assert first["asset"]["cached"] is False
    assert len(cloud.calls) == 1
    assert cloud.calls[0][1]["model"] == "vision-model"

    second = service.understand_asset(spec, "<Picture 1>", allowed=lambda _path: True)
    assert second["asset"]["cached"] is True
    assert len(cloud.calls) == 1

    third = service.understand_asset(
        spec, "<Picture 1>", allowed=lambda _path: True, force=True
    )
    assert third["asset"]["text"] == "A refreshed description."
    assert len(cloud.calls) == 2


def test_understand_asset_rejects_unknown_label_and_path(tmp_path: Path) -> None:
    image = _image(tmp_path)
    cloud = FakeCloud([])
    service = _service(tmp_path, cloud)
    spec = {"mode": "ref2va-multi", "refs": [{"kind": "image", "path": str(image)}]}
    with pytest.raises(LlmError) as excinfo:
        service.understand_asset(spec, "<Picture 9>")
    assert excinfo.value.code == "ASSET_LABEL_UNKNOWN"
    with pytest.raises(LlmError) as excinfo:
        service.understand_asset(spec, "<Picture 1>", allowed=lambda _path: False)
    assert excinfo.value.code == "ASSET_PATH_FORBIDDEN"


def test_understand_audio_does_not_call_model(tmp_path: Path, monkeypatch) -> None:
    audio = tmp_path / "voice.wav"
    audio.write_bytes(b"fake")
    cloud = FakeCloud([])
    service = _service(tmp_path, cloud)
    monkeypatch.setattr(
        assetvision, "probe_audio_info", lambda *_args, **_kwargs: {"durationS": 3.2}
    )
    spec = {"mode": "ref2va-multi", "refs": [{"kind": "audio", "path": str(audio)}]}
    result = service.understand_asset(spec, "<Audio 1>", allowed=lambda _path: True)
    assert "no automatic content analysis" in result["asset"]["text"]
    assert result["asset"]["warnings"]
    assert cloud.calls == []


def test_optimize_injects_asset_briefs(tmp_path: Path) -> None:
    cloud = FakeCloud(
        [
            "subject_definitions: <Picture 1> is a woman.\n"
            "summary: A woman walks.\n"
            "retention_analysis: <Picture 1> is preserved.\n"
            "detailed_description: [Shot 1] A woman walks.\n"
            "overall_soundscape: Rain.\n"
            "non_diegetic_music: N/A"
        ]
    )
    service = _service(tmp_path, cloud)
    result = service.optimize(
        {
            "mode": "ref2va-multi",
            "refs": [{"kind": "image", "path": "D:/hero.png"}],
            "output": {"frames": 121},
        },
        "A woman walks",
        "draft",
        options={
            "assetBriefs": [
                {"label": "<Picture 1>", "kind": "image", "name": "hero.png", "text": "A woman in blue."}
            ]
        },
    )
    assert result["meta"]["assetsUsed"] == 1
    assert "A woman in blue." in cloud.calls[0][0][1]["content"]


def test_local_understanding_starts_a_stopped_vision_model(tmp_path: Path) -> None:
    image = _image(tmp_path)
    local = FakeLocal(['{"summary":"A woman in a blue cardigan."}'])
    service = _service_local(tmp_path, local)
    spec = {
        "mode": "ref2va-multi",
        "refs": [{"kind": "image", "path": str(image)}],
        "output": {"frames": 121},
    }
    assert service.status()["vision"]["ready"] is True
    result = service.understand_asset(spec, "<Picture 1>", allowed=lambda _path: True)
    assert result["asset"]["text"].startswith("A woman")
    assert local.calls
    assert local.calls[0][0][1]["content"][1]["type"] == "image_url"


def test_local_understanding_requires_mmproj(tmp_path: Path) -> None:
    image = _image(tmp_path)
    local = FakeLocal([], use_mmproj=False)
    service = _service_local(tmp_path, local)
    assert service.status()["vision"]["ready"] is False
    with pytest.raises(LlmError) as excinfo:
        service.understand_asset(
            {
                "mode": "ref2va-multi",
                "refs": [{"kind": "image", "path": str(image)}],
            },
            "<Picture 1>",
            allowed=lambda _path: True,
        )
    assert excinfo.value.code == "ASSET_VISION_UNAVAILABLE"
