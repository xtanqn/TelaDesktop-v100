from __future__ import annotations

from app import taskbar


def test_parse_guid_matches_the_canonical_layout() -> None:
    value = taskbar._guid("{56FDF344-FD6D-11D0-958A-006097C9A090}")
    assert value.Data1 == 0x56FDF344
    assert value.Data2 == 0xFD6D
    assert value.Data3 == 0x11D0
    assert list(value.Data4) == [0x95, 0x8A, 0x00, 0x60, 0x97, 0xC9, 0xA0, 0x90]


def test_no_window_means_every_call_is_a_noop(monkeypatch) -> None:
    monkeypatch.setattr(taskbar.window_util, "find_window", lambda _title: None)
    created: list[int] = []
    monkeypatch.setattr(taskbar, "_create_api", lambda hwnd: created.append(hwnd))

    progress = taskbar.TaskbarProgress("Tela Desktop")
    progress.start()
    progress.update(0.5)
    progress.update(None)
    progress.finish(error=True)

    assert created == []


class _FakeApi:
    def __init__(self) -> None:
        self.states: list[int] = []
        self.values: list[tuple[int, int]] = []

    def state(self, flag: int) -> None:
        self.states.append(flag)

    def value(self, completed: int, total: int) -> None:
        self.values.append((completed, total))


def test_update_maps_a_percentage_onto_the_thousand_step_scale(monkeypatch) -> None:
    api = _FakeApi()
    monkeypatch.setattr(taskbar.window_util, "find_window", lambda _title: 7)
    monkeypatch.setattr(taskbar, "_create_api", lambda _hwnd: api)

    progress = taskbar.TaskbarProgress()
    progress.update(42.5)

    assert api.states == [taskbar.TBPF_NORMAL]
    # ctypes truncates floats, so 0.425 -> 425 of 1000 with rounding applied first.
    assert api.values == [(425, 1000)]


def test_update_without_a_percentage_shows_indeterminate(monkeypatch) -> None:
    api = _FakeApi()
    monkeypatch.setattr(taskbar.window_util, "find_window", lambda _title: 7)
    monkeypatch.setattr(taskbar, "_create_api", lambda _hwnd: api)

    taskbar.TaskbarProgress().update(None)

    assert api.states == [taskbar.TBPF_INDETERMINATE]
    assert api.values == []


def test_update_clamps_out_of_range_percentages(monkeypatch) -> None:
    api = _FakeApi()
    monkeypatch.setattr(taskbar.window_util, "find_window", lambda _title: 7)
    monkeypatch.setattr(taskbar, "_create_api", lambda _hwnd: api)

    progress = taskbar.TaskbarProgress()
    progress.update(-5)
    progress.update(900)

    assert api.values == [(0, 1000), (1000, 1000)]


def test_finish_without_error_clears_the_progress(monkeypatch) -> None:
    api = _FakeApi()
    monkeypatch.setattr(taskbar.window_util, "find_window", lambda _title: 7)
    monkeypatch.setattr(taskbar, "_create_api", lambda _hwnd: api)

    taskbar.TaskbarProgress().finish()

    assert api.states == [taskbar.TBPF_NOPROGRESS]


def test_finish_with_error_shows_the_red_state_then_clears(monkeypatch) -> None:
    api = _FakeApi()
    timers: list[object] = []
    monkeypatch.setattr(taskbar.window_util, "find_window", lambda _title: 7)
    monkeypatch.setattr(taskbar, "_create_api", lambda _hwnd: api)

    class _Timer:
        def __init__(self, delay, func) -> None:
            self.delay = delay
            self.func = func
            self.daemon = False

        def start(self) -> None:
            timers.append(self)

    monkeypatch.setattr(taskbar.threading, "Timer", _Timer)

    taskbar.TaskbarProgress().finish(error=True)

    assert api.states == [taskbar.TBPF_ERROR]
    assert len(timers) == 1
    # The red overlay is transient; the reset must happen from the timer.
    timers[0].func()
    assert api.states == [taskbar.TBPF_ERROR, taskbar.TBPF_NOPROGRESS]


def test_a_broken_com_object_disables_further_attempts(monkeypatch) -> None:
    attempts: list[int] = []
    monkeypatch.setattr(taskbar.window_util, "find_window", lambda _title: 7)

    def boom(hwnd: int):
        attempts.append(hwnd)
        raise OSError("no taskbar")

    monkeypatch.setattr(taskbar, "_create_api", boom)

    progress = taskbar.TaskbarProgress()
    progress.start()
    progress.update(0.1)
    progress.finish()

    assert attempts == [7]
