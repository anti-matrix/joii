"""Raw hearing on synthetic audio: level, adapting ambient, loud_sound and the voice events."""

import math

import numpy as np
import pytest

from joii.body.audio import (FRAME_MS, HearingConfig, HearingEngine, describe_devices, level_db, pick_device)

RATE = 16000
N = RATE * FRAME_MS // 1000
DT = FRAME_MS / 1000


def tone(db, freq=440.0):
    """One 30 ms frame of a sine at about `db` dBFS (RMS)."""
    amp = 32768 * 10 ** (db / 20) * math.sqrt(2)
    t = np.arange(N) / RATE
    return np.clip(amp * np.sin(2 * np.pi * freq * t), -32768, 32767).astype(np.int16)


class Sim:
    def __init__(self, config=None):
        self.engine = HearingEngine(config or HearingConfig())
        self.t = 100.0
        self.events = []

    def play(self, seconds, db, voiced=False):
        for _ in range(round(seconds / DT)):
            for kind, name, data in self.engine.process(self.t, db, voiced):
                self.events.append((round(self.t - 100, 2), kind, name, data))
            self.t += DT
        return self

    def names(self, kind="derived"):
        return [n for _, k, n, _ in self.events if k == kind]


def test_level_db():
    assert level_db(tone(-20)) == pytest.approx(-20, abs=0.3)
    assert level_db(tone(-50)) == pytest.approx(-50, abs=0.3)
    assert level_db(np.zeros(N, np.int16)) == -90
    assert level_db(np.zeros(0, np.int16)) == -90


def test_ambient_adapts_fast_down_slow_up():
    sim = Sim().play(5, -50)
    assert sim.engine.ambient == pytest.approx(-50, abs=1)
    sim.play(3, -30)  # a fan switched on: slowly accepted (30 s time constant)
    assert -49 < sim.engine.ambient < -45
    sim.play(90, -30)
    assert sim.engine.ambient == pytest.approx(-30, abs=2)
    sim.play(5, -50)  # and off again: back down quickly
    assert sim.engine.ambient == pytest.approx(-50, abs=2)


def test_loud_sound_is_a_spike_above_ambient():
    sim = Sim().play(5, -55).play(0.06, -20).play(3, -55)
    loud = [e for e in sim.events if e[2] == "loud_sound"]
    assert len(loud) == 1 and loud[0][3]["above"] >= 20


def test_quiet_room_spike_below_absolute_floor_is_not_loud():
    sim = Sim().play(5, -80).play(0.06, -40)  # 40 dB above a silent room, but still quiet
    assert "loud_sound" not in sim.names()


def test_steady_noise_becomes_ambient_not_loud():
    sim = Sim().play(5, -55).play(0.03, -20)
    assert sim.names().count("loud_sound") == 1
    sim.play(120, -20)  # it stays: after the first spike it's just the new normal
    sim.play(1, -20)
    assert sim.names().count("loud_sound") == 1
    assert sim.engine.ambient == pytest.approx(-20, abs=1)


def test_loud_sound_cooldown():
    sim = Sim().play(5, -55)
    for _ in range(4):  # 4 claps 0.5 s apart
        sim.play(0.03, -15).play(0.47, -55)
    assert sim.names().count("loud_sound") == 1  # 2 s cooldown


def test_talking_is_not_a_loud_sound():
    sim = Sim().play(5, -55).play(3, -30, voiced=True)
    assert "loud_sound" not in sim.names() and "voice_start" in sim.names()


def test_voice_start_and_end():
    sim = Sim().play(5, -55).play(2.0, -35, voiced=True).play(2, -55)
    assert sim.names() == ["voice_start", "voice_end"]
    start = next(t for t, _, n, _ in sim.events if n == "voice_start")
    end, data = next((t, d) for t, _, n, d in sim.events if n == "voice_end")
    assert 5.15 <= start <= 5.35  # about 6 voiced frames in
    assert 7.7 <= end <= 8.0  # about 800 ms after the voice stopped
    assert data["s"] == pytest.approx(2.0, abs=0.3)


def test_short_pauses_dont_end_the_voice():
    sim = Sim().play(5, -55)
    for _ in range(4):  # words with 300 ms pauses
        sim.play(0.6, -35, voiced=True).play(0.3, -55)
    sim.play(2, -55)
    assert sim.names() == ["voice_start", "voice_end"]


def test_vad_on_background_noise_is_not_voice():
    # WebRTC's VAD can call a steady noise voiced; it must also stand out from the ambient.
    sim = Sim().play(5, -40, voiced=True)
    assert "voice_start" not in sim.names()


def test_a_click_is_not_voice():
    sim = Sim().play(5, -55).play(0.09, -30, voiced=True).play(2, -55)
    assert "voice_start" not in sim.names()


def test_sound_level_stream_rate():
    sim = Sim().play(2, -50)
    levels = [d for _, k, n, d in sim.events if n == "sound_level"]
    assert 9 <= len(levels) <= 11  # 5 Hz
    assert set(levels[-1]) == {"db", "ambient", "voice"}


def test_webrtc_vad_hears_no_voice_in_silence():
    webrtcvad = pytest.importorskip("webrtcvad")
    vad = webrtcvad.Vad(2)
    assert not vad.is_speech(np.zeros(N, np.int16).tobytes(), RATE)


DEVICES = [
    {"index": 1, "name": "Microfone (High Definition Audi", "api": "MME", "channels": 2, "rate": 44100,
     "default": True},
    {"index": 2, "name": "CABLE Output (VB-Audio Virtual", "api": "MME", "channels": 16, "rate": 44100,
     "default": False},
]


def test_pick_device():
    assert pick_device(None, DEVICES) is None
    assert pick_device("2", DEVICES) == 2
    assert pick_device("cable", DEVICES) == 2
    with pytest.raises(ValueError, match="not an input device"):
        pick_device("7", DEVICES)
    with pytest.raises(ValueError, match="no input device"):
        pick_device("webcam", DEVICES)


def test_describe_devices_marks_default_and_current():
    lines = describe_devices(DEVICES, current=2).splitlines()
    assert lines[1].split()[:2] == ["*", "1"] and lines[2].split()[:2] == [">", "2"]
