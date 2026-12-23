"""Event bus replay behaviour."""

from __future__ import annotations

import asyncio

from app.events import EventBus


def _first_chunks(bus: EventBus, since_id: int | None, count: int = 1) -> list[str]:
    async def collect() -> list[str]:
        stream = bus.stream(since_id)
        chunks: list[str] = []
        try:
            for _ in range(count):
                chunks.append(await asyncio.wait_for(stream.__anext__(), timeout=1.0))
        finally:
            await stream.aclose()
        return chunks

    return asyncio.run(collect())


def test_fresh_stream_replays_only_latest_state() -> None:
    bus = EventBus()
    bus.publish("engine.install.started", {"version": "1.0.0"})
    bus.publish("engine.install.finished", {"active": {"version": "1.0.0"}})
    bus.publish("engine.state", {"state": "succeeded", "phase": "done"})

    chunks = _first_chunks(bus, None)

    assert len(chunks) == 1
    assert "event: engine.state" in chunks[0]
    assert "engine.install.finished" not in chunks[0]
    assert '"succeeded"' in chunks[0]


def test_fresh_stream_without_state_replays_nothing() -> None:
    bus = EventBus()
    bus.publish("engine.install.finished", {"active": {"version": "1.0.0"}})

    async def collect() -> str:
        stream = bus.stream()
        try:
            await asyncio.wait_for(stream.__anext__(), timeout=0.2)
        except asyncio.TimeoutError:
            return "timeout"
        finally:
            await stream.aclose()
        return "chunk"

    assert asyncio.run(collect()) == "timeout"


def test_reconnect_replays_events_after_last_id() -> None:
    bus = EventBus()
    first = bus.publish("engine.install.started", {"version": "1.0.0"})
    bus.publish("engine.install.finished", {"active": {"version": "1.0.0"}})
    bus.publish("engine.state", {"state": "succeeded"})

    chunks = _first_chunks(bus, first.id, count=2)

    assert "engine.install.started" not in "".join(chunks)
    assert "engine.install.finished" in chunks[0]
    assert "engine.state" in chunks[1]
