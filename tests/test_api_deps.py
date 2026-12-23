from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import deps as deps_module
from app import paths
from app import server as server_module
from app.config import SettingsStore
from app.depservice import DependencyService
from app.deps import DependencyManager
from app.engine import EngineManager
from app.events import EventBus
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT, session_cookie

TOKEN = "test-token"


def _fake_run(argv, **_kwargs):
    name = Path(argv[0]).name.lower()
    if name == "llama-server.exe":
        if argv[1] == "--version":
            return 0, "version: 1.1.1 (build 13171, commit x)\n"
        return 0, "Available devices:\n  CUDA0: NVIDIA GeForce RTX 5090\n"
    if name == "ffmpeg.exe":
        return 0, "ffmpeg version 8.0.1-full_build\n"
    if name == "ffprobe.exe":
        return 0, "ffprobe version 8.0.1-full_build\n"
    return 127, "not found"


@pytest.fixture()
def api(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", lambda *_a, **_k: {})
    monkeypatch.setattr(deps_module, "_common_llama_paths", lambda: [])
    monkeypatch.setattr(deps_module, "_common_ffmpeg_paths", lambda: [])
    monkeypatch.setattr(paths, "llama_tools_dir", lambda: tmp_path / "tools" / "llama")
    monkeypatch.setattr(paths, "ffmpeg_tools_dir", lambda: tmp_path / "tools" / "ffmpeg")
    monkeypatch.setattr(paths, "ffmpeg_bin_dir", lambda: tmp_path / "tools" / "ffmpeg" / "bin")

    settings = SettingsStore(tmp_path / "config" / "settings.json")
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
    ctx.deps = DependencyManager(
        settings,
        which=lambda _name: None,
        run=_fake_run,
        env={},
        hardware_provider=lambda: {"driverCudaCeiling": "13.1"},
    )
    ctx.depservice = DependencyService(ctx.deps, bus)
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.cookies.set("tela_session", session_cookie(TOKEN))
        yield client, ctx, tmp_path


def test_deps_shape(api) -> None:
    client, _ctx, _tmp = api
    response = client.get("/api/deps")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"deps", "install"}
    assert body["deps"]["llama"]["state"] == "missing"
    assert body["deps"]["ffmpeg"]["required"] is True
    assert body["install"]["busy"] is False


def test_install_unknown_dependency(api) -> None:
    client, _ctx, _tmp = api
    response = client.post("/api/deps/install", json={"name": "nope"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "DEP_NOT_FOUND"


def test_install_already_installed_requires_force(api) -> None:
    client, _ctx, tmp_path = api
    build = tmp_path / "tools" / "llama" / "b13171"
    build.mkdir(parents=True)
    (build / "llama-server.exe").write_text("fake", encoding="utf-8")

    response = client.post("/api/deps/install", json={"name": "llama"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "DEP_ALREADY_INSTALLED"


def test_uninstall_managed_ffmpeg(api) -> None:
    client, _ctx, tmp_path = api
    bin_dir = tmp_path / "tools" / "ffmpeg" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "ffmpeg.exe").write_text("fake", encoding="utf-8")
    (bin_dir / "ffprobe.exe").write_text("fake", encoding="utf-8")

    response = client.delete("/api/deps/ffmpeg")
    assert response.status_code == 200
    assert not bin_dir.exists()
    assert response.json()["deps"]["ffmpeg"]["state"] == "missing"


def test_bootstrap_includes_dependency_snapshot(api) -> None:
    client, _ctx, _tmp = api
    body = client.get("/api/bootstrap").json()
    assert "deps" in body
    assert "depInstall" in body
    assert "llama" in body["deps"]
