"""Long-running operations orchestrated for the HTTP layer."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from .engine import EngineError, EngineManager
from .events import EventBus
from .util import now_iso

log = logging.getLogger(__name__)


class EngineService:
    """Runs a single engine install at a time and mirrors progress on the bus."""

    def __init__(self, engine: EngineManager, bus: EventBus) -> None:
        self.engine = engine
        self.bus = bus
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._state: dict[str, Any] = {
            "state": "idle",
            "operation": None,
            "phase": None,
            "message": "",
            "pct": None,
            "version": None,
            "startedAt": None,
            "finishedAt": None,
            "error": None,
            "warning": False,
        }
        self._last_emit = 0.0
        self._last_pct: float | None = None

    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self._state)
        data["busy"] = data.get("state") == "running"
        data["active"] = self.engine.active_version()
        return data

    @property
    def busy(self) -> bool:
        return self._state.get("state") == "running"

    def guard_idle(self, action: str = "该操作") -> None:
        if self.busy:
            raise EngineError("ENGINE_BUSY", f"引擎正在更新，暂不能{action}", self._state.get("message") or "")

    def cancel(self) -> dict[str, Any]:
        if not self.busy:
            return self.snapshot()
        self._cancel.set()
        self._set(message="正在取消…", phase=self._state.get("phase"))
        return self.snapshot()

    # ------------------------------------------------------------------
    def start_release(self, version: str | None = None) -> dict[str, Any]:
        return self._start(
            operation="update",
            version=version,
            runner=lambda emit: self.engine.install_release(version, emit=emit, cancel=self._cancel),
        )

    def start_zip(self, zip_path: str, expected_version: str | None = None) -> dict[str, Any]:
        return self._start(
            operation="import",
            version=expected_version,
            runner=lambda emit: self.engine.install_zip(
                zip_path,
                expected_version=expected_version,
                source="local",
                emit=emit,
                cancel=self._cancel,
            ),
        )

    def _start(
        self,
        *,
        operation: str,
        version: str | None,
        runner: Callable[[Callable[[str, dict[str, Any]], None]], dict[str, Any]],
    ) -> dict[str, Any]:
        with self._lock:
            if self._state.get("state") == "running":
                raise EngineError("ENGINE_BUSY", "已有引擎更新正在进行", self._state.get("message") or "")
            self._cancel = threading.Event()
            self._last_pct = None
            self._last_emit = 0.0
            self._state = {
                "state": "running",
                "operation": operation,
                "phase": "prepare",
                "message": "准备中…",
                "pct": None,
                "version": version,
                "startedAt": now_iso(),
                "finishedAt": None,
                "error": None,
                "warning": False,
            }
        self.bus.publish("engine.install.started", {"operation": operation, "version": version})
        thread = threading.Thread(target=self._run, args=(runner,), name="engine-install", daemon=True)
        self._thread = thread
        thread.start()
        return self.snapshot()

    def _run(self, runner: Callable[[Callable[[str, dict[str, Any]], None]], dict[str, Any]]) -> None:
        def emit(event_type: str, payload: dict[str, Any]) -> None:
            self._apply_event(event_type, payload)

        try:
            result = runner(emit)
        except EngineError as exc:
            cancelled = exc.code == "ENGINE_CANCELLED" or self._cancel.is_set()
            state = "cancelled" if cancelled else "failed"
            message = "已取消引擎更新" if cancelled else exc.message
            self._finish(state, message=message, error=None if cancelled else exc.as_dict())
            self.bus.publish(
                "engine.install.failed" if not cancelled else "engine.install.cancelled",
                {"message": message, "error": None if cancelled else exc.as_dict()},
            )
            log.warning("engine install %s: %s", state, exc.message)
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("engine install crashed")
            error = {"code": "ENGINE_INTERNAL", "message": "引擎更新过程异常", "detail": str(exc)}
            self._finish("failed", message=error["message"], error=error)
            self.bus.publish("engine.install.failed", {"message": error["message"], "error": error})
        else:
            self._finish("succeeded", message="引擎已更新", pct=100.0)
            self.bus.publish(
                "engine.install.finished",
                {
                    "operation": self._state.get("operation"),
                    "active": result.get("active"),
                    "state": result,
                },
            )

    # ------------------------------------------------------------------
    def _apply_event(self, event_type: str, payload: dict[str, Any]) -> None:
        phase = payload.get("phase")
        pct = payload.get("pct")
        message = str(payload.get("message") or "")
        now = time.time()
        # Throttle noisy extraction progress; always pass phase changes/end states.
        important = pct in (None, 100.0) and phase != "extract"
        if not important and now - self._last_emit < 0.25:
            if pct is not None and self._last_pct is not None and abs((pct or 0) - self._last_pct) < 1.5:
                return
        self._last_emit = now
        self._last_pct = pct
        with self._lock:
            self._state.update(
                {
                    "phase": phase,
                    "message": message,
                    "pct": pct,
                    "warning": bool(payload.get("warning")),
                    "version": payload.get("version") or self._state.get("version"),
                }
            )
        self.bus.publish("engine.state", {**payload, "operation": self._state.get("operation")})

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
    ) -> None:
        with self._lock:
            self._state.update(
                {
                    "state": state,
                    "message": message,
                    "pct": 100.0 if state == "succeeded" else self._state.get("pct"),
                    "error": error,
                    "finishedAt": now_iso(),
                    "phase": "done" if state == "succeeded" else self._state.get("phase"),
                }
            )
        self.bus.publish(
            "engine.state",
            {
                "phase": self._state.get("phase"),
                "message": message,
                "pct": self._state.get("pct"),
                "state": state,
                "version": self._state.get("version"),
            },
        )
