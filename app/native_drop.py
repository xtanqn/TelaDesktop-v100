"""WebView2 native file-drop bridge.

WebView2's page-side ``File`` objects intentionally do not expose an absolute
path.  The only CSP-safe way to get one is the host message channel: the page
posts the dropped ``FileList`` with ``postMessageWithAdditionalObjects`` and
Python reads ``CoreWebView2File.Path`` from ``AdditionalObjects``.

The bridge deliberately does not use pywebview's DOM API: in pywebview 6.2
``Element.on()`` goes through ``evaluate_js`` / ``eval``, which the app's
``script-src 'self'`` CSP blocks.  ``window.run_js`` is the CSP-safe direction
back to the page.

Messages are only accepted for the reserved ``"FilesDropped"`` payload that
pywebview already ignores (it only consumes them when a DOM drop listener is
registered).  The page cannot fabricate a path: only real ``CoreWebView2File``
objects carry ``Path``.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

log = logging.getLogger(__name__)


def _read(obj: Any, attribute: str, getter: str) -> Any:
    """Read a pythonnet property or its ``get_*()`` accessor."""
    try:
        value = getattr(obj, attribute)
        return value() if callable(value) else value
    except Exception:  # noqa: BLE001 - pythonnet properties are opaque
        pass
    try:
        return getattr(obj, getter)()
    except Exception:  # noqa: BLE001
        return None


class NativeDropBridge:
    """Receive WebView2 file drops and hand the real paths to the React app."""

    MESSAGE = '"FilesDropped"'
    MAX_PATHS = 64

    def __init__(self, window: Any, ctx: Any, *, deliver_sync: bool = False) -> None:
        self.window = window
        self.ctx = ctx
        self.deliver_sync = deliver_sync
        self._attached = False
        self._attempt = 0
        self._lock = threading.Lock()
        self._ui_action: Any = None

    def attach(self) -> None:
        """Subscribe to page loads; every navigation needs a fresh handler."""
        try:
            self.window.events.loaded += self._on_loaded
        except Exception:  # noqa: BLE001 - window may already be gone
            log.exception("native drop: could not subscribe to loaded")

    def _on_loaded(self) -> None:
        log.debug("native drop: loaded handler fired")
        self._dispatch_to_ui()

    def _dispatch_to_ui(self) -> None:
        """Run the CoreWebView2 lookup on the WinForms UI thread.

        ``CoreWebView2`` explicitly throws when touched from a worker thread
        (pywebview fires ``loaded`` on a new thread), so marshal through the
        form instead of polling from the background.
        """
        native = getattr(self.window, "native", None)
        if native is None:
            log.debug("native drop: native window not ready")
            self._retry()
            return
        try:
            if getattr(native, "InvokeRequired", False):
                from System import Action

                action = Action(self._subscribe_ui)
                self._ui_action = action
                native.BeginInvoke(action)
            else:
                self._subscribe_ui()
        except Exception:  # noqa: BLE001 - pythonnet/WinForms is opaque
            log.exception("native drop: could not marshal to the UI thread")
            self._retry()

    def _retry(self) -> None:
        with self._lock:
            if self._attached:
                return
            if self._attempt >= 25:
                if self._attempt == 25:
                    self._attempt += 1
                    log.warning("native drop: CoreWebView2 never became available")
                return
            self._attempt += 1
        timer = threading.Timer(0.2, self._dispatch_to_ui)
        timer.daemon = True
        timer.start()

    def _subscribe_ui(self) -> None:
        with self._lock:
            if self._attached:
                return
        log.debug("native drop: subscribing on UI thread (attempt %s)", self._attempt)
        core = self._core()
        log.debug("native drop: core lookup done (%s)", core is not None)
        if core is None:
            self._retry()
            return
        try:
            core.WebMessageReceived += self._on_web_message
        except Exception:  # noqa: BLE001 - runtime may not expose the event
            log.exception("native drop: could not subscribe to WebMessageReceived")
            self._retry()
            return
        with self._lock:
            self._attached = True
        log.info("native drop: bridge attached")

    def _core(self) -> Any:
        try:
            log.debug("native drop: reading window.native")
            native = getattr(self.window, "native", None)
            log.debug("native drop: reading native.webview")
            webview = getattr(native, "webview", None)
            log.debug("native drop: reading webview.CoreWebView2")
            core = getattr(webview, "CoreWebView2", None)
            log.debug("native drop: CoreWebView2 read complete")
            return core
        except Exception:  # noqa: BLE001 - WebView2 may still be initializing
            log.debug("native drop: CoreWebView2 not readable yet", exc_info=True)
            return None

    def _on_web_message(self, _sender: Any, args: Any) -> None:
        try:
            message = _read(args, "WebMessageAsJson", "get_WebMessageAsJson")
            if message not in (self.MESSAGE, "FilesDropped"):
                return
            objects = _read(args, "AdditionalObjects", "get_AdditionalObjects")
            paths = self._paths(objects)
            if not paths:
                return
            if self.deliver_sync:
                self._deliver(paths)
            else:
                thread = threading.Thread(target=self._deliver, args=(paths,), daemon=True)
                thread.start()
        except Exception:  # noqa: BLE001 - never let a message kill the UI thread
            log.exception("native drop: failed to handle WebMessage")

    def _paths(self, objects: Any) -> list[str]:
        try:
            items = list(objects or [])
        except TypeError:
            return []
        paths: list[str] = []
        seen: set[str] = set()
        for item in items:
            try:
                if "CoreWebView2File" not in str(type(item)):
                    continue
                path = getattr(item, "Path", None) or _read(item, "Path", "get_Path")
                text = str(path or "").strip()
                if not text:
                    continue
                key = os.path.normcase(os.path.abspath(text))
                if key in seen:
                    continue
                if not os.path.isfile(text):
                    continue
                seen.add(key)
                paths.append(text)
                if len(paths) >= self.MAX_PATHS:
                    break
            except Exception:  # noqa: BLE001 - one bad object must not drop the batch
                continue
        return paths

    def _deliver(self, paths: list[str]) -> None:
        if getattr(self.ctx, "shutting_down", False):
            return
        try:
            self.ctx.media.remember_many(paths)
        except Exception:  # noqa: BLE001 - preview guard is best effort here
            log.exception("native drop: could not remember dropped paths")
        payload = json.dumps({"paths": paths}, ensure_ascii=True)
        script = f"window.__telaNativeDrop && window.__telaNativeDrop({payload});"
        try:
            self.window.run_js(script)
        except Exception:  # noqa: BLE001 - page may be navigating
            log.exception("native drop: could not deliver paths to the page")
        log.info("native drop: %d file(s)", len(paths))
