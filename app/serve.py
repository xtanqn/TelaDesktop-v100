"""Local ``tela serve`` lifecycle: start, health, free, stop.

The desktop app never talks to the engine's HTTP API for rendering (that goes
through :class:`app.runner.JobRunner`), but ``tela serve`` is a long-running
child process with its own port. This module owns that process so the HTTP
layer only sees a state machine and never touches ``subprocess`` directly.

Lifecycle::

    stopped -> starting -> ready -> stopping -> stopped
                    |         |
                    +---------+--> failed / degraded

``degraded`` means the process is still alive but ``/health`` stopped answering
(or stopped reporting ``ready``). It is deliberately distinct from ``failed``:
the user can still try ``/free`` or stop it without losing the log.

The real engine's ``/health`` answers **200 while it is still loading weights**
(with ``ready: false``), so HTTP 200 alone is not "ready" - ``ready`` must be
literally ``true``. That was measured against tela 0.5.18.
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .command import format_lora
from .config import SettingsStore
from .events import EventBus
from .netutil import lan_addresses, local_http_client
from .util import CREATE_NO_WINDOW, now_iso, tail_text
from .winjob import JobObject

log = logging.getLogger(__name__)

READY_TIMEOUT = 120.0
PROBE_INTERVAL = 0.5
MONITOR_INTERVAL = 3.0
DEGRADED_AFTER = 3

# Flags the manager owns. Letting ``extraArgs`` repeat them silently produces a
# second ``--listen`` (the engine takes the last one) or a checkpoint that does
# not match what the panel says it started.
CONTROLLED_FLAGS = {
    "--models",
    "--checkpoint",
    "--preset",
    "--listen",
    "--port",
    "--crf",
    "--pix-fmt",
    "--preload-codecs",
    "--quant",
    "--lora",
    "--text-encoder",
    "--video-vae",
    "--video-vae-decode",
    "--audio-vae",
}

_PIX_FMTS = {"yuv420p", "yuv444p"}


class ServeError(Exception):
    """An actionable ``tela serve`` problem for the HTTP layer."""

    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "detail": self.detail}


def _port_available(host: str, port: int) -> bool:
    if port < 1 or port > 65535:
        return False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, port))
        return True
    except OSError:
        return False


class ServeManager:
    """Own one ``tela serve`` child process and expose its state.

    Testing hooks (all optional): ``popen``, ``probe``, ``sleep``, ``clock``,
    ``log_dir`` and ``monitor_interval``. They keep the unit tests off the GPU
    and out of a real 25-second weight load.
    """

    def __init__(
        self,
        settings: SettingsStore,
        bus: EventBus | None = None,
        *,
        engine_provider: Callable[[], dict[str, Any] | None],
        allow_lan_provider: Callable[[], bool] | None = None,
        popen: Callable[..., Any] | None = None,
        probe: Callable[[int], dict[str, Any] | None] | None = None,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        log_dir: Path | None = None,
        monitor_interval: float = MONITOR_INTERVAL,
    ) -> None:
        self.settings = settings
        self.bus = bus
        self._engine_provider = engine_provider
        self._allow_lan = allow_lan_provider or (lambda: False)
        self._popen = popen or subprocess.Popen
        self._sleep = sleep or time.sleep
        self._clock = clock or time.time
        self._monitor_interval = max(0.01, float(monitor_interval))
        self._probe_override = probe
        self._log_dir = log_dir

        self._lock = threading.RLock()
        self._state = "stopped"
        self._process: Any = None
        self._job: JobObject | None = None
        self._thread: threading.Thread | None = None
        self._monitor: threading.Thread | None = None
        self._monitor_stop = threading.Event()
        self._start_cancel = threading.Event()
        self._log_file: Any = None
        self._log_path: Path | None = None
        self._options: dict[str, Any] = {}
        self._argv: list[str] = []
        self._host = "127.0.0.1"
        self._port = 0
        self._started_at: float | None = None
        self._started_iso: str | None = None
        self._health: dict[str, Any] | None = None
        self._health_failures = 0
        self._error: dict[str, str] | None = None
        self._last_exit: int | None = None
        self._preload = True
        self._owner = "manual"
        self._fingerprint = ""

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def is_running(self) -> bool:
        """True while a serve process exists (including mid-start)."""
        with self._lock:
            return self._state in {"starting", "ready", "degraded", "stopping"}

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._state
            process = self._process
            uptime = (
                round(max(0.0, self._clock() - self._started_at), 1)
                if self._started_at and state in {"starting", "ready", "degraded"}
                else 0.0
            )
            health = dict(self._health) if isinstance(self._health, dict) else None
            options = dict(self._options)
            pid = getattr(process, "pid", None) if process is not None else None
            port = self._port
            host = self._host
            preload = bool(options.get("preloadCodecs", self._preload))
            data = {
                "state": state,
                "owner": self._owner,
                "fingerprint": self._fingerprint,
                "running": state in {"starting", "ready", "degraded", "stopping"},
                "ready": state == "ready",
                "pid": pid,
                "host": host,
                "port": port,
                "url": f"http://127.0.0.1:{port}"
                if port and state in {"starting", "ready", "degraded", "stopping"}
                else "",
                "lan": host not in {"127.0.0.1", ""},
                "lanUrls": [f"http://{ip}:{port}" for ip in lan_addresses()] if host == "0.0.0.0" and port else [],
                "startedAt": self._started_iso,
                "uptimeS": uptime,
                "engineVersion": str(options.get("engineVersion") or ""),
                "checkpoint": str(options.get("checkpoint") or ""),
                "preset": str(options.get("preset") or ""),
                "quant": str(options.get("quant") or ""),
                "loras": list(options.get("loras") or []),
                "crf": options.get("crf", 16),
                "pixFmt": options.get("pixFmt", "yuv420p"),
                "preloadCodecs": preload,
                "extraArgs": list(options.get("extraArgs") or []),
                "health": health,
                "vram": _vram_block(health),
                "error": dict(self._error) if self._error else None,
                "logPath": str(self._log_path) if self._log_path else "",
                "argv": list(self._argv),
                "exitCode": self._last_exit,
            }
        return data

    def start(
        self,
        options: dict[str, Any] | None = None,
        *,
        wait: bool = False,
        owner: str = "manual",
        fingerprint: str = "",
    ) -> dict[str, Any]:
        """Validate, spawn the engine and begin health polling.

        Returns as soon as ``starting`` is published unless ``wait`` is true;
        the HTTP layer must not block for the ~25 s weight load.
        """
        with self._lock:
            if self._state in {"starting", "ready", "degraded", "stopping"}:
                raise ServeError("SERVE_BUSY", "tela serve 已在运行", f"当前状态：{self._state}")
            normalized = self._normalize(dict(options or {}))
            self._state = "starting"
            self._owner = owner
            self._fingerprint = str(fingerprint or "")
            self._error = None
            self._health = None
            self._last_exit = None
            self._options = normalized
            self._host = normalized["host"]
            self._port = normalized["port"]
            self._preload = bool(normalized["preloadCodecs"])
            self._started_at = self._clock()
            self._started_iso = now_iso()
            self._start_cancel = threading.Event()
            self._monitor_stop = threading.Event()
        self._publish()
        thread = threading.Thread(
            target=self._start_worker,
            args=(normalized,),
            name="tela-serve-start",
            daemon=True,
        )
        self._thread = thread
        thread.start()
        if wait:
            thread.join(timeout=READY_TIMEOUT + 5)
        return self.status()

    def stop(self, *, reason: str = "") -> dict[str, Any]:
        """Free VRAM (best effort), then terminate the child tree."""
        with self._lock:
            if self._state == "stopped" and self._process is None:
                return self.status()
            was_ready = self._state == "ready"
            process = self._process
            job = self._job
            self._state = "stopping"
            self._start_cancel.set()
            self._monitor_stop.set()
        self._publish()

        if was_ready:
            try:
                self._request("POST", "/free", timeout=5.0)
            except ServeError:
                log.debug("tela serve /free failed during stop", exc_info=True)

        if job is not None:
            job.terminate()
        if process is not None:
            try:
                process.wait(timeout=3)
            except Exception:  # noqa: BLE001 - already gone / not waitable
                try:
                    process.kill()
                except Exception:  # noqa: BLE001
                    pass
        if job is not None:
            job.close()

        with self._lock:
            log_file = self._log_file
            self._log_file = None
            self._process = None
            self._job = None
            self._state = "stopped"
            self._owner = "manual"
            self._fingerprint = ""
            self._health = None
            self._health_failures = 0
            self._error = None
            self._started_at = None
            self._started_iso = None
        if log_file is not None:
            try:
                log_file.close()
            except Exception:  # noqa: BLE001
                pass
        self._publish()
        log.info("tela serve stopped (%s)", reason or "manual")
        return self.status()

    def free(self) -> dict[str, Any]:
        """``POST /free`` and report the VRAM delta measured by ``/health``."""
        with self._lock:
            if self._state != "ready":
                raise ServeError("SERVE_NOT_RUNNING", "tela serve 尚未就绪", f"当前状态：{self._state}")
            before = _vram_block(self._health)
        _status, result, _text = self._request("POST", "/free", timeout=30.0)
        if not isinstance(result, dict):
            result = {}
        # Give the engine a moment to return the pages before re-reading.
        self._sleep(0.2)
        health = self._probe()
        after = _vram_block(health or self._health)
        with self._lock:
            if health is not None:
                self._health = health
        self._publish()
        before_free = before.get("freeMb")
        after_free = after.get("freeMb")
        freed = (
            round(float(after_free) - float(before_free), 1)
            if isinstance(before_free, (int, float)) and isinstance(after_free, (int, float))
            else None
        )
        return {
            "ok": bool(result.get("ok", True)),
            "raw": result,
            "before": before,
            "after": after,
            "freedMb": freed,
            "serve": self.status(),
        }

    def log_tail(self, lines: int = 300) -> dict[str, Any]:
        with self._lock:
            path = self._log_path
        if path is None:
            return {"path": "", "lines": [], "sizeBytes": 0}
        text = tail_text(path, lines=max(1, min(int(lines), 2000)))
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        return {
            "path": str(path),
            "lines": text.splitlines() if text else [],
            "sizeBytes": size,
        }

    def shutdown(self) -> None:
        try:
            self.stop(reason="shutdown")
        except Exception:  # noqa: BLE001 - never block application exit
            log.warning("tela serve shutdown failed", exc_info=True)

    # ------------------------------------------------------------------
    # option validation
    # ------------------------------------------------------------------
    def _normalize(self, raw: dict[str, Any]) -> dict[str, Any]:
        engine = self._engine()
        checkpoint = str(raw.get("checkpoint") or "").strip()
        preset = str(raw.get("preset") or "").strip()
        if checkpoint and preset:
            raise ServeError(
                "SERVE_INVALID",
                "checkpoint 与 preset 只能二选一",
                "引擎不接受同时传入 --checkpoint 与 --preset。",
            )

        if checkpoint:
            checkpoint = str(self._resolve_checkpoint(checkpoint))
        if preset:
            preset = str(self._resolve_preset(preset, engine))

        port = raw.get("port")
        try:
            port = int(port or 0)
        except (TypeError, ValueError) as exc:
            raise ServeError("SERVE_INVALID", "端口必须是数字", str(raw.get("port"))) from exc
        if port == 0:
            port = int(self.settings.serve_port() or 8765)
        if not 1 <= port <= 65535:
            raise ServeError("SERVE_INVALID", "端口超出范围", f"{port} 不在 1..65535")

        lan = bool(raw.get("lan"))
        if lan and not self._allow_lan():
            raise ServeError(
                "SERVE_LAN_DISABLED",
                "局域网监听未开启",
                "请先在服务页开启「局域网访问」并确认安全风险。",
            )
        if lan and not bool(raw.get("lanConfirmed")):
            raise ServeError(
                "SERVE_LAN_CONFIRM",
                "需要二次确认局域网访问",
                "tela serve 没有鉴权；开放到局域网前必须显式确认。",
            )
        host = "0.0.0.0" if lan else "127.0.0.1"
        if not _port_available(host, port):
            raise ServeError("SERVE_PORT_IN_USE", f"端口 {port} 已被占用", f"监听地址 {host}:{port}")

        crf_raw = raw.get("crf", 16)
        try:
            crf = int(crf_raw)
        except (TypeError, ValueError) as exc:
            raise ServeError("SERVE_INVALID", "CRF 必须是整数", str(crf_raw)) from exc
        if not 0 <= crf <= 51:
            raise ServeError("SERVE_INVALID", "CRF 超出范围", f"{crf} 不在 0..51")

        pix_fmt = str(raw.get("pixFmt") or "yuv420p").strip().lower()
        if pix_fmt not in _PIX_FMTS:
            raise ServeError("SERVE_INVALID", "像素格式只支持 yuv420p / yuv444p", pix_fmt)

        quant = str(raw.get("quant") or "").strip()
        if quant:
            for part in quant.split(","):
                key, sep, value = part.partition("=")
                if not sep or not key.strip() or not value.strip():
                    raise ServeError("SERVE_INVALID", "quant 需要 key=value 形式", quant)

        loras: list[dict[str, Any]] = []
        for item in raw.get("loras") or []:
            if not isinstance(item, dict):
                raise ServeError("SERVE_INVALID", "LoRA 参数格式不正确", repr(item))
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            resolved = self._resolve_model_file(path, ("loras", "lora"))
            if resolved is None:
                raise ServeError("SERVE_INVALID", "LoRA 文件不存在", path)
            entry: dict[str, Any] = {"path": str(resolved)}
            if item.get("strength") is not None:
                try:
                    entry["strength"] = float(item["strength"])
                except (TypeError, ValueError) as exc:
                    raise ServeError("SERVE_INVALID", "LoRA 强度必须是数字", repr(item.get("strength"))) from exc
            mode = str(item.get("mode") or "").strip()
            if mode:
                entry["mode"] = mode
            loras.append(entry)

        extra: list[str] = []
        for token in raw.get("extraArgs") or []:
            text = str(token).strip()
            if not text:
                continue
            if "\r" in text or "\n" in text:
                raise ServeError("SERVE_INVALID", "高级参数不能包含换行", text)
            if " " in text:
                raise ServeError(
                    "SERVE_INVALID",
                    "高级参数每行只能是一个 token",
                    f"「{text}」包含空格；请拆成多行，带空格的路径请改用对应字段。",
                )
            head = text.split("=", 1)[0]
            if head in CONTROLLED_FLAGS:
                raise ServeError(
                    "SERVE_INVALID",
                    f"高级参数不能覆盖 {head}",
                    "该参数由服务页管理，请使用上方字段。",
                )
            extra.append(text)

        return {
            "engineExe": str(engine["exePath"]),
            "engineVersion": str(engine.get("version") or ""),
            "host": host,
            "port": port,
            "checkpoint": checkpoint,
            "preset": preset,
            "quant": quant,
            "textEncoder": str(raw.get("textEncoder") or "").strip(),
            "videoVae": str(raw.get("videoVae") or "").strip(),
            "videoVaeDecode": str(raw.get("videoVaeDecode") or "").strip(),
            "audioVae": str(raw.get("audioVae") or "").strip(),
            "loras": loras,
            "crf": crf,
            "pixFmt": pix_fmt,
            "preloadCodecs": bool(raw.get("preloadCodecs", True)),
            "extraArgs": extra,
            "lan": lan,
        }

    def _engine(self) -> dict[str, Any]:
        try:
            engine = self._engine_provider()
        except Exception as exc:  # noqa: BLE001 - provider is our own code
            raise ServeError("SERVE_NO_ENGINE", "无法读取 tela 引擎", str(exc)) from exc
        if not engine or not engine.get("exePath"):
            raise ServeError(
                "SERVE_NO_ENGINE",
                "尚未安装 tela 引擎",
                "请先在设置 → 引擎中安装或链接引擎。",
            )
        return engine

    def _resolve_model_file(self, value: str, role_dirs: tuple[str, ...]) -> Path | None:
        path = Path(value).expanduser()
        if path.is_absolute() or path.drive:
            return path.resolve() if path.is_file() else None
        for root in self.settings.model_roots():
            for dirname in role_dirs:
                candidate = root / dirname / value
                if candidate.is_file():
                    return candidate.resolve()
        return None

    def _resolve_checkpoint(self, value: str) -> Path:
        path = self._resolve_model_file(value, ("diffusion_models",))
        if path is None:
            raise ServeError("SERVE_INVALID", "checkpoint 不存在", value)
        return path

    def _resolve_preset(self, value: str, engine: dict[str, Any]) -> Path:
        path = Path(value).expanduser()
        if not path.is_absolute():
            exe = Path(str(engine.get("exePath") or ""))
            # V100 flat layout keeps presets inside versions/<ver>/presets;
            # official bin layout keeps them at versions/<ver>/presets too,
            # reachable from bin/tela.exe via parent.parent. Check both.
            candidates = (exe.parent / "presets" / value, exe.parent.parent / "presets" / value)
            path = next((item.with_suffix(".txt") if item.suffix.lower() != ".txt" else item for item in candidates if (item.with_suffix(".txt") if item.suffix.lower() != ".txt" else item).is_file()), candidates[1].with_suffix(".txt"))
        if not path.is_file():
            raise ServeError("SERVE_INVALID", "preset 不存在", str(path))
        return path.resolve()

    # ------------------------------------------------------------------
    # process + health
    # ------------------------------------------------------------------
    def _build_argv(self, options: dict[str, Any]) -> list[str]:
        argv = [
            str(options["engineExe"]),
            "serve",
            "--models",
            str(self.settings.models_dir()),
            "--listen",
            f"{options['host']}:{options['port']}",
        ]
        if options.get("checkpoint"):
            argv.extend(["--checkpoint", str(options["checkpoint"])])
        elif options.get("preset"):
            argv.extend(["--preset", str(options["preset"])])
        # Put explicit component paths before --quant: --video-vae-decode
        # resets the VAE decode precision to int8 for re-probing, so the path
        # must be parsed before an explicit quant=vae-video-dec=fp16.
        for flag, key in (
            ("--text-encoder", "textEncoder"),
            ("--video-vae", "videoVae"),
            ("--video-vae-decode", "videoVaeDecode"),
            ("--audio-vae", "audioVae"),
        ):
            value = str(options.get(key) or "").strip()
            if value:
                argv.extend([flag, value])
        if options.get("quant"):
            for part in str(options["quant"]).split(","):
                part = part.strip()
                if part:
                    argv.extend(["--quant", part])
        for lora in options.get("loras") or []:
            token = format_lora(lora)
            if token:
                argv.extend(["--lora", token])
        argv.extend(["--crf", str(options["crf"])])
        argv.extend(["--pix-fmt", str(options["pixFmt"])])
        argv.extend(["--preload-codecs", "on" if options.get("preloadCodecs") else "off"])
        argv.extend(str(token) for token in options.get("extraArgs") or [])
        return argv

    def _start_worker(self, options: dict[str, Any]) -> None:
        process = None
        log_file = None
        try:
            argv = self._build_argv(options)
            log_path = self._new_log_path(options)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_file = log_path.open("w", encoding="utf-8", errors="replace")
            env = os.environ.copy()
            env.update(self.settings.env_for_engine())
            env.setdefault("NO_COLOR", "1")
            popen_kwargs: dict[str, Any] = {
                "cwd": str(Path(str(options["engineExe"])).parent),
                "env": env,
                "stdout": log_file,
                "stderr": subprocess.STDOUT,
                "stdin": subprocess.DEVNULL,
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = CREATE_NO_WINDOW
            process = self._popen(argv, **popen_kwargs)
            job = JobObject()
            job.assign(int(getattr(process, "pid", 0) or 0))
            with self._lock:
                cancelled = self._start_cancel.is_set() or self._state != "starting"
                if not cancelled:
                    self._process = process
                    self._job = job
                    self._argv = argv
                    self._log_path = log_path
                    self._log_file = log_file
            if cancelled:
                # ``stop()`` landed between spawn and registration. The process
                # is not in ``self._process`` yet, so nothing else can kill it.
                job.terminate()
                job.close()
                try:
                    process.kill()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    log_file.close()
                except Exception:  # noqa: BLE001
                    pass
                return
            self._publish()

            health = self._await_ready(process, options["port"])
            with self._lock:
                if self._state == "stopping":
                    raise ServeError("SERVE_CANCELLED", "已取消启动")
                self._health = health
                self._state = "ready"
            self._publish()
            self._ensure_monitor()
            log.info(
                "tela serve ready on %s:%s (%s)",
                options["host"],
                options["port"],
                health.get("version") or options.get("engineVersion"),
            )
        except ServeError as exc:
            self._fail(exc, process=process, log_file=log_file)
        except Exception as exc:  # noqa: BLE001 - defensive, keep the app alive
            log.exception("tela serve start failed")
            self._fail(
                ServeError("SERVE_START_FAILED", "tela serve 启动失败", str(exc)),
                process=process,
                log_file=log_file,
            )

    def _await_ready(self, process: Any, port: int) -> dict[str, Any]:
        deadline = self._clock() + READY_TIMEOUT
        while self._clock() < deadline:
            if self._start_cancel.is_set():
                raise ServeError("SERVE_CANCELLED", "已取消启动")
            code = process.poll()
            if code is not None:
                with self._lock:
                    self._last_exit = int(code) if isinstance(code, int) else None
                raise ServeError(
                    "SERVE_START_FAILED",
                    "tela serve 启动后立即退出",
                    self._log_hint(),
                )
            with self._lock:
                if self._state == "stopping":
                    raise ServeError("SERVE_CANCELLED", "已取消启动")
            if self._probe_override is not None:
                health = self._probe(port)
                if health is not None and health.get("ready") is True:
                    return health
            else:
                status, data, text = self._request(
                    "GET", "/health", port=port, timeout=2.0, raise_on_error=False
                )
                if status == 200 and isinstance(data, dict) and data.get("ready") is True:
                    return data
            self._sleep(PROBE_INTERVAL)
        raise ServeError(
            "SERVE_TIMEOUT",
            "tela serve 在 120 秒内没有就绪",
            self._log_hint() or "权重加载可能仍在进行；可查看启动日志。",
        )

    def _ensure_monitor(self) -> None:
        with self._lock:
            if self._monitor is not None and self._monitor.is_alive():
                return
            self._monitor = threading.Thread(target=self._monitor_worker, name="tela-serve-monitor", daemon=True)
            monitor = self._monitor
        monitor.start()

    def _monitor_worker(self) -> None:
        while not self._monitor_stop.wait(self._monitor_interval):
            try:
                self._monitor_once()
            except Exception:  # noqa: BLE001 - monitor must never die
                log.warning("tela serve monitor failed", exc_info=True)

    def _monitor_once(self) -> None:
        with self._lock:
            if self._state not in {"ready", "degraded"}:
                return
            process = self._process
            state = self._state
        if process is None:
            return
        code = process.poll()
        if code is not None:
            with self._lock:
                self._last_exit = int(code) if isinstance(code, int) else None
            self._fail(
                ServeError(
                    "SERVE_EXITED",
                    "tela serve 已退出",
                    self._log_hint() or f"退出码 {code}",
                ),
                process=None,
            )
            return
        health = self._probe()
        if health is not None and health.get("ready") is True:
            with self._lock:
                if self._state not in {"ready", "degraded"}:
                    return
                self._health = health
                self._health_failures = 0
                changed = self._state == "degraded"
                if changed:
                    self._state = "ready"
            if changed:
                self._publish()
            return
        with self._lock:
            if self._state not in {"ready", "degraded"}:
                return
            self._health_failures += 1
            failures = self._health_failures
            degrade = state == "ready" and failures >= DEGRADED_AFTER
            if degrade:
                self._state = "degraded"
        if degrade:
            self._publish()

    def _fail(self, error: ServeError, *, process: Any = None, log_file: Any = None) -> None:
        with self._lock:
            if self._state in {"stopped", "stopping"}:
                return
            self._state = "failed"
            self._error = error.as_dict()
            job = self._job
            self._job = None
            self._process = None
            if log_file is None:
                log_file = self._log_file
            self._log_file = None
            self._health = None
            self._monitor_stop.set()
        if job is not None:
            job.terminate()
            job.close()
        if process is not None:
            try:
                process.wait(timeout=2)
            except Exception:  # noqa: BLE001
                try:
                    process.kill()
                except Exception:  # noqa: BLE001
                    pass
        if log_file is not None:
            try:
                log_file.close()
            except Exception:  # noqa: BLE001
                pass
        self._publish()
        log.warning("tela serve %s: %s", error.code, error.message)

    def _new_log_path(self, options: dict[str, Any]) -> Path:
        base = self._log_dir
        if base is None:
            from . import paths

            base = paths.logs_dir()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        return base / f"serve-{stamp}-{options['port']}.log"

    def _log_hint(self, lines: int = 20) -> str:
        with self._lock:
            path = self._log_path
        if path is None:
            return ""
        return tail_text(path, lines=lines)

    # ------------------------------------------------------------------
    # HTTP helpers
    # ------------------------------------------------------------------
    def _probe(self, port: int | None = None) -> dict[str, Any] | None:
        if self._probe_override is not None:
            try:
                return self._probe_override(port or self._port)
            except Exception:  # noqa: BLE001
                return None
        status, data, _text = self._request(
            "GET", "/health", port=port, timeout=3.0, raise_on_error=False
        )
        if status == 200 and isinstance(data, dict):
            return data
        return None

    def _request(
        self,
        method: str,
        path: str,
        *,
        port: int | None = None,
        timeout: float = 5.0,
        raise_on_error: bool = True,
    ) -> tuple[int, Any, str]:
        with self._lock:
            target = int(port or self._port)
        if not target:
            raise ServeError("SERVE_NOT_RUNNING", "tela serve 未运行")
        url = f"http://127.0.0.1:{target}{path}"
        try:
            # ``trust_env=False`` (inside ``local_http_client``): the user may
            # have a system/global proxy; it must never intercept loopback
            # control calls to our own tela serve.
            with local_http_client(timeout=timeout) as client:
                response = client.request(method, url)
        except Exception as exc:  # noqa: BLE001 - httpx raises a wide family
            if raise_on_error:
                raise ServeError("SERVE_OFFLINE", "无法连接 tela serve", str(exc)) from exc
            return 0, None, str(exc)
        text = response.text or ""
        data: Any = None
        try:
            data = response.json()
        except ValueError:
            data = None
        if raise_on_error and response.status_code >= 400:
            detail = text[:500]
            if isinstance(data, dict) and data.get("error"):
                detail = str(data.get("error"))
            raise ServeError(
                "SERVE_HTTP_FAILED",
                f"tela serve 返回 HTTP {response.status_code}",
                detail,
            )
        return response.status_code, data, text

    # ------------------------------------------------------------------
    def _publish(self) -> None:
        if self.bus is None:
            return
        try:
            self.bus.publish("serve.state", self.status())
        except Exception:  # noqa: BLE001
            log.debug("serve.state publish failed", exc_info=True)


def _vram_block(health: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(health, dict):
        return {"freeMb": None, "totalMb": None, "usedMb": None}
    free = health.get("vram_free_mb")
    total = health.get("vram_total_mb")
    used = None
    if isinstance(free, (int, float)) and isinstance(total, (int, float)):
        used = round(float(total) - float(free), 1)
    return {
        "freeMb": round(float(free), 1) if isinstance(free, (int, float)) else None,
        "totalMb": round(float(total), 1) if isinstance(total, (int, float)) else None,
        "usedMb": used,
    }
