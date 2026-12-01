"""Body hub (body interface layer).

One asyncio server on one port that

- serves the face app's static files (the repo's face/ directory) at `/`,
- accepts body components over WebSocket at `/ws`,
- validates every message against the protocol envelope, rejecting and logging
  bad ones without dropping the connection,
- keeps a capability registry from each component's `hello`,
- sends brain commands only to components that announced the needed capability,
- pings every connection so a dead one is noticed within a few seconds,
- appends every message in and out to the daily JSONL event log.

Library: `websockets` alone. Its `process_request` hook answers plain HTTP GETs,
which is all the static files need, so the hub adds no extra dependency.

`GET /hub.json` tells the face app it is being served by a hub and where the
WebSocket is, so the phone needs no settings.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from . import static
from .eventlog import EventLog
from .protocol import PROTOCOL_VERSION, ProtocolError, make_command, parse_message, validate_hello
from .registry import CapabilityRegistry, Component

WS_PATH = "/ws"
HUB_INFO_PATH = "/hub.json"
PING_INTERVAL = 3.0  # seconds between keepalive pings
PING_TIMEOUT = 3.0  # seconds to wait for the pong before giving up on the connection
CLOSE_TIMEOUT = 1.0  # seconds to wait for a dead peer's close frame (websockets default: 10)
# Worst case, a silent peer is dropped PING_INTERVAL + PING_TIMEOUT + CLOSE_TIMEOUT = 7 s after its last pong.

log = logging.getLogger("joii.hub")

# on_event(kind, component, payload): kind is "connect", "disconnect", "message"
# (payload = validated msg), "rejected" (payload = reason) or "sent" (payload =
# (msg, targets)). Used by the console to print what happens.
EventCallback = Callable[[str, Component, Any], None]


class Hub:
    def __init__(
        self,
        face_dir: Path,
        event_log: EventLog | None = None,
        on_event: EventCallback | None = None,
        ping_interval: float = PING_INTERVAL,
        ping_timeout: float = PING_TIMEOUT,
        close_timeout: float = CLOSE_TIMEOUT,
    ) -> None:
        self.face_dir = Path(face_dir).resolve()
        self.event_log = event_log
        self.on_event = on_event
        self.ping_interval = ping_interval
        self.ping_timeout = ping_timeout
        self.close_timeout = close_timeout
        self.registry = CapabilityRegistry()
        self._sockets: dict[int, ServerConnection] = {}
        self._server: Server | None = None

    # ---- lifecycle --------------------------------------------------------

    async def start(self, host: str = "0.0.0.0", port: int = 8765) -> None:
        if not (self.face_dir / "index.html").is_file():
            raise FileNotFoundError(f"face app not found: {self.face_dir / 'index.html'}")
        self._server = await serve(
            self._handler,
            host,
            port,
            process_request=self._process_request,
            ping_interval=self.ping_interval,
            ping_timeout=self.ping_timeout,
            close_timeout=self.close_timeout,
        )

    @property
    def port(self) -> int:
        assert self._server is not None, "hub not started"
        return self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # ---- HTTP: static files ------------------------------------------------

    def _process_request(self, connection: ServerConnection, request: Request) -> Response | None:
        path = urlsplit(request.path).path
        if path == WS_PATH:
            return None  # continue with the WebSocket handshake
        if path == HUB_INFO_PATH:
            body = json.dumps({"hub": "joii", "ws": WS_PATH, "v": PROTOCOL_VERSION}).encode()
            return self._file_response(connection, body, "application/json; charset=utf-8")
        file = static.resolve(self.face_dir, request.path)
        if file is None:
            return connection.respond(404, "Not found\n")
        return self._file_response(connection, file.read_bytes(), static.content_type(file))

    @staticmethod
    def _file_response(connection: ServerConnection, body: bytes, ctype: str) -> Response:
        response = connection.respond(200, "")
        headers = response.headers
        del headers["Content-Type"]
        del headers["Content-Length"]
        headers["Content-Type"] = ctype
        headers["Content-Length"] = str(len(body))
        headers["Cache-Control"] = "no-cache"  # always revalidate: edits show up on reload
        return dataclasses.replace(response, body=body)

    # ---- WebSocket: body components ----------------------------------------

    async def _handler(self, ws: ServerConnection) -> None:
        addr = ws.remote_address
        peer = f"{addr[0]}:{addr[1]}" if addr else "?"
        comp = self.registry.connect(peer)
        self._sockets[comp.conn_id] = ws
        self._log("connect", conn=comp.conn_id, peer=peer)
        self._notify("connect", comp, None)
        try:
            async for raw in ws:
                self.handle_raw(comp, raw)
        except ConnectionClosed:
            pass
        finally:
            self._sockets.pop(comp.conn_id, None)
            self.registry.disconnect(comp.conn_id)
            self._log("disconnect", conn=comp.conn_id, peer=peer, src=comp.src)
            self._notify("disconnect", comp, None)

    def handle_raw(self, comp: Component, raw: str | bytes) -> dict | None:
        """Validate one incoming frame and act on it. Returns the message, or None if rejected."""
        try:
            msg = parse_message(raw)
            if msg["kind"] == "command":
                raise ProtocolError("bodies send events or streams, not commands")
            if msg["kind"] == "event" and msg["name"] == "hello":
                body, caps = validate_hello(msg)
                self.registry.hello(comp.conn_id, msg["src"], body, caps)
        except ProtocolError as err:
            self._log("rejected", conn=comp.conn_id, peer=comp.peer, error=str(err), raw=raw)
            self._notify("rejected", comp, str(err))
            return None
        self._log("in", conn=comp.conn_id, msg=msg)
        self._notify("message", comp, msg)
        return msg

    async def send_command(self, name: str, data: dict | None = None,
                           cap: str | None = None) -> list[Component]:
        """Send a command to every component with `cap` (or every announced one if cap is None).

        Returns the components it was sent to.
        """
        msg = make_command(name, data)
        targets = self.registry.with_cap(cap) if cap else self.registry.announced()
        raw = json.dumps(msg, separators=(",", ":"))
        sent: list[Component] = []
        for comp in targets:
            ws = self._sockets.get(comp.conn_id)
            if ws is None:
                continue
            try:
                await ws.send(raw)
                sent.append(comp)
            except ConnectionClosed:
                pass
        self._log("out", to=[c.conn_id for c in sent], msg=msg)
        self._notify("sent", None, (msg, sent))
        return sent

    # ---- helpers ------------------------------------------------------------

    def _log(self, direction: str, **fields: Any) -> None:
        if self.event_log is not None:
            try:
                self.event_log.write(direction, **fields)
            except OSError:
                log.exception("event log write failed")

    def _notify(self, kind: str, comp: Component | None, payload: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event(kind, comp, payload)
            except Exception:  # a display bug must never take the hub down
                log.exception("on_event callback failed")


async def wait_forever() -> None:
    await asyncio.Event().wait()
