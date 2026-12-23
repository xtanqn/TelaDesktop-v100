"""In-process event bus used by the SSE endpoint and background operations."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, AsyncIterator


@dataclass
class Event:
    id: int
    type: str
    data: dict[str, Any]
    ts: str


class EventBus:
    def __init__(self, history: int = 300) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self._history: deque[Event] = deque(maxlen=history)
        self._subscribers: set[asyncio.Queue[Event]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish(self, event_type: str, data: dict[str, Any] | None = None) -> Event:
        with self._lock:
            self._seq += 1
            event = Event(
                id=self._seq,
                type=event_type,
                data=data or {},
                ts=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
            )
            self._history.append(event)
            loop = self._loop
        if loop and loop.is_running():
            loop.call_soon_threadsafe(self._fanout, event)
        else:
            self._fanout(event)
        return event

    def history(self, since_id: int | None = None) -> list[Event]:
        with self._lock:
            items = list(self._history)
        if since_id:
            return [e for e in items if e.id > since_id]
        return items

    def _fanout(self, event: Event) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except Exception:
                    pass

    async def stream(self, since_id: int | None = None) -> AsyncIterator[str]:
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=2000)
        self._subscribers.add(queue)
        try:
            if since_id is not None:
                # 断线重连：补发客户端错过的事件。
                replay = self.history(since_id)
            else:
                # 新页面：只恢复最近一次实时状态，不回放历史通知
                # （否则每次打开窗口都会重播旧的“更新完成”等提示）。
                history = self.history()
                latest_state = next((e for e in reversed(history) if e.type == "engine.state"), None)
                replay = [latest_state] if latest_state else []
            for event in replay:
                yield _format(event)
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield _format(event)
        finally:
            self._subscribers.discard(queue)


def _format(event: Event) -> str:
    payload = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event.id}\nevent: {event.type}\ndata: {payload}\n\n"
