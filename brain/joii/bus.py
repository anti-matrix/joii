"""Internal event bus: a small typed async pub/sub inside the brain.

Body events (from the hub), sensor streams (from the SensorServer bridge) and
derived events (from reflexes, later the cerebellum) are published here, so
consumers subscribe without touching any network code.

Publishing never blocks: each subscriber has its own bounded queue, and when a
slow subscriber's queue is full its oldest event is dropped (and counted), so
one slow consumer can't stall the 50 Hz motion stream for everyone else.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

Kind = Literal["event", "stream", "derived"]


@dataclass(frozen=True, slots=True)
class BusEvent:
    kind: Kind  # "event" and "stream" come from bodies; "derived" from brain layers
    name: str  # e.g. "touch", "motion", "picked_up"
    data: Mapping[str, Any]
    ts: int  # ms since the epoch
    src: str  # who produced it, e.g. "phone-face", "phone-sensors", "reflex"

    @classmethod
    def from_message(cls, msg: dict) -> "BusEvent":
        """From a validated protocol message (event or stream)."""
        return cls(msg["kind"], msg["name"], msg["data"], int(msg["ts"]), msg["src"])

    def to_dict(self) -> dict:
        return {"kind": self.kind, "name": self.name, "ts": self.ts, "src": self.src, "data": dict(self.data)}


class Subscription:
    """An async iterator of the events matching its filter."""

    def __init__(self, bus: "Bus", names: frozenset[str] | None, kinds: frozenset[str] | None,
                 maxsize: int) -> None:
        self._bus = bus
        self.names = names
        self.kinds = kinds
        self._queue: asyncio.Queue[BusEvent] = asyncio.Queue(maxsize)
        self.dropped = 0

    def matches(self, event: BusEvent) -> bool:
        return ((self.names is None or event.name in self.names)
                and (self.kinds is None or event.kind in self.kinds))

    def _offer(self, event: BusEvent) -> None:
        if self._queue.full():
            self._queue.get_nowait()
            self.dropped += 1
        self._queue.put_nowait(event)

    def pending(self) -> int:
        return self._queue.qsize()

    async def get(self) -> BusEvent:
        return await self._queue.get()

    def get_nowait(self) -> BusEvent:
        return self._queue.get_nowait()

    def close(self) -> None:
        self._bus.unsubscribe(self)

    def __aiter__(self) -> "Subscription":
        return self

    async def __anext__(self) -> BusEvent:
        return await self._queue.get()


class Bus:
    def __init__(self) -> None:
        self._subscriptions: list[Subscription] = []
        self.published = 0

    def subscribe(self, names: Iterable[str] | None = None, kinds: Iterable[Kind] | None = None,
                  maxsize: int = 2048) -> Subscription:
        """Subscribe to events by name and/or kind (None = all)."""
        sub = Subscription(self, frozenset(names) if names is not None else None,
                           frozenset(kinds) if kinds is not None else None, maxsize)
        self._subscriptions.append(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        if sub in self._subscriptions:
            self._subscriptions.remove(sub)

    def publish(self, event: BusEvent) -> None:
        self.published += 1
        for sub in tuple(self._subscriptions):
            if sub.matches(event):
                sub._offer(event)
