"""Attention reflexes: eyes follow, glance, greeting, startle, attentive, sleepy."""

import asyncio

import pytest

from joii.attention import AttentionConfig, AttentionEngine, AttentionRunner, look_from
from joii.body.vision import Face, Motion
from joii.bus import Bus, BusEvent


def face_at(cx, cy, size=0.2):
    return Face(cx - size / 2, cy - size / 2, size, size, 0.9)


def looks(outs):
    return [(d["x"], d["y"]) for k, n, d in outs if n == "look"]


def faces(outs):
    return [d["blend"] for k, n, d in outs if n == "face"]


def test_look_from_picture_coordinates():
    assert look_from(0.5, 0.5) == (0, 0)
    assert look_from(1.0, 0.0) == (1, -1)  # right edge, top
    assert look_from(0.25, 0.75) == (-0.5, 0.5)
    assert look_from(1.0, 0.5, gain=2) == (1, 0)  # clamped


def follow(engine, t0, seconds, cx, cy, fps=20, jitter=0.0):
    outs = []
    for i in range(int(seconds * fps)):
        j = jitter if i % 2 else -jitter
        outs += engine.frame(t0 + i / fps, [face_at(cx + j, cy)])
    return outs


def test_eyes_follow_the_face_smoothly():
    eng = AttentionEngine()
    eng.event(0.0, "face_appeared")
    outs = follow(eng, 0.0, 1.0, 0.8, 0.5)
    sent = looks(outs)
    assert sent[0] == pytest.approx((0.6, 0.0), abs=0.01)  # the first frame jumps to the face
    outs = follow(eng, 1.0, 2.0, 0.2, 0.5)  # the person walks to the other side
    xs = [x for x, _ in looks(outs)]
    assert xs == sorted(xs, reverse=True)  # glides, never back and forth
    assert xs[0] > 0.3 and xs[-1] == pytest.approx(-0.6, abs=0.05)
    assert len(xs) <= 20  # at most 10 a second, and only when it moved


def test_detection_jitter_does_not_move_the_eyes():
    eng = AttentionEngine()
    eng.event(0.0, "face_appeared")
    follow(eng, 0.0, 1.0, 0.5, 0.5)
    outs = follow(eng, 1.0, 3.0, 0.5, 0.5, jitter=0.02)  # the box shakes by 2% each frame
    assert looks(outs) == []


def test_larger_face_is_followed():
    eng = AttentionEngine()
    eng.event(0.0, "face_appeared")
    outs = eng.frame(0.0, [face_at(0.1, 0.5, 0.05), face_at(0.9, 0.5, 0.3)])
    assert looks(outs)[0][0] > 0.7


def test_face_lost_recenters_after_a_moment():
    eng = AttentionEngine()
    eng.event(0.0, "face_appeared")
    follow(eng, 0.0, 1.0, 0.9, 0.2)
    outs = eng.event(1.0, "face_lost") + eng.tick(1.5)
    assert looks(outs) == []
    assert looks(eng.tick(2.05)) == [(0.0, 0.0)]


def test_face_back_before_recentering_cancels_it():
    eng = AttentionEngine()
    eng.event(0.0, "face_appeared")
    eng.event(1.0, "face_lost")
    eng.event(1.5, "face_appeared")
    assert looks(eng.tick(3.0)) == []


def test_glance_toward_motion_then_back():
    eng = AttentionEngine()
    outs = eng.frame(10.0, [], Motion(0.05, (0.7, 0.4, 0.2, 0.2), 0.8, 0.5))
    assert looks(outs) == [(0.6, 0.0)]
    assert looks(eng.frame(10.5, [], Motion(0.05, None, 0.1, 0.5))) == []  # holding the glance
    assert looks(eng.tick(11.3)) == [(0.0, 0.0)]
    assert looks(eng.frame(12.0, [], Motion(0.05, None, 0.1, 0.5))) == []  # cooldown
    assert looks(eng.frame(13.1, [], Motion(0.05, None, 0.1, 0.5))) == [(-0.8, 0.0)]


def test_no_glance_when_the_whole_picture_moves_or_barely_changes():
    eng = AttentionEngine()
    assert looks(eng.frame(10.0, [], Motion(0.8, (0, 0, 1, 1), 0.5, 0.5))) == []  # the phone moved
    assert looks(eng.frame(10.1, [], Motion(0.004, (0.5, 0.5, 0.01, 0.01), 0.5, 0.5))) == []


def test_no_glance_while_following_a_face():
    eng = AttentionEngine()
    eng.event(0.0, "face_appeared")
    eng.frame(0.0, [face_at(0.5, 0.5)])
    assert looks(eng.frame(5.0, [face_at(0.5, 0.5)], Motion(0.05, None, 0.9, 0.5))) == []


def test_greeting_after_a_while_alone_with_cooldown():
    eng = AttentionEngine()
    outs = eng.event(0.0, "face_appeared")  # nobody seen since the start
    assert faces(outs) == [{"happy": 0.6, "curious": 0.4}]
    assert faces(eng.tick(2.1)) == [{"neutral": 1.0}]
    eng.event(5.0, "face_lost")
    assert faces(eng.event(10.0, "face_appeared")) == []  # only gone 5 s
    eng.event(20.0, "face_lost")
    assert faces(eng.event(60.0, "face_appeared")) == []  # gone 40 s, but greeted 60 s ago (cooldown 120)
    eng.event(70.0, "face_lost")
    assert faces(eng.event(130.0, "face_appeared")) == [{"happy": 0.6, "curious": 0.4}]


def test_startle_on_loud_sound():
    eng = AttentionEngine()
    outs = eng.event(1.0, "loud_sound", {"db": -10})
    assert faces(outs) == [{"surprised": 1.0}]
    assert faces(eng.event(2.0, "loud_sound")) == []  # cooldown
    assert faces(eng.tick(2.6)) == [{"neutral": 1.0}]


def test_attentive_when_spoken_to_with_a_face_visible():
    eng = AttentionEngine()
    assert faces(eng.event(0.0, "voice_start")) == []  # nobody visible: nothing
    eng.event(1.0, "face_appeared")
    eng.tick(3.5)  # greeting over
    assert faces(eng.event(10.0, "voice_start")) == [{"curious": 0.6}]
    eng.event(13.0, "voice_end")
    assert faces(eng.tick(14.0)) == []
    assert faces(eng.tick(14.6)) == [{"neutral": 1.0}]


def test_sleepy_needs_darkness_and_silence():
    eng = AttentionEngine(AttentionConfig(silence_for_sleepy=60))
    eng.tick(0.0)
    eng.event(10.0, "dark")
    eng.event(40.0, "voice_start")
    eng.event(42.0, "voice_end")
    assert eng.tick(70.0) == []  # dark for 60 s, but someone spoke 28 s ago
    outs = eng.tick(102.5)
    assert [n for k, n, _ in outs if k == "derived"] == ["sleepy"]
    assert faces(outs) == [{"sleepy": 1.0}]
    assert eng.tick(200.0) == []  # once


def test_voice_wakes_a_sleepy_joii():
    eng = AttentionEngine()
    eng.tick(0.0)
    eng.event(0.0, "dark")
    eng.tick(61.0)
    outs = eng.event(70.0, "voice_start")
    assert ("command", "wake", {}) in outs and faces(outs) == [{"neutral": 1.0}]


def test_light_cancels_sleepiness():
    eng = AttentionEngine()
    eng.tick(0.0)
    eng.event(0.0, "dark")
    eng.event(30.0, "bright")
    assert eng.tick(100.0) == []


def test_runner_sends_looks_and_publishes_sleepy():
    async def scenario():
        bus = Bus()
        sent = []
        logged = []
        now = [1000.0]

        async def send(name, data, cap):
            sent.append((name, cap))
            return []

        runner = AttentionRunner(bus, AttentionEngine(AttentionConfig(silence_for_sleepy=0.5)), send,
                                 log=lambda d, **kw: logged.append(kw["msg"]["name"]), clock=lambda: now[0])
        task = asyncio.create_task(runner.run())
        await asyncio.sleep(0)
        bus.publish(BusEvent("derived", "face_appeared", {}, int(now[0] * 1000), "vision"))
        await asyncio.sleep(0.01)
        runner.on_frame([face_at(0.7, 0.5)], None)
        bus.publish(BusEvent("derived", "dark", {}, int(now[0] * 1000), "reflex"))
        await asyncio.sleep(0.01)
        now[0] += 1
        await asyncio.sleep(0.4)  # the ticker
        runner.reactions_on = False
        runner.on_frame([face_at(0.1, 0.5)], None)
        await asyncio.sleep(0.01)
        task.cancel()
        return sent, logged

    sent, logged = asyncio.run(scenario())
    assert ("look", "face") in sent and ("face", "face") in sent
    assert sent.count(("look", "face")) == 1  # nothing sent once reactions are off
    assert logged == ["sleepy"]
