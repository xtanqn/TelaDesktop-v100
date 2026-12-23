"""鉴权重构的单测：会话凭据与局域网口令门。

覆盖 AUTH_REFACTOR_PLAN.md §6 列出的 14 条：会话 cookie 不再是令牌本身、
远端来源拿不到会话凭据、口令 cookie 不泄露口令、非回环绑定强制口令、
``--dev`` 与非回环地址互斥、访问信息端点的可见性等。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from pathlib import Path

from fastapi.testclient import TestClient

from app import main as main_mod
from app.auth import (
    AccessGate,
    SessionAuth,
    is_loopback_host,
    resolve_access_secret,
    secret_fingerprint,
)
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.secrets import SecretStore
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import LOOPBACK_CLIENT, make_app_context, make_client

TOKEN = "test-token"
SECRET = "let-me-in"
LOOPBACK = LOOPBACK_CLIENT
REMOTE = ("192.168.1.6", 50000)


# Shared helpers live in conftest so these tests and test_onboarding_access.py
# cannot drift apart (a non-loopback bind with an empty secret is rejected there).
_context = make_app_context
_client = make_client

# --- 1. 会话 cookie 不是令牌本身 ---------------------------------------


def test_session_cookie_is_a_derivation_of_the_token(tmp_path) -> None:
    with _client(tmp_path) as client:
        first = client.get("/")
        second = client.get("/")
        cookie = first.cookies.get("tela_session")
        assert cookie
        assert cookie != TOKEN
        expected = hmac.new(TOKEN.encode(), b"tela-session", hashlib.sha256).hexdigest()
        assert cookie == expected
        # 同一进程内稳定
        assert second.cookies.get("tela_session") == cookie


def test_session_auth_accepts_cookie_and_header() -> None:
    auth = SessionAuth(TOKEN)
    assert auth.accepts(auth.cookie_value(), "")
    assert auth.accepts("", TOKEN)
    assert not auth.accepts(TOKEN, "")
    assert not auth.accepts("wrong", "")


# --- 2/3. 谁拿得到会话凭据 ----------------------------------------------


def test_loopback_client_receives_the_session_cookie(tmp_path) -> None:
    with _client(tmp_path, address=LOOPBACK) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert response.cookies.get("tela_session")


def test_remote_client_receives_no_session_cookie(tmp_path) -> None:
    """远端来源拿不到会话 cookie（D1）。

    以前任何非 /api 的响应都会下发它，于是 ``GET /assets/<任意>.js`` 就等于
    拿到了整套 API 的会话凭据。
    """
    with _client(tmp_path, address=REMOTE) as client:
        page = client.get("/")
        assert "tela_session" not in page.headers.get("set-cookie", "")
        asset = client.get("/assets/whatever.js")
        assert "tela_session" not in asset.headers.get("set-cookie", "")


def test_remote_client_gets_a_session_cookie_after_the_gate(tmp_path) -> None:
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        granted = client.get(f"/?k={SECRET}", follow_redirects=False)
        assert granted.status_code == 303
        assert granted.cookies.get("tela_access")
        assert granted.cookies.get("tela_session")


# --- 5. 口令门对 API 同样生效 ------------------------------------------


def test_gate_still_guards_the_api(tmp_path) -> None:
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        denied = client.get("/api/settings")
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "ACCESS_DENIED"

        # 过了口令门但没有会话凭据：仍然是 403
        no_session = client.get("/api/settings", headers={"X-Tela-Access": SECRET})
        assert no_session.status_code == 403
        assert no_session.json()["error"]["code"] == "AUTH_REQUIRED"

        allowed = client.get(
            "/api/settings",
            headers={"X-Tela-Access": SECRET, "X-Tela-Token": TOKEN},
        )
        assert allowed.status_code == 200


# --- 6/7. 口令与凭据都不泄露 --------------------------------------------


def test_access_cookie_does_not_leak_the_secret(tmp_path) -> None:
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        granted = client.get(f"/?k={SECRET}", follow_redirects=False)
        cookie = granted.cookies.get("tela_access")
        assert cookie
        assert cookie != SECRET
        assert cookie != hashlib.sha256(SECRET.encode()).hexdigest()
        assert cookie != hmac.new(TOKEN.encode(), b"tela-access", hashlib.sha256).hexdigest()


def test_access_cookie_changes_with_the_process(tmp_path) -> None:
    """cookie 与进程内随机密钥绑定：重启即失效，旧 cookie 也无法离线爆破。"""
    values = []
    for _ in range(2):
        with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
            granted = client.get(f"/?k={SECRET}", follow_redirects=False)
            values.append(granted.cookies.get("tela_access"))
    assert values[0] and values[1]
    assert values[0] != values[1]


def test_wrong_credentials_all_report_the_same_code(tmp_path) -> None:
    """错的凭据不区分种类：不能靠错误码反推是哪一项错了。"""
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        query = client.get("/?k=wrong")
        header = client.get("/api/settings", headers={"X-Tela-Access": "wrong"})
        cookie = client.get("/api/settings", cookies={"tela_access": "wrong"})
        # 页面与 API 都是 401，API 侧的错误码也只有一个
        assert query.status_code == header.status_code == cookie.status_code == 401
        assert header.json()["error"]["code"] == "ACCESS_DENIED"
        assert cookie.json()["error"]["code"] == "ACCESS_DENIED"


def test_wrong_session_credentials_report_the_same_code(tmp_path) -> None:
    with _client(tmp_path) as client:
        by_cookie = client.get("/api/settings", cookies={"tela_session": "wrong"})
        by_header = client.get("/api/settings", headers={"X-Tela-Token": "wrong"})
        assert by_cookie.status_code == by_header.status_code == 403
        assert by_cookie.json()["error"]["code"] == "AUTH_REQUIRED"
        assert by_header.json()["error"]["code"] == "AUTH_REQUIRED"


# --- 8/9. 口令的来源与持久化 --------------------------------------------


def test_lan_bind_generates_and_persists_a_secret(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("TELA_SHARED_SECRET", raising=False)
    store = SecretStore(tmp_path / "config" / "secrets.json")

    first = resolve_access_secret(bind_host="0.0.0.0", store=store)
    assert first
    # 落盘，下一次启动读到同一个口令
    assert store.lan_access_secret() == first
    assert json.loads((tmp_path / "config" / "secrets.json").read_text(encoding="utf-8"))[
        "lanAccessSecret"
    ] == first
    assert resolve_access_secret(bind_host="0.0.0.0", store=store) == first


def test_env_secret_wins_over_the_persisted_one(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TELA_SHARED_SECRET", "from-env")
    store = SecretStore(tmp_path / "config" / "secrets.json")
    store.set_lan_access_secret("from-disk")

    assert resolve_access_secret(bind_host="0.0.0.0", store=store) == "from-env"


def test_loopback_bind_needs_no_secret(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("TELA_SHARED_SECRET", raising=False)
    store = SecretStore(tmp_path / "config" / "secrets.json")

    assert resolve_access_secret(bind_host="127.0.0.1", store=store) == ""
    assert not store.lan_access_secret()


# --- 10. 限流语义不变 ----------------------------------------------------


def test_throttle_locks_the_source_but_not_the_health_check(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TELA_ACCESS_MAX_FAILURES", "3")
    monkeypatch.setenv("TELA_ACCESS_LOCKOUT", "60")
    monkeypatch.setenv("TELA_ACCESS_DELAY", "0")
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        for _ in range(3):
            assert client.get("/?k=wrong").status_code == 401
        locked = client.get("/?k=wrong")
        assert locked.status_code == 429
        assert locked.json()["error"]["code"] == "ACCESS_LOCKED"
        assert int(locked.headers["retry-after"]) >= 1
        # 探活不参与锁定
        assert client.get("/api/health").status_code == 200


# --- 11. --dev 不能和非回环地址同时使用 ---------------------------------


def test_dev_mode_is_refused_for_a_lan_bind() -> None:
    args = main_mod.parse_args(["--no-window", "--host", "0.0.0.0", "--dev"])
    error = main_mod.lan_host_error(args)
    assert error
    assert "--dev" in error


def test_dev_mode_exits_with_code_2_before_binding(monkeypatch) -> None:
    started: list[str] = []
    monkeypatch.setattr(main_mod, "_set_app_id", lambda: None)
    monkeypatch.setattr(main_mod.paths, "ensure_runtime_dirs", lambda: None)
    monkeypatch.setattr(main_mod.logging_setup, "configure", lambda *a, **k: None)
    monkeypatch.setattr(
        main_mod, "pick_port", lambda preferred=0, host="127.0.0.1": started.append("pick_port") or 1234
    )
    monkeypatch.setattr(main_mod, "_start_server", lambda *a, **k: started.append("_start_server"))
    monkeypatch.setattr(main_mod, "_message_box", lambda text, title="": None)

    code = main_mod.main(["--no-window", "--host", "0.0.0.0", "--dev"])

    assert code == 2
    assert started == []


def test_dev_mode_stays_allowed_on_loopback() -> None:
    args = main_mod.parse_args(["--host", "127.0.0.1", "--dev"])
    assert main_mod.lan_host_error(args) == ""


# --- 12. 访问信息端点的可见性 --------------------------------------------


def test_access_endpoint_shows_the_secret_to_loopback_clients(tmp_path) -> None:
    """本机请求能拿到口令：它本来就是这台机器上的操作者。"""
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=LOOPBACK) as client:
        body = client.get("/api/system/access", headers={"X-Tela-Token": TOKEN}).json()
        assert body["bindHost"] == "192.168.1.6"
        assert body["loopback"] is False
        assert body["secretRequired"] is True
        assert body["secretSet"] is True
        assert body["secret"] == SECRET
        assert body["lanUrls"] == ["http://192.168.1.6:8800/"]


def test_local_client_is_not_challenged_by_the_gate_on_a_lan_bind(tmp_path) -> None:
    """局域网绑定下，本机请求不受口令门约束：口令门是给别的设备设的。"""
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=LOOPBACK) as client:
        # 会话校验照旧生效：没有令牌是 403（不是口令门的 401 ACCESS_DENIED）
        denied = client.get("/api/settings")
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "AUTH_REQUIRED"
        assert client.get("/").status_code == 200


def test_loopback_bind_still_challenges_local_clients(tmp_path) -> None:
    """绑定回环时口令门照旧对所有来源生效（与现状一致）。"""
    with _client(tmp_path, bind_host="127.0.0.1", secret=SECRET, address=LOOPBACK) as client:
        assert client.get("/").status_code == 401


def test_access_endpoint_is_closed_to_unauthorised_remote_clients(tmp_path) -> None:
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        denied = client.get("/api/system/access")
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "ACCESS_DENIED"

        # 过了口令门、但没有会话凭据：仍然拿不到
        no_session = client.get("/api/system/access", headers={"X-Tela-Access": SECRET})
        assert no_session.status_code == 403
        assert no_session.json()["error"]["code"] == "AUTH_REQUIRED"


def test_access_endpoint_hides_the_secret_from_remote_sources(tmp_path) -> None:
    """不是本机、也没过口令门：口令字段是空的。"""
    with _client(tmp_path, address=REMOTE) as client:
        body = client.get("/api/system/access", headers={"X-Tela-Token": TOKEN}).json()
        assert body["secret"] is None
        assert body["secretSet"] is False
        assert body["secretRequired"] is False


# --- 13. 脚本用的令牌头照旧可用 ------------------------------------------


def test_token_header_still_works(tmp_path) -> None:
    with _client(tmp_path) as client:
        assert client.get("/api/bootstrap").status_code == 403
        allowed = client.get("/api/bootstrap", headers={"X-Tela-Token": TOKEN})
        assert allowed.status_code == 200


# --- 辅助判定 ------------------------------------------------------------


def test_loopback_host_recognises_the_whole_127_range() -> None:
    assert is_loopback_host("127.0.0.1")
    assert is_loopback_host("127.0.0.53")
    assert is_loopback_host("localhost")
    assert not is_loopback_host("192.168.1.6")
    assert not is_loopback_host("")


def test_access_gate_is_disabled_without_a_secret() -> None:
    gate = AccessGate("")
    assert not gate.enabled
    assert not gate.secret_matches("")
    assert not gate.cookie_matches("whatever")


# --- 14. 口令不进日志（诊断包会原样带走 logs/） ---------------------------


def test_secret_fingerprint_never_contains_the_secret() -> None:
    fingerprint = secret_fingerprint(SECRET)
    assert fingerprint
    assert SECRET not in fingerprint
    assert secret_fingerprint(SECRET) == fingerprint
    assert secret_fingerprint("another-secret") != fingerprint
    assert secret_fingerprint("") == ""


def test_lan_banner_logs_only_the_fingerprint(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.main"):
        main_mod._log_access_banner(main_mod.log, SECRET, ["http://192.168.1.6:8800/"])
    assert secret_fingerprint(SECRET) in caplog.text
    assert SECRET not in caplog.text
    # 口令为空或没有局域网地址时不该打这一行
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.main"):
        main_mod._log_access_banner(main_mod.log, "", ["http://192.168.1.6:8800/"])
        main_mod._log_access_banner(main_mod.log, SECRET, [])
    assert caplog.text == ""


# --- 15. 带转发头的请求不享受本机豁免（反向代理 fail-closed） -------------


def test_forwarded_headers_disable_the_loopback_bypass(tmp_path) -> None:
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=LOOPBACK) as client:
        page = client.get("/", headers={"X-Forwarded-For": "203.0.113.9"})
        assert page.status_code == 401
        assert "tela_session" not in page.headers.get("set-cookie", "")
        denied = client.get("/api/settings", headers={"X-Forwarded-For": "203.0.113.9"})
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "ACCESS_DENIED"


def test_forwarded_proto_alone_also_disables_the_bypass(tmp_path) -> None:
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=LOOPBACK) as client:
        page = client.get("/", headers={"X-Forwarded-Proto": "https"})
        assert page.status_code == 401
        assert "tela_session" not in page.headers.get("set-cookie", "")
