"""API tests for the model download centre."""

from __future__ import annotations

import json
import time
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
from tests.hub_server import FakeHub
from tests.test_server import TOKEN, fake_hardware


MANIFEST = {
    "schema": 1,
    "models": [
        {
            "id": "dit-a",
            "role": "diffusion",
            "label": "DiT A",
            "repo": "owner/repo",
            "file": "dit/a.safetensors",
            "target": "diffusion_models",
            "sizeBytes": 10,
        },
        {
            "id": "text-b",
            "role": "text_encoder",
            "label": "Text B",
            "repo": "owner/repo",
            "file": "text_encoders/b.safetensors",
            "target": "text_encoders",
            "sizeBytes": 12,
        },
        {
            "id": "vae-c",
            "role": "vae",
            "label": "VAE C",
            "repo": "owner/repo",
            "file": "vae/c.safetensors",
            "target": "vae",
            "sizeBytes": 8,
        },
    ],
    "packs": {
        "minimal": {"label": "极简包", "modelIds": ["dit-a", "vae-c"]},
        "standard": {"label": "标准包", "modelIds": ["dit-a", "text-b", "vae-c"]},
    },
}


def _wait(client: TestClient, model_id: str, states: set[str], timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        status = client.get("/api/models/downloads").json()["downloads"]
        last = next(item for item in status["models"] if item["id"] == model_id)
        if last["state"] in states:
            return last
        time.sleep(0.05)
    raise AssertionError(f"{model_id} never reached {states}; last={last}")


@pytest.fixture()
def env(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(MANIFEST), encoding="utf-8")
    monkeypatch.setattr(server_module.paths, "models_manifest_path", lambda: manifest)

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
        port=8795,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.get("/")
        yield client, ctx, tmp_path


def test_downloads_status_shape(env) -> None:
    client, _ctx, _tmp = env
    body = client.get("/api/models/downloads").json()["downloads"]
    ids = [item["id"] for item in body["models"]]
    assert ids == ["dit-a", "text-b", "vae-c"]
    assert body["concurrency"] == 2
    assert body["endpoint"] == "https://huggingface.co"
    assert all(item["state"] == "missing" for item in body["models"])
    pack = next(item for item in body["packs"] if item["id"] == "minimal")
    assert pack["missingCount"] == 2
    assert pack["missingBytes"] == 18


def test_downloads_start_and_complete(env, monkeypatch) -> None:
    client, ctx, tmp_path = env
    with FakeHub() as hub:
        hub.add("/owner/repo/resolve/main/dit/a.safetensors", b"0123456789")
        ctx.settings.update({"download": {"mirror": hub.endpoint}})
        started = client.post("/api/models/downloads", json={"modelIds": ["dit-a"]}).json()
        assert started["downloads"]["models"][0]["state"] in {"running", "queued"}
        done = _wait(client, "dit-a", {"complete"})
        assert done["verified"] == "md5"
        assert Path(done["path"]).read_bytes() == b"0123456789"
        # The file is now listed by the catalog scan too.
        catalog = client.get("/api/models").json()["models"]
        assert any(item["name"] == "a.safetensors" for item in catalog["roles"]["diffusion"])


def test_downloads_start_by_pack(env, monkeypatch) -> None:
    client, ctx, _tmp = env
    with FakeHub() as hub:
        hub.add("/owner/repo/resolve/main/dit/a.safetensors", b"a" * 10)
        hub.add("/owner/repo/resolve/main/vae/c.safetensors", b"c" * 8)
        ctx.settings.update({"download": {"mirror": hub.endpoint}})
        client.post("/api/models/downloads", json={"pack": "minimal"})
        _wait(client, "dit-a", {"complete"})
        c = _wait(client, "vae-c", {"complete"})
        assert c["state"] == "complete"
        # Not part of the pack, so it was never requested.
        text = _wait(client, "text-b", {"missing"})
        assert text["state"] == "missing"


def test_downloads_unknown_pack_is_404(env) -> None:
    client, _ctx, _tmp = env
    response = client.post("/api/models/downloads", json={"pack": "nope"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "MODEL_NOT_FOUND"


def test_downloads_empty_selection_is_400(env) -> None:
    client, _ctx, _tmp = env
    response = client.post("/api/models/downloads", json={"modelIds": []})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "MODEL_IDS_EMPTY"


def test_downloads_failure_is_reported(env) -> None:
    client, ctx, _tmp = env
    with FakeHub() as hub:
        # No file registered: every request 404s.
        ctx.settings.update({"download": {"mirror": hub.endpoint}})
        client.post("/api/models/downloads", json={"modelIds": ["text-b"]})
        failed = _wait(client, "text-b", {"failed"})
        assert "404" in failed["message"]
        assert failed["error"]["code"] == "MODEL_DOWNLOAD_HTTP"


def test_downloads_cancel_queued(env) -> None:
    client, ctx, _tmp = env
    with FakeHub() as hub:
        hub.add("/owner/repo/resolve/main/dit/a.safetensors", b"x" * 2000)
        hub.add("/owner/repo/resolve/main/text_encoders/b.safetensors", b"b" * 1400)
        hub.add("/owner/repo/resolve/main/vae/c.safetensors", b"c" * 900)
        ctx.settings.update({"download": {"mirror": hub.endpoint}})
        started = client.post("/api/models/downloads", json={"modelIds": ["dit-a", "text-b", "vae-c"]})
        models = {item["id"]: item["state"] for item in started.json()["downloads"]["models"]}
        # Only two files may transfer at once; the third waits in the queue.
        assert models["vae-c"] == "queued"
        client.post("/api/models/downloads/vae-c/cancel")
        cancelled = _wait(client, "vae-c", {"cancelled"})
        assert cancelled["message"] == "已取消下载"
        client.post("/api/models/downloads/cancel-all")


def test_downloads_pause_and_resume(env, monkeypatch) -> None:
    client, ctx, tmp_path = env
    with FakeHub() as hub:
        hub.add("/owner/repo/resolve/main/dit/a.safetensors", b"p" * 1500)
        ctx.settings.update({"download": {"mirror": hub.endpoint}})
        # Hub waits before the body so the pause lands while the worker is
        # blocked in a read; the hub itself is fast afterwards.
        hub.throttle = 0.4
        downloader_module = __import__("app.downloader", fromlist=["ModelDownloader"])
        saved_init = downloader_module.ModelDownloader.__init__

        def fast_progress(self, **kwargs):
            kwargs["progress_interval"] = 0.0
            saved_init(self, **kwargs)

        monkeypatch.setattr(downloader_module.ModelDownloader, "__init__", fast_progress)
        started = client.post("/api/models/downloads", json={"modelIds": ["dit-a"]}).json()["downloads"]
        first = next(item for item in started["models"] if item["id"] == "dit-a")
        assert first["state"] == "running"
        time.sleep(0.15)
        client.post("/api/models/downloads/dit-a/pause")
        paused = _wait(client, "dit-a", {"paused"}, timeout=10.0)
        assert paused["state"] == "paused"
        # Resuming is just starting it again; it finishes from the partial.
        client.post("/api/models/downloads", json={"modelIds": ["dit-a"]})
        done = _wait(client, "dit-a", {"complete"})
        assert Path(done["path"]).read_bytes() == b"p" * 1500


def test_downloads_pause_unknown_model_is_404(env) -> None:
    client, _ctx, _tmp = env
    response = client.post("/api/models/downloads/nope/pause")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "MODEL_NOT_FOUND"


def test_bootstrap_advertises_downloads(env) -> None:
    client, _ctx, _tmp = env
    assert client.get("/api/bootstrap").json()["features"]["downloads"] is True


def test_validate_offers_download_for_missing_models(env) -> None:
    client, _ctx, _tmp = env
    body = client.post("/api/validate", json={"spec": {"mode": "ref2va-swap"}}).json()
    plan = body["downloads"]
    assert plan, "validation should carry the manifest plan"
    assert "dit-a" in [item["id"] for item in plan["missing"]]
    missing_issues = [issue for issue in body["issues"] if issue["code"] == "V22_MODEL_MISSING"]
    assert missing_issues
    # A manifest-known missing model offers the download centre, not just settings.
    assert any(issue["fix"]["kind"] == "download" for issue in missing_issues)
    assert all(issue["fix"]["route"] == "#/assets/downloads" for issue in missing_issues)


def test_validate_plan_clears_once_file_exists(env) -> None:
    client, _ctx, tmp_path = env
    target = tmp_path / "models" / "diffusion_models" / "a.safetensors"
    target.parent.mkdir(parents=True)
    with target.open("wb") as handle:
        handle.truncate(64 * 1024 * 1024)
    body = client.post("/api/validate", json={"spec": {"mode": "ref2va-swap"}}).json()
    assert "dit-a" not in [item["id"] for item in body["downloads"]["missing"]]
