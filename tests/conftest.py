"""Shared fixtures for the Tela Desktop backend tests.

The tests never touch a real tela build or the GPU: ``run_capture`` is
replaced with a tiny fake that reads a ``version`` marker from the fake
``tela.exe`` file, and every writable path lives under ``tmp_path``.
"""

from __future__ import annotations

import hashlib
import hmac
import zipfile
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from app import engine as engine_module
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.netutil import is_loopback
from app.secrets import SecretStore
from app.server import AppContext, create_app
from app.services import EngineService


FAKE_ABI = 2

# 会话 cookie 只发给回环来源（见 app/auth.py），所以测试客户端必须像
# 「从本机发起的请求」。TestClient 的默认地址 "testclient" 不是回环地址，
# 用它就拿不到会话凭据了。
LOOPBACK_CLIENT = ("127.0.0.1", 50000)


def session_cookie(token: str) -> str:
    """The value the server puts into the ``tela_session`` cookie.

    The cookie holds a derivation of the token, never the token itself
    (see ``app/auth.py``), so tests that hand it to the client have to derive
    it the same way.
    """
    return hmac.new(token.encode("utf-8"), b"tela-session", hashlib.sha256).hexdigest()


def make_engine_zip(
    target: Path,
    version: str,
    *,
    nested: bool = True,
    payload: str = "x" * 256,
) -> Path:
    """Build a release-shaped zip containing a fake ``tela.exe``."""
    prefix = "tela-windows-x86_64/" if nested else ""
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(prefix + "tela.exe", version)
        zf.writestr(prefix + "share/model.gguf", payload)
        zf.writestr(prefix + "README.txt", "fake tela build")
    return target


@pytest.fixture()
def fake_probe(monkeypatch):
    """Patch engine probing so fake exe files report their own version."""

    def fake_run_capture(argv, *, timeout=30.0, env=None, cwd=None):  # noqa: ARG001
        exe = Path(argv[0])
        if len(argv) > 1 and argv[1] == "doctor":
            import json

            return 0, json.dumps(
                {
                    "ok": True,
                    "gpu": {
                        "ok": True,
                        "name": "NVIDIA GeForce RTX 5090",
                        "cc": 120,
                        "support": "supported",
                        "vram_total_mb": 32607,
                        "vram_free_mb": 30000,
                        "driver_version": 12080,
                        "runtime_version": 13050,
                        "max_resident_blocks": {"default": 12},
                    },
                    "models": {
                        "dir": "C:/models",
                        "checkpoints": ["h3.safetensors"],
                        "text_encoder": True,
                        "video_vae_enc": True,
                        "video_vae_dec": True,
                        "image_vae": "flux-vae.safetensors",
                        "audio_vae": True,
                    },
                    "media": {
                        "ffmpeg": True,
                        "ffprobe": True,
                        "version": "ffmpeg version 7.1 Copyright (c) 2000-2024",
                    },
                    "host": {"ram_total_mb": 65536, "ram_avail_mb": 50000},
                    "cache": {"dir": "C:/cache", "writable": True},
                }
            )
        try:
            marker = exe.read_text(encoding="utf-8").strip()
        except OSError:
            return 127, f"executable not found: {exe}"
        if marker == "broken":
            return 1, "boom: fake engine cannot start"
        return 0, f"tela {marker}\nabi {FAKE_ABI}\n"

    monkeypatch.setattr(engine_module, "run_capture", fake_run_capture)
    return fake_run_capture


@pytest.fixture()
def manager(tmp_path: Path, fake_probe) -> EngineManager:
    return EngineManager(root=tmp_path / "engines" / "tela")


def make_app_context(
    tmp_path: Path,
    *,
    bind_host: str = "127.0.0.1",
    secret: str | None = "",
    token: str = "test-token",
    port: int = 8800,
    allow_unreachable: bool = False,
) -> AppContext:
    """Build an ``AppContext`` for the auth / onboarding tests.

    ``secret=\"\"`` keeps the gate closed (the "no secret" cases); ``secret=None``
    lets ``create_app`` resolve one, including the generated + persisted path a
    non-loopback bind uses.

    A non-loopback bind with ``secret=\"\"`` cannot happen in production - main()
    always resolves or generates a secret - so it is rejected unless a test opts
    in explicitly (the contract-flags test that separates mandatory from required).
    """
    if not is_loopback(bind_host) and secret == "" and not allow_unreachable:
        raise AssertionError(
            "non-loopback bind with secret='' is unreachable in production; "
            "pass secret=None to exercise generation, or allow_unreachable=True "
            "when the test is about the contract flags."
        )
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    return AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=token,
        port=port,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
        bind_host=bind_host,
        access_secret=secret,
        secrets_store=SecretStore(tmp_path / "config" / "secrets.json"),
    )


def make_client(
    tmp_path: Path,
    *,
    bind_host: str = "127.0.0.1",
    secret: str | None = "",
    address: tuple[str, int] = LOOPBACK_CLIENT,
    token: str = "test-token",
    port: int = 8800,
    allow_unreachable: bool = False,
) -> TestClient:
    return TestClient(
        create_app(
            make_app_context(
                tmp_path,
                bind_host=bind_host,
                secret=secret,
                token=token,
                port=port,
                allow_unreachable=allow_unreachable,
            )
        ),
        client=address,
    )


def bootstrap_payload(
    client: TestClient, token: str = "test-token"
) -> dict:
    """Fetch ``/api/bootstrap`` with the script-style session header."""
    response = client.get("/api/bootstrap", headers={"X-Tela-Token": token})
    assert response.status_code == 200
    return response.json()
