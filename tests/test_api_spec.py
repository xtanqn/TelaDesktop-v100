from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import server as server_module
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT
from tests.test_server import TOKEN, fake_hardware


@pytest.fixture()
def client_env(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    settings.update(
        {
            "paths": {
                "models": str(tmp_path / "models"),
                "output": str(tmp_path / "out"),
                "cache": str(tmp_path / "cache"),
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
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.get("/")
        yield client, ctx, tmp_path


def test_spec_modes(client_env) -> None:
    client, _ctx, _tmp = client_env
    body = client.get("/api/spec/modes").json()
    ids = {mode["id"] for mode in body["modes"]}
    assert {"ref2va-swap", "i2v", "image-16mp"} <= ids


def test_spec_defaults(client_env) -> None:
    client, _ctx, _tmp = client_env
    body = client.get("/api/spec/defaults?mode=image-16mp").json()
    assert body["spec"]["output"]["frames"] == 1
    assert body["spec"]["output"]["width"] == 3648
    assert body["spec"]["output"]["height"] == 4864


def test_spec_defaults_carries_model_defaults(client_env) -> None:
    client, ctx, _tmp = client_env
    ctx.settings.update(
        {
            "modelDefaults": {
                "diffusion": "default_dit.safetensors",
                "text_encoder": "default_te.safetensors",
                "vae": "default_enc_vae.safetensors",
                "videoVaeDecode": "default_dec_vae.safetensors",
                "audioVae": "default_audio_vae.safetensors",
            }
        }
    )
    model = client.get("/api/spec/defaults?mode=t2v").json()["spec"]["model"]
    assert model["checkpoint"] == "default_dit.safetensors"
    assert model["textEncoder"] == "default_te.safetensors"
    assert model["videoVae"] == "default_enc_vae.safetensors"
    assert model["videoVaeDecode"] == "default_dec_vae.safetensors"
    assert model["audioVae"] == "default_audio_vae.safetensors"


def test_minimal_profile_endpoint(client_env) -> None:
    client, _ctx, _tmp = client_env
    response = client.get("/api/minimal/profile?mode=ref2va-multi")
    assert response.status_code == 200
    body = response.json()
    profile = body["profile"]
    assert profile["defaultMode"] == "ref2va-multi"
    assert [mode["label"] for mode in profile["modes"]] == [
        "文生视频",
        "首帧生视频",
        "首尾帧生视频",
        "全能参考",
    ]
    assert profile["fixed"]["sampler"] == "euler"
    assert profile["fixed"]["steps"] == 8
    assert profile["fixed"]["stage1Steps"] == 5
    assert profile["fixed"]["megapixels"] == 0.5
    keys = {item["key"] for item in profile["dependencies"]}
    assert {"checkpoint", "lora", "loraFl2va", "latentUpscaler", "textEncoder", "videoVae", "audioVae"} <= keys
    assert body["spec"]["sampling"]["steps"] == 8
    assert body["spec"]["output"]["megapixels"] == 0.5
    assert body["spec"]["latentUpscale"]["enabled"] is True


def test_minimal_profile_rejects_unknown_mode(client_env) -> None:
    client, _ctx, _tmp = client_env
    assert client.get("/api/minimal/profile?mode=storyboard").status_code == 400


def test_validate_endpoint_returns_block(client_env) -> None:
    client, _ctx, _tmp = client_env
    response = client.post(
        "/api/validate",
        json={"spec": {"mode": "i2v", "firstFrame": "a.png", "output": {"frames": 1}}},
    )
    assert response.status_code == 200
    body = response.json()
    assert "V07_FIRSTLAST_MIN_FRAMES" in {issue["code"] for issue in body["issues"]}
    assert body["summary"]["ok"] is False


def test_validate_endpoint_exposes_window_plan(client_env) -> None:
    """The per-window prompt editor reads its window count from here."""
    client, _ctx, _tmp = client_env
    body = client.post(
        "/api/validate",
        json={
            "spec": {
                "mode": "long-video",
                "output": {"frames": 600},
                "memory": {"windowFrames": 141, "windowOverlap": 39},
                "prompt": {"text": "one beat"},
            }
        },
    ).json()
    plan = body["windowPlan"]
    assert plan["windows"] == 6
    assert plan["stepFrames"] == 102
    assert plan["beats"] == 1
    assert "V28_WINDOW_PROMPT_BEATS" in {issue["code"] for issue in body["issues"]}

    # Off-windowing modes report null so the editor hides the tab.
    plain = client.post("/api/validate", json={"spec": {"mode": "t2v"}}).json()
    assert plain["windowPlan"] is None


def test_command_preview_endpoint(client_env) -> None:
    client, _ctx, _tmp = client_env
    response = client.post(
        "/api/command/preview",
        json={
            "spec": {
                "mode": "image-16mp",
                "model": {"checkpoint": "image_int4.safetensors"},
                "prompt": {"text": "cat"},
            }
        },
    )
    assert response.status_code == 200
    preview = response.json()["preview"]
    assert preview["argv"][0] == "tela.exe"
    assert preview["argv"][1] == "render"
    assert "--prompt" in preview["argv"]


def test_models_endpoint_scans_root(client_env) -> None:
    client, _ctx, tmp_path = client_env
    model = tmp_path / "models" / "diffusion_models" / "h3_int4.safetensors"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"x" * 16)
    client.put("/api/settings", json={"patch": {"paths": {"models": str(tmp_path / "models")}}})
    response = client.post("/api/models/scan")
    assert response.status_code == 200
    roles = response.json()["models"]["roles"]
    assert roles["diffusion"][0]["name"] == "h3_int4.safetensors"
