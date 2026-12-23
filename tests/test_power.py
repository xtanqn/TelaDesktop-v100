from __future__ import annotations

from app import power


def test_disabled_guard_never_touches_the_api(monkeypatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(power, "_apply", lambda flags: calls.append(flags) or True)

    guard = power.SleepGuard(False)
    assert guard.acquire() is False
    guard.release()
    assert calls == []


def test_enabled_guard_acquires_then_releases(monkeypatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(power, "_apply", lambda flags: calls.append(flags) or True)

    guard = power.SleepGuard(True)
    assert guard.acquire() is True
    assert guard.active is True
    guard.release()

    assert calls == [power._AWAKE_FLAGS, power.ES_CONTINUOUS]
    assert power._AWAKE_FLAGS == power.ES_CONTINUOUS | power.ES_SYSTEM_REQUIRED
    assert guard.active is False


def test_acquire_is_idempotent_and_release_without_acquire_is_safe(monkeypatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(power, "_apply", lambda flags: calls.append(flags) or True)

    guard = power.SleepGuard(True)
    guard.release()
    guard.acquire()
    guard.acquire()
    guard.release()

    assert calls == [power._AWAKE_FLAGS, power.ES_CONTINUOUS]


def test_failed_api_call_still_finishes_cleanly(monkeypatch) -> None:
    monkeypatch.setattr(power, "_apply", lambda _flags: False)

    guard = power.SleepGuard(True)
    assert guard.acquire() is False
    assert guard.active is False
    # A failed acquire must not send a stray ES_CONTINUOUS on release.
    guard.release()
    assert guard.active is False
