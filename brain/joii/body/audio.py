"""Audio (senses): raw hearing from the PC microphone. No speech to text yet (milestone 8).

The mic is read in 30 ms frames (16 kHz mono, 16-bit; 48 kHz if the device refuses 16).
Nothing is saved: frames live in memory for one step; only the events below reach
the event log.

Per frame:
- level     loudness in dBFS (RMS; 0 is full scale, silence is about -90)
- ambient   the background level, which adapts: it follows quieter sound quickly
            (about 2 s) and louder sound slowly (about 30 s), so a fan or the rain
            becomes "normal" after a while but a door slam doesn't
- voiced    WebRTC's voice activity detector (a GMM over spectral features, written in C:
            well under 1 ms per frame on the CPU, no model to download, no torch). Silero VAD
            is more accurate but needs onnxruntime or torch; WebRTC is enough to say "someone is
            talking" and costs nothing.

Events (the engine `HearingEngine` is pure and driven by timestamps):
- sound_level   stream, 5 Hz: db, ambient, voice (bool)
- voice_start   derived: most of the last 300 ms was voiced and louder than the background
- voice_end     derived: nearly no voice for 800 ms (data: how long the voice lasted)
- loud_sound    derived: a sudden level well above the ambient, on its first frame (data: db, above)
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from ..bus import Bus, BusEvent

log = logging.getLogger(__name__)

SRC = "hearing"
FRAME_MS = 30
RATES = (16000, 48000)  # webrtcvad accepts 8/16/32/48 kHz; 16 is enough for voice
SILENCE_DB = -90.0


def level_db(samples: np.ndarray) -> float:
    """RMS level of int16 samples in dBFS."""
    if samples.size == 0:
        return SILENCE_DB
    rms = math.sqrt(float(np.mean(np.square(samples.astype(np.float64)))))
    return max(SILENCE_DB, 20 * math.log10(rms / 32768)) if rms > 0 else SILENCE_DB


@dataclass
class HearingConfig:
    ambient_down_s: float = 2.0  # the ambient level follows quieter sound this fast ...
    ambient_up_s: float = 30.0  # ... and louder sound this slowly
    ambient_start: float = -60.0  # until it has heard anything
    loud_above: float = 25.0  # loud_sound: this many dB above the ambient ...
    loud_min_db: float = -25.0  # ... and at least this loud (talking near the PC stays below);
    # it fires on the rising edge only: a noise that starts and stays is one event, then ambient
    loud_cooldown_s: float = 2.0
    voice_window: int = 10  # frames (300 ms) judged for voice_start
    voice_start_frames: int = 6  # voiced frames in that window to start
    voice_above: float = 6.0  # a voiced frame must also be this many dB above the ambient
    voice_end_frames: int = 27  # frames (about 800 ms) judged for voice_end ...
    voice_end_max: int = 2  # ... with at most this many voiced
    stream_hz: float = 5.0


@dataclass
class HearingEngine:
    config: HearingConfig = field(default_factory=HearingConfig)
    ambient: float | None = None
    level: float = SILENCE_DB
    voice: bool = False
    voice_since: float | None = None
    last_voice: float | None = None  # last voiced frame (s)
    last_loud: float | None = None
    _was_loud: bool = False
    _last_t: float | None = None
    _last_stream: float = float("-inf")
    _recent: deque = field(default_factory=deque)  # voiced flags, newest last

    def process(self, t: float, db: float, voiced: bool) -> list[tuple[str, str, dict]]:
        """One frame at time t (s): its level and the VAD's verdict. Returns (kind, name, data)."""
        c = self.config
        out: list[tuple[str, str, dict]] = []
        dt = t - self._last_t if self._last_t is not None else FRAME_MS / 1000
        self._last_t = t
        self.level = db
        if self.ambient is None:
            self.ambient = db if db > SILENCE_DB else c.ambient_start
        above = db - self.ambient

        # loud: a sudden level well above the ambient (judged before the ambient takes it in),
        # on the frame it starts
        loud = above >= c.loud_above and db >= c.loud_min_db
        rising, self._was_loud = loud and not self._was_loud, loud
        if rising:
            if self.last_loud is None or t - self.last_loud >= c.loud_cooldown_s:
                self.last_loud = t
                out.append(("derived", "loud_sound", {"db": round(db, 1), "above": round(above, 1)}))

        # ambient: fast down, slow up (time constants, so it doesn't depend on the frame size)
        tau = c.ambient_down_s if db < self.ambient else c.ambient_up_s
        self.ambient += (1 - math.exp(-max(dt, 0.0) / tau)) * (db - self.ambient)

        # voice: WebRTC's verdict, only when the frame also stands out from the background
        speech = voiced and above >= c.voice_above
        if speech:
            self.last_voice = t
        self._recent.append(speech)
        while len(self._recent) > max(c.voice_window, c.voice_end_frames):
            self._recent.popleft()
        recent = list(self._recent)
        if not self.voice and sum(recent[-c.voice_window:]) >= c.voice_start_frames:
            self.voice = True
            self.voice_since = t - c.voice_window * FRAME_MS / 1000
            out.append(("derived", "voice_start", {"db": round(db, 1)}))
        elif (self.voice and len(recent) >= c.voice_end_frames
              and sum(recent[-c.voice_end_frames:]) <= c.voice_end_max):
            self.voice = False
            lasted = (self.last_voice or t) - (self.voice_since or t)
            out.append(("derived", "voice_end", {"s": round(max(lasted, 0.0), 1)}))

        if t - self._last_stream >= 1 / c.stream_hz:
            self._last_stream = t
            out.append(("stream", "sound_level", {"db": round(db, 1), "ambient": round(self.ambient, 1),
                                                  "voice": self.voice}))
        return out


# ---- devices ----------------------------------------------------------------------------

def input_devices() -> list[dict]:
    """The PC's input devices: index, name, host API, channels, default rate, default flag."""
    import sounddevice as sd  # noqa: PLC0415  (PortAudio loads on first use)
    apis = sd.query_hostapis()
    default_in = sd.default.device[0]
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            out.append({"index": i, "name": d["name"], "api": apis[d["hostapi"]]["name"],
                        "channels": d["max_input_channels"], "rate": int(d["default_samplerate"]),
                        "default": i == default_in})
    return out


def pick_device(setting: str | None, devices: list[dict]) -> int | None:
    """MIC_DEVICE: an index, or part of a name (the first match). None = the system default."""
    if setting is None or not setting.strip():
        return None
    text = setting.strip()
    if text.isdigit():
        index = int(text)
        if any(d["index"] == index for d in devices):
            return index
        raise ValueError(f"MIC_DEVICE {index} is not an input device (type mics)")
    for d in devices:
        if text.lower() in d["name"].lower():
            return d["index"]
    raise ValueError(f"no input device matches MIC_DEVICE {text!r} (type mics)")


def describe_devices(devices: list[dict], current: int | None = None) -> str:
    if not devices:
        return "no input devices found"
    lines = ["input devices (MIC_DEVICE = index or part of the name; * = system default, > = in use):"]
    for d in devices:
        mark = (">" if d["index"] == current else " ") + ("*" if d["default"] else " ")
        lines.append(f" {mark} {d['index']:>3}  {d['name']}  [{d['api']}, {d['channels']} ch, {d['rate']} Hz]")
    return "\n".join(lines)


# ---- the runner -------------------------------------------------------------------------

class Hearing:
    """Reads the mic on PortAudio's thread and runs the engine on the event loop."""

    def __init__(self, bus: Bus, device: str | None = None,
                 log_event: Callable[..., None] | None = None) -> None:
        self.bus = bus
        self.setting = device  # MIC_DEVICE: None = default, "off" = no hearing
        self.log_event = log_event
        self.engine = HearingEngine()
        self.state = "off" if self.enabled is False else "starting"
        self.detail = ""
        self.device: int | None = None
        self.device_name = ""
        self.rate = 0
        self.frames = 0

    @property
    def enabled(self) -> bool:
        return (self.setting or "").strip().lower() != "off"

    async def run(self) -> None:
        if not self.enabled:
            self.state, self.detail = "off", "MIC_DEVICE=off"
            return
        try:
            import sounddevice as sd  # noqa: PLC0415
            import webrtcvad  # noqa: PLC0415
        except (ImportError, OSError) as err:
            self.state, self.detail = "offline", f"audio libraries missing: {err}"
            return
        vad = webrtcvad.Vad(2)  # 0..3: 2 is a middle setting
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[float, bytes]] = asyncio.Queue(maxsize=200)

        def callback(indata, frames, _time, status) -> None:  # PortAudio's thread
            item = (time.time(), bytes(indata))
            loop.call_soon_threadsafe(_offer, queue, item)

        while True:
            try:
                devices = input_devices()
                self.device = pick_device(self.setting, devices)
                info = sd.query_devices(self.device, "input")
                self.device_name = info["name"]
                stream = self._open(sd, callback)
            except (ValueError, OSError, sd.PortAudioError) as err:
                self.state, self.detail = "offline", str(err)[:160]
                await asyncio.sleep(5)
                continue
            self.state, self.detail = "listening", ""
            try:
                with stream:
                    await self._consume(queue, vad)
            except sd.PortAudioError as err:
                self.state, self.detail = "offline", str(err)[:160]
            await asyncio.sleep(2)

    def _open(self, sd, callback):
        last: Exception | None = None
        for rate in RATES:
            try:
                stream = sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", device=self.device,
                                           blocksize=rate * FRAME_MS // 1000, callback=callback)
                self.rate = rate
                return stream
            except sd.PortAudioError as err:
                last = err
        raise last or OSError("can't open the microphone")

    async def _consume(self, queue: asyncio.Queue, vad) -> None:
        while True:
            try:
                t, raw = await asyncio.wait_for(queue.get(), 3.0)
            except (TimeoutError, asyncio.TimeoutError):
                raise OSError("the microphone stopped sending audio") from None
            samples = np.frombuffer(raw, dtype=np.int16)
            try:
                voiced = vad.is_speech(raw, self.rate)
            except Exception:  # a short frame at the start or end
                voiced = False
            self.frames += 1
            self._publish(self.engine.process(t, level_db(samples), voiced))

    def _publish(self, events: list[tuple[str, str, dict]]) -> None:
        ts = int(time.time() * 1000)
        for kind, name, data in events:
            ev = BusEvent(kind, name, data, ts, SRC)
            self.bus.publish(ev)
            if kind == "derived" and self.log_event:
                self.log_event("derived", msg=ev.to_dict())

    # ---- status ---------------------------------------------------------------------

    def status(self) -> dict:
        e = self.engine
        return {"state": self.state, "detail": self.detail, "device": self.device_name, "rate": self.rate,
                "db": round(e.level, 1),
                "ambient": round(e.ambient, 1) if e.ambient is not None else None,
                "voice": e.voice}

    def status_line(self) -> str:
        s = self.status()
        if s["state"] != "listening":
            return f"hearing: {s['state']}" + (f" ({s['detail']})" if s["detail"] else "")
        amb = f"{s['ambient']:.0f}" if s["ambient"] is not None else "?"
        return (f"hearing: level {s['db']:.0f} dBFS, ambient {amb} dBFS, "
                f"voice {'yes' if s['voice'] else 'no'}; {s['device']} at {s['rate']} Hz")


def _offer(queue: asyncio.Queue, item: Any) -> None:
    if queue.full():
        queue.get_nowait()
    queue.put_nowait(item)
