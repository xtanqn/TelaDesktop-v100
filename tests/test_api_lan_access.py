"""局域网访问：来源白名单与访问口令门槛的回归测试。

口令门有三档来源：环境变量 ``TELA_SHARED_SECRET``、持久化的 ``lanAccessSecret``、
以及非回环绑定时自动生成的那一份。这里直接构造 AppContext 验证中间件。
"""

from __future__ import annotations

import hashlib
import hmac
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.auth import AccessThrottle
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.secrets import SecretStore
from app.server import AppContext, create_app
from app.services import EngineService

TOKEN = "test-token"
LOOPBACK = ("127.0.0.1", 50000)
REMOTE = ("192.168.1.6", 50000)


def _client(
    tmp_path: Path,
    bind_host: str = "127.0.0.1",
    *,
    secret: str | None = "",
    client_address: tuple[str, int] = LOOPBACK,
) -> TestClient:
    settings = SettingsStore(tmp_path / "config" / "settings.json")
    engine = EngineManager(root=tmp_path / "engines" / "tela")
    bus = EventBus()
    ctx = AppContext(
        settings=settings,
        engine=engine,
        bus=bus,
        service=EngineService(engine, bus),
        token=TOKEN,
        port=8800,
        jobs_root=tmp_path / "data" / "jobs",
        library_root=tmp_path / "data" / "library",
        bind_host=bind_host,
        access_secret=secret,
        secrets_store=SecretStore(tmp_path / "config" / "secrets.json"),
    )
    return TestClient(create_app(ctx), client=client_address)


def test_extra_origin_from_env_is_accepted(tmp_path, monkeypatch):
    monkeypatch.setenv("TELA_ALLOW_ORIGINS", "http://192.168.1.6:8800 , http://other:8800/")
    with _client(tmp_path) as client:
        client.get("/")  # 首页会下发会话 cookie
        allowed = client.get("/api/settings", headers={"Origin": "http://192.168.1.6:8800"})
        assert allowed.status_code == 200
        blocked = client.get("/api/settings", headers={"Origin": "http://10.0.0.9:8800"})
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "CSRF_ORIGIN"


def test_shared_secret_gates_every_entry(tmp_path, monkeypatch):
    secret = "let-me-in"
    monkeypatch.setenv("TELA_SHARED_SECRET", secret)
    with _client(tmp_path, secret=None) as client:
        assert client.get("/").status_code == 401
        # 探活接口不受口令影响，便于外部监控
        assert client.get("/api/health").status_code == 200
        assert client.get("/?k=wrong").status_code == 401

        first = client.get(f"/?k={secret}", follow_redirects=False)
        assert first.status_code == 303
        # cookie 里是进程内随机密钥的派生值，不再是口令的哈希
        access_cookie = first.cookies.get("tela_access")
        assert access_cookie
        assert access_cookie != hashlib.sha256(secret.encode()).hexdigest()

        # cookie 生效后与普通模式一致
        assert client.get("/").status_code == 200
        assert client.get("/api/settings").status_code == 200


def test_without_secret_nothing_changes(tmp_path):
    with _client(tmp_path) as client:
        assert client.get("/").status_code == 200


def test_denied_payload_keeps_detail_a_string(tmp_path, monkeypatch):
    monkeypatch.setenv("TELA_SHARED_SECRET", "let-me-in")
    with _client(tmp_path, secret=None) as client:
        denied = client.get("/api/settings")
        assert denied.status_code == 401
        body = denied.json()["error"]
        assert body["code"] == "ACCESS_DENIED"
        # 信封契约（AGENTS.md §6.1）：detail 永远是字符串，前端按 "" 兜底
        assert isinstance(body["detail"], str)


def test_gate_page_and_redirect_carry_security_headers(tmp_path, monkeypatch):
    secret = "let-me-in"
    monkeypatch.setenv("TELA_SHARED_SECRET", secret)
    with _client(tmp_path, secret=None) as client:
        page = client.get("/")
        assert page.status_code == 401
        # 口令页是一个完整 HTML 文档，必须自己挡住 iframe 嵌套与脚本
        assert page.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert page.headers["referrer-policy"] == "no-referrer"
        assert page.headers["x-content-type-options"] == "nosniff"
        assert page.headers["cache-control"] == "no-store"
        assert page.headers["permissions-policy"].startswith("camera=()")

        redirect = client.get(f"/?k={secret}", follow_redirects=False)
        assert redirect.status_code == 303
        # 303 的存在意义就是让 ?k= 不进历史记录，别再让它从 Referer 漏出去
        assert redirect.headers["referrer-policy"] == "no-referrer"
        assert redirect.headers["x-frame-options"] == "DENY"
        assert redirect.headers["cache-control"] == "no-store"


def test_query_secret_is_page_only(tmp_path, monkeypatch):
    secret = "let-me-in"
    monkeypatch.setenv("TELA_SHARED_SECRET", secret)
    with _client(tmp_path, secret=None) as client:
        # API 路径上的 ?k= 不授权：否则口令会进访问日志、代理日志和 Referer
        assert client.get(f"/api/settings?k={secret}").status_code == 401
        # 脚本走请求头；会话校验照旧生效
        allowed = client.get(
            "/api/settings", headers={"X-Tela-Access": secret, "X-Tela-Token": TOKEN}
        )
        assert allowed.status_code == 200
        wrong = client.get("/api/settings", headers={"X-Tela-Access": "nope", "X-Tela-Token": TOKEN})
        assert wrong.status_code == 401
        assert wrong.json()["error"]["code"] == "ACCESS_DENIED"


def test_repeated_failures_get_locked(tmp_path, monkeypatch):
    monkeypatch.setenv("TELA_SHARED_SECRET", "let-me-in")
    monkeypatch.setenv("TELA_ACCESS_MAX_FAILURES", "3")
    monkeypatch.setenv("TELA_ACCESS_LOCKOUT", "60")
    monkeypatch.setenv("TELA_ACCESS_DELAY", "0")
    with _client(tmp_path, secret=None) as client:
        for _ in range(3):
            assert client.get("/?k=wrong").status_code == 401
        locked = client.get("/?k=wrong")
        assert locked.status_code == 429
        assert locked.json()["error"]["code"] == "ACCESS_LOCKED"
        assert int(locked.headers["retry-after"]) >= 1
        # 锁定期间正确口令也不行，但探活不参与锁定
        assert client.get("/?k=let-me-in").status_code == 429
        assert client.get("/api/health").status_code == 200


def test_bind_address_is_allowed_without_any_env(tmp_path, monkeypatch):
    """绑定到 192.168.1.6 时，用它自己的地址打开必须能用。

    以前要先猜出 TELA_ALLOW_ORIGINS 才能通过 CSRF 检查，主打功能开箱不可用。
    """
    monkeypatch.delenv("TELA_ALLOW_ORIGINS", raising=False)
    with _client(tmp_path, bind_host="192.168.1.6", secret="let-me-in") as client:
        client.get("/")  # 本机来源：拿到会话 cookie
        allowed = client.get("/api/settings", headers={"Origin": "http://192.168.1.6:8800"})
        assert allowed.status_code == 200


def test_wildcard_bind_allows_a_local_address(tmp_path, monkeypatch):
    monkeypatch.delenv("TELA_ALLOW_ORIGINS", raising=False)
    monkeypatch.setattr("app.netutil.local_ipv4_addresses", lambda: ["10.0.0.7"])
    with _client(tmp_path, bind_host="0.0.0.0", secret="let-me-in") as client:
        client.get("/")
        allowed = client.get("/api/settings", headers={"Origin": "http://10.0.0.7:8800"})
        assert allowed.status_code == 200


def test_foreign_origin_is_still_blocked_with_actionable_detail(tmp_path, monkeypatch):
    """放行绑定地址不等于放开白名单：跨站来源依旧拒绝，但要告诉人怎么办。"""
    monkeypatch.delenv("TELA_ALLOW_ORIGINS", raising=False)
    with _client(tmp_path, bind_host="192.168.1.6", secret="let-me-in") as client:
        client.get("/")
        blocked = client.get("/api/settings", headers={"Origin": "http://evil.example"})
        assert blocked.status_code == 403
        error = blocked.json()["error"]
        assert error["code"] == "CSRF_ORIGIN"
        assert "http://192.168.1.6:8800" in error["detail"]
        assert "TELA_ALLOW_ORIGINS" in error["detail"]


def test_gate_page_names_the_address_that_was_requested(tmp_path, monkeypatch):
    """口令页把示例地址写成请求实际用的地址，省得人去猜端口。"""
    monkeypatch.setenv("TELA_SHARED_SECRET", "let-me-in")
    with _client(tmp_path, secret=None) as client:
        page = client.get("/")  # TestClient 的 Host 是 testserver
        assert page.status_code == 401
        assert "http://testserver/?k=" in page.text


def test_wildcard_bind_allows_every_nic_behind_a_tun_proxy(tmp_path, monkeypatch):
    """TUN 代理开着时，出口地址可能是 fake-ip，真正的网卡地址必须照样放行。

    只信「默认出口网卡」的那一版会返回 198.18.0.1，于是 192.168.1.x 全部 403，
    而打印出来的「局域网访问」是别的设备连不上的地址。
    """
    monkeypatch.delenv("TELA_ALLOW_ORIGINS", raising=False)
    monkeypatch.setattr(
        "app.netutil.local_ipv4_addresses",
        lambda: ["198.18.0.1", "192.168.1.2", "192.168.1.118"],
    )
    with _client(tmp_path, bind_host="0.0.0.0", secret="let-me-in") as client:
        client.get("/")
        for origin in ("http://192.168.1.2:8800", "http://192.168.1.118:8800"):
            allowed = client.get("/api/settings", headers={"Origin": origin})
            assert allowed.status_code == 200, origin


def test_gate_page_follows_x_forwarded_proto(tmp_path, monkeypatch):
    monkeypatch.setenv("TELA_SHARED_SECRET", "let-me-in")
    with _client(tmp_path, secret=None) as client:
        page = client.get("/", headers={"X-Forwarded-Proto": "https"})
        assert page.status_code == 401
        assert "https://testserver/?k=" in page.text


def test_throttle_prunes_idle_sources(monkeypatch):
    """失败次数没到阈值、从未被锁定的来源也要能回收，否则按 IP 无限增长。"""
    throttle = AccessThrottle(max_failures=10, lockout=60.0, delay=0.0)
    stale = time.monotonic() - 3600
    throttle._state = {f"10.0.0.{i}": [1.0, 0.0, stale] for i in range(600)}
    throttle.record_failure("192.168.1.6")
    assert list(throttle._state) == ["192.168.1.6"]


def test_throttle_keeps_active_sources(monkeypatch):
    throttle = AccessThrottle(max_failures=10, lockout=60.0, delay=0.0)
    throttle._state = {f"10.0.0.{i}": [1.0, 0.0, time.monotonic()] for i in range(600)}
    throttle.record_failure("192.168.1.6")
    assert len(throttle._state) == 601


def test_session_cookie_is_not_the_token(tmp_path):
    """会话 cookie 里装的是令牌的派生值，不是令牌本身。"""
    with _client(tmp_path) as client:
        response = client.get("/")
        cookie = response.cookies.get("tela_session")
        assert cookie and cookie != TOKEN
        expected = hmac.new(TOKEN.encode(), b"tela-session", hashlib.sha256).hexdigest()
        assert cookie == expected


def test_remote_client_never_gets_a_session_cookie(tmp_path):
    """远端来源拿不到会话凭据：否则任何连得上端口的设备都等于管理员。"""
    with _client(tmp_path, bind_host="192.168.1.6", secret="let-me-in", client_address=REMOTE) as client:
        denied = client.get("/")
        assert denied.status_code == 401
        assert "tela_session" not in denied.headers.get("set-cookie", "")

        static = client.get("/assets/whatever.js")
        assert "tela_session" not in static.headers.get("set-cookie", "")


def test_remote_client_gets_a_session_cookie_after_the_gate(tmp_path):
    with _client(tmp_path, bind_host="192.168.1.6", secret="let-me-in", client_address=REMOTE) as client:
        granted = client.get("/?k=let-me-in", follow_redirects=False)
        assert granted.status_code == 303
        assert granted.cookies.get("tela_access")
        assert granted.cookies.get("tela_session")
