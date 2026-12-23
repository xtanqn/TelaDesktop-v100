from __future__ import annotations

from app import notify


def test_job_message_reports_success_with_duration() -> None:
    title, body, is_error = notify.job_message("succeeded", "夜景镜头", 61.4)
    assert title == "渲染完成"
    assert "夜景镜头" in body
    assert "1 分 1 秒" in body
    assert is_error is False


def test_job_message_uses_seconds_under_a_minute() -> None:
    title, body, _error = notify.job_message("succeeded", "shot", 18.0)
    assert title == "渲染完成"
    assert "18 秒" in body


def test_job_message_handles_missing_duration_and_title() -> None:
    title, body, is_error = notify.job_message("succeeded", "", None)
    # No title means the generic label, and no duration means no "用时" suffix.
    assert body == "渲染任务"
    assert "用时" not in body
    assert is_error is False


def test_job_message_maps_cancelled() -> None:
    title, body, is_error = notify.job_message("cancelled", "shot", 5.0)
    assert title == "渲染已取消"
    assert body == "shot"
    assert is_error is False


def test_job_message_maps_failure_with_reason() -> None:
    title, body, is_error = notify.job_message("failed", "shot", 2.0, "显存不足")
    assert title == "渲染失败"
    assert "显存不足" in body
    assert is_error is True


def test_job_message_falls_back_when_reason_is_blank() -> None:
    _title, body, is_error = notify.job_message("failed", "shot", None, "")
    assert "引擎退出异常" in body
    assert is_error is True


def test_notify_is_a_noop_without_a_window(monkeypatch) -> None:
    called: list[object] = []
    monkeypatch.setattr(notify, "_window_handle", lambda: None)
    monkeypatch.setattr(notify, "_shell_add", lambda _data: called.append("add") or True)
    assert notify.notify("t", "b") is False
    assert called == []


def test_notify_is_suppressed_when_the_window_is_focused(monkeypatch) -> None:
    monkeypatch.setattr(notify, "_window_handle", lambda: 42)
    monkeypatch.setattr(notify, "_is_foreground", lambda _hwnd: True)
    monkeypatch.setattr(notify, "_shell_add", lambda _data: True)
    assert notify.notify("t", "b") is False


def test_notify_shows_and_removes_the_balloon(monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(notify, "_window_handle", lambda: 42)
    monkeypatch.setattr(notify, "_is_foreground", lambda _hwnd: False)
    monkeypatch.setattr(notify, "_shell_add", lambda _data: calls.append("add") or True)
    monkeypatch.setattr(notify, "_shell_modify", lambda _data: calls.append("modify") or True)
    monkeypatch.setattr(notify, "_remove_later", lambda _data: calls.append("timer"))

    assert notify.notify("t", "b") is True
    assert calls == ["add", "modify", "timer"]


def test_notify_reports_failure_when_the_shell_rejects_the_icon(monkeypatch) -> None:
    removed: list[str] = []
    monkeypatch.setattr(notify, "_window_handle", lambda: 42)
    monkeypatch.setattr(notify, "_is_foreground", lambda _hwnd: False)
    monkeypatch.setattr(notify, "_shell_add", lambda _data: True)
    monkeypatch.setattr(notify, "_shell_modify", lambda _data: False)
    monkeypatch.setattr(notify, "_remove_later", lambda _data: removed.append("timer"))
    monkeypatch.setattr(notify, "_shell_remove", lambda _data: removed.append("remove"))

    assert notify.notify("t", "b") is False
    # A rejected balloon must clean the tray icon up instead of leaking it.
    assert removed == ["remove"]


def test_notify_never_raises_when_native_calls_blow_up(monkeypatch) -> None:
    monkeypatch.setattr(notify, "_window_handle", lambda: 42)
    monkeypatch.setattr(notify, "_is_foreground", lambda _hwnd: False)

    def boom(_data):
        raise OSError("shell exploded")

    monkeypatch.setattr(notify, "_shell_add", boom)
    assert notify.notify("t", "b") is False
