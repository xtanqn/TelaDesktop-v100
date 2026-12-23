"""Single-flight background installer for runtime dependencies."""

from __future__ import annotations

import logging
import threading
from typing import Any

from .deps import DependencyError, DependencyManager
from .events import EventBus
from .util import now_iso

log = logging.getLogger(__name__)


class DependencyService:
    """Runs one llama.cpp / FFmpeg install at a time and mirrors progress."""

    def __init__(self, deps: DependencyManager, bus: EventBus) -> None:
        self.deps = deps
        self.bus = bus
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._state: dict[str, Any] = {
            "state": "idle",
            "name": None,
            "phase": None,
            "message": "",
            "pct": None,
            "version": None,
            "startedAt": None,
            "finishedAt": None,
            "error": None,
        }
        self._last_emit = 0.0
        self._last_pct: float | None = None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self._state)
        data["busy"] = data.get("state") == "running"
        return data

    @property
    def busy(self) -> bool:
        return self._state.get("state") == "running"

    def guard_idle(self) -> None:
        if self.busy:
            raise DependencyError(
                "DEP_BUSY",
                "已有依赖安装正在进行",
                str(self._state.get("message") or ""),
            )

    def cancel(self) -> dict[str, Any]:
        if not self.busy:
            return self.snapshot()
        self._cancel.set()
        self._set(message="正在取消…", phase=self._state.get("phase"))
        return self.snapshot()

    def start(self, name: str, *, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._state.get("state") == "running":
                raise DependencyError(
                    "DEP_BUSY",
                    "已有依赖安装正在进行",
                    str(self._state.get("message") or ""),
                )
            self._cancel = threading.Event()
            self._last_pct = None
            self._last_emit = 0.0
            self._state = {
                "state": "running",
                "name": name,
                "phase": "prepare",
                "message": "准备中…",
                "pct": None,
                "version": None,
                "startedAt": now_iso(),
                "finishedAt": None,
                "error": None,
            }
        self.bus.publish("dep.install.started", {"name": name})
        thread = threading.Thread(
            target=self._run,
            args=(name, force),
            name=f"dep-install-{name}",
            daemon=True,
        )
        self._thread = thread
        thread.start()
        return self.snapshot()

    # -- internals ------------------------------------------------------
    def _run(self, name: str, force: bool) -> None:
        def emit(phase: str, message: str, pct: float | None, **extra: Any) -> None:
            self._set(phase=phase, message=message, pct=pct, **extra)

        try:
            info = self.deps.install(name, emit=emit, cancel=self._cancel, force=force)
            self._finish("succeeded", version=info.version)
            self.bus.publish(
                "dep.install.finished",
                {"name": name, "version": info.version, "source": info.source},
            )
            self.bus.publish(
                "dep.changed",
                {"name": name, "installed": True, "source": info.source},
            )
        except DependencyError as exc:
            if exc.code == "DEP_CANCELLED":
                self._finish("cancelled")
                self.bus.publish("dep.install.cancelled", {"name": name})
            else:
                self._finish(
                    "failed",
                    error={"code": exc.code, "message": exc.message, "detail": exc.detail},
                )
                self.bus.publish(
                    "dep.install.failed",
                    {
                        "name": name,
                        "error": {
                            "code": exc.code,
                            "message": exc.message,
                            "detail": exc.detail,
                        },
                    },
                )
        except Exception as exc:  # noqa: BLE001 - never leave the state running
            log.exception("dependency install failed: %s", name)
            error = {"code": "DEP_INSTALL_FAILED", "message": "依赖安装失败", "detail": str(exc)}
            self._finish("failed", error=error)
            self.bus.publish("dep.install.failed", {"name": name, "error": error})

    def _set(self, **patch: Any) -> None:
        with self._lock:
            self._state.update(patch)
            snapshot = dict(self._state)
        self.bus.publish("dep.install.state", snapshot)

    def _finish(
        self,
        state: str,
        *,
        version: str | None = None,
        error: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._state.update(
                {
                    "state": state,
                    "finishedAt": now_iso(),
                    "version": version if version is not None else self._state.get("version"),
                    "error": error,
                }
            )
            snapshot = dict(self._state)
        self.bus.publish("dep.install.state", snapshot)
