"""Runtime dependency discovery for llama.cpp and FFmpeg.

Both tools are optional to *install* but one of them is needed at runtime:
``llama-server`` powers the local prompt assistant, while ``ffmpeg`` / ``ffprobe``
are used by tela and by :mod:`app.media`. The application can manage private
copies under ``<data_root>/tools`` or use a global installation; this module is
only concerned with finding the best one and describing it.

Precedence is deliberate and matches the onboarding copy:

1. an explicit path pinned in settings (never silently falls back),
2. a global ``PATH`` entry (unless it points inside our managed tree),
3. the application-managed copy under ``tools/``,
4. a few common per-user install locations.

The installer lives in the same module but is added in a later task; keeping the
probe code free of network access makes it cheap to call from ``bootstrap``.
"""

from __future__ import annotations

import glob
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import paths
from .config import SettingsStore
from .util import (
    atomic_write_json,
    now_iso,
    read_json,
    remove_tree_safe,
    run_capture,
    safe_extract_zip,
)

log = logging.getLogger(__name__)

LLAMA = "llama"
FFMPEG = "ffmpeg"

LLAMA_REPO = "ggml-org/llama.cpp"
LLAMA_ASSET_RE = re.compile(r"^llama-b(\d+)-bin-win-cuda-(\d+\.\d+)-x64\.zip$")
CUDART_ASSET_RE = re.compile(r"^cudart-llama-bin-win-cuda-(\d+\.\d+)-x64\.zip$")
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
FFMPEG_FALLBACK_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-win64-gpl.zip"
)


class DependencyError(Exception):
    """A dependency operation failed with a stable error code."""

    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


DepEmit = Callable[..., None]

DEP_LABELS = {LLAMA: "llama.cpp", FFMPEG: "FFmpeg"}
# FFmpeg is required for rendering; llama.cpp is only needed by the local
# prompt assistant, so a missing copy must not block onboarding.
DEP_REQUIRED = {LLAMA: False, FFMPEG: True}

_VERSION_RE = re.compile(r"version:\s*(\S+)\s+\(build\s+(\d+)")
_BUILD_ONLY_RE = re.compile(r"build\s+(\d+)")
_COMPILER_RE = re.compile(r"built with\s+(.+?)\s+for\s+Windows", re.I)
_DIR_BUILD_RE = re.compile(r"llama-b(\d+)", re.I)
_FFMPEG_VERSION_RE = re.compile(r"ffmpeg version\s+(\S+)", re.I)
_FFPROBE_VERSION_RE = re.compile(r"ffprobe version\s+(\S+)", re.I)
_DEVICE_RE = re.compile(r"^\s*(CUDA\d+):\s*(.+)$", re.I)
_FFMPEG_FEATURES = (
    ("libx264", "--enable-libx264"),
    ("libx265", "--enable-libx265"),
    ("nvenc", "--enable-nvenc"),
    ("cuda", "--enable-cuda"),
    ("cuda-llvm", "--enable-cuda-llvm"),
    ("vulkan", "--enable-vulkan"),
)


@dataclass
class DepInfo:
    """One dependency's public snapshot."""

    key: str
    label: str
    required: bool
    installed: bool = False
    state: str = "missing"  # ok | missing | broken
    source: str = "none"  # override | path | managed | none
    path: str = ""
    version: str = ""
    detail: str = ""
    managed: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    checked_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        data = {
            "key": self.key,
            "label": self.label,
            "required": self.required,
            "installed": self.installed,
            "state": self.state,
            "source": self.source,
            "path": self.path,
            "version": self.version,
            "detail": self.detail,
            "managed": self.managed,
            "checkedAt": self.checked_at,
        }
        data.update(self.extra)
        return data


class DependencyManager:
    """Discover the best llama.cpp / FFmpeg for the current settings.

    ``run`` / ``which`` / ``clock`` are injectable so tests never spawn a real
    binary. Probing is cached for 60 s (``deep`` probes for 5 min) because the
    bootstrap endpoint is read on every page load.
    """

    CACHE_TTL_S = 60.0
    DEEP_CACHE_TTL_S = 300.0

    def __init__(
        self,
        settings: SettingsStore,
        *,
        run: Callable[..., tuple[int, str]] | None = None,
        which: Callable[[str], str | None] | None = None,
        clock: Callable[[], float] | None = None,
        env: dict[str, str] | None = None,
        client_factory: Callable[[], Any] | None = None,
        hardware_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.settings = settings
        self._run = run or run_capture
        self._which = which or shutil.which
        self._clock = clock or time.time
        self._env = env if env is not None else os.environ
        self._client_factory = client_factory
        self._hardware_provider = hardware_provider or (lambda: {})
        self._cache: dict[tuple[str, bool], tuple[float, DepInfo]] = {}
        self._release_cache: tuple[float, dict[str, Any]] | None = None

    # -- public ---------------------------------------------------------
    def snapshot(self, *, refresh: bool = False, deep: bool = False) -> dict[str, DepInfo]:
        return {
            LLAMA: self.resolve(LLAMA, refresh=refresh, deep=deep),
            FFMPEG: self.resolve(FFMPEG, refresh=refresh, deep=deep),
        }

    def public(self, *, refresh: bool = False, deep: bool = False) -> dict[str, Any]:
        deps = self.snapshot(refresh=refresh, deep=deep)
        return {key: info.as_dict() for key, info in deps.items()}

    def resolve(
        self, key: str, *, refresh: bool = False, deep: bool = False
    ) -> DepInfo:
        if key not in DEP_LABELS:
            raise ValueError(f"unknown dependency: {key}")
        if not refresh:
            cached = self._cache.get((key, deep))
            if cached and self._clock() - cached[0] < (
                self.DEEP_CACHE_TTL_S if deep else self.CACHE_TTL_S
            ):
                return cached[1]
        info = self._discover_llama(deep=deep) if key == LLAMA else self._discover_ffmpeg()
        self._cache[(key, deep)] = (self._clock(), info)
        return info

    def invalidate(self) -> None:
        self._cache.clear()

    def tool_path_dirs(self) -> list[Path]:
        """Directories that should precede ``PATH`` for managed tools."""
        return self.settings.tool_path_dirs()

    def apply_process_path(self) -> None:
        """Prepend managed tool dirs to this process' ``PATH`` (idempotent).

        tela, :mod:`app.media` and ``tela doctor`` all resolve ``ffmpeg`` /
        ``ffprobe`` through ``PATH``. Adding the managed directory here means a
        one-click install works without asking the user to edit the system
        environment or restart the application.
        """
        dirs = [str(path) for path in self.tool_path_dirs() if path.is_dir()]
        if not dirs:
            return
        current = self._env.get("PATH", "")
        parts = [part for part in current.split(os.pathsep) if part]
        known = {part.rstrip("\\/").lower() for part in parts}
        prepend: list[str] = []
        for directory in dirs:
            token = directory.rstrip("\\/").lower()
            if token not in known:
                known.add(token)
                prepend.append(directory)
        if not prepend:
            return
        self._env["PATH"] = os.pathsep.join([*prepend, *parts])

    # -- llama.cpp ------------------------------------------------------
    def _discover_llama(self, *, deep: bool) -> DepInfo:
        info = DepInfo(
            key=LLAMA,
            label=DEP_LABELS[LLAMA],
            required=DEP_REQUIRED[LLAMA],
            checked_at=_now_iso(),
        )
        override = str(self.settings.section("tools").get("llamaPath") or "").strip()
        if override:
            info.source = "override"
            return self._probe_llama(Path(override), info, deep=deep, strict=True)

        global_path = self._which("llama-server")
        if global_path:
            path = Path(global_path)
            managed = _is_under(path, self._managed_llama_dirs())
            info.source = "managed" if managed else "path"
            info.managed = managed
            return self._probe_llama(path, info, deep=deep)

        managed_exe = self._find_managed_llama()
        if managed_exe:
            info.source = "managed"
            info.managed = True
            return self._probe_llama(managed_exe, info, deep=deep)

        for candidate in _common_llama_paths():
            if candidate.is_file():
                info.source = "path"
                return self._probe_llama(candidate, info, deep=deep)
        return info

    def _probe_llama(self, path: Path, info: DepInfo, *, deep: bool, strict: bool = False) -> DepInfo:
        info.path = str(path)
        if not path.is_file():
            info.state = "broken"
            info.detail = "指定的 llama-server 不存在"
            return info
        code, output = self._run([str(path), "--version"], timeout=15)
        version = ""
        build: int | None = None
        match = _VERSION_RE.search(output or "")
        if match:
            version = match.group(1)
            build = int(match.group(2))
        else:
            fallback = _BUILD_ONLY_RE.search(output or "")
            if fallback:
                build = int(fallback.group(1))
                version = f"b{build}"
            else:
                directory = _DIR_BUILD_RE.search(path.parent.name)
                if directory:
                    build = int(directory.group(1))
                    version = f"b{build}"
        compiler = ""
        compiler_match = _COMPILER_RE.search(output or "")
        if compiler_match:
            compiler = compiler_match.group(1).strip()
        if code != 0 or build is None:
            info.state = "broken"
            info.detail = (output or "").strip()[-400:] or f"llama-server --version 返回 {code}"
            return info

        info.installed = True
        info.state = "ok"
        info.version = f"b{build}" if not version.startswith("b") else version
        info.extra = {
            "build": build,
            "versionDetail": version,
            "compiler": compiler,
            "backend": "CUDA" if "cuda" in (output or "").lower() else "",
            "devices": [],
        }
        if deep:
            self._probe_llama_devices(path, info)
        if strict and info.state == "broken":
            return info
        return info

    def _probe_llama_devices(self, path: Path, info: DepInfo) -> None:
        code, output = self._run([str(path), "--list-devices"], timeout=60)
        devices = []
        for line in (output or "").splitlines():
            match = _DEVICE_RE.match(line)
            if match:
                devices.append(f"{match.group(1)}: {match.group(2).strip()}")
        info.extra["devices"] = devices
        if code != 0:
            info.state = "broken"
            info.detail = (output or "").strip()[-400:] or f"--list-devices 返回 {code}"
            return
        if not devices:
            info.state = "broken"
            info.detail = "llama.cpp 未检测到 CUDA 设备"
            return
        info.extra["backend"] = "CUDA"

    # -- ffmpeg ---------------------------------------------------------
    def _discover_ffmpeg(self) -> DepInfo:
        info = DepInfo(
            key=FFMPEG,
            label=DEP_LABELS[FFMPEG],
            required=DEP_REQUIRED[FFMPEG],
            checked_at=_now_iso(),
        )
        override = str(self.settings.section("tools").get("ffmpegPath") or "").strip()
        if override:
            info.source = "override"
            return self._probe_ffmpeg(Path(override), info, strict=True)

        # V100 branch: prefer the bundled/managed binary over system PATH. The
        # client ships its own FFmpeg under tools/ffmpeg/bin; using a random
        # system build first makes rendering depend on the host environment.
        managed = paths.ffmpeg_bin_dir() / "ffmpeg.exe"
        if managed.is_file():
            info.source = "managed"
            info.managed = True
            return self._probe_ffmpeg(managed, info)

        global_path = self._which("ffmpeg")
        if global_path:
            path = Path(global_path)
            managed = _is_under(path, [paths.ffmpeg_bin_dir()])
            info.source = "managed" if managed else "path"
            info.managed = managed
            return self._probe_ffmpeg(path, info)

        for candidate in _common_ffmpeg_paths():
            if candidate.is_file():
                info.source = "path"
                return self._probe_ffmpeg(candidate, info)
        return info

    def _probe_ffmpeg(self, path: Path, info: DepInfo, *, strict: bool = False) -> DepInfo:
        info.path = str(path)
        if not path.is_file():
            info.state = "broken"
            info.detail = "指定的 ffmpeg 不存在"
            return info
        code, output = self._run([str(path), "-version"], timeout=15)
        match = _FFMPEG_VERSION_RE.search(output or "")
        if code != 0 or not match:
            info.state = "broken"
            info.detail = (output or "").strip()[-400:] or f"ffmpeg -version 返回 {code}"
            return info
        info.version = match.group(1)
        info.installed = True

        ffprobe = path.with_name("ffprobe.exe")
        if not ffprobe.is_file():
            sibling = self._which("ffprobe")
            ffprobe = Path(sibling) if sibling else ffprobe
        if not ffprobe.is_file():
            info.state = "broken"
            info.detail = "找到 ffmpeg，但没有找到同目录或 PATH 中的 ffprobe"
            return info
        pcode, poutput = self._run([str(ffprobe), "-version"], timeout=15)
        pmatch = _FFPROBE_VERSION_RE.search(poutput or "")
        if pcode != 0 or not pmatch:
            info.state = "broken"
            info.detail = (poutput or "").strip()[-400:] or f"ffprobe -version 返回 {pcode}"
            return info

        features = [
            name for name, flag in _FFMPEG_FEATURES if flag in (output or "")
        ]
        info.state = "ok"
        info.extra = {
            "ffprobePath": str(ffprobe),
            "ffprobeVersion": pmatch.group(1),
            "features": features,
        }
        if strict and info.state == "broken":
            return info
        return info

    # -- install --------------------------------------------------------
    def install(
        self,
        key: str,
        *,
        emit: DepEmit | None = None,
        cancel: Any | None = None,
        force: bool = False,
    ) -> DepInfo:
        """Install (or reinstall) one dependency into ``tools/``."""
        emit = emit or (lambda *_args, **_kwargs: None)
        if key == LLAMA:
            self._install_llama(emit, cancel, force)
        elif key == FFMPEG:
            self._install_ffmpeg(emit, cancel, force)
        else:
            raise DependencyError("DEP_NOT_FOUND", f"未知依赖：{key}")
        self.invalidate()
        return self.resolve(key, refresh=True, deep=(key == LLAMA))

    def uninstall(self, key: str) -> None:
        info = self.resolve(key, refresh=True)
        if not info.managed:
            raise DependencyError(
                "DEP_NOT_MANAGED",
                "只能卸载应用安装的版本",
                "全局安装或手动指定的路径请自行管理",
            )
        if key == LLAMA:
            remove_tree_safe(Path(info.path).parent)
            (paths.llama_tools_dir() / "state.json").unlink(missing_ok=True)
        else:
            remove_tree_safe(paths.ffmpeg_tools_dir())
            (paths.ffmpeg_tools_dir() / "state.json").unlink(missing_ok=True)
        self.invalidate()

    def _install_llama(self, emit: DepEmit, cancel: Any | None, force: bool) -> None:
        release = self._latest_llama_release()
        build = int(release["build"])
        target = paths.llama_tools_dir() / f"b{build}"
        if target.exists():
            if not force:
                raise DependencyError(
                    "DEP_ALREADY_INSTALLED",
                    f"llama.cpp b{build} 已安装",
                    "传 force=true 可重新安装",
                )
            remove_tree_safe(target)

        downloads = paths.tools_downloads_dir()
        downloads.mkdir(parents=True, exist_ok=True)
        staging = paths.llama_tools_dir() / ".staging" / f"{int(time.time())}-{uuid.uuid4().hex[:8]}"
        try:
            emit("download", f"下载 llama.cpp b{build}…", 0, version=f"b{build}")
            main_zip = downloads / release["asset"]["name"]
            self._download(
                release["asset"]["browser_download_url"],
                main_zip,
                _digest(release["asset"]),
                emit,
                cancel,
            )
            safe_extract_zip(main_zip, staging, cancelled=_cancelled(cancel))
            exe = _find_file(staging, "llama-server.exe")
            if exe is None:
                raise DependencyError(
                    "DEP_EXTRACT_FAILED",
                    "llama.cpp 安装包中没有 llama-server.exe",
                )

            cudart = release.get("cudart")
            if cudart:
                emit("download", "下载 CUDA 运行库…", 0)
                cudart_zip = downloads / cudart["name"]
                self._download(
                    cudart["browser_download_url"],
                    cudart_zip,
                    _digest(cudart),
                    emit,
                    cancel,
                )
                cudart_dir = staging / ".cudart"
                safe_extract_zip(cudart_zip, cudart_dir, cancelled=_cancelled(cancel))
                for dll in cudart_dir.rglob("*.dll"):
                    shutil.copy2(dll, exe.parent / dll.name)

            emit("probe", "验证 llama.cpp…", None)
            probe = DepInfo(
                key=LLAMA,
                label=DEP_LABELS[LLAMA],
                required=False,
                path=str(exe),
            )
            self._probe_llama(exe, probe, deep=True)
            if probe.state != "ok":
                code = "DEP_LLAMA_NO_CUDA" if "CUDA" in probe.detail else "DEP_INSTALL_FAILED"
                raise DependencyError(code, "llama.cpp 无法启动", probe.detail)

            payload = exe.parent
            emit("activate", f"安装 llama.cpp b{build}…", 90)
            self._activate_dir(payload, target)
            self._write_state(
                paths.llama_tools_dir(),
                {
                    "schema": 1,
                    "version": f"b{build}",
                    "build": build,
                    "source": "managed",
                    "installedAt": now_iso(),
                    "asset": release["asset"]["name"],
                    "cudart": release["cudart"]["name"] if release.get("cudart") else "",
                },
            )
            remove_tree_safe(staging)
            emit("done", f"llama.cpp b{build} 安装完成", 100, version=f"b{build}")
        except DependencyError:
            remove_tree_safe(staging)
            raise
        except Exception as exc:  # noqa: BLE001 - map to a user-facing error
            remove_tree_safe(staging)
            raise DependencyError("DEP_INSTALL_FAILED", "llama.cpp 安装失败", str(exc)) from exc

    def _install_ffmpeg(self, emit: DepEmit, cancel: Any | None, force: bool) -> None:
        target = paths.ffmpeg_bin_dir()
        if target.exists():
            if not force:
                raise DependencyError(
                    "DEP_ALREADY_INSTALLED",
                    "FFmpeg 已安装",
                    "传 force=true 可重新安装",
                )
            remove_tree_safe(paths.ffmpeg_tools_dir())

        downloads = paths.tools_downloads_dir()
        downloads.mkdir(parents=True, exist_ok=True)
        zip_path = downloads / "ffmpeg-release-essentials.zip"
        staging = paths.ffmpeg_tools_dir() / ".staging" / f"{int(time.time())}-{uuid.uuid4().hex[:8]}"
        try:
            emit("download", "下载 FFmpeg…", 0)
            try:
                self._download(FFMPEG_URL, zip_path, "", emit, cancel)
            except DependencyError:
                # A different host serves a different archive; a resumed .part
                # from the first URL cannot be appended to it.
                zip_path.unlink(missing_ok=True)
                zip_path.with_name(zip_path.name + ".part").unlink(missing_ok=True)
                emit("download", "主源失败，尝试备用源…", 0)
                self._download(FFMPEG_FALLBACK_URL, zip_path, "", emit, cancel)
            safe_extract_zip(zip_path, staging, cancelled=_cancelled(cancel))
            ffmpeg = _find_file(staging, "ffmpeg.exe")
            if ffmpeg is None:
                raise DependencyError(
                    "DEP_EXTRACT_FAILED",
                    "FFmpeg 安装包中没有 ffmpeg.exe",
                )
            ffprobe = _find_file(staging, "ffprobe.exe")
            if ffprobe is None:
                raise DependencyError(
                    "DEP_EXTRACT_FAILED",
                    "FFmpeg 安装包中没有 ffprobe.exe",
                )
            if ffprobe.parent != ffmpeg.parent:
                shutil.copy2(ffprobe, ffmpeg.parent / ffprobe.name)

            probe = DepInfo(
                key=FFMPEG,
                label=DEP_LABELS[FFMPEG],
                required=True,
                path=str(ffmpeg),
            )
            self._probe_ffmpeg(ffmpeg, probe)
            if probe.state != "ok":
                raise DependencyError("DEP_INSTALL_FAILED", "FFmpeg 无法启动", probe.detail)

            emit("activate", "安装 FFmpeg…", 90)
            self._activate_dir(ffmpeg.parent, target)
            self._write_state(
                paths.ffmpeg_tools_dir(),
                {
                    "schema": 1,
                    "version": probe.version,
                    "source": "managed",
                    "installedAt": now_iso(),
                    "sourceUrl": FFMPEG_URL,
                },
            )
            remove_tree_safe(staging)
            emit("done", f"FFmpeg {probe.version} 安装完成", 100, version=probe.version)
        except DependencyError:
            remove_tree_safe(staging)
            raise
        except Exception as exc:  # noqa: BLE001
            remove_tree_safe(staging)
            raise DependencyError("DEP_INSTALL_FAILED", "FFmpeg 安装失败", str(exc)) from exc

    # -- install helpers ------------------------------------------------
    def _latest_llama_release(self) -> dict[str, Any]:
        if self._release_cache and self._clock() - self._release_cache[0] < 3600:
            return self._release_cache[1]
        url = f"https://api.github.com/repos/{LLAMA_REPO}/releases?per_page=20"
        try:
            with self._client() as client:
                response = client.get(
                    url,
                    headers={
                        "Accept": "application/vnd.github+json",
                        "User-Agent": "TelaDesktop/deps",
                    },
                )
        except Exception as exc:  # noqa: BLE001
            raise DependencyError("DEP_DOWNLOAD_FAILED", "无法连接 GitHub 检查 llama.cpp", str(exc)) from exc
        if response.status_code == 403 and "rate limit" in response.text.lower():
            raise DependencyError(
                "DEP_RATE_LIMIT",
                "GitHub API 速率限制，请稍后再试",
                response.text[:400],
            )
        if response.status_code != 200:
            raise DependencyError(
                "DEP_DOWNLOAD_FAILED",
                f"检查 llama.cpp 发布失败（HTTP {response.status_code}）",
                response.text[:400],
            )
        releases = response.json()
        if not isinstance(releases, list):
            raise DependencyError("DEP_DOWNLOAD_FAILED", "llama.cpp 发布响应格式异常")

        for release in releases:
            assets = release.get("assets") or []
            candidates = []
            for asset in assets:
                match = LLAMA_ASSET_RE.match(str(asset.get("name") or ""))
                if match:
                    candidates.append(
                        {
                            **asset,
                            "build": int(match.group(1)),
                            "cuda": match.group(2),
                        }
                    )
            if not candidates:
                continue
            build = max(item["build"] for item in candidates)
            same_build = [item for item in candidates if item["build"] == build]
            chosen = _choose_cuda(
                [item["cuda"] for item in same_build],
                str(self._hardware_provider().get("driverCudaCeiling") or "12.8"),
            )
            asset = next(item for item in same_build if item["cuda"] == chosen)
            cudart = None
            major = chosen.split(".", 1)[0]
            if not _has_cudart(major):
                for item in assets:
                    match = CUDART_ASSET_RE.match(str(item.get("name") or ""))
                    if match and match.group(1) == chosen:
                        cudart = item
                        break
            result = {"build": build, "cuda": chosen, "asset": asset, "cudart": cudart}
            self._release_cache = (self._clock(), result)
            return result
        raise DependencyError(
            "DEP_LLAMA_RELEASE_MISSING",
            "没有找到可用的 Windows CUDA llama.cpp 发布",
            "GitHub release 资产名可能已变化；可手动指定 llama-server.exe",
        )

    def _client(self) -> Any:
        if self._client_factory:
            return self._client_factory()
        import httpx

        proxy = str(self.settings.section("download").get("proxy") or "").strip()
        return httpx.Client(
            timeout=60,
            follow_redirects=True,
            proxy=proxy or None,
            headers={"User-Agent": "TelaDesktop/deps"},
        )

    def _download(
        self,
        url: str,
        dest: Path,
        sha256: str,
        emit: DepEmit,
        cancel: Any | None,
    ) -> None:
        if dest.is_file() and dest.stat().st_size > 0:
            emit("download", f"复用已下载的 {dest.name}", 100)
            return

        def progress(phase: str, message: str, pct: float | None, extra: dict[str, Any]) -> None:
            emit(phase, message, pct, **extra)

        try:
            from .fetch import FetchError, download_file

            download_file(
                url,
                dest,
                proxy=str(self.settings.section("download").get("proxy") or "").strip() or None,
                expected_sha256=sha256,
                cancel=cancel,
                progress=progress,
                client_factory=self._client_factory,
            )
        except FetchError as exc:
            if exc.code == "FETCH_CANCELLED":
                raise DependencyError("DEP_CANCELLED", "已取消安装") from exc
            if exc.code == "FETCH_HASH_MISMATCH":
                raise DependencyError("DEP_VERIFY_FAILED", exc.message, exc.detail) from exc
            raise DependencyError("DEP_DOWNLOAD_FAILED", exc.message, exc.detail) from exc

    def _activate_dir(self, source: Path, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        backup = target.with_name(target.name + ".old")
        if backup.exists():
            remove_tree_safe(backup)
        had_target = target.exists()
        if had_target:
            os.replace(target, backup)
        try:
            os.replace(source, target)
        except OSError:
            if had_target and backup.exists():
                os.replace(backup, target)
            raise
        remove_tree_safe(backup)

    def _write_state(self, root: Path, data: dict[str, Any]) -> None:
        root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(root / "state.json", data)

    def _managed_llama_dirs(self) -> list[Path]:
        root = paths.llama_tools_dir()
        if not root.is_dir():
            return []
        return [child for child in root.iterdir() if child.is_dir()]

    def _find_managed_llama(self) -> Path | None:
        candidates = [
            child / "llama-server.exe"
            for child in self._managed_llama_dirs()
            if (child / "llama-server.exe").is_file()
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda path: _build_from_name(path.parent.name))


def _digest(asset: dict[str, Any]) -> str:
    value = str(asset.get("digest") or "")
    return value.split(":", 1)[1] if value.startswith("sha256:") else ""


def _find_file(root: Path, name: str) -> Path | None:
    direct = root / name
    if direct.is_file():
        return direct
    try:
        return next((item for item in root.rglob(name) if item.is_file()), None)
    except OSError:
        return None


def _cancelled(cancel: Any | None) -> Callable[[], bool] | None:
    if cancel is None:
        return None
    return lambda: bool(cancel.is_set())


def _version_key(value: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in value.split("."))
    except ValueError:
        return (0,)


def _choose_cuda(versions: list[str], ceiling: str) -> str:
    """Pick the newest CUDA variant compatible with the driver.

    CUDA minor-version compatibility lets a 13.5 build run on a 13.1 driver, so
    the same major version wins even when its minor is above the ceiling.
    """
    if not versions:
        return ""
    major = _version_key(ceiling)[0]
    same_major = [value for value in versions if _version_key(value)[0] == major]
    if same_major:
        return max(same_major, key=_version_key)
    under = [value for value in versions if _version_key(value) <= _version_key(ceiling)]
    if under:
        return max(under, key=_version_key)
    return min(versions, key=_version_key)


def _has_cudart(major: str) -> bool:
    roots: list[Path] = []
    windir = os.environ.get("WINDIR") or "C:/Windows"
    roots.append(Path(windir) / "System32")
    for entry in (os.environ.get("PATH") or "").split(os.pathsep):
        if entry:
            roots.append(Path(entry))
    for root in roots:
        try:
            if any(root.glob(f"cudart64_{major}*.dll")):
                return True
        except OSError:
            continue
    return False


def _build_from_name(name: str) -> int:
    match = _DIR_BUILD_RE.search(name)
    return int(match.group(1)) if match else 0


def _is_under(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
            return True
        except (OSError, ValueError):
            continue
    return False


def _now_iso() -> str:
    from .util import now_iso

    return now_iso()


def _common_llama_paths() -> list[Path]:
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    results = [
        local / "Programs" / "llama.cpp" / "llama-server.exe",
        home / "scoop" / "apps" / "llama.cpp" / "current" / "llama-server.exe",
        Path("C:/Program Files/llama.cpp/llama-server.exe"),
        home / "llama.cpp" / "llama-server.exe",
        Path("C:/llama.cpp/llama-server.exe"),
    ]
    # Portable developer installs are often unpacked as ``<drive>:\UserApps\
    # llama-b<build>-...`` without touching PATH. Checking the directory's
    # existence first keeps this to a couple of stats on normal machines.
    for letter in "CDEFGH":
        base = Path(f"{letter}:/UserApps")
        try:
            if not base.is_dir():
                continue
            results.extend(sorted(base.glob("llama-*/llama-server.exe"), reverse=True))
        except OSError:
            continue
    return results


def _common_ffmpeg_paths() -> list[Path]:
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    results: list[Path] = []
    for pattern in (
        "C:/Program Files/ffmpeg*/bin/ffmpeg.exe",
        str(local / "Microsoft" / "WinGet" / "Packages" / "Gyan.FFmpeg*" / "**" / "bin" / "ffmpeg.exe"),
    ):
        results.extend(Path(item) for item in glob.glob(pattern, recursive=True))
    results.append(home / "scoop" / "shims" / "ffmpeg.exe")
    choco = Path(os.environ.get("ChocolateyInstall") or "C:/ProgramData/chocolatey")
    results.append(choco / "bin" / "ffmpeg.exe")
    return results
