"""Body hub (body interface layer).

One aiohttp server on one port that

- serves the face app's static files (the repo's face/ directory) at `/`,
- accepts body components over WebSocket at `/ws`,
- validates every message against the protocol envelope, rejecting and logging
  bad ones without dropping the connection,
- keeps a capability registry from each component's `hello` (the SensorServer
  bridge registers itself too, as a local component),
- sends brain commands only to components that announced the needed capability,
- pings every connection so a dead one is noticed within a few seconds,
- appends every message in and out to the daily JSONL event log,
- publishes accepted body messages on the brain's internal event bus,
- re-serves the phone camera as MJPEG at `/camera.mjpg` (status at `/camera.json`),
- reports what vision and hearing perceive right now at `/senses.json` (for the dev
  panel's detection overlay and audio meter; polled, so it never slows the senses).

Library: aiohttp (milestone 3). Milestone 2 used `websockets` alone, which can only
send complete HTTP responses; the camera needs an endless streaming response.

`GET /hub.json` tells the face app it is being served by a hub and where the
WebSocket is, so no settings are needed.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Callable

from aiohttp import WSMsgType, web

from ..bus import Bus, BusEvent
from . import static
from .eventlog import EventLog
from .protocol import PROTOCOL_VERSION, ProtocolError, make_command, parse_message, validate_hello
from .registry import CapabilityRegistry, Component

WS_PATH = "/ws"
HUB_INFO_PATH = "/hub.json"
HEARTBEAT = 4.0  # ping every 4 s; aiohttp waits HEARTBEAT/2 for the pong, so a dead peer drops within ~6 s

log = logging.getLogger("joii.hub")

# on_event(kind, component, payload): kind is "connect", "disconnect", "message"
# (payload = validated msg), "rejected" (payload = reason) or "sent" (payload =
# (msg, targets)). Used by the console to print what happens.
EventCallback = Callable[[str, Component | None, Any], None]


class Hub:
    def __init__(
        self,
        face_dir: Path,
        event_log: EventLog | None = None,
        on_event: EventCallback | None = None,
        bus: Bus | None = None,
        camera=None,  # body.camera.CameraProxy, optional
        senses: Callable[[], dict] | None = None,  # () -> {"vision": {...}, "hearing": {...}}
        heartbeat: float = HEARTBEAT,
    ) -> None:
        self.face_dir = Path(face_dir).resolve()
        self.event_log = event_log
        self.on_event = on_event
        self.bus = bus
        self.camera = camera
        self.senses = senses
        self.heartbeat = heartbeat
        self.registry = CapabilityRegistry()
        self._sockets: dict[int, web.WebSocketResponse] = {}
        self._runner: web.AppRunner | None = None
        self._port: int | None = None

    # ---- lifecycle --------------------------------------------------------

    async def start(self, host: str = "0.0.0.0", port: int = 8765) -> None:
        if not (self.face_dir / "index.html").is_file():
            raise FileNotFoundError(f"face app not found: {self.face_dir / 'index.html'}")
        app = web.Application()
        app.router.add_get(WS_PATH, self._ws_handler)
        app.router.add_get(HUB_INFO_PATH, self._hub_info)
        app.router.add_get("/camera.mjpg", self._camera_stream)
        app.router.add_get("/camera.json", self._camera_status)
        app.router.add_get("/senses.json", self._senses)
        app.router.add_get("/{tail:.*}", self._static)
        # handler_cancellation: a viewer that closes the camera preview is noticed at once,
        # even while no frames are flowing (so the hub can stop reading the phone's camera).
        self._runner = web.AppRunner(app, access_log=None, handle_signals=False, shutdown_timeout=1.0,
                                     handler_cancellation=True)
        await self._runner.setup()
        site = web.TCPSite(self._runner, host, port)
        await site.start()
        self._port = site._server.sockets[0].getsockname()[1]  # actual port (port 0 picks a free one)

    @property
    def port(self) -> int:
        assert self._port is not None, "hub not started"
        return self._port

    async def stop(self) -> None:
        for ws in list(self._sockets.values()):
            await ws.close(code=1001, message=b"hub stopping")
        if self.camera is not None:
            await self.camera.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    # ---- HTTP ------------------------------------------------------------------

    @staticmethod
    def _bytes_response(body: bytes, ctype: str) -> web.Response:
        # Cache-Control no-cache: always revalidate, so edits show up on reload.
        return web.Response(body=body, headers={"Content-Type": ctype, "Cache-Control": "no-cache"})

    async def _hub_info(self, request: web.Request) -> web.Response:
        body = json.dumps({"hub": "joii", "ws": WS_PATH, "v": PROTOCOL_VERSION}).encode()
        return self._bytes_response(body, "application/json; charset=utf-8")

    async def _static(self, request: web.Request) -> web.Response:
        file = static.resolve(self.face_dir, request.raw_path)
        if file is None:
            return web.Response(status=404, text="Not found\n")
        return self._bytes_response(file.read_bytes(), static.content_type(file))

    async def _camera_status(self, request: web.Request) -> web.Response:
        status = self.camera.status() if self.camera else {"state": "off", "detail": "no camera"}
        return self._bytes_response(json.dumps(status).encode(), "application/json; charset=utf-8")

    async def _senses(self, request: web.Request) -> web.Response:
        senses = self.senses() if self.senses else {"vision": None, "hearing": None}
        return self._bytes_response(json.dumps(senses).encode(), "application/json; charset=utf-8")

    async def _camera_stream(self, request: web.Request) -> web.StreamResponse:
        if self.camera is None:
            return web.Response(status=503, text="no camera\n")
        boundary = "joiiframe"
        resp = web.StreamResponse(headers={
            "Content-Type": f"multipart/x-mixed-replace; boundary={boundary}",
            "Cache-Control": "no-store",
        })
        await resp.prepare(request)
        try:
            async for frame in self.camera.frames():
                await resp.write(
                    f"--{boundary}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n\r\n".encode()
                    + frame + b"\r\n")
        except ConnectionResetError:
            pass
        return resp

    # ---- WebSocket: body components ----------------------------------------

    async def _ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=self.heartbeat)
        await ws.prepare(request)
        peername = request.transport.get_extra_info("peername") if request.transport else None
        peer = f"{peername[0]}:{peername[1]}" if peername else (request.remote or "?")
        comp = self.registry.connect(peer)
        self._sockets[comp.conn_id] = ws
        self.log("connect", conn=comp.conn_id, peer=peer)
        self._notify("connect", comp, None)
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    self.handle_raw(comp, msg.data)
                elif msg.type == WSMsgType.BINARY:
                    self.handle_raw(comp, msg.data)
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            self._sockets.pop(comp.conn_id, None)
            self.registry.disconnect(comp.conn_id)
            self.log("disconnect", conn=comp.conn_id, peer=peer, src=comp.src)
            self._notify("disconnect", comp, None)
        return ws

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
            self.log("rejected", conn=comp.conn_id, peer=comp.peer, error=str(err), raw=raw)
            self._notify("rejected", comp, str(err))
            return None
        self.log("in", conn=comp.conn_id, msg=msg)
        self._notify("message", comp, msg)
        if self.bus is not None:
            self.bus.publish(BusEvent.from_message(msg))
        return msg

    # ---- local components (the SensorServer bridge) -------------------------

    def attach_local(self, peer: str, src: str, body: str, caps: list[str]) -> Component:
        """Register a component that lives inside the brain (no socket); it shows in `clients`."""
        comp = self.registry.connect(peer)
        self.registry.hello(comp.conn_id, src, body, tuple(caps))
        hello = {"v": PROTOCOL_VERSION, "kind": "event", "name": "hello", "ts": int(comp.hello_at * 1000),
                 "src": src, "data": {"body": body, "caps": list(caps)}}
        self.log("connect", conn=comp.conn_id, peer=peer)
        self.log("in", conn=comp.conn_id, msg=hello)
        self._notify("connect", comp, None)
        self._notify("message", comp, hello)
        return comp

    def detach_local(self, comp: Component) -> None:
        self.registry.disconnect(comp.conn_id)
        self.log("disconnect", conn=comp.conn_id, peer=comp.peer, src=comp.src)
        self._notify("disconnect", comp, None)

    # ---- commands ---------------------------------------------------------------

    async def send_command(self, name: str, data: dict | None = None,
                           cap: str | None = None) -> list[Component]:
        """Send a command to every component with `cap` (or every announced one if cap is None).

        Returns the components it was sent to. Local components have no socket and are skipped.
        """
        msg = make_command(name, data)
        targets = self.registry.with_cap(cap) if cap else self.registry.announced()
        raw = json.dumps(msg, separators=(",", ":"))
        sent: list[Component] = []
        for comp in targets:
            ws = self._sockets.get(comp.conn_id)
            if ws is None or ws.closed:
                continue
            try:
                await ws.send_str(raw)
                sent.append(comp)
            except (ConnectionResetError, RuntimeError):
                pass
        self.log("out", to=[c.conn_id for c in sent], msg=msg)
        self._notify("sent", None, (msg, sent))
        return sent

    # ---- helpers ------------------------------------------------------------

    def log(self, direction: str, **fields: Any) -> None:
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
