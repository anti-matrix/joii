"""SensorServer bridge (body interface layer).

Connects as a WebSocket client to the SensorServer app on the phone
(github.com/UmerCodez/SensorServer) and turns its readings into protocol
messages on the brain's event bus:

- `motion` stream: ax, ay, az (m/s^2, with gravity), gx, gy, gz (rad/s); one per
  accelerometer reading (about 50 Hz), with the latest gyroscope reading
- `light` stream: lux, 2 Hz (latest value, re-sent even when unchanged, since
  Android only reports light on change)
- `heading` stream: deg, 2 Hz, tilt-compensated compass from accelerometer +
  magnetic field (same math as Android's getRotationMatrix/getOrientation)
- `proximity` event: near, cm, on change, only if the phone has the sensor

SensorServer protocol (from its source, verified against the M15):
- multiple sensors: ws://<phone>:8080/sensors/connect?types=["t1","t2",...]
  (JSON array, at least 2 types); each message is
  {"values": [...], "timestamp": <ns since boot>, "accuracy": <int>, "type": "<t>"}
- single sensor: ws://<phone>:8080/sensor/connect?type=<t>; messages have no "type"
- unknown sensor: the server closes with code 4001; server stopped: 4004
Its sensor list lives on a separate HTTP server (port 9090) that is usually
off, so optional sensors are checked by trying a single-sensor connection.

Timestamps: SensorServer's are nanoseconds since the phone booted, so protocol
`ts` is ms since the epoch on the PC clock. Over Wi-Fi the readings arrive in
bursts (often 3 or 4 within a few ms, then a 50-100 ms gap), so motion samples
are spaced by SensorServer's own per-reading timestamp (ns since the phone
booted), mapped onto the PC clock with the smallest latency seen so far. Light,
heading and proximity use the receive time.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
import urllib.parse
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from ..bus import Bus, BusEvent
from .protocol import now_ms

SRC = "phone-sensors"
PORT = 8080

ACCEL = "android.sensor.accelerometer"
GYRO = "android.sensor.gyroscope"
LIGHT = "android.sensor.light"
MAG = "android.sensor.magnetic_field"
PROXIMITY = "android.sensor.proximity"
REQUIRED = (ACCEL, GYRO, LIGHT, MAG)
OPTIONAL = (PROXIMITY,)

SLOW_RATE_MS = 500  # light and heading: 2 Hz
PROXIMITY_NEAR_CM = 3.0  # binary proximity sensors report 0 (near) or their max range (far, 5 cm on the M15)
BACKOFF_MIN, BACKOFF_MAX = 1.0, 30.0
CLOSE_SENSOR_NOT_FOUND = 4001
CLOSE_SERVER_STOPPED = 4004


# ---- pure conversion ------------------------------------------------------------

def heading_deg(accel: tuple[float, float, float], mag: tuple[float, float, float]) -> float | None:
    """Tilt-compensated compass heading in degrees (0 = magnetic north, clockwise).

    Port of Android's SensorManager.getRotationMatrix + getOrientation (azimuth).
    None when the phone is in free fall or the vectors are degenerate.
    """
    ax, ay, az = accel
    ex, ey, ez = mag
    hx, hy, hz = ey * az - ez * ay, ez * ax - ex * az, ex * ay - ey * ax
    norm_h = math.sqrt(hx * hx + hy * hy + hz * hz)
    norm_a = math.sqrt(ax * ax + ay * ay + az * az)
    if norm_h < 0.1 or norm_a < 1.0:
        return None
    hx, hy, hz = hx / norm_h, hy / norm_h, hz / norm_h
    ax, ay, az = ax / norm_a, ay / norm_a, az / norm_a
    my = az * hx - ax * hz
    return round(math.degrees(math.atan2(hy, my)) % 360.0, 1)


def _vector(values: Any, n: int) -> tuple[float, ...] | None:
    if not isinstance(values, list) or len(values) < n:
        return None
    try:
        out = tuple(float(v) for v in values[:n])
    except (TypeError, ValueError):
        return None
    return out if all(math.isfinite(v) for v in out) else None


def _message(kind: str, name: str, data: dict, ts: int) -> dict:
    return {"v": 1, "kind": kind, "name": name, "ts": ts, "src": SRC, "data": data}


MAX_LAG_MS = 1000  # re-anchor the phone clock if samples seem this late


class SensorConverter:
    """SensorServer readings in, protocol messages out. No I/O, time passed in."""

    def __init__(self, proximity_near_cm: float = PROXIMITY_NEAR_CM, smoothing: float = 0.15) -> None:
        self.proximity_near_cm = proximity_near_cm
        self.smoothing = smoothing  # low-pass factor for the vectors used by the compass
        self.gyro: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self.accel: tuple[float, float, float] | None = None
        self.gravity: tuple[float, float, float] | None = None  # low-passed accel
        self.mag: tuple[float, float, float] | None = None  # low-passed magnetic field
        self.lux: float | None = None
        self.near: bool | None = None
        self.proximity_cm: float | None = None
        self.heading: float | None = None
        self.rejected = 0
        self._offset: float | None = None  # PC ms minus phone ms, for the smallest latency seen
        self._last_sensor_ms: float | None = None
        self._last_motion_ts = 0

    def motion_ts(self, reading: dict, now: int) -> int:
        """The reading's phone timestamp on the PC clock (the receive time if it has none)."""
        raw = reading.get("timestamp")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw <= 0:
            ts = now
        else:
            sensor_ms = raw / 1e6
            if (self._offset is None or self._last_sensor_ms is None or sensor_ms < self._last_sensor_ms
                    or now - (sensor_ms + self._offset) > MAX_LAG_MS):
                self._offset = now - sensor_ms  # first reading, phone rebooted, or drifted too far
            elif sensor_ms + self._offset > now:
                self._offset = now - sensor_ms  # less latency than before: tighten the mapping
            self._last_sensor_ms = sensor_ms
            ts = round(sensor_ms + self._offset)
        ts = max(ts, self._last_motion_ts)  # never backwards
        self._last_motion_ts = ts
        return ts

    def _lowpass(self, old, new):
        if old is None:
            return new
        k = self.smoothing
        return tuple(o + (n - o) * k for o, n in zip(old, new))

    def feed(self, reading: Any, now: int, sensor_type: str | None = None) -> list[dict]:
        """One SensorServer message (dict). Returns protocol messages to publish now."""
        if not isinstance(reading, dict):
            self.rejected += 1
            return []
        kind = reading.get("type", sensor_type)
        values = reading.get("values")
        if kind == ACCEL:
            v = _vector(values, 3)
            if v is None:
                self.rejected += 1
                return []
            self.accel = v
            self.gravity = self._lowpass(self.gravity, v)
            ax, ay, az = v
            gx, gy, gz = self.gyro
            return [_message("stream", "motion", {
                "ax": round(ax, 4), "ay": round(ay, 4), "az": round(az, 4),
                "gx": round(gx, 4), "gy": round(gy, 4), "gz": round(gz, 4)}, self.motion_ts(reading, now))]
        if kind == GYRO:
            v = _vector(values, 3)
            if v is None:
                self.rejected += 1
            else:
                self.gyro = v
            return []
        if kind == MAG:
            v = _vector(values, 3)
            if v is None:
                self.rejected += 1
            else:
                self.mag = self._lowpass(self.mag, v)
            return []
        if kind == LIGHT:
            v = _vector(values, 1)
            if v is None or v[0] < 0:
                self.rejected += 1
            else:
                self.lux = v[0]
            return []
        if kind == PROXIMITY:
            v = _vector(values, 1)
            if v is None:
                self.rejected += 1
                return []
            near = v[0] < self.proximity_near_cm
            self.proximity_cm = v[0]
            if near != self.near:
                self.near = near
                return [_message("event", "proximity", {"near": near, "cm": round(v[0], 1)}, now)]
            return []
        self.rejected += 1
        return []

    def tick(self, now: int) -> list[dict]:
        """Called at 2 Hz: the latest light level and compass heading."""
        out = []
        if self.lux is not None:
            out.append(_message("stream", "light", {"lux": round(self.lux, 1)}, now))
        if self.gravity is not None and self.mag is not None:
            self.heading = heading_deg(self.gravity, self.mag)
            if self.heading is not None:
                out.append(_message("stream", "heading", {"deg": self.heading}, now))
        return out


def multi_url(host: str, types: list[str], port: int = PORT) -> str:
    q = urllib.parse.quote(json.dumps(types, separators=(",", ":")), safe="")
    return f"ws://{host}:{port}/sensors/connect?types={q}"


# ---- bridge -----------------------------------------------------------------------

@dataclass
class RateMeter:
    window_s: float = 2.0
    times: deque = field(default_factory=deque)

    def hit(self, t: float) -> None:
        self.times.append(t)
        while self.times and t - self.times[0] > self.window_s:
            self.times.popleft()

    def hz(self, t: float) -> float:
        while self.times and t - self.times[0] > self.window_s:
            self.times.popleft()
        return len(self.times) / self.window_s


class SensorBridge:
    """Keeps a connection to SensorServer, converts readings and publishes them on the bus."""

    def __init__(self, bus: Bus, host: str | None = None, port: int = PORT,
                 on_connect=None, on_disconnect=None) -> None:
        self.bus = bus
        self.host = host
        self.port = port
        self.on_connect = on_connect  # callback(caps) when streaming starts
        self.on_disconnect = on_disconnect  # callback() when it stops
        self.converter = SensorConverter()
        self.state = "idle"  # idle | connecting | streaming | waiting
        self.detail = "no phone address yet"
        self.sensors: list[str] = []
        self.retry_at = 0.0
        self.rates = {name: RateMeter() for name in ("motion", "light", "heading")}
        self._wake = asyncio.Event()
        self._attempt = 0

    def set_host(self, host: str | None) -> None:
        """Point the bridge at a (new) phone address; reconnects at once if it changed."""
        if host != self.host:
            self.host = host
            self._attempt = 0
            self._wake.set()

    def retry_now(self) -> None:
        self._attempt = 0
        self._wake.set()

    def status_line(self) -> str:
        now = time.monotonic()
        if self.state == "streaming":
            rates = ", ".join(f"{n} {m.hz(now):.0f} Hz" for n, m in self.rates.items())
            extra = " + proximity" if PROXIMITY in self.sensors else " (no proximity sensor)"
            return f"streaming from {self.host}:{self.port}: {rates}{extra}"
        if self.state == "waiting":
            return f"reconnecting in {max(0, round(self.retry_at - now))} s ({self.detail})"
        if self.state == "connecting":
            return f"connecting to {self.host}:{self.port}"
        return self.detail

    async def run(self) -> None:
        while True:
            if not self.host:
                self.state, self.detail = "idle", "no phone address yet (see the phone status)"
                self._wake.clear()
                await self._wake.wait()
                continue
            self._wake.clear()
            host = self.host
            try:
                await self._stream(host)
                reason = "SensorServer closed the connection"
            except ConnectionClosed as err:
                code = err.rcvd.code if err.rcvd else None
                reason = ("SensorServer was stopped" if code == CLOSE_SERVER_STOPPED
                          else f"connection closed ({code})")
            except (OSError, TimeoutError, asyncio.TimeoutError, InvalidHandshake, InvalidURI) as err:
                reason = _short_reason(err, self.port)
            finally:
                if self.state == "streaming" and self.on_disconnect:
                    self.on_disconnect()
            if self.host != host:
                continue  # address changed: connect to the new one right away
            delay = min(BACKOFF_MAX, BACKOFF_MIN * 2 ** self._attempt)
            self._attempt += 1
            self.state, self.detail = "waiting", reason
            self.retry_at = time.monotonic() + delay
            try:
                await asyncio.wait_for(self._wake.wait(), delay)
            except (TimeoutError, asyncio.TimeoutError):
                pass

    async def _has_sensor(self, host: str, sensor_type: str) -> bool:
        url = f"ws://{host}:{self.port}/sensor/connect?type={sensor_type}"
        try:
            async with connect(url, open_timeout=4, close_timeout=1) as ws:
                await asyncio.wait_for(ws.recv(), 3)
                return True
        except ConnectionClosed as err:
            return not (err.rcvd and err.rcvd.code == CLOSE_SENSOR_NOT_FOUND)
        except (TimeoutError, asyncio.TimeoutError):
            return True  # opened, just no reading yet (sensors report on change)

    async def _stream(self, host: str) -> None:
        self.state, self.detail = "connecting", ""
        optional = [t for t in OPTIONAL if await self._has_sensor(host, t)]
        types = list(REQUIRED) + optional
        async with connect(multi_url(host, types, self.port), open_timeout=5, close_timeout=1,
                           ping_interval=5, ping_timeout=5, max_queue=256) as ws:
            self.sensors = types
            self.converter = SensorConverter()
            self.state = "streaming"
            self._attempt = 0
            caps = ["motion", "light", "heading"] + (["proximity"] if PROXIMITY in types else [])
            if self.on_connect:
                self.on_connect(caps)
            ticker = asyncio.create_task(self._tick())
            try:
                async for raw in ws:
                    if self.host != host:
                        return
                    try:
                        reading = json.loads(raw)
                    except (json.JSONDecodeError, TypeError):
                        self.converter.rejected += 1
                        continue
                    self._publish(self.converter.feed(reading, now_ms()))
            finally:
                ticker.cancel()

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(SLOW_RATE_MS / 1000)
            self._publish(self.converter.tick(now_ms()))

    def _publish(self, messages: list[dict]) -> None:
        t = time.monotonic()
        for msg in messages:
            if msg["name"] in self.rates:
                self.rates[msg["name"]].hit(t)
            self.bus.publish(BusEvent.from_message(msg))


def _short_reason(err: BaseException, port: int = PORT) -> str:
    if isinstance(err, ConnectionRefusedError):
        return f"port {port} closed: is SensorServer started?"
    if isinstance(err, (TimeoutError, asyncio.TimeoutError)):
        return "no answer from the phone"
    return f"{type(err).__name__}: {err}"[:120]
