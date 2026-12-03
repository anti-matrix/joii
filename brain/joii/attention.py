"""Attention reflexes: what joii does with what it sees and hears (milestone 4a).

The engine (`AttentionEngine`) is pure: it is fed vision frames, derived events
and clock ticks with their own timestamps (seconds) and returns what to do, so
tests drive it exactly. The runner wires it to vision, the bus and the hub.

- eyes follow   while a face is visible, `look` follows the largest face, smoothed
                (exponential, about 0.2 s) and sent only when the gaze really moved,
                at most 10 times a second, so the eyes don't jitter
- face lost     after a moment the eyes go back to the centre; the face app's own
                idle drift resumes by itself 3 s after the last `look`
- glance        no face, but something moves: a brief look toward it, then back.
                Not when most of the picture changes at once (the phone itself moved)
- greeting      a face appears after nobody was around for a while: a brief happy,
                curious face (with a cooldown)
- startle       loud_sound: a surprised face, then calm again
- attentive     voice_start while a face is visible: a curious, attentive face until
                the voice ends
- sleepy        darkness and a long silence together: the sleepy face (the dark reflex
                alone only makes joii drowsy). Voice, a loud sound or light wakes it up.
                Without a microphone the silence can't be heard, so darkness alone
                counts after the same wait.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .bus import Bus, BusEvent

SRC = "attention"

Out = tuple[str, str, dict]  # ("command", name, data) or ("derived", name, data)


@dataclass
class AttentionConfig:
    # eyes follow
    follow_tau: float = 0.2  # smoothing time constant (s)
    follow_min_step: float = 0.04  # send look only when the smoothed gaze moved this much ...
    follow_min_interval: float = 0.1  # ... and at most this often
    follow_gain: float = 1.0  # face at the picture's edge = eyes at their edge
    recenter_after: float = 1.0  # face lost: eyes back to the centre after this long
    # glance
    glance_min: float = 0.01  # motion amount (fraction of the picture) to glance at ...
    glance_max: float = 0.4  # ... but not when most of the picture changed (the camera moved)
    glance_hold: float = 1.2
    glance_cooldown: float = 3.0
    # greeting
    greet_after_absent: float = 30.0  # nobody around this long before
    greet_cooldown: float = 120.0
    greet_hold: float = 2.0
    # startle and attention
    startle_hold: float = 1.5
    startle_cooldown: float = 5.0
    attentive_cooldown: float = 5.0
    attentive_release: float = 1.5  # after voice_end
    # sleepy
    silence_for_sleepy: float = 60.0


def look_from(cx: float, cy: float, gain: float = 1.0) -> tuple[float, float]:
    """A point in 0..1 of the upright picture (mirrored for the front camera) to `look` x, y in -1..1.
    The mirrored picture is what joii's screen sees: a person on its right is on the picture's right."""
    def clamp(v: float) -> float:
        return max(-1.0, min(1.0, v))
    return clamp((2 * cx - 1) * gain), clamp((2 * cy - 1) * gain)


def face_cmd(blend: dict, transition: int) -> Out:
    return ("command", "face", {"blend": blend, "transition": transition})


def look_cmd(x: float, y: float) -> Out:
    return ("command", "look", {"x": round(x, 3), "y": round(y, 3)})


NEUTRAL = {"neutral": 1.0}


@dataclass
class AttentionEngine:
    config: AttentionConfig = field(default_factory=AttentionConfig)
    face_visible: bool = False
    gaze: tuple[float, float] | None = None  # smoothed target
    sent: tuple[float, float] | None = None  # last look sent
    sent_at: float = float("-inf")
    _last_frame: float | None = None
    absent_since: float | None = None  # when the last face was lost (None: never seen)
    last_greet: float | None = None
    last_glance: float | None = None
    glancing_until: float = float("-inf")
    last_startle: float | None = None
    last_attentive: float | None = None
    attentive: bool = False
    dark_since: float | None = None
    last_sound: float | None = None  # last voice or loud sound
    started: float | None = None
    sleepy: bool = False
    pending: dict[str, tuple[float, list[Out]]] = field(default_factory=dict)  # tag: (due, outputs)

    # ---- timers ---------------------------------------------------------------------

    def _later(self, tag: str, due: float, outs: list[Out]) -> None:
        self.pending[tag] = (due, outs)

    def tick(self, t: float) -> list[Out]:
        if self.started is None:
            self.started = t
        out: list[Out] = []
        for tag, (due, outs) in sorted(self.pending.items(), key=lambda kv: kv[1][0]):
            if t >= due:
                del self.pending[tag]
                if tag == "recenter":
                    self.gaze = self.sent = (0.0, 0.0)
                out += outs
        out += self._check_sleepy(t)
        return out

    # ---- vision ---------------------------------------------------------------------

    def frame(self, t: float, faces: list, motion: Any = None) -> list[Out]:
        """Every vision frame: faces (with cx, cy, area), motion (amount, cx, cy) or None."""
        c = self.config
        out = self.tick(t)
        dt = t - self._last_frame if self._last_frame is not None else 0.05
        self._last_frame = t
        if faces and self.face_visible:
            face = max(faces, key=lambda f: f.area)
            target = look_from(face.cx, face.cy, c.follow_gain)
            if self.gaze is None:
                self.gaze = target
            else:
                k = 1 - math.exp(-max(dt, 0.0) / c.follow_tau)
                self.gaze = (self.gaze[0] + k * (target[0] - self.gaze[0]),
                             self.gaze[1] + k * (target[1] - self.gaze[1]))
            moved = self.sent is None or max(abs(self.gaze[0] - self.sent[0]),
                                             abs(self.gaze[1] - self.sent[1])) >= c.follow_min_step
            if moved and t - self.sent_at >= c.follow_min_interval:
                self.sent, self.sent_at = self.gaze, t
                out.append(look_cmd(*self.gaze))
        elif (not self.face_visible and motion is not None and motion.cx is not None
              and c.glance_min <= motion.amount <= c.glance_max and t >= self.glancing_until
              and (self.last_glance is None or t - self.last_glance >= c.glance_cooldown)):
            self.last_glance = t
            self.glancing_until = t + c.glance_hold
            x, y = look_from(motion.cx, motion.cy, c.follow_gain)
            self.sent, self.sent_at = (x, y), t
            out.append(look_cmd(x, y))
            self._later("recenter", t + c.glance_hold, [look_cmd(0.0, 0.0)])
        return out

    # ---- events ---------------------------------------------------------------------

    def event(self, t: float, name: str, data: dict | None = None) -> list[Out]:
        c = self.config
        out = self.tick(t)
        if name == "face_appeared":
            self.face_visible = True
            self.gaze = None  # jump to the new face, then smooth
            self.pending.pop("recenter", None)
            self.glancing_until = float("-inf")
            away = self.absent_since is None or t - self.absent_since >= c.greet_after_absent
            if away and (self.last_greet is None or t - self.last_greet >= c.greet_cooldown) and not self.sleepy:
                self.last_greet = t
                out.append(face_cmd({"happy": 0.6, "curious": 0.4}, 300))
                self._later("calm", t + c.greet_hold, [face_cmd(NEUTRAL, 800)])
        elif name == "face_lost":
            self.face_visible = False
            self.absent_since = t
            self._later("recenter", t + c.recenter_after, [look_cmd(0.0, 0.0)])
        elif name == "loud_sound":
            self.last_sound = t
            if self.last_startle is None or t - self.last_startle >= c.startle_cooldown:
                self.last_startle = t
                self.sleepy = False
                out.append(("command", "wake", {}))
                out.append(face_cmd({"surprised": 1.0}, 120))
                self._later("calm", t + c.startle_hold, [face_cmd(NEUTRAL, 700)])
        elif name == "voice_start":
            self.last_sound = t
            if self.sleepy:
                self.sleepy = False
                out.append(("command", "wake", {}))
                out.append(face_cmd(NEUTRAL, 600))
            if self.face_visible and (self.last_attentive is None
                                      or t - self.last_attentive >= c.attentive_cooldown):
                self.last_attentive = t
                self.attentive = True
                self.pending.pop("calm", None)
                out.append(face_cmd({"curious": 0.6}, 400))
        elif name == "voice_end":
            self.last_sound = t
            if self.attentive:
                self.attentive = False
                self._later("calm", t + c.attentive_release, [face_cmd(NEUTRAL, 800)])
        elif name == "dark":
            self.dark_since = t
        elif name == "bright":
            self.dark_since = None
            self.sleepy = False  # the light reflex wakes the face itself
        return out

    def _check_sleepy(self, t: float) -> list[Out]:
        c = self.config
        if self.sleepy or self.dark_since is None:
            return []
        # quiet = dark, and no voice or loud sound, for the whole wait (without a microphone
        # nothing is ever heard, so it is just the wait in the dark)
        quiet_since = max(x for x in (self.last_sound, self.started, self.dark_since) if x is not None)
        if t - quiet_since >= c.silence_for_sleepy:
            self.sleepy = True
            self.pending.pop("calm", None)
            return [("derived", "sleepy", {"dark_s": round(t - self.dark_since), "silent_s": round(t - quiet_since)}),
                    face_cmd({"sleepy": 1.0}, 2000)]
        return []


# ---- runner --------------------------------------------------------------------------------

SendCommand = Callable[[str, dict, str], Any]
EVENTS = ("face_appeared", "face_lost", "loud_sound", "voice_start", "voice_end", "dark", "bright")


class AttentionRunner:
    def __init__(self, bus: Bus, engine: AttentionEngine, send_command: SendCommand | None = None,
                 log: Callable[..., None] | None = None, clock: Callable[[], float] = time.time) -> None:
        self.bus = bus
        self.engine = engine
        self.send_command = send_command
        self.log = log
        self.clock = clock
        self.reactions_on = True
        self._tasks: set[asyncio.Task] = set()

    def on_frame(self, faces: list, motion: Any) -> None:
        """Called by vision for every frame (on the event loop)."""
        self._emit(self.engine.frame(self.clock(), faces, motion))

    async def run(self) -> None:
        sub = self.bus.subscribe(names=set(EVENTS), kinds={"derived"})
        ticker = asyncio.create_task(self._tick())
        try:
            async for event in sub:
                self._emit(self.engine.event(event.ts / 1000, event.name, dict(event.data)))
        finally:
            ticker.cancel()
            sub.close()

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            self._emit(self.engine.tick(self.clock()))

    def _emit(self, outs: list[Out]) -> None:
        for kind, name, data in outs:
            if kind == "derived":
                ev = BusEvent("derived", name, data, int(self.clock() * 1000), SRC)
                self.bus.publish(ev)
                if self.log:
                    self.log("derived", msg=ev.to_dict())
            elif self.reactions_on and self.send_command:
                task = asyncio.create_task(self.send_command(name, data, "face"))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
