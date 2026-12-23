"""Local API credentials: the session cookie and the LAN access gate.

The local API is reachable from the browser SPA and from scripts, and two
independent credentials guard it:

* the **session** credential (``tela_session`` cookie / ``X-Tela-Token`` header)
  says "this request comes from a client that was let in";
* the **access gate** (``TELA_SHARED_SECRET``) is the extra layer a LAN bind
  requires: without it every device on the network could walk in and take a
  session cookie.

Both used to live inside the single middleware in ``app/server.py``, which made
them impossible to unit test. They live here now; the middleware only turns
their verdicts into responses.

Two rules shaped the current shape of this module:

* a cookie never carries the credential it stands for. The session cookie
  carries ``HMAC(token, b"tela-session")`` and the access cookie carries
  ``HMAC(process key, b"tela-access")`` - both are derivations, so a stolen
  cookie is not the token, not a password hash and not reusable after a
  restart;
* every comparison goes through ``hmac.compare_digest``, and a wrong
  credential of any kind produces the same error, so the response cannot be
  used to tell which part was wrong.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import os
import re
import secrets as _secrets
import time
from typing import Any, TypedDict

from .netutil import LOOPBACK_HOSTS, is_loopback, is_wildcard, lan_addresses
from .secrets import ENV_ACCESS_SECRET, SecretStore

SESSION_COOKIE = "tela_session"
ACCESS_COOKIE = "tela_access"

# The two "info" strings below are the HMAC domain separators: they keep the
# session derivation and the access derivation from ever colliding.
SESSION_COOKIE_INFO = b"tela-session"
ACCESS_COOKIE_INFO = b"tela-access"

# 局域网口令是那个模式下唯一的缓解手段（端口无 TLS，能连上即等于完整控制权），
# 所以猜错必须有代价：连续失败到阈值后短暂锁定，每次失败再加固定延迟。
ACCESS_MAX_FAILURES = 5
ACCESS_LOCKOUT_SECONDS = 60.0
ACCESS_FAILURE_DELAY = 0.35


def is_loopback_host(host: str) -> bool:
    """True when ``host`` is this machine's loopback interface."""
    raw = (host or "").strip().lower()
    return raw in LOOPBACK_HOSTS or raw.startswith("127.")


# 反向代理会改写 ``request.client``（uvicorn 只为回环对端信任 X-Forwarded-*）。
# 只要请求带着转发头，就一律不认「本机来源」：否则同机反代、或把
# FORWARDED_ALLOW_IPS 放宽之后伪造 ``X-Forwarded-For: 127.0.0.1``，都能重新拿回
# 本机豁免，把口令门整个绕过去。失败关闭。
FORWARDED_HEADERS = ("x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "forwarded")


def is_loopback_request(request: Any) -> bool:
    """True when the peer of ``request`` is on the loopback interface.

    This is the trust anchor for handing out a session cookie: a request that
    arrives over loopback was made by somebody sitting at this machine.

    Requests carrying forwarding headers are never trusted, even from a
    loopback peer: a same-host reverse proxy (or a widened
    ``FORWARDED_ALLOW_IPS``) would otherwise turn every remote client into a
    loopback client and silently disable the LAN access gate.
    """
    client = getattr(request, "client", None)
    host = getattr(client, "host", "") if client is not None else ""
    if not is_loopback_host(str(host or "")):
        return False
    headers = getattr(request, "headers", None)
    if headers is not None:
        for name in FORWARDED_HEADERS:
            if headers.get(name):
                return False
    return True


def secret_fingerprint(secret: str) -> str:
    """A short, non-reversible label for a secret, safe to write to a log.

    The full LAN password goes to the console, ``config/secrets.json``, the
    single-instance file and ``GET /api/system/access``; logs end up in
    diagnostics bundles that users hand to other people, so they only get
    this fingerprint.
    """
    value = (secret or "").strip()
    if not value:
        return ""
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]
    return f"{value[:4]}…{digest}"


class SessionAuth:
    """The session credential.

    The raw token is the credential for ``/api/window/focus`` and is written
    to the single-instance file, so putting it into a cookie would turn any
    cookie leak into a full takeover. The cookie therefore carries
    ``HMAC(token, b"tela-session")``: stable for the lifetime of the process,
    useless without the token.
    """

    def __init__(self, token: str) -> None:
        self._token = token or ""

    @property
    def token(self) -> str:
        return self._token

    def cookie_value(self) -> str:
        return hmac.new(self._token.encode("utf-8"), SESSION_COOKIE_INFO, hashlib.sha256).hexdigest()

    def accepts(self, cookie: str = "", header: str = "") -> bool:
        """True when the request carries a valid session credential.

        The cookie holds the derivation; the header holds the raw token (that
        is what scripts and curl use).
        """
        if cookie and hmac.compare_digest(
            cookie.encode("utf-8"), self.cookie_value().encode("utf-8")
        ):
            return True
        if header and hmac.compare_digest(
            header.encode("utf-8"), self._token.encode("utf-8")
        ):
            return True
        return False


class AccessThrottle:
    """按来源记录口令失败次数：超限短暂锁定，每次失败再加固定延迟。

    状态只放进程内：重启等于清空，锁定的目的也只是把在线爆破从「线路速度」
    压到「每分钟几次」，不替代防火墙、TLS 或反向代理。
    """

    def __init__(
        self,
        max_failures: float = ACCESS_MAX_FAILURES,
        lockout: float = ACCESS_LOCKOUT_SECONDS,
        delay: float = ACCESS_FAILURE_DELAY,
    ) -> None:
        self.max_failures = max(1, int(max_failures))
        self.lockout = max(0.0, lockout)
        self.delay = max(0.0, delay)
        # 来源 -> [连续失败次数, 锁定截止时间, 最后一次失败时间]
        self._state: dict[str, list[float]] = {}

    def locked_for(self, key: str) -> float:
        """剩余锁定秒数；0 表示未锁定。"""
        _failures, locked_until, _seen = self._state.get(key, [0.0, 0.0, 0.0])
        remaining = locked_until - time.monotonic()
        if remaining > 0:
            return remaining
        if locked_until:
            self._state.pop(key, None)  # 锁已过期，计数归零
        return 0.0

    def record_failure(self, key: str) -> None:
        failures, _locked_until, _seen = self._state.get(key, [0.0, 0.0, 0.0])
        failures += 1
        now = time.monotonic()
        locked_until = 0.0
        if failures >= self.max_failures:
            locked_until = now + self.lockout
            failures = 0.0  # 解锁后重新计数，避免一次手滑被永久惩罚
        self._state[key] = [failures, locked_until, now]
        self._prune()

    def reset(self, key: str) -> None:
        self._state.pop(key, None)

    def _prune(self) -> None:
        """回收过期与长期闲置的来源，避免按 IP 无限增长。

        只清「锁定已过期」的条目是不够的：失败次数没到阈值、``locked_until``
        一直是 0 的条目永远不会被回收，扫一遍 IP 段就能把字典撑大。
        """
        if len(self._state) <= 512:
            return
        now = time.monotonic()
        idle_cutoff = now - max(self.lockout, 300.0)
        for key, (_failures, until, seen) in list(self._state.items()):
            if (until and until < now) or seen < idle_cutoff:
                self._state.pop(key, None)


class AccessGate:
    """The LAN access gate: one shared secret plus an opaque cookie.

    The cookie used to be ``sha256(secret)``: a stolen cookie was a hash of the
    password (brute-forceable offline) and it stayed valid across restarts. It
    is now ``HMAC(process key, b"tela-access")`` - opaque, useless without the
    process key, and invalid after a restart.
    """

    def __init__(
        self,
        secret: str = "",
        *,
        throttle: AccessThrottle | None = None,
        cookie_key: bytes | None = None,
    ) -> None:
        self.secret = (secret or "").strip()
        self.enabled = bool(self.secret)
        self.throttle = throttle or AccessThrottle()
        # 进程内随机：cookie 因此与口令无关，重启即失效。
        self._cookie_key = cookie_key or _secrets.token_bytes(32)

    @property
    def cookie_value(self) -> str:
        return hmac.new(self._cookie_key, ACCESS_COOKIE_INFO, hashlib.sha256).hexdigest()

    def secret_matches(self, given: str) -> bool:
        if not self.enabled or not given:
            return False
        return hmac.compare_digest(given.encode("utf-8"), self.secret.encode("utf-8"))

    def cookie_matches(self, value: str) -> bool:
        if not self.enabled or not value:
            return False
        return hmac.compare_digest(value.encode("utf-8"), self.cookie_value.encode("utf-8"))


def resolve_access_secret(*, bind_host: str, store: SecretStore) -> str:
    """The access secret this instance should use.

    Priority: ``TELA_SHARED_SECRET`` > the persisted ``lanAccessSecret`` > a
    freshly generated one (which is persisted for the next start).

    A non-loopback bind *requires* a secret: without one every device on the
    network could take a session cookie and drive the whole API. A loopback
    bind keeps the gate off unless a secret was configured explicitly.
    """
    env_secret = (os.environ.get(ENV_ACCESS_SECRET, "") or "").strip()
    if env_secret:
        return env_secret
    if is_loopback(bind_host):
        return ""
    stored = store.lan_access_secret()
    if stored:
        return stored
    generated = _secrets.token_urlsafe(24)
    store.set_lan_access_secret(generated)
    return generated


def lan_urls(bind_host: str, port: int) -> list[str]:
    """Addresses other devices can open, with a trailing slash."""
    host = (bind_host or "").strip()
    if not host or not port or is_loopback(host):
        return []
    if is_wildcard(host):
        return [f"http://{ip}:{port}/" for ip in lan_addresses()]
    return [f"http://{host}:{port}/"]


# --------------------------------------------------------------------------
# 访问状态契约
#
# 「这台实例现在能被谁访问」只有一处定义：端点只负责序列化，前端（向导与
# 设置页）消费的是同一份形状。字段分两半：
#
# * AccessSummary —— 不含口令明文，可以放进 /api/bootstrap；
# * AccessState   —— 完整的形状，多一个 ``secret``。
#
# 形状变了一定要同步 docs/api.md。
# --------------------------------------------------------------------------

# 口令的来源标签：口令是部署者自己设的，还是应用替他生成并留在本地的，
# 决定界面该怎么解释它（env 的口令每次启动都要重新设，store 的会留下来）。
ACCESS_SECRET_SOURCE_NONE = "none"
ACCESS_SECRET_SOURCE_ENV = "env"
ACCESS_SECRET_SOURCE_STORE = "store"
ACCESS_SECRET_SOURCE_MANUAL = "manual"


class AccessSummary(TypedDict):
    """访问状态里不含口令明文的那部分。

    可以安全地放进 ``/api/bootstrap``：里面没有任何凭据。
    """

    bindHost: str
    port: int
    loopback: bool
    wildcard: bool
    lanUrls: list[str]
    localUrl: str
    secretRequired: bool
    secretSet: bool
    secretMandatory: bool
    secretSource: str
    secretVisible: bool


class AccessState(AccessSummary):
    """访问状态的完整形状（``GET /api/system/access``）。"""

    secret: str | None


def access_secret_source(
    *,
    secret: str = "",
    store: SecretStore | None = None,
) -> str:
    """当前生效的口令来自哪里（无副作用，不生成也不落盘）。

    * ``env``：环境变量 ``TELA_SHARED_SECRET``；
    * ``store``：``config/secrets.json`` 里持久化的 ``lanAccessSecret``
      （非回环绑定首次启动时自动生成的那一份也属于此类——它同样被持久化）；
    * ``manual``：既不来自环境变量也不来自本地持久化（启动时显式注入）；
    * ``none``：没有生效的口令。
    """
    effective = (secret or "").strip()
    if not effective:
        return ACCESS_SECRET_SOURCE_NONE
    env = (os.environ.get(ENV_ACCESS_SECRET, "") or "").strip()
    if env and hmac.compare_digest(env, effective):
        return ACCESS_SECRET_SOURCE_ENV
    stored = store.lan_access_secret() if store is not None else ""
    if stored and hmac.compare_digest(stored, effective):
        return ACCESS_SECRET_SOURCE_STORE
    return ACCESS_SECRET_SOURCE_MANUAL


def _local_url(host: str, port: int, loopback: bool) -> str:
    """本机自己能打开的地址。

    绑到某个具体网卡地址时 127.0.0.1 并不在监听范围内，所以那种绑定没有
    「本机专属」地址——局域网地址列表里那一条本机同样能开。
    """
    if not port or (not loopback and not is_wildcard(host)):
        return ""
    return f"http://127.0.0.1:{port}/"


def _access_fields(
    *,
    bind_host: str,
    port: int,
    gate: AccessGate,
    store: SecretStore | None,
    secret_visible: bool,
) -> tuple[AccessSummary, str | None]:
    host = (bind_host or "").strip()
    port_value = int(port or 0)
    secret = (gate.secret or "").strip()
    loopback = is_loopback(host)
    summary: AccessSummary = {
        "bindHost": host,
        "port": port_value,
        "loopback": loopback,
        "wildcard": is_wildcard(host),
        "lanUrls": lan_urls(host, port_value),
        "localUrl": _local_url(host, port_value, loopback),
        # 口令门是否真的开着（调用方必须出示口令才能过）。
        "secretRequired": bool(gate.enabled),
        # 有没有配置口令。
        "secretSet": bool(secret),
        # 这个绑定下口令是不是强制的：非回环绑定没有口令就等于把整套 API
        # 敞开给局域网，所以应用会强制要求（缺失时自动生成并持久化）。
        # 本机来源不受这道门约束（见 server.py 的 guard 中间件）。
        "secretMandatory": not loopback,
        "secretSource": access_secret_source(secret=secret, store=store),
        # 「有没有权限看到口令明文」，与口令是否已设置无关——两件事分开，
        # 前端才不用靠猜。
        "secretVisible": bool(secret_visible),
    }
    return summary, (secret if (secret_visible and secret) else None)


def access_state(
    *,
    bind_host: str,
    port: int,
    gate: AccessGate,
    store: SecretStore | None = None,
    secret_visible: bool = False,
) -> AccessState:
    """这台实例当前的访问状态。

    ``secret_visible`` 由调用方判定（请求来源是不是本机、是不是过了口令门）：
    口令明文只对这两类调用方可见，其余一律是 ``None``。
    """
    summary, secret = _access_fields(
        bind_host=bind_host,
        port=port,
        gate=gate,
        store=store,
        secret_visible=secret_visible,
    )
    return {**summary, "secret": secret}


def access_summary(
    *,
    bind_host: str,
    port: int,
    gate: AccessGate,
    store: SecretStore | None = None,
    secret_visible: bool = False,
) -> AccessSummary:
    """访问状态里不含口令明文的那部分（bootstrap 用）。

    这里**永远**不含 ``secret``：bootstrap 是首屏聚合，口令明文只走
    ``GET /api/system/access``。
    """
    summary, _secret = _access_fields(
        bind_host=bind_host,
        port=port,
        gate=gate,
        store=store,
        secret_visible=secret_visible,
    )
    return summary


# 口令页是操作者被锁在门外时唯一能看到的页面，所以它自带样式：既不能依赖
# web/dist 构建过，也不能依赖静态资源通过口令门（/assets/* 同样要过 guard）。
# 但配色/圆角/字体沿用 web/src/styles.css 的设计令牌，布局里只引用同名变量，
# 不写死颜色；tests/test_access_page.py 会比对这里的取值与 styles.css，
# 两份调色板不可能悄悄漂移。
ACCESS_PAGE_TOKENS = {
    "bg": "#0b0e14",
    "surface-1": "#11151d",
    "surface-2": "#161b24",
    "border": "#2e3746",
    "border-soft": "#232b37",
    "text": "#e8edf5",
    "text-soft": "#c3ccda",
    "muted": "#9aa6b8",
    "text-faint": "#6f7c90",
    "accent": "#f0b45e",
    "accent-dim": "rgba(240, 180, 94, 0.14)",
    "accent-border": "rgba(240, 180, 94, 0.38)",
    "radius-sm": "6px",
    "radius": "9px",
    "radius-lg": "12px",
    "shadow-3": "0 18px 48px rgba(0, 0, 0, 0.5)",
    "font-ui": (
        '"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", system-ui, sans-serif'
    ),
    "font-display": (
        '"Segoe UI Variable Display", "Segoe UI", "Microsoft YaHei UI", system-ui, sans-serif'
    ),
    "font-mono": (
        '"Cascadia Code", "Cascadia Mono", "JetBrains Mono", Consolas, "Courier New", monospace'
    ),
}

# {{TOKENS}} / {{URL}} 由 access_page_html() 填充，避免与 CSS 的大括号打架。
ACCESS_PAGE_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>Tela Desktop · 需要访问口令</title>
<style>
:root {
  color-scheme: dark;
{{TOKENS}}
}
*, *::before, *::after { box-sizing: border-box; }
body {
  margin: 0; min-height: 100vh; padding: 32px;
  display: flex; align-items: center; justify-content: center;
  background: var(--bg); color: var(--text);
  font-family: var(--font-ui); font-size: 13px; line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}
main {
  width: 100%; max-width: 560px; padding: 32px;
  border: 1px solid var(--border); border-radius: var(--radius-lg);
  background: var(--surface-1); box-shadow: var(--shadow-3);
}
.eyebrow {
  display: inline-block; margin: 0 0 14px; padding: 3px 9px;
  border: 1px solid var(--accent-border); border-radius: 999px;
  background: var(--accent-dim); color: var(--accent);
  font-size: 11px; letter-spacing: 0.06em;
}
h1 {
  margin: 0 0 10px; font-family: var(--font-display);
  font-size: 19px; font-weight: 600; letter-spacing: -0.01em;
}
p { margin: 0 0 16px; color: var(--muted); }
p.lead { color: var(--text-soft); }
ol { margin: 0; padding-left: 20px; color: var(--muted); }
li { margin: 0 0 14px; }
li:last-child { margin-bottom: 0; }
li > span { display: block; margin-bottom: 8px; }
code { font-family: var(--font-mono); font-size: 12px; }
p code {
  padding: 2px 6px; border: 1px solid var(--border-soft);
  border-radius: var(--radius-sm); background: var(--surface-2); color: var(--text);
}
pre {
  margin: 0; padding: 12px 14px; overflow-x: auto;
  border: 1px solid var(--border-soft); border-radius: var(--radius);
  background: var(--surface-2);
}
pre code { color: var(--accent); }
footer {
  margin-top: 20px; padding-top: 14px;
  border-top: 1px solid var(--border-soft);
  color: var(--text-faint); font-size: 12px;
}
</style></head><body><main>
<p class="eyebrow">局域网访问</p>
<h1>需要访问口令</h1>
<p class="lead">这个实例开启了访问口令（<code>TELA_SHARED_SECRET</code>），直接打开地址不会授权。</p>
<ol>
<li><span>用带口令的完整链接访问一次：</span><pre><code>{{URL}}</code></pre></li>
<li>验证通过后会写入 <code>tela_access</code> cookie 并跳回干净地址，之后直接打开首页即可。</li>
<li>口令不会留在地址栏历史里；换了浏览器或清了 cookie，需要重新走一次。</li>
</ol>
<footer>口令由部署者设置。忘记口令时，需重启实例并修改 <code>TELA_SHARED_SECRET</code>。</footer>
</main></body></html>"""


def access_page_html(host_hint: str = "", scheme: str = "http") -> str:
    """口令页；``host_hint`` / ``scheme`` 来自请求，只用来把示例地址写准。"""
    host = (host_hint or "").strip()
    # Host 头是请求方给的，写回页面前必须确认它长得像个地址：只允许字母、
    # 数字、点、横线、方括号和冒号（IPv6 与 :port 都要过），并且转义。
    if not host or len(host) > 80 or not re.fullmatch(r"[A-Za-z0-9.\-\[\]:]+", host):
        host = "<主机>:<端口>"
    # 挂在 HTTPS 反向代理后面时，示例写 http:// 会把人引到一个连不上的地址。
    proto = (scheme or "").strip().lower()
    if proto not in {"http", "https"}:
        proto = "http"
    url = html.escape(f"{proto}://{host}/?k=<口令>")
    tokens = "\n".join(f"  --{name}: {value};" for name, value in ACCESS_PAGE_TOKENS.items())
    return ACCESS_PAGE_HTML.replace("{{TOKENS}}", tokens).replace("{{URL}}", url)
