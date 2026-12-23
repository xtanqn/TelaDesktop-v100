"""Background orchestration for the desktop client self-update.

One download at a time, progress mirrored on the event bus, and an install step
that starts the detached helper and then asks the shell to exit. The HTTP layer
owns the "is a render running?" policy; this service only owns the state
machine.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from .events import EventBus
from .updater import AppUpdater, UpdateError
from .util import now_iso

log = logging.getLogger(__name__)

ExitCallback = Callable[[], None]


class AppUpdateService:
    def __init__(self, updater: AppUpdater, bus: EventBus) -> None:
        self.updater = updater
        self.bus = bus
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._state: dict[str, Any] = {
            "state": "idle",
            "phase": None,
            "message": "",
            "pct": None,
            "version": None,
            "startedAt": None,
            "finishedAt": None,
            "error": None,
            "downloadReady": False,
            "setupPath": "",
            "sizeBytes": 0,
            "receivedBytes": 0,
            "totalBytes": 0,
            "speedBps": 0,
            "verified": "",
        }

    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self._state)
        ok, reason = self.updater.installable()
        data["busy"] = data.get("state") == "running"
        data["installable"] = ok
        data["installReason"] = reason
        data["current"] = self.updater.current_version
        return data

    @property
    def busy(self) -> bool:
        return self._state.get("state") == "running"

    def check(self, force: bool = False) -> dict[str, Any]:
        data = self.updater.check(force=force)
        if data.get("updateAvailable"):
            self.bus.publish("app.update.available", {"check": data})
        return data

    # ------------------------------------------------------------------
    def start_download(self) -> dict[str, Any]:
        with self._lock:
            if self._state.get("state") == "running":
                raise UpdateError("UPDATE_BUSY", "已有客户端更新正在下载", self._state.get("message") or "")
            self._cancel = threading.Event()
            self._state = {
                "state": "running",
                "phase": "prepare",
                "message": "正在检查最新版本…",
                "pct": None,
                "version": None,
                "startedAt": now_iso(),
                "finishedAt": None,
                "error": None,
                "downloadReady": False,
                "setupPath": "",
                "sizeBytes": 0,
                "receivedBytes": 0,
                "totalBytes": 0,
                "speedBps": 0,
                "verified": "",
            }
        self.bus.publish("app.update.started", {"state": "running"})
        thread = threading.Thread(target=self._run, name="app-update", daemon=True)
        self._thread = thread
        thread.start()
        return self.snapshot()

    def cancel(self) -> dict[str, Any]:
        if self.busy:
            self._cancel.set()
            self._set(message="正在取消下载…")
            self._publish()
        return self.snapshot()

    # ------------------------------------------------------------------
    def _run(self) -> None:
        try:
            check = self.updater.check(force=False)
            if not check.get("updateAvailable"):
                raise UpdateError(
                    "UPDATE_NOT_AVAILABLE",
                    "当前已是最新版本",
                    f"当前 {check.get('current')}，最新 {check.get('latest')}",
                )
            self._set(version=check.get("latest"), phase="download", message="开始下载安装包…")
            self._publish()
            result = self.updater.download(check, emit=self._emit, cancel=self._cancel)
        except UpdateError as exc:
            cancelled = exc.code == "UPDATE_CANCELLED" or self._cancel.is_set()
            state = "cancelled" if cancelled else "failed"
            message = "已取消客户端更新" if cancelled else exc.message
            self._finish(state, message=message, error=None if cancelled else exc.as_dict())
            self.bus.publish(
                "app.update.cancelled" if cancelled else "app.update.failed",
                {"message": message, "error": None if cancelled else exc.as_dict()},
            )
            log.warning("client update %s: %s", state, exc.message)
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("client update crashed")
            error = {"code": "UPDATE_INTERNAL", "message": "客户端更新过程异常", "detail": str(exc)}
            self._finish("failed", message=error["message"], error=error)
            self.bus.publish("app.update.failed", {"message": error["message"], "error": error})
        else:
            self._finish(
                "succeeded",
                message=f"Tela Desktop {result['version']} 已下载，等待安装",
                pct=100.0,
                downloadReady=True,
                setupPath=result["path"],
                sizeBytes=result["sizeBytes"],
                receivedBytes=result["sizeBytes"],
                totalBytes=result["sizeBytes"],
                verified=result["verified"],
            )
            self.bus.publish("app.update.finished", {"update": self.snapshot(), "result": result})

    def _emit(self, phase: str, message: str, pct: float | None, extra: dict[str, Any]) -> None:
        patch: dict[str, Any] = {
            "phase": phase,
            "message": message,
            "pct": pct,
            "version": extra.get("version") or self._state.get("version"),
        }
        for key in ("receivedBytes", "totalBytes", "speedBps"):
            if isinstance(extra.get(key), (int, float)):
                patch[key] = int(extra[key])
        with self._lock:
            self._state.update(patch)
        self._publish()

    def _publish(self) -> None:
        with self._lock:
            payload = dict(self._state)
        payload["busy"] = payload.get("state") == "running"
        self.bus.publish("app.update.state", payload)

    def _set(self, **patch: Any) -> None:
        with self._lock:
            self._state.update(patch)

    def _finish(
        self,
        state: str,
        *,
        message: str,
        pct: float | None = None,
        error: dict[str, Any] | None = None,
        **extra: Any,
    ) -> None:
        with self._lock:
            self._state.update(
                {
                    "state": state,
                    "message": message,
                    "pct": 100.0 if state == "succeeded" else pct,
                    "error": error,
                    "finishedAt": now_iso(),
                    "phase": "ready" if state == "succeeded" else self._state.get("phase"),
                    **extra,
                }
            )
        self._publish()

    # ------------------------------------------------------------------
    def install(self, exit_callback: ExitCallback | None = None) -> dict[str, Any]:
        """Stage and launch the helper, then request a graceful app exit."""
        with self._lock:
            state = self._state.get("state")
            setup = str(self._state.get("setupPath") or "")
            version = self._state.get("version")
        if state == "running":
            raise UpdateError("UPDATE_BUSY", "更新仍在下载，请完成后再安装")
        if not setup:
            raise UpdateError("UPDATE_NOT_READY", "还没有下载好的安装包，请先下载更新")
        if exit_callback is None:
            # Validate before touching the filesystem: this entry point could be
            # used headless, where there is no window to close.
            raise UpdateError("UPDATE_UNSUPPORTED", "当前启动方式不支持自动重启，请重启应用后再试")
        ok, reason = self.updater.installable()
        if not ok:
            raise UpdateError("UPDATE_UNSUPPORTED", reason)

        prepared = self.updater.prepare_apply(setup_path=setup)
        self.updater.launch_apply(prepared["script"])
        self._set(
            state="installing",
            phase="install",
            message="正在重启并安装新版本…",
            finishedAt=now_iso(),
        )
        self._publish()
        self.bus.publish("app.update.installing", {"version": version, **prepared})
        # Give the HTTP response and the SSE event time to leave the process.
        timer = threading.Timer(1.5, exit_callback)
        timer.daemon = True
        timer.start()
        return {"ok": True, "restarting": True, "version": version, **prepared}

    def close(self) -> None:
        self._cancel.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
