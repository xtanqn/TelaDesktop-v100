"""tela serve lifecycle tests (no GPU, no real engine)."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest

from app.config import SettingsStore
from app.serve import ServeError, ServeManager


class FakeProcess:
    """Minimal ``subprocess.Popen`` stand-in."""

    def __init__(self, pid: int = 999_999) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self.killed = False

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        return int(self.returncode or 0)

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


@pytest.fixture()
def settings(tmp_path: Path) -> SettingsStore:
    models = tmp_path / "models"
    (models / "diffusion_models").mkdir(parents=True)
    (models / "diffusion_models" / "demo.safetensors").write_bytes(b"fake")
    store = SettingsStore(tmp_path / "config" / "settings.json")
    store.update({"paths": {"models": str(models)}, "serve": {"port": 8765, "allowLan": False}})
    return store


@pytest.fixture()
def engine(tmp_path: Path) -> dict[str, Any]:
    exe = tmp_path / "engine" / "bin" / "tela.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("fake tela", encoding="utf-8")
    (exe.parent.parent / "presets").mkdir()
    (exe.parent.parent / "presets" / "default.txt").write_text("--steps 4", encoding="utf-8")
    return {"exePath": str(exe), "version": "0.5.18"}


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def make_manager(
    settings: SettingsStore,
    engine: dict[str, Any],
    *,
    process: FakeProcess | None = None,
    health: dict[str, Any] | None = None,
    allow_lan: bool = False,
    probe: Any | None = None,
    monitor_interval: float = 60.0,
) -> tuple[ServeManager, list[list[str]]]:
    process = process or FakeProcess()
    calls: list[list[str]] = []
    payload = health or {
        "ok": True,
        "ready": True,
        "status": "ok",
        "version": "0.5.18",
        "vram_free_mb": 20000,
        "vram_total_mb": 32000,
    }

    def fake_popen(argv: list[str], **kwargs: Any) -> FakeProcess:  # noqa: ARG001
        calls.append(list(argv))
        return process

    manager = ServeManager(
        settings,
        None,
        engine_provider=lambda: engine,
        allow_lan_provider=lambda: allow_lan,
        popen=fake_popen,
        probe=probe or (lambda port: dict(payload)),  # noqa: ARG005
        log_dir=settings.path.parent / "logs",
        monitor_interval=monitor_interval,
    )
    return manager, calls


def test_start_builds_argv_and_reaches_ready(settings: SettingsStore, engine: dict[str, Any]) -> None:
    manager, calls = make_manager(settings, engine)
    port = free_port()
    checkpoint = str(settings.models_dir() / "diffusion_models" / "demo.safetensors")

    status = manager.start(
        {
            "checkpoint": checkpoint,
            "port": port,
            "crf": 18,
            "pixFmt": "yuv444p",
            "preloadCodecs": False,
            "quant": "dit=w4a8",
        },
        wait=True,
    )

    assert status["state"] == "ready"
    assert status["ready"] is True
    assert status["pid"] == 999_999
    assert status["port"] == port
    assert status["checkpoint"] == checkpoint
    assert status["vram"]["freeMb"] == 20000
    argv = calls[0]
    assert argv[:2] == [engine["exePath"], "serve"]
    assert argv[argv.index("--listen") + 1] == f"127.0.0.1:{port}"
    assert argv[argv.index("--checkpoint") + 1] == checkpoint
    assert argv[argv.index("--quant") + 1] == "dit=w4a8"
    assert argv[argv.index("--crf") + 1] == "18"
    assert argv[argv.index("--pix-fmt") + 1] == "yuv444p"
    assert argv[argv.index("--preload-codecs") + 1] == "off"

    manager.shutdown()


def test_start_rejects_checkpoint_and_preset_together(
    settings: SettingsStore, engine: dict[str, Any]
) -> None:
    manager, calls = make_manager(settings, engine)
    checkpoint = str(settings.models_dir() / "diffusion_models" / "demo.safetensors")
    preset = str(Path(engine["exePath"]).parent.parent / "presets" / "default.txt")
    with pytest.raises(ServeError) as caught:
        manager.start({"checkpoint": checkpoint, "preset": preset, "port": free_port()})
    assert caught.value.code == "SERVE_INVALID"
    assert calls == []


def test_start_rejects_occupied_port(settings: SettingsStore, engine: dict[str, Any]) -> None:
    manager, _calls = make_manager(settings, engine)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = int(sock.getsockname()[1])
        with pytest.raises(ServeError) as caught:
            manager.start({"port": port})
    assert caught.value.code == "SERVE_PORT_IN_USE"


def test_start_rejects_missing_checkpoint(settings: SettingsStore, engine: dict[str, Any]) -> None:
    manager, _calls = make_manager(settings, engine)
    with pytest.raises(ServeError) as caught:
        manager.start({"checkpoint": "nope.safetensors", "port": free_port()})
    assert caught.value.code == "SERVE_INVALID"


def test_extra_args_cannot_override_managed_flags(
    settings: SettingsStore, engine: dict[str, Any]
) -> None:
    manager, _calls = make_manager(settings, engine)
    with pytest.raises(ServeError) as caught:
        manager.start({"port": free_port(), "extraArgs": ["--listen", "0.0.0.0:1"]})
    assert caught.value.code == "SERVE_INVALID"


def test_lan_requires_setting_and_confirmation(settings: SettingsStore, engine: dict[str, Any]) -> None:
    manager, _calls = make_manager(settings, engine, allow_lan=False)
    with pytest.raises(ServeError) as caught:
        manager.start({"port": free_port(), "lan": True, "lanConfirmed": True})
    assert caught.value.code == "SERVE_LAN_DISABLED"

    manager2, _calls2 = make_manager(settings, engine, allow_lan=True)
    with pytest.raises(ServeError) as caught2:
        manager2.start({"port": free_port(), "lan": True, "lanConfirmed": False})
    assert caught2.value.code == "SERVE_LAN_CONFIRM"


def test_free_reports_vram_delta(settings: SettingsStore, engine: dict[str, Any]) -> None:
    readings = iter(
        [
            {"ready": True, "vram_free_mb": 19000, "vram_total_mb": 32000},
            {"ready": True, "vram_free_mb": 28000, "vram_total_mb": 32000},
        ]
    )

    def probe(port: int) -> dict[str, Any]:  # noqa: ARG001
        try:
            return dict(next(readings))
        except StopIteration:
            return {"ready": True, "vram_free_mb": 28000, "vram_total_mb": 32000}

    manager, _calls = make_manager(settings, engine, probe=probe)
    manager.start({"port": free_port()}, wait=True)
    manager._request = lambda *args, **kwargs: (200, {"ok": True}, "")  # type: ignore[method-assign]

    result = manager.free()

    assert result["freedMb"] == 9000
    assert result["after"]["freeMb"] == 28000
    assert result["serve"]["state"] == "ready"
    manager.shutdown()


def test_monitor_marks_failed_when_process_exits(
    settings: SettingsStore, engine: dict[str, Any]
) -> None:
    process = FakeProcess()
    manager, _calls = make_manager(settings, engine, process=process)
    manager.start({"port": free_port()}, wait=True)

    process.returncode = 1
    manager._monitor_once()

    status = manager.status()
    assert status["state"] == "failed"
    assert status["error"]["code"] == "SERVE_EXITED"


def test_monitor_degrades_after_repeated_health_failures(
    settings: SettingsStore, engine: dict[str, Any]
) -> None:
    healthy = {"ready": True, "vram_free_mb": 20000, "vram_total_mb": 32000}
    manager, _calls = make_manager(settings, engine, health=healthy)
    manager.start({"port": free_port()}, wait=True)

    manager._probe_override = lambda port: {"ready": False}  # noqa: ARG005
    for _ in range(3):
        manager._monitor_once()

    assert manager.status()["state"] == "degraded"
    manager.shutdown()


def test_stop_returns_to_stopped(
    settings: SettingsStore, engine: dict[str, Any]
) -> None:
    manager, _calls = make_manager(settings, engine)
    manager.start({"port": free_port()}, wait=True)

    status = manager.stop(reason="test")

    assert status["state"] == "stopped"
    assert status["url"] == ""
    assert status["pid"] is None
    assert manager.is_running() is False


def test_log_tail_reads_child_output(
    settings: SettingsStore, engine: dict[str, Any], tmp_path: Path
) -> None:
    manager, _calls = make_manager(settings, engine)
    manager.start({"port": free_port()}, wait=True)
    with manager._lock:
        path = manager._log_path
    assert path is not None
    path.write_text("first\nsecond\n", encoding="utf-8")

    result = manager.log_tail(lines=1)

    assert result["lines"] == ["second"]
    assert result["path"] == str(path)
    manager.shutdown()
