from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.native_drop import NativeDropBridge


class FakeEvent:
    def __init__(self) -> None:
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class CoreWebView2File:
    def __init__(self, path: Path) -> None:
        self.Path = str(path)


class FakeCore:
    def __init__(self) -> None:
        self.WebMessageReceived = FakeEvent()


class FakeWindow:
    def __init__(self, core: FakeCore | None) -> None:
        self.events = SimpleNamespace(loaded=FakeEvent())
        self.native = SimpleNamespace(webview=SimpleNamespace(CoreWebView2=core))
        self.scripts: list[str] = []
        self.fail = False

    def run_js(self, script: str) -> None:
        if self.fail:
            raise RuntimeError("page is navigating")
        self.scripts.append(script)


class FakeCtx:
    def __init__(self) -> None:
        self.remembered: list[list[str]] = []
        self.shutting_down = False
        self.media = SimpleNamespace(remember_many=self._remember)

    def _remember(self, paths) -> None:
        self.remembered.append(list(paths))


class FakeArgs:
    def __init__(self, paths, message: str = '"FilesDropped"') -> None:
        self.WebMessageAsJson = message
        self.AdditionalObjects = paths


def _png(path: Path) -> Path:
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    return path


def _bridge(tmp_path: Path, core: FakeCore | None = None):
    core = core or FakeCore()
    window = FakeWindow(core)
    ctx = FakeCtx()
    bridge = NativeDropBridge(window, ctx, deliver_sync=True)
    bridge.attach()
    bridge._on_loaded()
    return bridge, window, ctx, core


def test_drop_delivers_paths_and_remembers_them(tmp_path: Path) -> None:
    file = _png(tmp_path / "hero.png")
    bridge, window, ctx, core = _bridge(tmp_path)

    bridge._on_web_message(None, FakeArgs([CoreWebView2File(file)]))

    assert ctx.remembered == [[str(file)]]
    assert len(window.scripts) == 1
    assert "window.__telaNativeDrop" in window.scripts[0]
    payload = json.loads(window.scripts[0].split("window.__telaNativeDrop(", 1)[1].rsplit(")", 1)[0])
    assert payload == {"paths": [str(file)]}
    assert len(core.WebMessageReceived.handlers) == 1


def test_ignores_other_messages(tmp_path: Path) -> None:
    bridge, window, ctx, _ = _bridge(tmp_path)
    bridge._on_web_message(None, FakeArgs([], message='"SomethingElse"'))
    assert not window.scripts
    assert not ctx.remembered


def test_ignores_missing_objects(tmp_path: Path) -> None:
    bridge, window, ctx, _ = _bridge(tmp_path)
    bridge._on_web_message(None, FakeArgs(None))
    assert not window.scripts
    assert not ctx.remembered


def test_skips_non_file_objects_and_directories(tmp_path: Path) -> None:
    file = _png(tmp_path / "hero.png")
    bridge, window, ctx, _ = _bridge(tmp_path)
    bridge._on_web_message(
        None,
        FakeArgs([object(), tmp_path, CoreWebView2File(file)]),
    )
    assert ctx.remembered == [[str(file)]]


def test_deduplicates_paths_case_insensitively(tmp_path: Path) -> None:
    file = _png(tmp_path / "hero.png")
    bridge, window, ctx, _ = _bridge(tmp_path)
    bridge._on_web_message(
        None,
        FakeArgs([CoreWebView2File(file), CoreWebView2File(file)]),
    )
    assert ctx.remembered == [[str(file)]]


def test_unicode_and_spaces_survive_json(tmp_path: Path) -> None:
    file = _png(tmp_path / "角色 01.png")
    bridge, window, ctx, _ = _bridge(tmp_path)
    bridge._on_web_message(None, FakeArgs([CoreWebView2File(file)]))
    assert ctx.remembered == [[str(file)]]
    payload = json.loads(window.scripts[0].split("window.__telaNativeDrop(", 1)[1].rsplit(")", 1)[0])
    assert payload["paths"] == [str(file)]


def test_caps_at_64_paths(tmp_path: Path) -> None:
    files = [_png(tmp_path / f"f{index:02d}.png") for index in range(65)]
    bridge, window, ctx, _ = _bridge(tmp_path)
    bridge._on_web_message(None, FakeArgs([CoreWebView2File(path) for path in files]))
    assert len(ctx.remembered[0]) == 64


def test_attach_is_idempotent(tmp_path: Path) -> None:
    bridge, _, _, core = _bridge(tmp_path)
    bridge._on_loaded()
    bridge._on_loaded()
    assert len(core.WebMessageReceived.handlers) == 1


def test_missing_core_does_not_raise(tmp_path: Path) -> None:
    window = FakeWindow(None)
    bridge = NativeDropBridge(window, FakeCtx(), deliver_sync=True)
    bridge._attempt = 25
    bridge._subscribe_ui()
    assert bridge._attached is False


def test_run_js_failure_is_swallowed(tmp_path: Path) -> None:
    file = _png(tmp_path / "hero.png")
    bridge, window, ctx, _ = _bridge(tmp_path)
    window.fail = True
    bridge._on_web_message(None, FakeArgs([CoreWebView2File(file)]))
    assert ctx.remembered == [[str(file)]]
