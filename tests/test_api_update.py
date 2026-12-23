"""HTTP surface for the desktop client self-update."""

from __future__ import annotations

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
from app.updater import AppUpdater, UpdateError
from tests.conftest import LOOPBACK_CLIENT
from tests.hub_server import FakeHub
from tests.test_server import TOKEN, fake_hardware
from tests.test_updater import make_release

pytestmark = pytest.mark.usefixtures("fake_probe")


@pytest.fixture()
def update_env(tmp_path: Path, monkeypatch, fake_probe):
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    service = EngineService(engine, bus)
    updater = AppUpdater(
        current_version="0.7.1",
        download_dir=tmp_path / "updates",
        installable_provider=lambda: (True, ""),
    )
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=service,
        token=TOKEN,
        port=8795,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
        updater=updater,
    )
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.get("/")  # session cookie
        yield client, ctx, tmp_path


def wait_state(client: TestClient, wanted: set[str], timeout: float = 6.0) -> dict:
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        last = client.get("/api/app/update").json()
        if last["update"]["state"] in wanted:
            return last
        time.sleep(0.05)
    raise AssertionError(f"update did not reach {wanted}: {last}")


def test_update_state_is_idle_without_a_check(update_env) -> None:
    client, _ctx, _tmp = update_env
    payload = client.get("/api/app/update").json()
    assert payload["check"] is None
    assert payload["update"]["state"] == "idle"
    assert payload["update"]["installable"] is True
    assert payload["update"]["current"] == "0.7.1"


def test_check_then_cached_state(update_env) -> None:
    client, ctx, _tmp = update_env
    ctx.updater._fetch_release = lambda: make_release()  # type: ignore[method-assign]
    response = client.post("/api/app/update/check", json={"force": True})
    assert response.status_code == 200
    check = response.json()["check"]
    assert check["latest"] == "0.8.0"
    assert check["updateAvailable"] is True
    assert check["asset"]["name"] == "TelaDesktop-Setup-0.8.0.exe"

    cached = client.get("/api/app/update").json()["check"]
    assert cached["latest"] == "0.8.0"
    assert cached["updateAvailable"] is True

    # A cached check must not hit the network again.
    ctx.updater._fetch_release = lambda: (_ for _ in ()).throw(AssertionError("network"))  # type: ignore[method-assign]
    again = client.post("/api/app/update/check", json={"force": False})
    assert again.status_code == 200
    assert again.json()["check"]["latest"] == "0.8.0"


def test_check_offline_is_502(update_env) -> None:
    client, ctx, _tmp = update_env

    def boom():
        raise UpdateError("UPDATE_OFFLINE", "无法连接 GitHub", "offline")

    ctx.updater._fetch_release = boom  # type: ignore[method-assign]
    response = client.post("/api/app/update/check", json={"force": True})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "UPDATE_OFFLINE"


def test_download_then_install(update_env) -> None:
    client, ctx, tmp_path = update_env
    payload = b"setup" * 700
    with FakeHub() as hub:
        hub.add("/TelaDesktop-Setup-0.8.0.exe", payload)
        release = make_release(url=hub.endpoint + "/TelaDesktop-Setup-0.8.0.exe", data=payload)
        ctx.updater._fetch_release = lambda: release  # type: ignore[method-assign]
        ctx.updater.check(force=True)

        started = client.post("/api/app/update/download")
        assert started.status_code == 200
        assert started.json()["update"]["state"] == "running"

        done = wait_state(client, {"succeeded", "failed"})
        state = done["update"]
        assert state["state"] == "succeeded", state
        assert state["downloadReady"] is True
        assert Path(state["setupPath"]).read_bytes() == payload
        assert state["pct"] == 100.0

    launched: list[str] = []
    ctx.updater.prepare_apply = lambda **_kwargs: {  # type: ignore[method-assign]
        "script": str(tmp_path / "apply-update.ps1"),
        "setup": state["setupPath"],
        "exe": str(tmp_path / "TelaDesktop.exe"),
        "log": str(tmp_path / "apply.log"),
    }
    ctx.updater.launch_apply = lambda script: launched.append(str(script))  # type: ignore[method-assign]
    ctx.exit_callback = lambda: None

    response = client.post("/api/app/update/install")
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["ok"] is True
    assert result["restarting"] is True
    assert launched
    assert client.get("/api/app/update").json()["update"]["state"] == "installing"


def test_install_is_blocked_while_a_job_is_active(update_env, monkeypatch) -> None:
    client, ctx, _tmp = update_env
    ctx.app_update._state.update({"state": "succeeded", "downloadReady": True, "setupPath": "x"})
    monkeypatch.setattr(ctx.runner, "active_job_id", lambda: "job-1")
    response = client.post("/api/app/update/install")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "UPDATE_BUSY"


def test_install_requires_a_download(update_env) -> None:
    client, ctx, _tmp = update_env
    ctx.exit_callback = lambda: None
    response = client.post("/api/app/update/install")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "UPDATE_NOT_READY"


def test_install_rejects_headless_entry_point(update_env) -> None:
    client, ctx, tmp_path = update_env
    setup = tmp_path / "updates" / "0.8.0" / "TelaDesktop-Setup-0.8.0.exe"
    setup.parent.mkdir(parents=True)
    setup.write_bytes(b"setup")
    ctx.app_update._state.update(
        {"state": "succeeded", "downloadReady": True, "setupPath": str(setup)}
    )
    response = client.post("/api/app/update/install")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "UPDATE_UNSUPPORTED"
