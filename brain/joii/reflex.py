"""Reflexes: fast rules on the raw sensor streams.

The engine (`ReflexEngine`) is pure: it takes bus events and returns derived
events, using only the events' own timestamps, so synthetic traces test it
exactly. The runner (`ReflexRunner`) wires it to the bus, logs a small raw
window around each event (the "optics" of the moment), and sends the face
reaction through the hub when reactions are on.

Derived events:
- picked_up   a clear acceleration change (or rotation) after a period of stillness
- shaken      sustained high variance of the acceleration magnitude
- freefall    total acceleration near zero for more than about 80 ms
- put_down    still again after being moved (picked up, shaken or dropped)
- dark/bright lux crossing thresholds with hysteresis and a few seconds of persistence
- orientation state change: face_up, face_down, upright, upside_down, on_side, tilted

Every event has a cooldown so it doesn't spam (orientation uses persistence instead).
"""

from __future__ import annotations

import asyncio
import json
import math
import statistics
import time
from collections import deque
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Callable

from .bus import Bus, BusEvent

SRC = "reflex"
G = 9.81


@dataclass
class ReflexConfig:
    """All thresholds in one place. Accelerations in m/s^2, rotation in rad/s, times in seconds."""
    gravity: float = G  # resting |a|; replaced by the calibrated baseline
    # stillness
    still_window: float = 1.0  # stillness is judged over this window
    still_accel_std: float = 0.25  # std of |a| below this ...
    still_gyro: float = 0.3  # ... and |gyro| below this = still
    rest_before_pickup: float = 1.5  # must be resting this long before a pickup counts
    settle: float = 0.5  # still (over a full window) this long after moving = put down
    # pickup
    pickup_accel_delta: float = 1.5  # | |a| - gravity | above this ...
    pickup_gyro: float = 1.2  # ... or |gyro| above this
    pickup_samples: int = 2  # on this many consecutive samples (a single bump isn't a pickup)
    # shake: spread of the acceleration vector (all three axes; |a| alone is dominated by gravity)
    shake_window: float = 0.6
    shake_accel_std: float = 4.0
    shake_sustain: float = 0.3  # above the threshold this long = shaken
    # freefall
    freefall_accel: float = 2.5
    freefall_time: float = 0.08
    # light (lux)
    dark_lux: float = 5.0
    bright_lux: float = 15.0
    light_persist: float = 3.0
    # orientation
    orientation_persist: float = 0.5
    orientation_axis: float = 0.8  # fraction of gravity along an axis to call it that way
    # cooldowns per derived event
    cooldowns: dict[str, float] = field(default_factory=lambda: {
        "picked_up": 3.0, "shaken": 3.0, "freefall": 2.0, "put_down": 2.0,
        "dark": 10.0, "bright": 10.0,
    })

    def apply_calibration(self, cal: dict) -> None:
        """Use a calibration record: the resting |a| and noise set the stillness thresholds."""
        self.gravity = float(cal["gravity"])
        self.still_accel_std = max(ReflexConfig.still_accel_std, 4 * float(cal["accel_std"]))
        self.still_gyro = max(ReflexConfig.still_gyro, 4 * float(cal["gyro_mean"]))


@dataclass(frozen=True)
class Derived:
    name: str
    ts: int
    data: dict

    def to_bus(self) -> BusEvent:
        return BusEvent("derived", self.name, self.data, self.ts, SRC)


class ReflexEngine:
    def __init__(self, config: ReflexConfig | None = None) -> None:
        self.config = config or ReflexConfig()
        # motion: (t seconds, |a|, |gyro|, ax, ay, az) for the last few seconds
        self.samples: deque[tuple[float, float, float, float, float, float]] = deque()
        self.motion = "unknown"  # unknown | resting | moving
        self.still_since: float | None = None
        self.freefall_since: float | None = None
        self.pickup_hits = 0
        self.shake_since: float | None = None
        self.last_fired: dict[str, float] = {}
        self.light: str | None = None  # dark | bright
        self.light_pending: tuple[str, float] | None = None
        self.lux: float | None = None
        self.orientation: str | None = None
        self.orientation_pending: tuple[str, float] | None = None
        self.heading: float | None = None

    # ---- input ------------------------------------------------------------------

    def process(self, event: BusEvent) -> list[Derived]:
        if event.kind != "stream":
            return []
        t = event.ts / 1000.0
        if event.name == "motion":
            return self._motion(t, event.data)
        if event.name == "light":
            return self._light(t, float(event.data["lux"]))
        if event.name == "heading":
            self.heading = float(event.data["deg"])
        return []

    # ---- helpers ----------------------------------------------------------------

    def _fire(self, name: str, t: float, data: dict) -> list[Derived]:
        cooldown = self.config.cooldowns.get(name, 0.0)
        last = self.last_fired.get(name)
        if last is not None and t - last < cooldown:
            return []
        self.last_fired[name] = t
        return [Derived(name, int(t * 1000), data)]

    def _window(self, t: float, length: float):
        return [s for s in self.samples if t - s[0] <= length]

    def _is_still(self, t: float) -> bool:
        c = self.config
        win = self._window(t, c.still_window)
        if len(win) < 5 or t - win[0][0] < 0.8 * c.still_window:
            return False
        mags = [s[1] for s in win]
        return (statistics.pstdev(mags) < c.still_accel_std
                and max(s[2] for s in win) < c.still_gyro
                and abs(statistics.fmean(mags) - c.gravity) < c.pickup_accel_delta)

    def _vector_std(self, t: float) -> float | None:
        """sqrt(var(ax) + var(ay) + var(az)) over the shake window, without free-fall samples."""
        c = self.config
        win = [s for s in self._window(t, c.shake_window) if s[1] >= c.freefall_accel]
        if len(win) < 5 or t - win[0][0] < 0.8 * c.shake_window:
            return None
        return math.sqrt(sum(statistics.pvariance(s[i] for s in win) for i in (3, 4, 5)))

    # ---- motion -----------------------------------------------------------------

    def _motion(self, t: float, d: Any) -> list[Derived]:
        c = self.config
        ax, ay, az = float(d["ax"]), float(d["ay"]), float(d["az"])
        amag = math.sqrt(ax * ax + ay * ay + az * az)
        gmag = math.sqrt(float(d["gx"]) ** 2 + float(d["gy"]) ** 2 + float(d["gz"]) ** 2)
        self.samples.append((t, amag, gmag, ax, ay, az))
        horizon = max(c.still_window, c.shake_window) + 1.0
        while self.samples and t - self.samples[0][0] > horizon:
            self.samples.popleft()

        out: list[Derived] = []
        still = self._is_still(t)
        if still:
            if self.still_since is None:
                self.still_since = t
        else:
            self.still_since = None
        still_for = t - self.still_since if self.still_since is not None else 0.0

        # freefall: |a| near zero for long enough
        if amag < c.freefall_accel:
            if self.freefall_since is None:
                self.freefall_since = t
            elif t - self.freefall_since >= c.freefall_time:
                fired = self._fire("freefall", t, {"ms": round((t - self.freefall_since) * 1000)})
                if fired:
                    self.motion = "moving"
                out += fired
        else:
            self.freefall_since = None

        # shaken: sustained spread of the acceleration vector over the shake window.
        # Near-zero (falling) samples are left out, so a drop isn't also a shake.
        std = self._vector_std(t)
        if std is not None and std > c.shake_accel_std:
            if self.shake_since is None:
                self.shake_since = t
            elif t - self.shake_since >= c.shake_sustain:
                fired = self._fire("shaken", t, {"std": round(std, 2)})
                if fired:
                    self.motion = "moving"
                out += fired
        else:
            self.shake_since = None

        # picked up: a clear change after resting, on consecutive samples (not while falling)
        delta = abs(amag - c.gravity)
        lifted = amag >= c.freefall_accel and (delta > c.pickup_accel_delta or gmag > c.pickup_gyro)
        if self.motion == "resting" and lifted:
            self.pickup_hits += 1
            if self.pickup_hits >= c.pickup_samples:
                self.motion = "moving"
                out += self._fire("picked_up", t, {"accel_delta": round(delta, 2), "gyro": round(gmag, 2)})
        else:
            self.pickup_hits = 0

        # resting / put down
        if self.motion == "moving" and still_for >= c.settle:
            self.motion = "resting_after_move"
            out += self._fire("put_down", t, {"still_s": round(still_for, 2)})
        if self.motion in ("unknown", "resting_after_move") and still_for >= c.rest_before_pickup:
            self.motion = "resting"

        out += self._orientation(t, ax, ay, az, amag)
        return out

    def _orientation(self, t: float, ax: float, ay: float, az: float, amag: float) -> list[Derived]:
        c = self.config
        if abs(amag - c.gravity) > c.pickup_accel_delta:
            return []  # accelerating: gravity direction unreliable
        lim = c.orientation_axis * amag
        if az > lim:
            state = "face_up"
        elif az < -lim:
            state = "face_down"
        elif ay > lim:
            state = "upright"
        elif ay < -lim:
            state = "upside_down"
        elif abs(ax) > lim:
            state = "on_side"
        else:
            state = "tilted"
        if state == self.orientation:
            self.orientation_pending = None
            return []
        if self.orientation_pending is None or self.orientation_pending[0] != state:
            self.orientation_pending = (state, t)
            return []
        if t - self.orientation_pending[1] >= c.orientation_persist:
            previous, self.orientation = self.orientation, state
            self.orientation_pending = None
            return [Derived("orientation", int(t * 1000), {"state": state, "previous": previous})]
        return []

    # ---- light ------------------------------------------------------------------

    def _light(self, t: float, lux: float) -> list[Derived]:
        c = self.config
        self.lux = lux
        candidate = "dark" if lux < c.dark_lux else "bright" if lux > c.bright_lux else None
        if candidate is None or candidate == self.light:
            self.light_pending = None  # inside the hysteresis band, or no change
            return []
        if self.light_pending is None or self.light_pending[0] != candidate:
            self.light_pending = (candidate, t)
            return []
        if t - self.light_pending[1] < c.light_persist:
            return []
        previous, self.light = self.light, candidate
        self.light_pending = None
        if previous is None and candidate == "bright":
            return []  # starting in normal light is not an event
        return self._fire(candidate, t, {"lux": round(lux, 1)})


# ---- reactions ------------------------------------------------------------------------

# Face reactions: (commands to send now, commands to send after a delay in ms, or None)
REACTIONS: dict[str, tuple[list[tuple[str, dict]], tuple[int, list[tuple[str, dict]]] | None]] = {
    "picked_up": ([("face", {"blend": {"surprised": 1.0}, "transition": 150})],
                  (1500, [("face", {"blend": {"curious": 0.6}, "transition": 600})])),
    "shaken": ([("face", {"blend": {"scared": 1.0}, "transition": 150})], None),
    "freefall": ([("face", {"blend": {"scared": 1.0}, "transition": 100})], None),
    "put_down": ([("face", {"blend": {"neutral": 1.0}, "transition": 700})], None),
    "dark": ([("face", {"blend": {"sleepy": 1.0}, "transition": 1500})], None),
    "bright": ([("wake", {}), ("face", {"blend": {"curious": 1.0}, "transition": 600})],
               (3000, [("face", {"blend": {"neutral": 1.0}, "transition": 1000})])),
}
COMMAND_CAPS = {"face": "face", "wake": "face"}

RAW_BEFORE_S = 2.0
RAW_AFTER_S = 1.0
LUX_TRACE_S = 10.0

SendCommand = Callable[[str, dict, str], Any]  # async (name, data, cap) -> ...


class ReflexRunner:
    """Feeds the engine from the bus, publishes derived events, logs raw windows, reacts."""

    def __init__(self, bus: Bus, engine: ReflexEngine, send_command: SendCommand | None = None,
                 log: Callable[..., None] | None = None) -> None:
        self.bus = bus
        self.engine = engine
        self.send_command = send_command
        self.log = log  # event_log.write-like: log(direction, **fields)
        self.reactions_on = True
        self.motion_buffer: deque[list] = deque()  # [t_ms, ax, ay, az, gx, gy, gz]
        self.lux_buffer: deque[list] = deque()  # [t_ms, lux]
        self._followup: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()

    def set_reactions(self, on: bool) -> None:
        self.reactions_on = on
        if not on and self._followup:
            self._followup.cancel()

    def _remember(self, event: BusEvent) -> None:
        d = event.data
        if event.name == "motion":
            self.motion_buffer.append([event.ts, d["ax"], d["ay"], d["az"], d["gx"], d["gy"], d["gz"]])
            while self.motion_buffer and event.ts - self.motion_buffer[0][0] > (RAW_BEFORE_S + RAW_AFTER_S) * 1000 + 500:
                self.motion_buffer.popleft()
        elif event.name == "light":
            self.lux_buffer.append([event.ts, d["lux"]])
            while self.lux_buffer and event.ts - self.lux_buffer[0][0] > LUX_TRACE_S * 1000:
                self.lux_buffer.popleft()

    async def run(self) -> None:
        sub = self.bus.subscribe(names={"motion", "light", "heading"}, kinds={"stream"})
        try:
            async for event in sub:
                self._remember(event)
                for derived in self.engine.process(event):
                    self.handle(derived)
        finally:
            sub.close()

    def handle(self, derived: Derived) -> None:
        self.bus.publish(derived.to_bus())
        if self.log:
            self.log("derived", msg=derived.to_bus().to_dict())
            self._spawn(self._log_raw(derived))
        if self.reactions_on and self.send_command and derived.name in REACTIONS:
            self._spawn(self._react(derived.name))

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _log_raw(self, derived: Derived) -> None:
        """The optics of the moment: motion 2 s before to 1 s after, or the recent lux trace."""
        if derived.name in ("dark", "bright"):
            trace = [row for row in self.lux_buffer if derived.ts - row[0] <= LUX_TRACE_S * 1000]
            self.log("raw", event=derived.name, event_ts=derived.ts,
                     columns=["t", "lux"], rows=trace)
            return
        if derived.name == "orientation":
            return
        # The "before" part is taken now, the "after" part once it has happened.
        before = [row for row in self.motion_buffer if -RAW_BEFORE_S * 1000 <= row[0] - derived.ts <= 0]
        await asyncio.sleep(RAW_AFTER_S)
        rows = before + [row for row in self.motion_buffer if 0 < row[0] - derived.ts <= RAW_AFTER_S * 1000]
        self.log("raw", event=derived.name, event_ts=derived.ts,
                 columns=["t", "ax", "ay", "az", "gx", "gy", "gz"], rows=rows)

    async def _react(self, name: str) -> None:
        now_cmds, later = REACTIONS[name]
        if self._followup:
            self._followup.cancel()  # a new reaction overrides a pending return-to-calm
            self._followup = None
        for cmd, data in now_cmds:
            await self.send_command(cmd, data, COMMAND_CAPS[cmd])
        if later:
            self._followup = asyncio.create_task(self._after(*later))

    async def _after(self, delay_ms: int, cmds: list[tuple[str, dict]]) -> None:
        await asyncio.sleep(delay_ms / 1000)
        if self.reactions_on:
            for cmd, data in cmds:
                await self.send_command(cmd, data, COMMAND_CAPS[cmd])


# ---- calibration ----------------------------------------------------------------------

def calibration_from_samples(samples: list[dict], seconds: float) -> dict:
    """Resting baseline from motion samples; raises ValueError if the phone wasn't still."""
    if len(samples) < 20:
        raise ValueError(f"only {len(samples)} motion samples: is the sensor bridge streaming?")
    mags = [math.sqrt(s["ax"] ** 2 + s["ay"] ** 2 + s["az"] ** 2) for s in samples]
    gyros = [math.sqrt(s["gx"] ** 2 + s["gy"] ** 2 + s["gz"] ** 2) for s in samples]
    accel_std = statistics.pstdev(mags)
    if accel_std > 0.5 or max(gyros) > 0.5:
        raise ValueError("the phone moved during calibration: put it down, keep it still, try again")
    return {
        "gravity": round(statistics.fmean(mags), 4),
        "accel_std": round(accel_std, 4),
        "gyro_mean": round(statistics.fmean(gyros), 4),
        "samples": len(samples),
        "seconds": seconds,
        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def save_calibration(path: Path, cal: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cal, indent=2), encoding="utf-8")


def load_calibration(path: Path) -> dict | None:
    try:
        cal = json.loads(path.read_text(encoding="utf-8"))
        float(cal["gravity"]), float(cal["accel_std"]), float(cal["gyro_mean"])
        return cal
    except (OSError, ValueError, KeyError, TypeError):
        return None


def config_summary(config: ReflexConfig) -> dict:
    return {f.name: getattr(config, f.name) for f in fields(config)}
