"""Capability registry: which body components are connected and what they can do.

A component is one WebSocket connection (the phone's face app, a desktop
browser used for testing, later an ESP32 board). It becomes usable once it has
sent `hello` with its body and capabilities; the brain only sends a command to
components that announced the matching capability. Components are forgotten
when they disconnect.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class Component:
    conn_id: int
    peer: str
    connected_at: float = field(default_factory=time.time)
    src: str | None = None
    body: str | None = None
    caps: tuple[str, ...] = ()
    hello_at: float | None = None

    @property
    def announced(self) -> bool:
        return self.hello_at is not None

    def has(self, cap: str) -> bool:
        return self.announced and cap in self.caps

    @property
    def label(self) -> str:
        return f"#{self.conn_id} {self.src or '(no hello yet)'}"


class CapabilityRegistry:
    def __init__(self) -> None:
        self._components: dict[int, Component] = {}
        self._next_id = 1

    def connect(self, peer: str) -> Component:
        comp = Component(conn_id=self._next_id, peer=peer)
        self._next_id += 1
        self._components[comp.conn_id] = comp
        return comp

    def hello(self, conn_id: int, src: str, body: str, caps: tuple[str, ...]) -> Component:
        """Record (or replace, on a repeated hello) what a component announced."""
        comp = self._components[conn_id]
        comp.src = src
        comp.body = body
        comp.caps = tuple(caps)
        comp.hello_at = time.time()
        return comp

    def disconnect(self, conn_id: int) -> Component | None:
        return self._components.pop(conn_id, None)

    def get(self, conn_id: int) -> Component | None:
        return self._components.get(conn_id)

    def all(self) -> list[Component]:
        return sorted(self._components.values(), key=lambda c: c.conn_id)

    def announced(self) -> list[Component]:
        return [c for c in self.all() if c.announced]

    def with_cap(self, cap: str) -> list[Component]:
        return [c for c in self.all() if c.has(cap)]

    def __len__(self) -> int:
        return len(self._components)
