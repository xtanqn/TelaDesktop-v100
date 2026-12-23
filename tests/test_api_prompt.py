from __future__ import annotations

import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.llm_common import ChatResult
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT, session_cookie

TOKEN = "test-token"
BASE_TEXT = (
    "integrated_multimodal_description: [Shot 1] A cat on a windowsill.\n\n"
    "overall_soundscape: Rain.\n\n"
    "non_diegetic_music: N/A"
)


class FakeCloud:
    def __init__(self, content: str = BASE_TEXT) -> None:
        self.content = content

    def configured(self) -> bool:
        return True

    def public(self) -> dict:
        return {"baseUrl": "https://example/v1", "model": "m", "keySet": True, "envKey": False}

    def chat(self, _messages, **_kwargs) -> ChatResult:
        return ChatResult(self.content, "m", "stop", 1, {})


@pytest.fixture()
def api(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "provider": "cloud",
                "cloud": {"baseUrl": "https://example/v1", "model": "m"},
            }
        }
    )
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=TOKEN,
        port=8793,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    ctx.secrets.set_llm_api_key("sk-test")
    ctx.prompts.cloud = FakeCloud()
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.cookies.set("tela_session", session_cookie(TOKEN))
        yield client, ctx, tmp_path


def test_llm_status_shape(api) -> None:
    client, _ctx, _tmp = api
    body = client.get("/api/llm").json()
    assert body["provider"] == "cloud"
    assert body["cloud"]["keySet"] is True
    assert "local" in body
    assert body["vision"]["enabled"] is True
    assert body["vision"]["ready"] is True


def test_credentials_are_not_in_settings(api) -> None:
    client, _ctx, _tmp = api
    response = client.put("/api/llm/credentials", json={"apiKey": "sk-new"})
    assert response.status_code == 200
    assert response.json()["keySet"] is True
    settings = client.get("/api/settings").json()
    assert "sk-new" not in str(settings)


def test_optimize_returns_h3_prompt(api) -> None:
    client, _ctx, _tmp = api
    response = client.post(
        "/api/prompt/optimize",
        json={
            "spec": {"mode": "t2v", "output": {"frames": 121}},
            "brief": "A cat on a windowsill",
            "action": "draft",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["prompt"]["h3Mode"] == "T2VA"
    assert body["prompt"]["missing"] == []
    assert body["meta"]["provider"] == "cloud"


def test_optimize_accepts_output_language(api) -> None:
    client, _ctx, _tmp = api
    response = client.post(
        "/api/prompt/optimize",
        json={
            "spec": {"mode": "t2v", "output": {"frames": 121}},
            "brief": "A cat on a windowsill",
            "action": "draft",
            "options": {"outputLanguage": "zh"},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["meta"]["outputLanguage"] == "zh"


def test_optimize_rejects_empty_brief(api) -> None:
    client, _ctx, _tmp = api
    response = client.post(
        "/api/prompt/optimize",
        json={"spec": {"mode": "t2v"}, "brief": "", "action": "draft"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "PROMPT_EMPTY_BRIEF"


def test_optimize_dub_returns_sound_prompt(api) -> None:
    client, _ctx, _tmp = api
    response = client.post(
        "/api/prompt/optimize",
        json={
            "spec": {
                "mode": "dub",
                "dub": {"source": ""},
                "prompt": {"text": "rain on a tin roof"},
            },
            "brief": "rain on a tin roof",
            "action": "polish",
            "options": {"existingPrompt": "rain on a tin roof", "durationSeconds": 3},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["prompt"]["format"] == "dub"
    assert body["prompt"]["h3Mode"] == "DUB"
    assert body["prompt"]["sections"] == {}
    assert body["meta"]["dub"] == {"durationSeconds": 3.0, "source": ""}


def test_optimize_inpaint_returns_facefix_prompt(api) -> None:
    client, ctx, _tmp = api
    ctx.prompts.cloud = FakeCloud(
        "Sharp natural eyes, lips and skin texture matching her exact likeness."
    )
    response = client.post(
        "/api/prompt/optimize",
        json={
            "spec": {
                "mode": "inpaint",
                "inpaint": {
                    "canvas": "D:/clips/canvas.png",
                    "mask": "D:/clips/mask.png",
                    "facefix": True,
                    "denoise": 0.4,
                },
                "prompt": {"text": "sharper eyes and skin"},
            },
            "brief": "sharper eyes and skin",
            "action": "polish",
            "options": {"existingPrompt": "sharper eyes and skin"},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["prompt"]["text"].startswith("Sharp natural eyes")
    assert body["prompt"]["warnings"] == []
    assert body["meta"]["provider"] == "cloud"
    assert body["meta"]["mode"] == "inpaint"
    assert body["meta"]["inpaint"]["canvasKind"] == "image"


def test_optimize_rejects_unsupported_mode(api) -> None:
    client, _ctx, _tmp = api
    response = client.post(
        "/api/prompt/optimize",
        json={"spec": {"mode": "image-16mp"}, "brief": "A cat", "action": "draft"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "PROMPT_MODE_UNSUPPORTED"


def test_disabled_provider_returns_llm_disabled(api) -> None:
    client, ctx, _tmp = api
    ctx.settings.update({"promptAssistant": {"provider": "off"}})
    response = client.post(
        "/api/prompt/optimize",
        json={"spec": {"mode": "t2v"}, "brief": "A cat", "action": "draft"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "LLM_DISABLED"


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z1xkAAAAASUVORK5CYII="
)


def _data_image(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir(parents=True, exist_ok=True)
    path = root / "hero.png"
    path.write_bytes(PNG_1X1)
    return path


def test_understand_asset_endpoint(api) -> None:
    client, _ctx, tmp_path = api
    image = _data_image(tmp_path)
    response = client.post(
        "/api/prompt/assets/understand",
        json={
            "spec": {
                "mode": "ref2va-multi",
                "refs": [{"kind": "image", "path": str(image)}],
            },
            "label": "<Picture 1>",
        },
    )
    assert response.status_code == 200
    asset = response.json()["asset"]
    assert asset["label"] == "<Picture 1>"
    assert asset["kind"] == "image"
    assert asset["text"]


def test_understand_asset_rejects_unknown_label(api) -> None:
    client, _ctx, tmp_path = api
    image = _data_image(tmp_path)
    response = client.post(
        "/api/prompt/assets/understand",
        json={
            "spec": {
                "mode": "ref2va-multi",
                "refs": [{"kind": "image", "path": str(image)}],
            },
            "label": "<Picture 9>",
        },
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ASSET_LABEL_UNKNOWN"


def test_understand_asset_rejects_path_outside_roots(api) -> None:
    client, _ctx, tmp_path = api
    outside = tmp_path / "outside.png"
    outside.write_bytes(PNG_1X1)
    response = client.post(
        "/api/prompt/assets/understand",
        json={
            "spec": {
                "mode": "ref2va-multi",
                "refs": [{"kind": "image", "path": str(outside)}],
            },
            "label": "<Picture 1>",
        },
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ASSET_PATH_FORBIDDEN"


def test_understand_audio_endpoint(api) -> None:
    client, _ctx, tmp_path = api
    root = tmp_path / "data"
    root.mkdir(parents=True, exist_ok=True)
    audio = root / "voice.wav"
    audio.write_bytes(b"fake")
    response = client.post(
        "/api/prompt/assets/understand",
        json={
            "spec": {
                "mode": "ref2va-multi",
                "refs": [{"kind": "audio", "path": str(audio)}],
            },
            "label": "<Audio 1>",
        },
    )
    assert response.status_code == 200
    asset = response.json()["asset"]
    assert asset["kind"] == "audio"
    assert asset["warnings"]
    assert "no automatic content analysis" in asset["text"]
