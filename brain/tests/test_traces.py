"""Recorded traces: file format, finding them, replay, and the console's record command."""

import asyncio
import json
import math

import pytest

from joii import app as app_module
from joii.app import Brain
from joii.bus import BusEvent
from joii.config import HubSettings
from joii.traces import find_traces, read_trace, replay, replay_config, trace_path, write_trace

G = 9.81


def motion(ts, ax=0.0, ay=0.0, az=G, g=0.0):
    return BusEvent("stream", "motion", {"ax": ax, "ay": ay, "az": az, "gx": g, "gy": g, "gz": g}, ts, "t")


def shake_events(t0=1_000_000):
    """3 s still, then 1.5 s of shaking at 5 Hz, then 2 s still (50 Hz)."""
    events, t = [], t0
    for i in range(int(6.5 * 50)):
        s = 9.0 * math.sin(2 * math.pi * 5 * i / 50) if 150 <= i < 225 else 0.0
        events.append(motion(t, ax=s, g=2.0 if s else 0.0))
        if i % 25 == 0:
            events.append(BusEvent("stream", "light", {"lux": 120.0}, t, "t"))
        t += 20
    return events


def test_write_read_and_replay(tmp_path):
    path = trace_path(tmp_path / "traces", "shake", 0)
    assert path.name.startswith("shake-") and path.suffix == ".jsonl"
    write_trace(path, {"label": "shake", "go_ts": 1_003_000, "seconds": 3.5, "calibration": None},
                shake_events())
    header = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert header["trace"] == 1 and header["label"] == "shake"
    trace = read_trace(path)
    assert trace.label == "shake" and trace.go_ts == 1_003_000
    names = [d.name for d in replay(trace, replay_config(trace, None)) if d.name != "orientation"]
    assert names[:2] == ["picked_up", "shaken"]  # shaken from rest: first a pickup, then the shake


def test_find_traces(tmp_path):
    folder = tmp_path / "traces"
    old = folder / "pickup-20261202-100000.jsonl"
    new = folder / "pickup-20261202-110000.jsonl"
    other = folder / "carry-20261202-100000.jsonl"
    for i, p in enumerate((old, other, new)):
        write_trace(p, {"label": p.stem.split("-")[0]}, [motion(i)])
    assert find_traces("pickup", folder) == [new]  # a label: its newest trace
    assert find_traces("all", folder) == sorted([old, new, other])
    assert find_traces(str(old), folder) == [old]
    assert find_traces(old.name, folder) == [old]
    assert find_traces("nothing", folder) == []


def test_not_a_trace(tmp_path):
    bad = tmp_path / "x.jsonl"
    bad.write_text('{"hello": 1}\n', encoding="utf-8")
    with pytest.raises(ValueError):
        read_trace(bad)


def test_record_command_saves_and_replays(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "COUNTDOWN_S", 1)

    async def scenario():
        settings = HubSettings("127.0.0.1", 0, tmp_path, tmp_path / "logs", None, data_dir=tmp_path / "data")
        brain = Brain(settings, no_console=True)
        printed = []
        brain.console.print = printed.append
        brain.bridge.state = "streaming"

        async def feed():
            t = 0
            while True:
                brain.bus.publish(motion(int(asyncio.get_running_loop().time() * 1000) + t))
                t += 1
                await asyncio.sleep(0.02)

        feeder = asyncio.create_task(feed())
        result = await brain.record("still", 1.0)
        feeder.cancel()
        return printed, result

    printed, result = asyncio.run(scenario())
    assert printed[0].startswith("recording 'still'") and any("GO" in line for line in printed)
    assert "saved" in result and "no events" in result
    files = list((tmp_path / "logs" / "traces").glob("still-*.jsonl"))
    assert len(files) == 1
    trace = read_trace(files[0])
    assert trace.header["countdown_s"] == 1 and 60 <= len(trace.events) <= 140


def test_record_needs_the_sensor_bridge(tmp_path):
    settings = HubSettings("127.0.0.1", 0, tmp_path, tmp_path / "logs", None, data_dir=tmp_path / "data")
    brain = Brain(settings, no_console=True)
    assert asyncio.run(brain.record("still", 1.0)).startswith("can't record")
