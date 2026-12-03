"""SensorServer bridge: conversion of real-format messages, and the bridge against a fake SensorServer."""

import asyncio
import json
import urllib.parse

import pytest
from websockets.asyncio.server import serve

from joii.body.protocol import validate_message
from joii.body.sensors import (
    ACCEL, GYRO, LIGHT, MAG, PROXIMITY, SensorBridge, SensorConverter, heading_deg, multi_url,
)
from joii.bus import Bus

# Messages captured from SensorServer on the Galaxy M15 (multi-sensor connection).
REAL = {
    ACCEL: {"values": [-0.019153614, 9.222465, 3.58412], "timestamp": 228829956544893, "accuracy": 3,
            "type": ACCEL},
    LIGHT: {"values": [18.0], "timestamp": 228829416536069, "accuracy": 3, "type": LIGHT},
    GYRO: {"values": [-0.00061086525, -0.0012217305, 0.0], "timestamp": 228829976050650, "accuracy": 3,
           "type": GYRO},
    MAG: {"values": [20.1, 43.2, -42.0], "timestamp": 228830116067819, "accuracy": 3, "type": MAG},
}
# Single-sensor connections have no "type" field.
REAL_PROXIMITY_SINGLE = {"values": [5.0], "timestamp": 228833882611811, "accuracy": 3}


def test_heading_matches_the_phone():
    # The phone's own (deprecated) orientation sensor read 339.4 deg at the same spot.
    assert heading_deg(tuple(REAL[ACCEL]["values"]), tuple(REAL[MAG]["values"])) == pytest.approx(340.1, abs=0.5)


@pytest.mark.parametrize("accel, mag, expected", [
    ((0, 0, 9.81), (0, 30, -40), 0.0),     # lying face up, top of phone pointing north
    ((0, 0, 9.81), (30, 0, -40), 270.0),   # field along +x: top points west
    ((0, 0, 9.81), (-30, 0, -40), 90.0),   # top points east
    ((0, 0, 9.81), (0, -30, -40), 180.0),  # top points south
])
def test_heading_cardinal_points(accel, mag, expected):
    assert heading_deg(accel, mag) == pytest.approx(expected, abs=0.1)


def test_heading_degenerate():
    assert heading_deg((0, 0, 0.1), (0, 30, -40)) is None  # free fall
    assert heading_deg((0, 0, 9.81), (0, 0, 40)) is None  # field parallel to gravity


def test_motion_combines_accel_with_latest_gyro():
    c = SensorConverter()
    assert c.feed(REAL[GYRO], 1000) == []
    [msg] = c.feed(REAL[ACCEL], 1001)
    validate_message(msg)
    assert (msg["kind"], msg["name"], msg["ts"], msg["src"]) == ("stream", "motion", 1001, "phone-sensors")
    assert msg["data"] == {"ax": -0.0192, "ay": 9.2225, "az": 3.5841, "gx": -0.0006, "gy": -0.0012, "gz": 0.0}


def test_motion_spaced_by_phone_timestamps_when_readings_arrive_in_bursts():
    # Over Wi-Fi, 4 readings 20 ms apart on the phone arrive within 2 ms, then a gap.
    conv = SensorConverter()
    boot_ns = 5_000_000_000_000
    ts = []
    for burst in range(3):
        for i in range(4):
            k = burst * 4 + i
            phone_ns = boot_ns + k * 20_000_000
            now = 1_000_000 + 80 * burst + 70 + i  # arrival: 70-150 ms after the first reading
            msg = conv.feed({"type": ACCEL, "values": [0, 0, 9.8], "timestamp": phone_ns}, now)
            ts.append(msg[0]["ts"])
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    # The first burst is squeezed while the mapping learns the smallest latency; then exact.
    assert all(18 <= g <= 22 for g in gaps[3:]), gaps
    assert all(g >= 0 for g in gaps)
    assert ts[-1] <= 1_000_000 + 80 * 2 + 70 + 3  # never ahead of the PC clock


def test_motion_without_phone_timestamp_uses_receive_time():
    conv = SensorConverter()
    assert conv.feed({"type": ACCEL, "values": [0, 0, 9.8]}, 1234)[0]["ts"] == 1234


def test_tick_sends_light_and_heading_at_the_slow_rate():
    c = SensorConverter()
    assert c.tick(0) == []  # nothing known yet
    for kind in (ACCEL, MAG, LIGHT):
        c.feed(REAL[kind], 0)
    light, heading = c.tick(500)
    validate_message(light)
    validate_message(heading)
    assert light["name"] == "light" and light["data"] == {"lux": 18.0}
    assert heading["name"] == "heading" and heading["data"]["deg"] == pytest.approx(340.1, abs=0.5)
    # light is re-sent even without a new reading (Android reports light only on change)
    assert c.tick(1000)[0]["data"] == {"lux": 18.0}


def test_proximity_events_only_on_change():
    c = SensorConverter()
    [far] = c.feed(REAL_PROXIMITY_SINGLE, 1, sensor_type=PROXIMITY)
    assert far["kind"] == "event" and far["data"] == {"near": False, "cm": 5.0}
    assert c.feed(REAL_PROXIMITY_SINGLE, 2, sensor_type=PROXIMITY) == []
    [near] = c.feed({"values": [0.0], "type": PROXIMITY}, 3)
    assert near["data"] == {"near": True, "cm": 0.0}


@pytest.mark.parametrize("bad", [
    "text", {"type": ACCEL}, {"type": ACCEL, "values": [1, 2]}, {"type": ACCEL, "values": ["a", 1, 2]},
    {"type": ACCEL, "values": [float("nan"), 1, 2]}, {"type": LIGHT, "values": [-1]},
    {"type": "android.sensor.unknown", "values": [1]},
])
def test_bad_readings_are_counted_not_raised(bad):
    c = SensorConverter()
    assert c.feed(bad, 1) == []
    assert c.rejected == 1


def test_multi_url_matches_sensorserver_syntax():
    url = multi_url("192.168.0.4", [ACCEL, GYRO])
    assert url.startswith("ws://192.168.0.4:8080/sensors/connect?types=")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert json.loads(query["types"][0]) == [ACCEL, GYRO]


# ---- bridge against a fake SensorServer -------------------------------------------------

class FakeSensorServer:
    """Speaks SensorServer's protocol: /sensors/connect?types=[...] and /sensor/connect?type=..."""

    def __init__(self, has_proximity=True):
        self.has_proximity = has_proximity
        self.connections = []
        self.server = None

    async def handler(self, ws):
        url = urllib.parse.urlsplit(ws.request.path)
        query = urllib.parse.parse_qs(url.query)
        if url.path == "/sensor/connect":
            sensor = query["type"][0]
            if sensor == PROXIMITY and self.has_proximity:
                await ws.send(json.dumps(REAL_PROXIMITY_SINGLE))
                await ws.wait_closed()
            else:
                await ws.close(4001, f"Sensor of type {sensor} not found")
            return
        types = json.loads(query["types"][0])
        self.connections.append(types)
        for _ in range(200):
            for t in types:
                if t == PROXIMITY:
                    await ws.send(json.dumps({**REAL_PROXIMITY_SINGLE, "type": PROXIMITY}))
                else:
                    await ws.send(json.dumps(REAL[t]))
            await asyncio.sleep(0.02)
        await ws.close(4004, "server stopped")

    async def start(self, port=0):
        self.server = await serve(self.handler, "127.0.0.1", port)
        return self.server.sockets[0].getsockname()[1]

    def stop(self):
        self.server.close()


@pytest.mark.parametrize("has_proximity", [True, False])
def test_bridge_streams_onto_the_bus(has_proximity):
    async def scenario():
        fake = FakeSensorServer(has_proximity)
        port = await fake.start()
        bus = Bus()
        sub = bus.subscribe()
        caps = []
        bridge = SensorBridge(bus, "127.0.0.1", port=port, on_connect=caps.append)
        task = asyncio.create_task(bridge.run())
        await asyncio.sleep(1.5)
        status = bridge.status_line()
        task.cancel()
        fake.stop()
        names = []
        while sub.pending():
            names.append(sub.get_nowait().name)
        return fake.connections, caps, names, status

    connections, caps, names, status = asyncio.run(asyncio.wait_for(scenario(), 20))
    assert connections[0][:4] == [ACCEL, GYRO, LIGHT, MAG]
    assert (PROXIMITY in connections[0]) is has_proximity
    assert caps == [["motion", "light", "heading"] + (["proximity"] if has_proximity else [])]
    assert names.count("motion") > 30 and names.count("light") >= 2 and names.count("heading") >= 2
    assert ("proximity" in names) is has_proximity
    assert status.startswith("streaming from 127.0.0.1")


def test_bridge_reconnects_after_the_app_stops():
    async def scenario():
        fake = FakeSensorServer()
        port = await fake.start()
        events = []
        bridge = SensorBridge(Bus(), "127.0.0.1", port=port,
                              on_connect=lambda caps: events.append("up"),
                              on_disconnect=lambda: events.append("down"))
        task = asyncio.create_task(bridge.run())
        await asyncio.sleep(0.5)
        fake.stop()  # SensorServer stopped
        await fake.server.wait_closed()
        await asyncio.sleep(0.5)
        waiting = bridge.status_line()
        await fake.start(port)  # started again on the same port
        bridge.retry_now()
        await asyncio.sleep(1.0)
        status = bridge.status_line()
        task.cancel()
        fake.stop()
        return events, waiting, status

    events, waiting, status = asyncio.run(asyncio.wait_for(scenario(), 20))
    assert events[:3] == ["up", "down", "up"]
    assert waiting.startswith("reconnecting in")
    assert status.startswith("streaming")


def test_bridge_without_address_waits():
    async def scenario():
        bridge = SensorBridge(Bus())
        task = asyncio.create_task(bridge.run())
        await asyncio.sleep(0.1)
        line = bridge.status_line()
        task.cancel()
        return line

    assert "no phone address" in asyncio.run(scenario())
