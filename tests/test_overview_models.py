"""Overview model check must agree with the asset page.

``tela doctor`` is exercised through the shared ``fake_probe`` fixture, which
reports whatever models it likes; the catalog scans the injected root.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import server as server_module
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.jobprobe import stage_of
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT
from tests.test_server import TOKEN, fake_hardware


def _make_models(root: Path, *, diffusion: bool, text: bool) -> Path:
    (root / "diffusion_models").mkdir(parents=True, exist_ok=True)
    if diffusion:
        (root / "diffusion_models" / "h3-int4.safetensors").write_bytes(b"x" * 16)
    (root / "text_encoders").mkdir(parents=True, exist_ok=True)
    if text:
        (root / "text_encoders" / "qwen3vl.safetensors").write_bytes(b"x" * 16)
    return root


def _env(tmp_path: Path, monkeypatch) -> tuple[TestClient, AppContext]:
    monkeypatch.setenv("TELA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(server_module, "collect_hardware", fake_hardware)
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    settings.update({"paths": {"models": str(tmp_path / "models"), "output": str(tmp_path / "out")}})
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
    client = TestClient(create_app(ctx), client=LOOPBACK_CLIENT)
    client.get("/")
    return client, ctx


def test_bootstrap_reports_models_from_injected_root(tmp_path: Path, monkeypatch, fake_probe) -> None:
    _make_models(tmp_path / "models", diffusion=True, text=True)
    client, _ctx = _env(tmp_path, monkeypatch)

    doctor = client.get("/api/bootstrap").json()["doctor"]
    models = doctor["models"]
    assert models["ready"] is True
    assert models["source"] == "catalog"
    assert models["checkpoints"]  # truthy count for the overview row
    assert models["dir"] == str(tmp_path / "models")

    lead = next(check for check in doctor["checks"] if check["id"] == "models")
    assert lead["status"] == "ok"
    assert str(tmp_path / "models") in lead["detail"]


def test_doctor_overlays_catalog_verdict(tmp_path: Path, monkeypatch, fake_probe) -> None:
    _make_models(tmp_path / "models", diffusion=True, text=True)
    # The fixture doctor agrees that models exist, so no disagreement row is due.
    client, _ctx = _env(tmp_path, monkeypatch)

    data = client.get("/api/system/doctor").json()
    assert data["modelsReady"] is True
    assert data["modelsRoot"] == str(tmp_path / "models")
    lead = data["checks"][0]
    assert lead["id"] == "models" and lead["status"] == "ok"
    assert "扫描根" in lead["detail"]
    # MODELS_MISSING from doctor must not survive the catalog correction.
    assert all(issue["code"] != "MODELS_MISSING" for issue in data["issues"])


def test_doctor_disagreement_is_dropped_when_catalog_is_ready() -> None:
    """Catalog ready + doctor missing: catalog wins and no contradicting row.

    Showing a second "文本编码器缺失" line under a green "就绪" line made the
    overview contradict itself for a root whose files are plainly present.
    """
    doctor = {
        "available": True,
        "ok": True,
        "checks": [
            {"id": "gpu", "label": "GPU 与架构", "status": "ok", "detail": ""},
            {"id": "models", "label": "模型文件", "status": "warn", "detail": "0 个 DiT"},
        ],
        "models": {"dir": "C:/nothing", "checkpoints": [], "textEncoder": False},
        "issues": [{"code": "MODELS_MISSING", "severity": "warn", "message": "模型文件不完整"}],
    }
    catalog = {
        "root": "F:/Workspace/tela-models",
        "diffusionCopies": 1,
        "textEncoder": True,
        "vae": True,
        "ready": True,
    }
    data = server_module._with_models_check(doctor, catalog)
    assert data["modelsReady"] is True
    assert [check["id"] for check in data["checks"]] == ["models", "gpu"]
    assert data["checks"][0]["status"] == "ok"
    assert data["issues"] == []


def test_doctor_row_survives_when_catalog_reports_a_problem() -> None:
    """When the app itself finds nothing, doctor's view is still useful context."""
    doctor = {
        "available": True,
        "ok": True,
        "checks": [{"id": "gpu", "label": "GPU 与架构", "status": "ok", "detail": ""}],
        "models": {"dir": "C:/nothing", "checkpoints": [{}], "textEncoder": True},
        "issues": [],
    }
    catalog = {"root": "F:/empty", "diffusionCopies": 0, "textEncoder": False, "vae": False, "ready": False}
    data = server_module._with_models_check(doctor, catalog)
    assert data["modelsReady"] is False
    assert [check["id"] for check in data["checks"]] == ["models", "doctor_models", "gpu"]
    assert data["checks"][1]["label"].startswith("tela doctor")


def test_missing_models_still_warns(tmp_path: Path, monkeypatch, fake_probe) -> None:
    _make_models(tmp_path / "models", diffusion=False, text=False)
    client, _ctx = _env(tmp_path, monkeypatch)

    doctor = client.get("/api/bootstrap").json()["doctor"]
    assert doctor["models"]["ready"] is False
    lead = next(check for check in doctor["checks"] if check["id"] == "models")
    assert lead["status"] in {"warn", "error"}
    assert "尚未" in lead["detail"]


def test_bootstrap_doctor_available_without_prior_run(tmp_path: Path, monkeypatch, fake_probe) -> None:
    """First paint cannot depend on someone pressing 运行体检 first."""
    client, _ctx = _env(tmp_path, monkeypatch)
    payload = client.get("/api/bootstrap").json()
    assert payload["doctor"]["ranAt"] is not None
    assert payload["doctor"]["checks"]


@pytest.mark.parametrize(
    ("line", "phase"),
    [
        ("w4a4 self-contained (11.8 GB · loaded in 6.35 s · x.safetensors)", "loading"),
        ("text_encoder prefix=miss", "encoding"),
        ("stages prompt_ms=9538.3 sheet_ms=0.0 keyframe_ms=0.0 sound_ms=0.0", "encoding"),
        ("decode video_vae: minimax_h3_video_vae_int8_convrot.safetensors (ViT3DDecoder int8)", "decoding"),
        ("saved F:\\out\\real-fox.mp4", "saving"),
        ("render · render · 3.0 s at 0.10 MP · 7.9 s per output second", None),
    ],
)
def test_stage_of_real_tela_lines(line: str, phase: str | None) -> None:
    assert stage_of(line) == phase
