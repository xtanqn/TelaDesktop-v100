"""Tela Desktop self-update: check GitHub Releases, download the setup, apply it.

The engine has its own updater (``app/engine.py``); this module only deals with
**the desktop client**. The update channel is the public GitHub Release of this
repository, which publishes a single ``TelaDesktop-Setup-<version>.exe`` asset
and a ``sha256:`` digest. Nothing is downloaded or installed unless the user
explicitly asks for it.

Installation is deliberately split in two steps so the render process is never
killed mid-job:

1. ``download()`` fetches and verifies the setup executable under
   ``<data root>/updates/<version>/``.
2. ``prepare_apply()`` writes a tiny PowerShell helper that waits for the
   current process to exit, runs the NSIS installer silently (``/S``, per-user
   install, so no UAC) and relaunches the app. ``launch_apply()`` starts that
   helper detached; the HTTP layer then asks the UI shell to quit.

The setup is unsigned. That is an existing distribution property, not something
this module can fix; the UI warns about SmartScreen on first run.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import paths
from .fetch import FetchError, download_file
from .util import human_bytes, now_iso, sha256_file, version_key

log = logging.getLogger(__name__)

APP_REPO = "mailzwj/TelaDesktop"
RELEASES_API = f"https://api.github.com/repos/{APP_REPO}/releases"
SETUP_PREFIX = "TelaDesktop-Setup-"
CHECK_TTL_SECONDS = 30 * 60

Emit = Callable[[str, str, float | None, dict[str, Any]], None]


class UpdateError(Exception):
    """A self-update failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "detail": self.detail}


def _version(text: str) -> str:
    raw = (text or "").strip().lstrip("vV")
    match = re.match(r"\d+\.\d+\.\d+", raw)
    return match.group(0) if match else raw


def _sha256_from_digest(value: Any) -> str:
    raw = str(value or "").strip()
    if raw.lower().startswith("sha256:"):
        raw = raw.split(":", 1)[1]
    return raw if re.fullmatch(r"[0-9a-fA-F]{64}", raw or "") else ""


def _setup_asset(release: dict[str, Any], latest: str) -> dict[str, Any] | None:
    """Pick the client installer from a release's assets.

    The exact name for this version wins; a case-insensitive ``Setup`` ``.exe``
    is the fallback so a renamed asset still works. Anything else (portable zip,
    checksums, engine archives) is ignored: applying the wrong file would either
    do nothing or install the wrong product.
    """
    wanted = f"{SETUP_PREFIX}{latest}.exe".lower()
    fallback: dict[str, Any] | None = None
    for asset in release.get("assets") or []:
        name = str(asset.get("name") or "")
        lower = name.lower()
        if not lower.endswith(".exe") or "setup" not in lower:
            continue
        item = {
            "name": name,
            "size": int(asset.get("size") or 0),
            "sha256": _sha256_from_digest(asset.get("digest")),
            "url": str(asset.get("browser_download_url") or ""),
        }
        if lower == wanted:
            return item
        version_in_name = re.search(r"(\d+\.\d+\.\d+)", name)
        if version_in_name and version_in_name.group(1) != latest:
            # Never offer a differently-versioned installer as "the latest"
            # (e.g. a release that only attached the previous build).
            continue
        if fallback is None:
            fallback = item
    return fallback


def _registered_install_dir() -> str:
    """``HKCU\\Software\\TelaStudio\\InstallDir`` written by the NSIS installer."""
    if os.name != "nt":
        return ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\TelaStudio") as key:
            value, _kind = winreg.QueryValueEx(key, "InstallDir")
            return str(value or "").strip()
    except OSError:
        return ""


def _same_dir(left: Path, right: Path) -> bool:
    try:
        return os.path.normcase(str(left.resolve())) == os.path.normcase(str(right.resolve()))
    except OSError:
        return False


def _ps_single(value: str) -> str:
    """Quote a literal for a single-quoted PowerShell string."""
    return "'" + str(value).replace("'", "''") + "'"


def build_apply_script(*, setup: Path, exe: Path, pid: int, log_path: Path) -> str:
    """PowerShell helper source: wait for exit, silent install, relaunch.

    Windows PowerShell 5.1 is the lowest common denominator on Windows 10/11,
    so the wait loop avoids ``Wait-Process -Timeout`` (not available there) and
    the file is written as UTF-8 **with BOM** for non-ASCII profile paths.
    """
    return f"""# Generated by Tela Desktop. Safe to delete after the update.
$ErrorActionPreference = 'SilentlyContinue'
$appPid = {int(pid)}
$setup = {_ps_single(str(setup))}
$exe = {_ps_single(str(exe))}
$log = {_ps_single(str(log_path))}

function Write-UpdateLog([string]$text) {{
  $stamp = Get-Date -Format 'yyyy-MM-ddTHH:mm:ssK'
  "$stamp $text" | Out-File -LiteralPath $log -Append -Encoding utf8
}}

if (-not (Test-Path -LiteralPath $setup)) {{
  Write-UpdateLog "setup missing: $setup"
  exit 2
}}

Write-UpdateLog "waiting for pid $appPid"
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Process -Id $appPid -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $deadline)) {{
  Start-Sleep -Milliseconds 250
}}
Start-Sleep -Milliseconds 800

Write-UpdateLog "running silent installer"
$proc = Start-Process -FilePath $setup -ArgumentList '/S' -Wait -PassThru
$code = if ($proc) {{ $proc.ExitCode }} else {{ -1 }}
Write-UpdateLog "installer exit code: $code"

if (Test-Path -LiteralPath $exe) {{
  Write-UpdateLog "relaunching $exe"
  Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe)
}} else {{
  Write-UpdateLog "executable not found, not relaunching"
}}
"""


def default_spawn(argv: list[str], *, flags: int, cwd: Path) -> None:
    subprocess.Popen(  # noqa: S603 - fixed argv built above, never shell=True
        argv,
        cwd=str(cwd),
        creationflags=flags,
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class AppUpdater:
    """Check the GitHub release, download and stage the desktop installer."""

    def __init__(
        self,
        *,
        current_version: str | None = None,
        repo: str | None = None,
        api_base: str | None = None,
        download_dir: Path | None = None,
        env_provider: Callable[[], dict[str, str]] | None = None,
        installable_provider: Callable[[], tuple[bool, str]] | None = None,
        pid_provider: Callable[[], int] | None = None,
        spawn: Callable[..., None] | None = None,
        client_factory: Callable[[], Any] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        from . import __version__

        self.current_version = current_version or __version__
        self.repo = repo or APP_REPO
        self.api_base = (api_base or RELEASES_API).rstrip("/")
        self.download_dir = download_dir or paths.updates_dir()
        self._env_provider = env_provider or (lambda: {})
        self._installable_provider = installable_provider
        self._pid_provider = pid_provider or os.getpid
        self._spawn = spawn or default_spawn
        self._client_factory = client_factory
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._check: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # update discovery
    # ------------------------------------------------------------------
    def _client(self) -> Any:
        import httpx

        proxy = str(self._env_provider().get("HTTPS_PROXY") or "") or None
        return httpx.Client(
            timeout=30,
            follow_redirects=True,
            proxy=proxy,
            headers={
                "User-Agent": f"TelaDesktop/{self.current_version} (+https://github.com/{self.repo})",
                "Accept": "application/vnd.github+json",
            },
        )

    def _fetch_release(self) -> dict[str, Any]:
        import httpx

        url = f"{self.api_base}/latest"
        factory = self._client_factory or self._client
        try:
            with factory() as client:
                resp = client.get(url)
        except Exception as exc:  # noqa: BLE001 - network/client failure
            raise UpdateError("UPDATE_OFFLINE", "无法连接 GitHub 检查客户端更新", str(exc)) from exc
        if resp.status_code == 404:
            raise UpdateError("UPDATE_NOT_FOUND", "还没有发布任何客户端版本", url)
        if resp.status_code == 403 and "rate limit" in resp.text.lower():
            raise UpdateError("UPDATE_RATE_LIMIT", "GitHub API 速率限制，请稍后再试", resp.text[:500])
        if resp.status_code != 200:
            raise UpdateError(
                "UPDATE_CHECK_FAILED",
                f"检查客户端更新失败（HTTP {resp.status_code}）",
                resp.text[:500],
            )
        data = resp.json()
        if not isinstance(data, dict):
            raise UpdateError("UPDATE_CHECK_FAILED", "更新响应格式异常", str(type(data)))
        return data

    def release_public(self, release: dict[str, Any]) -> dict[str, Any]:
        tag = str(release.get("tag_name") or "")
        latest = _version(tag) or "0.0.0"
        current = self.current_version
        asset = _setup_asset(release, latest)
        newer = bool(current) and version_key(latest) > version_key(current)
        # Never offer a draft; ``/releases/latest`` already excludes prereleases,
        # but a forced/pinned release payload may still be one.
        update_available = newer and not bool(release.get("draft")) and not bool(release.get("prerelease"))
        return {
            "current": current,
            "latest": latest,
            "tag": tag,
            "name": release.get("name") or tag,
            "notes": str(release.get("body") or ""),
            "publishedAt": release.get("published_at"),
            "htmlUrl": release.get("html_url") or f"https://github.com/{self.repo}/releases",
            "prerelease": bool(release.get("prerelease")),
            "draft": bool(release.get("draft")),
            "updateAvailable": update_available,
            "asset": asset,
            "checkedAt": now_iso(),
            "checkedEpoch": int(self._clock()),
            **self._installable_fields(),
        }

    def _installable_fields(self) -> dict[str, Any]:
        ok, reason = self.installable()
        return {"installable": ok, "installReason": reason}

    def installable(self) -> tuple[bool, str]:
        """Whether this instance can install an update in place.

        A frozen build only updates itself when the executable really lives in
        the directory the NSIS installer records. The portable ``dist`` tree and
        source checkout have no such record; silently installing to
        ``%LOCALAPPDATA%`` and relaunching the old portable exe would look like
        a successful update while changing nothing.
        """
        if self._installable_provider is not None:
            return self._installable_provider()
        if os.name != "nt":
            return False, "应用内更新仅支持 Windows。"
        if not paths.is_frozen():
            return False, "源码运行模式不支持应用内更新；请到 Release 页面下载安装包。"
        registered = _registered_install_dir()
        if not registered:
            return False, "当前是免安装目录版（没有安装记录），请到 Release 页面手动下载安装包。"
        if not _same_dir(Path(registered), paths.install_root()):
            return False, "当前程序目录与安装记录不一致，请重新运行安装包完成升级。"
        if not (paths.install_root() / paths.APP_EXE).is_file():
            return False, f"安装目录中找不到 {paths.APP_EXE}。"
        return True, ""

    def cached_check(self) -> dict[str, Any] | None:
        with self._lock:
            cached = self._check
        if not cached:
            return None
        # installability can change between calls (e.g. registry fixed externally)
        return {**cached, **self._installable_fields(), "cached": True}

    def check(self, force: bool = False) -> dict[str, Any]:
        now = self._clock()
        if not force:
            cached = self.cached_check()
            if cached and int(cached.get("checkedEpoch") or 0) > now - CHECK_TTL_SECONDS:
                return cached

        release = self._fetch_release()
        public = self.release_public(release)
        with self._lock:
            self._check = dict(public)
        return {**public, "cached": False}

    # ------------------------------------------------------------------
    # download
    # ------------------------------------------------------------------
    def download(
        self,
        check: dict[str, Any] | None = None,
        *,
        emit: Emit | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any]:
        emit = emit or (lambda *_args, **_kwargs: None)
        if check is None:
            check = self.check(force=False)
        version = str(check.get("latest") or "")
        if not check.get("updateAvailable"):
            raise UpdateError(
                "UPDATE_NOT_AVAILABLE",
                "当前已是最新版本",
                f"当前 {check.get('current')}，最新 {version}",
            )
        if bool(check.get("prerelease")):
            raise UpdateError("UPDATE_NOT_AVAILABLE", "最新发布仍是预发布版本，已跳过")
        asset = check.get("asset") or {}
        name = str(asset.get("name") or "")
        url = str(asset.get("url") or "")
        if not name or not url:
            raise UpdateError("UPDATE_ASSET_MISSING", "该版本没有提供 Windows 安装包", version)
        if not version:
            raise UpdateError("UPDATE_CHECK_FAILED", "发布信息缺少版本号")

        expected_size = int(asset.get("size") or 0)
        expected_sha = _sha256_from_digest(asset.get("sha256"))
        target_dir = self.download_dir / version
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / name

        if self._cached_ok(dest, expected_size, expected_sha):
            size = dest.stat().st_size
            emit(
                "download",
                f"使用已下载的安装包（{human_bytes(size)}）",
                100.0,
                {"version": version, "receivedBytes": size, "totalBytes": size, "cached": True},
            )
            return {
                "version": version,
                "path": str(dest),
                "sizeBytes": size,
                "sha256": expected_sha,
                "verified": "sha256" if expected_sha else "size",
                "cached": True,
            }

        if dest.exists():
            log.warning("discarding incomplete update package: %s", dest)
            dest.unlink(missing_ok=True)

        emit(
            "download",
            f"准备下载 Tela Desktop {version}…",
            0.0,
            {"version": version, "receivedBytes": 0, "totalBytes": expected_size},
        )

        def progress(phase: str, message: str, pct: float | None, extra: dict[str, Any]) -> None:
            emit(phase, message, pct, {**extra, "version": version})

        try:
            download_file(
                url,
                dest,
                headers={"Accept": "application/octet-stream"},
                expected_sha256=expected_sha,
                expected_size=expected_size,
                cancel=cancel,
                progress=progress,
            )
        except FetchError as exc:
            code = {
                "FETCH_CANCELLED": "UPDATE_CANCELLED",
                "FETCH_HASH_MISMATCH": "UPDATE_HASH_MISMATCH",
                "FETCH_OFFLINE": "UPDATE_OFFLINE",
            }.get(exc.code, "UPDATE_DOWNLOAD_FAILED")
            message = {
                "UPDATE_CANCELLED": "已取消下载更新",
                "UPDATE_HASH_MISMATCH": "安装包校验失败（SHA256 不匹配）",
                "UPDATE_OFFLINE": "下载更新时网络中断",
            }.get(code, "下载客户端更新失败")
            raise UpdateError(code, message, exc.detail or exc.message) from exc

        size = dest.stat().st_size
        if expected_size and size != expected_size:
            dest.unlink(missing_ok=True)
            raise UpdateError(
                "UPDATE_SIZE_MISMATCH",
                "安装包大小与发布信息不一致",
                f"expected {expected_size}, got {size}",
            )
        if not expected_sha:
            expected_sha = sha256_file(dest)
        emit(
            "verify",
            "安装包已下载并通过校验",
            100.0,
            {"version": version, "receivedBytes": size, "totalBytes": size, "verified": bool(asset.get("sha256"))},
        )
        self._prune(keep=version)
        return {
            "version": version,
            "path": str(dest),
            "sizeBytes": size,
            "sha256": expected_sha,
            "verified": "sha256" if asset.get("sha256") else "size",
            "cached": False,
        }

    def _cached_ok(self, path: Path, size: int, sha256: str) -> bool:
        try:
            if not path.is_file():
                return False
            actual = path.stat().st_size
            if size and actual != size:
                return False
            if sha256 and sha256_file(path).lower() != sha256.lower():
                return False
            return actual > 0
        except OSError:
            return False

    def _prune(self, *, keep: str) -> None:
        """Remove installers for other versions; keep logs and helper scripts."""
        try:
            children = list(self.download_dir.iterdir())
        except OSError:
            return
        for child in children:
            if not child.is_dir() or child.name == keep or child.name.startswith("."):
                continue
            try:
                for item in child.iterdir():
                    item.unlink(missing_ok=True)
                child.rmdir()
            except OSError:
                log.warning("could not remove old update package: %s", child)

    # ------------------------------------------------------------------
    # apply
    # ------------------------------------------------------------------
    def prepare_apply(
        self,
        *,
        setup_path: Path,
        pid: int | None = None,
        exe_path: Path | None = None,
        log_path: Path | None = None,
    ) -> dict[str, Any]:
        ok, reason = self.installable()
        if not ok:
            raise UpdateError("UPDATE_UNSUPPORTED", reason)
        setup = Path(setup_path)
        if not setup.is_file():
            raise UpdateError("UPDATE_NOT_READY", "安装包不存在，请重新下载", str(setup))
        exe = Path(exe_path) if exe_path else paths.install_root() / paths.APP_EXE
        if not exe.is_file():
            raise UpdateError("UPDATE_UNSUPPORTED", f"找不到应用可执行文件：{exe}")
        log_path = Path(log_path) if log_path else self.download_dir / "apply.log"
        self.download_dir.mkdir(parents=True, exist_ok=True)
        script = self.download_dir / "apply-update.ps1"
        source = build_apply_script(
            setup=setup,
            exe=exe,
            pid=pid if pid is not None else self._pid_provider(),
            log_path=log_path,
        )
        # Windows PowerShell 5.1 assumes the ANSI code page for BOM-less files;
        # the BOM keeps non-ASCII user-profile paths readable.
        script.write_bytes(b"\xef\xbb\xbf" + source.encode("utf-8"))
        log.info("staged update helper: %s", script)
        return {
            "script": str(script),
            "setup": str(setup),
            "exe": str(exe),
            "log": str(log_path),
        }

    def launch_apply(self, script_path: Path) -> None:
        if os.name != "nt":
            raise UpdateError("UPDATE_UNSUPPORTED", "应用内更新仅支持 Windows。")
        script = Path(script_path)
        if not script.is_file():
            raise UpdateError("UPDATE_NOT_READY", "更新脚本不存在", str(script))
        argv = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(script),
        ]
        # DETACHED_PROCESS: the helper must outlive this process.
        # CREATE_NO_WINDOW: the windowed build has no console to inherit.
        flags = 0x00000008 | 0x08000000
        try:
            self._spawn(argv, flags=flags, cwd=script.parent)
        except OSError as exc:
            raise UpdateError("UPDATE_LAUNCH_FAILED", "无法启动更新程序", str(exc)) from exc
        log.info("update helper launched: %s", script)


def human_size(value: int | None) -> str:
    """Small wrapper so the HTTP layer does not import ``util`` for one label."""
    return human_bytes(value)


__all__ = [
    "APP_REPO",
    "AppUpdater",
    "UpdateError",
    "build_apply_script",
    "SETUP_PREFIX",
    "human_size",
]
