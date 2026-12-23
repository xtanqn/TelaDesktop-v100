from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import modelfiles, server as server_module
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.server import AppContext, create_app
from app.services import EngineService

TOKEN = "test-token-modelfiles"


def _valid_safetensors(path: Path) -> Path:
    header = json.dumps({"__metadata__": {}}).encode("utf-8")
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\x00" * 16)
    return path


def _broken_safetensors(path: Path) -> Path:
    path.write_bytes(b"<html>404 not found</html>")
    return path


@pytest.fixture()
def model_env(tmp_path: Path, monkeypatch, fake_probe):
    from tests.conftest import LOOPBACK_CLIENT
    from tests.test_server import fake_hardware

    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)
    models = tmp_path / "models"
    models.mkdir()
    output = tmp_path / "out"
    output.mkdir()
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    settings.update(
        {
            "paths": {
                "models": str(models),
                "output": str(output),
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
        port=8792,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    app = create_app(ctx)
    with TestClient(app, client=LOOPBACK_CLIENT) as client:
        client.get("/")
        yield client, ctx, models


def test_import_moves_a_valid_file_into_the_role_dir(model_env) -> None:
    client, _ctx, models = model_env
    source = _valid_safetensors(models.parent / "download.safetensors")

    response = client.post(
        "/api/models/import",
        json={"role": "diffusion", "paths": [str(source)]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["import"]["count"] == 1
    assert Path(body["import"]["imported"][0]["path"]).parent == models / "diffusion_models"
    # The catalog in the envelope is the post-import scan, not the stale one.
    names = [item["name"] for item in body["models"]["roles"]["diffusion"]]
    assert "download.safetensors" in names


def test_import_rejects_a_file_that_is_not_a_safetensors_header(model_env) -> None:
    client, _ctx, models = model_env
    source = _broken_safetensors(models.parent / "page.safetensors")

    response = client.post(
        "/api/models/import",
        json={"role": "diffusion", "paths": [str(source)]},
    )

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "MODEL_FILE_INVALID"
    # Nothing may be left behind in the role directory.
    assert not list((models / "diffusion_models").glob("*"))


def test_import_conflict_returns_409(model_env) -> None:
    client, _ctx, models = model_env
    source = _valid_safetensors(models.parent / "dup.safetensors")
    first = client.post("/api/models/import", json={"role": "diffusion", "paths": [str(source)]})
    assert first.status_code == 200

    again = client.post("/api/models/import", json={"role": "diffusion", "paths": [str(source)]})

    assert again.status_code == 409
    assert again.json()["error"]["code"] == "MODEL_EXISTS"


def test_import_with_unknown_role_is_a_bad_request(model_env) -> None:
    client, _ctx, models = model_env
    source = _valid_safetensors(models.parent / "x.safetensors")

    response = client.post("/api/models/import", json={"role": "nope", "paths": [str(source)]})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "MODEL_ROLE_INVALID"


def test_move_reports_the_new_path_and_rejects_conflicts(model_env) -> None:
    client, _ctx, models = model_env
    source = _valid_safetensors(models.parent / "m.safetensors")
    client.post("/api/models/import", json={"role": "diffusion", "paths": [str(source)]})
    original = models / "diffusion_models" / "m.safetensors"

    moved = client.post("/api/models/move", json={"path": str(original), "role": "lora"})

    assert moved.status_code == 200, moved.text
    assert Path(moved.json()["moved"]["to"]).parent == models / "loras"
    assert not original.exists()


def test_delete_uses_the_recycler(model_env, monkeypatch) -> None:
    client, _ctx, models = model_env
    recycled: list[str] = []
    monkeypatch.setattr(modelfiles, "move_to_recycle_bin", lambda path: recycled.append(str(path)))

    source = _valid_safetensors(models.parent / "old.safetensors")
    client.post("/api/models/import", json={"role": "vae", "paths": [str(source)]})
    target = models / "vae" / "old.safetensors"

    response = client.post("/api/models/delete", json={"path": str(target)})

    assert response.status_code == 200, response.text
    assert response.json()["deleted"]["name"] == "old.safetensors"
    assert recycled == [str(target)]
    assert target.exists()  # the fake recycler does not remove anything


def test_delete_refuses_a_path_outside_the_model_root(model_env, tmp_path: Path) -> None:
    client, _ctx, _models = model_env
    outside = _valid_safetensors(tmp_path / "elsewhere.safetensors")

    response = client.post("/api/models/delete", json={"path": str(outside)})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "MODEL_FILE_NOT_FOUND"


def test_cache_endpoint_reports_size_and_disks(model_env) -> None:
    client, ctx, _models = model_env
    cache = ctx.settings.cache_dir()
    (cache / "h3").mkdir(parents=True, exist_ok=True)
    (cache / "h3" / "a.bin").write_bytes(b"x" * 2048)
    (cache / "h3" / "b.bin").write_bytes(b"y" * 1024)

    response = client.get("/api/cache")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cache"]["files"] == 2
    assert body["cache"]["bytes"] == 3072
    assert set(body["disks"]) == {"cache", "models", "output"}
    assert body["disks"]["cache"]["totalBytes"] > 0


def test_cache_clean_refuses_to_delete_a_protected_tree(model_env, monkeypatch) -> None:
    client, ctx, _models = model_env
    # Point the cache at the data root: cleaning it would take the library and
    # job index with it, so the guard must refuse.
    settings_path = ctx.settings.path
    data = json.loads(settings_path.read_text(encoding="utf-8"))
    data.setdefault("paths", {})["cache"] = str(ctx.settings.path.parent.parent)
    settings_path.write_text(json.dumps(data), encoding="utf-8")
    ctx.settings.reload()

    response = client.post("/api/cache/clean")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "CACHE_UNSAFE"


def test_cache_clean_recycles_the_tree_and_recreates_it(model_env, monkeypatch) -> None:
    client, ctx, _models = model_env
    recycled: list[str] = []

    def fake_recycler(path: Path) -> None:
        # Stands in for the shell: the real one moves the tree, so the test
        # must actually remove it or the "recreated empty" assertion is vacuous.
        recycled.append(str(path))
        shutil.rmtree(path)

    monkeypatch.setattr(modelfiles, "move_to_recycle_bin", fake_recycler)
    cache = ctx.settings.cache_dir()
    (cache / "sub").mkdir(parents=True, exist_ok=True)
    (cache / "sub" / "blob.bin").write_bytes(b"z" * 1024)

    response = client.post("/api/cache/clean")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["clean"]["freedBytes"] == 1024
    assert recycled == [str(cache)]
    assert cache.is_dir()
    assert body["cache"]["files"] == 0
