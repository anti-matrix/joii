"""Reflexes on synthetic sensor traces (50 Hz motion, 2 Hz light)."""

import asyncio
import math
import random

import pytest

from joii.bus import Bus, BusEvent
from joii.reflex import (
    REACTIONS, ReflexConfig, ReflexEngine, ReflexRunner, calibration_from_samples, load_calibration,
    save_calibration,
)

HZ = 50
G = 9.81


class Trace:
    """Builds a timeline of stream events and runs them through an engine."""

    def __init__(self, engine=None, seed=1):
        self.engine = engine or ReflexEngine()
        self.t = 1000.0  # seconds
        self.rng = random.Random(seed)
        self.derived = []

    def _motion(self, ax, ay, az, gx=0.0, gy=0.0, gz=0.0):
        ev = BusEvent("stream", "motion", {"ax": ax, "ay": ay, "az": az, "gx": gx, "gy": gy, "gz": gz},
                      int(self.t * 1000), "test")
        self.derived += [(d.name, round(d.ts / 1000 - 1000, 2), d.data) for d in self.engine.process(ev)]
        self.t += 1 / HZ

    def rest(self, seconds, axis=(0.0, 0.0, G), noise=0.02):
        for _ in range(int(seconds * HZ)):
            n = [self.rng.gauss(0, noise) for _ in range(3)]
            self._motion(axis[0] + n[0], axis[1] + n[1], axis[2] + n[2],
                         self.rng.gauss(0, 0.01), self.rng.gauss(0, 0.01), self.rng.gauss(0, 0.01))
        return self

    def lift(self, seconds=0.5):
        """Picked up: a push upward, then carried with small wobbles and some rotation."""
        for i in range(int(seconds * HZ)):
            extra = 3.0 if i < 8 else self.rng.gauss(0, 0.8)
            self._motion(self.rng.gauss(0, 0.5), self.rng.gauss(0, 0.5), G + extra, 0.8, 0.3, 0.2)
        return self

    def bump(self):
        """A single knock on the table: one sample."""
        self._motion(0.0, 0.0, G + 4.0)
        return self

    def shake(self, seconds, amplitude=9.0, freq=5.0):
        for i in range(int(seconds * HZ)):
            s = amplitude * math.sin(2 * math.pi * freq * i / HZ)
            self._motion(s, 0.0, G + s * 0.5, 2.0, 1.0, 0.5)
        return self

    def fall(self, seconds):
        for _ in range(int(seconds * HZ)):
            self._motion(0.1, 0.2, 0.3, 1.0, 0.5, 0.2)
        return self

    def light(self, lux, seconds, rate=2):
        for _ in range(int(seconds * rate)):
            ev = BusEvent("stream", "light", {"lux": lux}, int(self.t * 1000), "test")
            self.derived += [(d.name, round(d.ts / 1000 - 1000, 2), d.data) for d in self.engine.process(ev)]
            self.t += 1 / rate
        return self

    def names(self):
        return [d[0] for d in self.derived if d[0] != "orientation"]


# ---- motion -----------------------------------------------------------------------------

def test_pickup_after_rest_then_put_down():
    tr = Trace().rest(3).lift(0.6).rest(2)
    assert tr.names() == ["picked_up", "put_down"]
    pickup_t = next(t for n, t, _ in tr.derived if n == "picked_up")
    assert 3.0 <= pickup_t <= 3.1  # within a couple of samples of the lift


def test_no_pickup_without_rest_first():
    tr = Trace().rest(0.5).lift(0.6)  # never rested long enough
    assert "picked_up" not in tr.names()


def test_single_bump_is_not_a_pickup():
    tr = Trace().rest(3).bump().rest(2)
    assert tr.names() == []


def test_shake_then_put_down():
    tr = Trace().rest(2).shake(1.0).rest(2)
    names = tr.names()
    assert names.count("shaken") == 1
    assert names[-1] == "put_down"


def test_gentle_handling_is_not_a_shake():
    tr = Trace().rest(2).shake(2.0, amplitude=2.0)
    assert "shaken" not in tr.names()


def test_shake_cooldown():
    tr = Trace().rest(2).shake(7.0)  # 3 s cooldown: fires at the start, then every 3 s
    assert tr.names().count("shaken") == 3


def test_freefall_over_80ms():
    tr = Trace().rest(3).fall(0.2).rest(2)
    assert tr.names() == ["freefall", "put_down"]
    ms = next(d for n, _, d in tr.derived if n == "freefall")["ms"]
    assert 80 <= ms <= 100


def test_very_short_drop_is_not_freefall():
    tr = Trace().rest(3).fall(0.06).rest(2)
    assert "freefall" not in tr.names()


def test_freefall_cooldown():
    tr = Trace().rest(3).fall(0.2).rest(0.5).fall(0.2).rest(2)
    assert tr.names().count("freefall") == 1  # second drop within the 2 s cooldown


# ---- light ------------------------------------------------------------------------------

def test_dark_after_persistence_then_bright():
    tr = Trace().light(100, 5).light(2, 5).light(50, 5)
    assert tr.names() == ["dark", "bright"]
    dark_t = next(t for n, t, _ in tr.derived if n == "dark")
    assert 5 + 3.0 <= dark_t <= 5 + 3.6  # 3 s of persistence


def test_brief_shadow_is_not_dark():
    tr = Trace().light(100, 5).light(2, 2).light(100, 5)
    assert tr.names() == []


def test_hysteresis_band_does_not_flip():
    # dark below 5 lux, bright above 15: values in between never change the state
    tr = Trace().light(2, 5).light(8, 5).light(12, 5).light(3, 5)
    assert tr.names() == ["dark"]


def test_starting_in_the_dark_is_an_event_starting_bright_is_not():
    assert Trace().light(1, 5).names() == ["dark"]
    assert Trace().light(200, 5).names() == []


def test_dark_cooldown():
    tr = Trace().light(100, 4).light(1, 4).light(100, 4).light(1, 4)
    assert tr.names() == ["dark", "bright"]  # the second dark is within the 10 s cooldown


# ---- orientation ------------------------------------------------------------------------

@pytest.mark.parametrize("axis, state", [
    ((0, 0, G), "face_up"), ((0, 0, -G), "face_down"), ((0, G, 0), "upright"),
    ((0, -G, 0), "upside_down"), ((G, 0, 0), "on_side"), ((-G, 0, 0), "on_side"),
    ((0, G * 0.7, G * 0.7), "tilted"),
])
def test_orientation_states(axis, state):
    tr = Trace().rest(1.5, axis=axis)
    assert [d["state"] for n, _, d in tr.derived if n == "orientation"] == [state]


def test_orientation_change_needs_persistence():
    tr = Trace().rest(1.5).rest(0.3, axis=(0, 0, -G)).rest(1.5)  # brief flip only
    assert [d["state"] for n, _, d in tr.derived if n == "orientation"] == ["face_up"]
    tr.rest(1.5, axis=(0, 0, -G))
    assert [d["state"] for n, _, d in tr.derived if n == "orientation"] == ["face_up", "face_down"]


# ---- calibration ------------------------------------------------------------------------

def test_calibration_from_still_samples(tmp_path):
    rng = random.Random(2)
    samples = [{"ax": rng.gauss(0, 0.03), "ay": rng.gauss(0, 0.03), "az": 9.72 + rng.gauss(0, 0.03),
                "gx": 0.002, "gy": 0.001, "gz": 0.0} for _ in range(150)]
    cal = calibration_from_samples(samples, 3)
    assert cal["gravity"] == pytest.approx(9.72, abs=0.02)
    config = ReflexConfig()
    config.apply_calibration(cal)
    assert config.gravity == cal["gravity"]
    assert config.still_accel_std >= ReflexConfig.still_accel_std
    path = tmp_path / "data" / "calibration.json"
    save_calibration(path, cal)
    assert load_calibration(path) == cal
    assert load_calibration(tmp_path / "missing.json") is None


def test_calibration_rejects_movement():
    moving = [{"ax": 0, "ay": 0, "az": 9.8 + (3 if i % 2 else -3), "gx": 0, "gy": 0, "gz": 0} for i in range(100)]
    with pytest.raises(ValueError, match="moved"):
        calibration_from_samples(moving, 2)
    with pytest.raises(ValueError, match="samples"):
        calibration_from_samples(moving[:5], 2)


def test_calibrated_gravity_avoids_false_pickups():
    # A phone whose accelerometer reads 11.5 at rest would look "picked up" with the default 9.81.
    cal = {"gravity": 11.5, "accel_std": 0.02, "gyro_mean": 0.01}
    config = ReflexConfig()
    config.apply_calibration(cal)
    tr = Trace(ReflexEngine(config)).rest(5, axis=(0, 0, 11.5))
    assert tr.names() == []
    assert tr.engine.motion == "resting"


# ---- runner: reactions, switch, raw window ----------------------------------------------

def test_runner_reacts_logs_and_can_be_switched_off():
    async def scenario(reactions_on):
        bus = Bus()
        sent, logged = [], []

        async def send(name, data, cap):
            sent.append((name, data, cap))

        runner = ReflexRunner(bus, ReflexEngine(), send, lambda direction, **f: logged.append((direction, f)))
        runner.set_reactions(reactions_on)
        derived_sub = bus.subscribe(kinds={"derived"})
        task = asyncio.create_task(runner.run())
        tr = Trace()
        events = []
        tr.engine = type("Capture", (), {"process": lambda self, ev: events.append(ev) or []})()
        tr.rest(3).lift(0.6).rest(2)
        for ev in events:  # replay through the bus, as the bridge would
            bus.publish(ev)
            await asyncio.sleep(0)
        await asyncio.sleep(1.3)  # the raw window is written 1 s after the event
        task.cancel()
        names = []
        while derived_sub.pending():
            names.append(derived_sub.get_nowait().name)
        return sent, logged, names

    sent, logged, names = asyncio.run(scenario(True))
    assert "picked_up" in names and "put_down" in names
    assert sent[0] == ("face", {"blend": {"surprised": 1.0}, "transition": 150}, "face")
    assert ("face", {"blend": {"neutral": 1.0}, "transition": 700}, "face") in sent
    derived_logs = [f["msg"]["name"] for d, f in logged if d == "derived"]
    assert "picked_up" in derived_logs
    raw = [f for d, f in logged if d == "raw" and f["event"] == "picked_up"][0]
    assert raw["columns"] == ["t", "ax", "ay", "az", "gx", "gy", "gz"]
    span = (raw["rows"][-1][0] - raw["rows"][0][0]) / 1000
    assert 2.5 <= span <= 3.1  # about 2 s before to 1 s after
    assert 100 <= len(raw["rows"]) <= 160

    sent_off, logged_off, names_off = asyncio.run(scenario(False))
    assert sent_off == []  # reactions off ...
    assert "picked_up" in names_off  # ... but still detected and logged
    assert any(d == "derived" for d, _ in logged_off)


def test_every_reaction_targets_the_face():
    for name, (now, later) in REACTIONS.items():
        for cmd, data in now + (later[1] if later else []):
            assert cmd in ("face", "wake")
            if cmd == "face":
                assert set(data) == {"blend", "transition"}
