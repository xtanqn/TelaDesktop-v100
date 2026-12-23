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
from app.spec import prepare_spec
from tests.conftest import LOOPBACK_CLIENT
from tests.test_server import TOKEN, fake_hardware

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000000020001e221bc330000000049454e44ae426082"
)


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
        port=8794,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
    )
    with TestClient(create_app(ctx), client=LOOPBACK_CLIENT) as client:
        client.get("/")
        yield client, ctx, tmp_path


def test_drafts_start_empty(client_env) -> None:
    client, _ctx, _tmp = client_env
    assert client.get("/api/specs").json() == {"drafts": []}


def test_draft_roundtrip(client_env) -> None:
    client, _ctx, _tmp = client_env
    put = client.put(
        "/api/specs/main",
        json={"spec": {"mode": "i2v", "prompt": {"text": "hi"}}, "title": "主草稿"},
    )
    assert put.status_code == 200
    body = put.json()["draft"]
    assert body["title"] == "主草稿"
    assert body["spec"]["mode"] == "i2v"
    # The server normalizes before persisting, so defaults are filled in.
    assert body["spec"]["output"]["frames"] == 73
    assert client.get("/api/specs/main").json()["draft"]["spec"]["prompt"]["text"] == "hi"
    listed = client.get("/api/specs").json()["drafts"]
    assert listed[0]["id"] == "main"
    assert listed[0]["mode"] == "i2v"
    assert client.delete("/api/specs/main").json()["ok"] is True
    assert client.get("/api/specs/main").status_code == 404


def test_draft_rejects_bad_id(client_env) -> None:
    client, _ctx, _tmp = client_env
    # Uppercase and reserved device names reach the handler but fail validation.
    assert client.put("/api/specs/Bad-Id", json={"spec": {"mode": "i2v"}}).status_code == 400
    assert client.put("/api/specs/CON", json={"spec": {"mode": "i2v"}}).status_code == 400
    assert client.get("/api/specs/Bad-Id").status_code == 400
    assert client.delete("/api/specs/Bad-Id").status_code == 400


def test_draft_never_escapes_specs_dir(client_env) -> None:
    """Path traversal in the draft id must not create files outside config/specs."""
    client, ctx, _tmp = client_env
    # Percent-encode so the HTTP client cannot normalize the segments away.
    # 405 means the request fell through to the static SPA mount, i.e. it never
    # reached a draft handler — that is a safe rejection too.
    for evil in ("%2e%2e", "%2e%2e%2fsettings", "%2e%2e%5csettings", "a%2f%2e%2e%2fb"):
        response = client.put(f"/api/specs/{evil}", json={"spec": {"mode": "i2v"}})
        assert response.status_code in {400, 404, 405}
    created = list(ctx.drafts.root.glob("*.json")) if ctx.drafts.root.is_dir() else []
    assert created == []
    assert not (ctx.drafts.root.parent / "settings.json").is_file()


def test_media_probe_and_preview(client_env) -> None:
    client, _ctx, tmp_path = client_env
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    picked = out / "ref.png"
    picked.write_bytes(PNG)
    assets = client.post("/api/media/probe", json={"paths": [str(picked)]}).json()["assets"]
    assert assets[0]["kind"] == "image"
    assert assets[0]["width"] == 1
    response = client.get("/api/media/preview", params={"path": str(picked)})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert response.headers.get("x-content-type-options") == "nosniff"


def test_media_preview_blocks_outside_roots(client_env) -> None:
    client, _ctx, tmp_path = client_env
    secret = tmp_path / "secret.png"
    secret.write_bytes(PNG)
    assert client.get("/api/media/preview", params={"path": str(secret)}).status_code == 403


def test_media_preview_blocks_non_media_in_root(client_env) -> None:
    client, _ctx, tmp_path = client_env
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    text = out / "app.log"
    text.write_text("secret", encoding="utf-8")
    assert client.get("/api/media/preview", params={"path": str(text)}).status_code == 403


def test_pick_remembers_paths(client_env, monkeypatch) -> None:
    client, _ctx, tmp_path = client_env
    picked = tmp_path / "picked.png"
    picked.write_bytes(PNG)
    monkeypatch.setattr(server_module, "pick_dialog", lambda *a, **k: [str(picked)])
    assert client.post("/api/fs/pick", json={"kind": "file"}).json()["paths"] == [str(picked)]
    assert client.get("/api/media/preview", params={"path": str(picked)}).status_code == 200


def test_pick_failure_is_reported_not_internal(client_env, monkeypatch) -> None:
    """A broken native dialog must surface an actionable message.

    Regression: the raised RuntimeError fell through to the generic handler,
    so the user only saw "发生未预期的错误" with no clue what happened.
    """

    def boom(*_args, **_kwargs):
        raise RuntimeError("access violation reading 0x00000000124F9660")

    client, _ctx, _tmp = client_env
    monkeypatch.setattr(server_module, "pick_dialog", boom)
    response = client.post("/api/fs/pick", json={"kind": "dir"})
    assert response.status_code == 500
    body = response.json()["error"]
    assert body["code"] == "HTTP_ERROR"
    assert "无法打开系统选择框" in body["message"]
    assert "access violation" in body["message"]


def test_draft_spec_rehydrates_preview(client_env) -> None:
    """A reference in a saved draft stays previewable after a restart."""
    client, ctx, tmp_path = client_env
    asset = tmp_path / "elsewhere.png"
    asset.write_bytes(PNG)
    client.put(
        "/api/specs/main",
        json={"spec": {"mode": "i2v", "refs": [{"path": str(asset), "kind": "image"}]}},
    )
    assert client.get("/api/media/preview", params={"path": str(asset)}).status_code == 200


def test_bootstrap_reports_workbench(client_env) -> None:
    client, _ctx, _tmp = client_env
    features = client.get("/api/bootstrap").json()["features"]
    # M1-B added the workbench; M1-C turned the runner on. Library stays M1-D.
    assert features["workbench"] is True
    assert features["generation"] is True
    assert features["library"] is True


# --- command export -----------------------------------------------------
def test_export_ps1_writes_runnable_script_and_prompt(client_env) -> None:
    client, _ctx, tmp_path = client_env
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    target = out / "run.ps1"

    response = client.post(
        "/api/command/export",
        json={
            "spec": {"mode": "i2v", "prompt": {"text": "summary: a cat"}, "output": {"dir": str(out), "frames": 73}},
            "format": "ps1",
            "path": str(target),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["path"] == str(target)
    assert response.json()["argvLength"] > 1

    raw = target.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "PowerShell 5.1 needs a UTF-8 BOM"
    text = target.read_text(encoding="utf-8-sig")
    assert "render" in text
    assert "--prompt" in text
    assert (out / "run.prompt.txt").read_text(encoding="utf-8") == "summary: a cat"
    # The script points at the real prompt file, not the preview placeholder.
    assert str(out / "run.prompt.txt") in text
    assert "<jobDir>" not in text


def test_export_bat_uses_utf8_without_bom(client_env) -> None:
    client, _ctx, tmp_path = client_env
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    target = out / "run.bat"

    response = client.post(
        "/api/command/export",
        json={"spec": {"mode": "t2v", "prompt": {"text": "summary: a cat"}}, "format": "bat", "path": str(target)},
    )
    assert response.status_code == 200, response.text
    raw = target.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"chcp 65001" in raw
    assert b"--prompt" in raw


def test_export_rejects_mismatched_extension_and_missing_dir(client_env) -> None:
    client, _ctx, tmp_path = client_env
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    assert (
        client.post(
            "/api/command/export",
            json={"spec": {"mode": "i2v"}, "format": "ps1", "path": str(out / "run.bat")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/command/export",
            json={"spec": {"mode": "i2v"}, "format": "ps1", "path": str(tmp_path / "missing" / "run.ps1")},
        ).status_code
        == 400
    )


def test_export_saved_job_uses_its_real_argv(client_env) -> None:
    client, ctx, tmp_path = client_env
    spec, _issues = prepare_spec({"mode": "i2v", "prompt": {"text": "summary: a cat"}})
    job = ctx.jobs.create(
        spec,
        title="export me",
        argv=["tela.exe", "render", "--prompt", "@C:/jobs/x/assets/prompt.txt", "--frames", "73"],
        display="tela.exe render",
    )
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{job['id']}.ps1"

    response = client.post("/api/command/export", json={"jobId": job["id"], "format": "ps1", "path": str(target)})
    assert response.status_code == 200, response.text
    text = target.read_text(encoding="utf-8-sig")
    assert "@C:/jobs/x/assets/prompt.txt" in text
    assert "--frames 73" in text or "--frames', '73" in text


def test_command_export_writes_storyboard_json_for_a_storyboard_spec(client_env) -> None:
    client, _ctx, tmp_path = client_env
    spec = {
        "mode": "storyboard",
        "output": {"dir": str(tmp_path), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}, {"prompt": "b"}]},
    }
    target = tmp_path / "board.ps1"
    response = client.post("/api/command/export", json={"spec": spec, "format": "ps1", "path": str(target)})
    assert response.status_code == 200, response.text
    assert (tmp_path / "board.storyboard.json").is_file()
    assert not (tmp_path / "board.prompt.txt").is_file()
    text = target.read_text(encoding="utf-8-sig")
    assert "--shots" in text
    assert "--prompt" not in text


def test_command_export_refuses_a_storyboard_without_shots(client_env) -> None:
    client, _ctx, tmp_path = client_env
    spec = {
        "mode": "storyboard",
        "output": {"dir": str(tmp_path), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": []},
    }
    target = tmp_path / "empty.ps1"
    response = client.post("/api/command/export", json={"spec": spec, "format": "ps1", "path": str(target)})
    assert response.status_code == 400
    assert "镜头" in response.json()["error"]["message"]
    assert not (tmp_path / "empty.storyboard.json").exists()
    assert not target.exists()


def test_command_export_refuses_a_storyboard_with_a_blank_shot(client_env) -> None:
    client, _ctx, tmp_path = client_env
    spec = {
        "mode": "storyboard",
        "output": {"dir": str(tmp_path), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}, {"prompt": "  "}]},
    }
    target = tmp_path / "blank.ps1"
    response = client.post("/api/command/export", json={"spec": spec, "format": "ps1", "path": str(target)})
    assert response.status_code == 400
    assert "第 2 镜" in response.json()["error"]["message"]
    assert not (tmp_path / "blank.storyboard.json").exists()
    assert not target.exists()


def test_command_export_names_a_storyboard_file_write_failure(client_env, monkeypatch) -> None:
    """The storyboard branch writes ``{stem}.storyboard.json``, not a prompt file.

    A real read-only directory is unreliable on Windows (and under the test
    sandbox), so the write itself is made to fail: the behavior under test is
    the message, not the filesystem.
    """

    def boom(_path, _data) -> None:
        raise OSError("boom")

    monkeypatch.setattr(server_module, "atomic_write_json", boom)
    client, _ctx, tmp_path = client_env
    spec = {
        "mode": "storyboard",
        "output": {"dir": str(tmp_path), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    target = tmp_path / "denied.ps1"
    response = client.post("/api/command/export", json={"spec": spec, "format": "ps1", "path": str(target)})
    assert response.status_code == 400
    detail = response.json()["error"]["message"]
    assert "故事板文件" in detail
    assert "prompt" not in detail
    assert not target.exists()


def test_command_export_ps1_header_names_the_storyboard_file(client_env) -> None:
    """The header must not claim prompt files when the shots file was written."""
    client, _ctx, tmp_path = client_env
    spec = {
        "mode": "storyboard",
        "output": {"dir": str(tmp_path), "frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    target = tmp_path / "board.ps1"
    response = client.post("/api/command/export", json={"spec": spec, "format": "ps1", "path": str(target)})
    assert response.status_code == 200, response.text
    text = target.read_text(encoding="utf-8-sig")
    assert "board.storyboard.json" in text
    assert "Prompt files are written next to this script." not in text


def test_command_export_ps1_header_keeps_prompt_wording_for_other_modes(client_env) -> None:
    """Non-storyboard exports keep the exact header they always had."""
    client, _ctx, tmp_path = client_env
    spec = {"mode": "t2v", "prompt": {"text": "summary: a cat"}, "output": {"dir": str(tmp_path), "frames": 73}}
    target = tmp_path / "run.ps1"
    response = client.post("/api/command/export", json={"spec": spec, "format": "ps1", "path": str(target)})
    assert response.status_code == 200, response.text
    text = target.read_text(encoding="utf-8-sig")
    assert "# Prompt files are written next to this script." in text


def test_validate_reports_a_blank_shot_prompt_once(client_env) -> None:
    """``prepare_spec`` notices and rule 30 both flag the shot; the UI shows one row."""
    client, _ctx, _tmp = client_env
    spec = {
        "mode": "storyboard",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}, {"prompt": "  "}]},
    }
    payload = client.post("/api/validate", json={"spec": spec}).json()
    hits = [i for i in payload["issues"] if i["code"] == "SHOT_PROMPT_MISSING"]
    assert len(hits) == 1
    assert hits[0]["field"] == "storyboard.shots.1.prompt"


def test_validate_and_preview_gate_stale_shot_notices_by_mode(client_env) -> None:
    """A non-storyboard spec may still carry ``storyboard.shots`` from a mode
    switch. The runner's enqueue gate ignores their findings, so the two HTTP
    endpoints must ignore them too — otherwise the workbench shows a block the
    queue would accept."""
    client, _ctx, _tmp = client_env
    spec = {
        "mode": "t2v",
        "model": {"checkpoint": "h3.safetensors"},
        "output": {"frames": 73},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "  "}]},
    }
    validated = client.post("/api/validate", json={"spec": spec}).json()
    assert not any(i["code"] == "SHOT_PROMPT_MISSING" for i in validated["issues"])
    previewed = client.post("/api/command/preview", json={"spec": spec}).json()
    assert not any(i["code"] == "SHOT_PROMPT_MISSING" for i in previewed["issues"])

