"""首启向导与访问契约的测试覆盖。

前端没有测试框架（仓库里没有 Vitest / Playwright），所以向导的行为只能从
后端契约这一侧钉住：向导首屏要拿到的访问状态形状、``/api/bootstrap`` 里
的摘要、``GET /api/system/access`` 的口令可见性规则、三个鉴权错误码的状态码，
以及会话 cookie 的发放范围。

最要紧的一条：``/api/bootstrap`` 的摘要**永远不含口令明文**。首屏聚合是
每个页面都会打一次的请求，它一旦带上明文，口令就会落进浏览器的内存、
开发者工具和任何能读响应体的地方。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import (
    ACCESS_SECRET_SOURCE_ENV,
    ACCESS_SECRET_SOURCE_MANUAL,
    ACCESS_SECRET_SOURCE_NONE,
    ACCESS_SECRET_SOURCE_STORE,
    AccessGate,
    access_state,
    access_summary,
)
from app.config import SettingsStore
from app.engine import EngineManager
from app.events import EventBus
from app.secrets import SecretStore
from app.server import AppContext, create_app
from app.services import EngineService
from tests.conftest import (
    LOOPBACK_CLIENT,
    bootstrap_payload,
    make_app_context,
    make_client,
)

TOKEN = "test-token"
SECRET = "let-me-in"
REMOTE = ("192.168.1.6", 50000)

@pytest.fixture(autouse=True)
def _no_shared_secret(monkeypatch):
    """Host environment must not leak into these tests.

    A developer who exported ``TELA_SHARED_SECRET`` for LAN mode would otherwise
    see ``secretSource`` classify as ``env`` and break the store/manual cases.
    """
    monkeypatch.delenv("TELA_SHARED_SECRET", raising=False)

# 摘要（bootstrap）与完整状态（/api/system/access）差一个 ``secret``。
SUMMARY_KEYS = {
    "bindHost",
    "port",
    "loopback",
    "wildcard",
    "lanUrls",
    "localUrl",
    "secretRequired",
    "secretSet",
    "secretMandatory",
    "secretSource",
    "secretVisible",
}


# Helpers live in conftest (shared with test_auth.py).
_context = make_app_context
_client = make_client
_bootstrap = bootstrap_payload

# --- 1. 访问状态契约的形状 ----------------------------------------------


def test_access_summary_has_exactly_the_documented_fields() -> None:
    summary = access_summary(
        bind_host="127.0.0.1",
        port=8800,
        gate=AccessGate(""),
        store=None,
    )
    assert set(summary) == SUMMARY_KEYS
    # 摘要里没有口令字段：连键都不该有
    assert "secret" not in summary


def test_access_state_adds_only_the_secret_field() -> None:
    state = access_state(
        bind_host="127.0.0.1",
        port=8800,
        gate=AccessGate(SECRET),
        store=None,
        secret_visible=True,
    )
    assert set(state) == SUMMARY_KEYS | {"secret"}
    assert state["secret"] == SECRET


def test_access_state_hides_the_secret_when_the_caller_may_not_see_it() -> None:
    state = access_state(
        bind_host="127.0.0.1",
        port=8800,
        gate=AccessGate(SECRET),
        store=None,
        secret_visible=False,
    )
    assert state["secret"] is None
    # 「有没有权限看」与「有没有口令」是两件事，分开报
    assert state["secretSet"] is True
    assert state["secretVisible"] is False


def test_access_state_reports_the_secret_source(tmp_path) -> None:
    store = SecretStore(tmp_path / "secrets.json")

    assert (
        access_state(
            bind_host="127.0.0.1",
            port=8800,
            gate=AccessGate(""),
            store=store,
        )["secretSource"]
        == ACCESS_SECRET_SOURCE_NONE
    )

    store.set_lan_access_secret(SECRET)
    assert (
        access_state(
            bind_host="127.0.0.1",
            port=8800,
            gate=AccessGate(SECRET),
            store=store,
        )["secretSource"]
        == ACCESS_SECRET_SOURCE_STORE
    )

    # 本地存着另一份口令：生效的那份既不来自环境变量也不来自本地持久化
    store.set_lan_access_secret("another-secret")
    assert (
        access_state(
            bind_host="127.0.0.1",
            port=8800,
            gate=AccessGate(SECRET),
            store=store,
        )["secretSource"]
        == ACCESS_SECRET_SOURCE_MANUAL
    )
    assert (
        access_state(
            bind_host="127.0.0.1",
            port=8800,
            gate=AccessGate(SECRET),
            store=None,
        )["secretSource"]
        == ACCESS_SECRET_SOURCE_MANUAL
    )


def test_access_state_reports_the_env_secret_source(monkeypatch) -> None:
    monkeypatch.setenv("TELA_SHARED_SECRET", SECRET)
    state = access_state(
        bind_host="127.0.0.1",
        port=8800,
        gate=AccessGate(SECRET),
        store=None,
    )
    assert state["secretSource"] == ACCESS_SECRET_SOURCE_ENV


# --- 2. bootstrap 里的访问摘要 -------------------------------------------


def test_bootstrap_carries_the_access_summary(tmp_path) -> None:
    with _client(tmp_path) as client:
        payload = _bootstrap(client)
    access = payload["access"]
    assert set(access) == SUMMARY_KEYS
    assert access["bindHost"] == "127.0.0.1"
    assert access["port"] == 8800
    assert access["loopback"] is True
    assert access["wildcard"] is False
    assert access["lanUrls"] == []
    assert access["localUrl"] == "http://127.0.0.1:8800/"
    assert access["secretRequired"] is False
    assert access["secretSet"] is False
    assert access["secretMandatory"] is False


def test_bootstrap_summary_never_carries_the_secret_plaintext(tmp_path) -> None:
    """最重要的一条：首屏聚合不带口令明文。

    摘要里的 ``secretVisible`` 只说明「这个调用方有权限看」，
    载荷里却不能出现明文本身。
    """
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET) as client:
        response = client.get("/api/bootstrap", headers={"X-Tela-Token": TOKEN})
        assert response.status_code == 200
        payload = response.json()
        assert payload["access"]["secretVisible"] is True
        assert "secret" not in payload["access"]
        # 整个响应体里都搜不到口令
        assert SECRET not in response.text


def test_bootstrap_summary_describes_a_lan_bind(tmp_path) -> None:
    """向导据此决定要不要插「访问」步骤：非回环绑定才插。"""
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET) as client:
        access = _bootstrap(client)["access"]
    assert access["loopback"] is False
    assert access["lanUrls"] == ["http://192.168.1.6:8800/"]
    # 绑到具体网卡地址时 127.0.0.1 不在监听范围内，本机专属地址为空串
    assert access["localUrl"] == ""
    # 非回环绑定下口令是强制的
    assert access["secretMandatory"] is True
    assert access["secretRequired"] is True
    assert access["secretSet"] is True


def test_bootstrap_summary_is_present_before_and_after_onboarding(tmp_path) -> None:
    """向导在首屏和设置页读的是同一份摘要：字段不会随状态变化。"""
    with _client(tmp_path) as client:
        first = _bootstrap(client)
        assert first["firstRun"] is True
        client.put(
            "/api/settings",
            json={"patch": {"ui": {"onboarded": True}}},
            headers={"X-Tela-Token": TOKEN},
        )
        second = _bootstrap(client)
        assert second["firstRun"] is False
        assert set(second["access"]) == set(first["access"]) == SUMMARY_KEYS


def test_bootstrap_summary_reflects_a_generated_lan_secret(tmp_path, monkeypatch) -> None:
    """非回环绑定且没配口令时，应用会自己生成一份并持久化。

    摘要必须报「有口令」，否则向导会说「没有口令」，而实际门是开着的。
    """
    monkeypatch.delenv("TELA_SHARED_SECRET", raising=False)
    with _client(tmp_path, bind_host="192.168.1.6", secret=None) as client:
        access = _bootstrap(client)["access"]
    assert access["secretRequired"] is True
    assert access["secretSet"] is True
    assert access["secretMandatory"] is True
    assert access["secretSource"] == ACCESS_SECRET_SOURCE_STORE
    # 生成的那份被持久化了：下次启动还是同一个口令
    assert SecretStore(tmp_path / "config" / "secrets.json").lan_access_secret()


# --- 3. /api/system/access 的可见性规则 ----------------------------------


def test_access_endpoint_shows_the_secret_to_a_loopback_caller(tmp_path) -> None:
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET) as client:
        body = client.get("/api/system/access", headers={"X-Tela-Token": TOKEN}).json()
    assert body["secret"] == SECRET
    assert body["secretVisible"] is True
    assert body["secretRequired"] is True
    assert body["secretSet"] is True


def test_access_endpoint_shows_the_secret_after_the_gate(tmp_path) -> None:
    """过了口令门的远端客户端看得到口令：它本来就知道口令。"""
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        body = client.get(
            "/api/system/access",
            headers={"X-Tela-Access": SECRET, "X-Tela-Token": TOKEN},
        ).json()
    assert body["secret"] == SECRET
    assert body["secretVisible"] is True


def test_access_endpoint_denies_an_ungated_remote_caller(tmp_path) -> None:
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        denied = client.get("/api/system/access")
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "ACCESS_DENIED"


def test_access_endpoint_closes_to_a_remote_caller_without_session(tmp_path) -> None:
    """过了口令门但没有会话凭据：403，且拿不到口令。"""
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        denied = client.get("/api/system/access", headers={"X-Tela-Access": SECRET})
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "AUTH_REQUIRED"


def test_access_endpoint_hides_the_secret_from_a_remote_caller(tmp_path) -> None:
    """回环绑定、没有口令门时，远端客户端拿得到状态但拿不到口令。"""
    with _client(tmp_path, address=REMOTE) as client:
        body = client.get("/api/system/access", headers={"X-Tela-Token": TOKEN}).json()
    assert body["secret"] is None
    assert body["secretVisible"] is False
    assert body["secretSet"] is False
    assert body["secretRequired"] is False


def test_access_endpoint_serves_a_loopback_caller_on_a_loopback_bind(tmp_path) -> None:
    """回环绑定 + 回环来源：没有口令，也没有口令明文，但状态照常可读。"""
    with _client(tmp_path) as client:
        body = client.get("/api/system/access", headers={"X-Tela-Token": TOKEN}).json()
    assert body["loopback"] is True
    assert body["lanUrls"] == []
    assert body["localUrl"] == "http://127.0.0.1:8800/"
    assert body["secret"] is None
    assert body["secretSet"] is False
    assert body["secretRequired"] is False


def test_access_state_separates_mandatory_from_required(tmp_path) -> None:
    """``secretMandatory`` 是绑定策略，``secretRequired`` 是当前门是否开着。

    生产环境到不了这个组合（非回环绑定一定会生成口令），但它正好把两个轴分开：
    策略要求口令，当前却没有生效的口令。
    """
    state = access_state(bind_host="0.0.0.0", port=8800, gate=AccessGate(""), store=None)
    assert state["secretMandatory"] is True
    assert state["secretRequired"] is False
    assert state["secretSet"] is False

    # 同一个实例的接口形状也一致（请求走会话令牌，门没开就不需要口令）
    with _client(tmp_path, bind_host="0.0.0.0", allow_unreachable=True) as client:
        body = client.get("/api/system/access", headers={"X-Tela-Token": TOKEN}).json()
    assert body["wildcard"] is True
    assert body["loopback"] is False
    assert body["localUrl"] == "http://127.0.0.1:8800/"
    assert isinstance(body["lanUrls"], list)
    assert body["secretMandatory"] is True
    assert body["secretRequired"] is False


def test_loopback_bind_with_an_env_secret_still_challenges_local_callers(tmp_path, monkeypatch) -> None:
    """回环绑定 + 显式 env 口令：``mandatory`` 为 false，但本机也要过门。"""
    monkeypatch.setenv("TELA_SHARED_SECRET", SECRET)
    with _client(tmp_path, bind_host="127.0.0.1", secret=SECRET) as client:
        denied = client.get("/api/system/access", headers={"X-Tela-Token": TOKEN})
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "ACCESS_DENIED"
        body = client.get(
            "/api/system/access",
            headers={"X-Tela-Access": SECRET, "X-Tela-Token": TOKEN},
        ).json()
    assert body["secretRequired"] is True
    assert body["secretMandatory"] is False
    assert body["secretSource"] == ACCESS_SECRET_SOURCE_ENV
    assert body["secret"] == SECRET

def test_access_endpoint_flags_match_the_actual_configuration(tmp_path) -> None:
    """``secretRequired`` / ``secretSet`` 必须与实际配置一致。"""
    with _client(tmp_path) as client:
        body = client.get("/api/system/access", headers={"X-Tela-Token": TOKEN}).json()
    assert body["secretRequired"] is False
    assert body["secretSet"] is False
    assert body["secretMandatory"] is False

    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET) as client:
        body = client.get("/api/system/access", headers={"X-Tela-Token": TOKEN}).json()
    assert body["secretRequired"] is True
    assert body["secretSet"] is True
    assert body["secretMandatory"] is True


# --- 4. 三个错误码与 HTTP 状态 --------------------------------------------


def test_access_denied_is_401(tmp_path) -> None:
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        denied = client.get("/api/settings")
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "ACCESS_DENIED"


def test_auth_required_is_403(tmp_path) -> None:
    with _client(tmp_path) as client:
        denied = client.get("/api/settings")
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "AUTH_REQUIRED"


def test_access_locked_is_429(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TELA_ACCESS_MAX_FAILURES", "2")
    monkeypatch.setenv("TELA_ACCESS_LOCKOUT", "60")
    monkeypatch.setenv("TELA_ACCESS_DELAY", "0")
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        assert client.get("/?k=wrong").status_code == 401
        assert client.get("/?k=wrong").status_code == 401
        locked = client.get("/?k=wrong")
    assert locked.status_code == 429
    assert locked.json()["error"]["code"] == "ACCESS_LOCKED"
    assert int(locked.headers["retry-after"]) >= 1


def test_gate_codes_map_to_their_status() -> None:
    """门禁类错误码到状态码的映射钉死：前端按状态码分流。

    三个码都由 ``_status_for()`` 给出，``guard`` 也从这里取状态码，
    不再在别处写死。
    """
    from app.server import _status_for

    assert _status_for("ACCESS_DENIED") == 401
    assert _status_for("AUTH_REQUIRED") == 403
    assert _status_for("ACCESS_LOCKED") == 429


# --- 5. 会话 cookie 的发放范围 -------------------------------------------


def test_remote_caller_gets_no_session_cookie_on_a_lan_bind(tmp_path) -> None:
    """非回环绑定下，远端请求拿不到会话凭据。

    会话凭据等于整套 API 的控制权：拿它就能改设置、起渲染。
    """
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET, address=REMOTE) as client:
        page = client.get("/")
        assert page.status_code == 401
        assert "tela_session" not in page.headers.get("set-cookie", "")
        asset = client.get("/assets/whatever.js")
        assert "tela_session" not in asset.headers.get("set-cookie", "")


def test_loopback_caller_gets_a_session_cookie_on_a_lan_bind(tmp_path) -> None:
    """本机来源照常拿得到会话凭据：口令门不拦本机。"""
    with _client(tmp_path, bind_host="192.168.1.6", secret=SECRET) as client:
        page = client.get("/")
    assert page.status_code == 200
    assert page.cookies.get("tela_session")
