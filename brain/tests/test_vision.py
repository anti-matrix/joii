"""Vision on synthetic frames: rotation and mirroring, motion, face tracking, the meter, the runner."""

import asyncio

import cv2
import numpy as np
import pytest

from joii.body.vision import (Face, FaceTracker, Meter, MotionDetector, Vision, YuNetDetector, decode,
                              onnx_providers, upright)
from joii.bus import Bus


def marked_frame(w=8, h=6):
    """A landscape frame (as the camera sensor sends it) with a mark in its top-left corner."""
    img = np.zeros((h, w, 3), np.uint8)
    img[0, 0] = (255, 255, 255)
    return img


def mark(img):
    ys, xs = np.nonzero(img[:, :, 0])
    return int(ys[0]), int(xs[0])


@pytest.mark.parametrize("rotation, mirror, shape, where", [
    (0, False, (6, 8), (0, 0)),
    (90, False, (8, 6), (0, 5)),  # clockwise: the top-left corner goes to the top-right
    (180, False, (6, 8), (5, 7)),
    (270, False, (8, 6), (7, 0)),  # counter-clockwise: to the bottom-left
    (0, True, (6, 8), (0, 7)),  # mirrored: left and right swap
    (270, True, (8, 6), (7, 5)),  # front camera upright: turned, then mirrored
    (90, True, (8, 6), (0, 0)),
])
def test_upright_rotates_clockwise_then_mirrors(rotation, mirror, shape, where):
    out = upright(marked_frame(), rotation, mirror)
    assert out.shape[:2] == shape and mark(out) == where


def test_upright_rejects_odd_angles():
    with pytest.raises(ValueError):
        upright(marked_frame(), 45, False)


def test_decode_halves_large_frames_only():
    big = cv2.imencode(".jpg", np.full((480, 640, 3), 128, np.uint8))[1].tobytes()
    small = cv2.imencode(".jpg", np.full((240, 320, 3), 128, np.uint8))[1].tobytes()
    assert decode(big).shape[:2] == (240, 320)
    assert decode(big, reduce=False).shape[:2] == (480, 640)
    assert decode(small).shape[:2] == (240, 320)
    assert decode(b"not a jpeg") is None


# ---- motion -----------------------------------------------------------------------------

def scene(square_at=None):
    img = np.full((240, 320, 3), 60, np.uint8)
    if square_at:
        x, y = square_at
        img[y:y + 40, x:x + 40] = 220
    return img


def test_still_scene_has_no_motion():
    md = MotionDetector()
    assert md.update(scene()).amount == 0  # first frame: nothing to compare
    m = md.update(scene())
    assert m.amount == 0 and m.box is None


def test_motion_amount_and_region():
    md = MotionDetector()
    md.update(scene((20, 20)))
    m = md.update(scene((240, 160)))  # the square jumped to the bottom right
    assert 0.02 < m.amount < 0.1
    assert m.box is not None and m.cx is not None
    # changes at both places: the box spans them, the centre sits between them
    x, y, w, h = m.box
    assert x < 0.1 and x + w > 0.8 and y < 0.1 and y + h > 0.8
    md.update(scene((240, 160)))
    m = md.update(scene((250, 160)))  # small move at the bottom right only
    assert m.cx > 0.7 and m.cy > 0.6


def test_sensor_noise_is_not_motion():
    rng = np.random.default_rng(1)
    md = MotionDetector()
    for _ in range(3):
        m = md.update(np.clip(scene().astype(int) + rng.integers(-6, 7, (240, 320, 3)), 0, 255).astype(np.uint8))
    assert m.amount < 0.002 and m.box is None


# ---- tracking -----------------------------------------------------------------------------

FACE = Face(0.4, 0.3, 0.2, 0.25, 0.9)


def names(events):
    return [n for _, n, _ in events]


def test_face_appeared_then_lost_after_grace():
    tr = FaceTracker()
    assert "face_appeared" in names(tr.update(0.0, [FACE]))
    assert tr.present and tr.largest == FACE
    assert "face_lost" not in names(tr.update(0.3, []))  # a missed detection
    assert "face_lost" not in names(tr.update(0.6, []))
    events = tr.update(0.75, [])
    assert "face_lost" in names(events) and not tr.present
    lost = next(d for _, n, d in events if n == "face_lost")
    assert lost["seen_s"] == 0.0


def test_flicker_inside_grace_is_one_face():
    tr = FaceTracker()
    seen = []
    t = 0.0
    for i in range(60):  # 3 s at 20 fps, the detector misses every third frame
        seen += names(tr.update(t, [] if i % 3 == 2 else [FACE]))
        t += 0.05
    assert seen.count("face_appeared") == 1 and "face_lost" not in seen


def test_faces_and_motion_streams_are_low_rate():
    tr = FaceTracker()
    from joii.body.vision import Motion
    events = []
    for i in range(40):  # 2 s at 20 fps
        events += tr.update(i * 0.05, [FACE], Motion(0.01, (0.1, 0.1, 0.2, 0.2), 0.2, 0.2))
    assert names(events).count("faces") == 4 and names(events).count("visual_motion") == 4
    data = next(d for _, n, d in events if n == "faces")
    assert data["count"] == 1 and data["faces"][0]["w"] == 0.2


def test_largest_face_wins():
    tr = FaceTracker()
    small = Face(0.1, 0.1, 0.05, 0.05, 0.95)
    tr.update(0.0, [small, FACE])
    assert tr.largest == FACE


# ---- meter, backends -----------------------------------------------------------------------

def test_meter_fps_and_cpu():
    now = [0.0]
    cpu = [0.0]
    meter = Meter(window_s=1.0, clock=lambda: now[0], cpu_clock=lambda: cpu[0])
    for _ in range(25):  # 20 fps, each frame costs 10 ms of CPU
        now[0] += 0.05
        cpu[0] += 0.01
        meter.frame(8.0)
    assert meter.fps == pytest.approx(20, rel=0.05)
    assert meter.work_ms == 8.0
    assert meter.cpu_percent == pytest.approx(20, rel=0.1)


def test_onnx_prefers_directml_then_cpu():
    assert onnx_providers(["DmlExecutionProvider", "CPUExecutionProvider"]) == \
        ["DmlExecutionProvider", "CPUExecutionProvider"]
    assert onnx_providers(["CPUExecutionProvider"]) == ["CPUExecutionProvider"]


def test_yunet_finds_nothing_in_an_empty_picture():
    det = YuNetDetector()
    assert det.detect(np.zeros((480, 360, 3), np.uint8)) == []


# ---- the runner, end to end with a fake camera ----------------------------------------------

class FakeCamera:
    def __init__(self, frames, transform=(90, False)):
        self.frames = frames
        self._transform = transform

    async def next_frame(self, after=0):
        if after >= len(self.frames):
            await asyncio.sleep(3600)
        return after + 1, self.frames[after]

    def transform(self):
        return self._transform


class FakeDetector:
    name = "fake"

    def __init__(self):
        self.shapes = []

    def detect(self, bgr):
        self.shapes.append(bgr.shape[:2])
        return [FACE]


def test_runner_turns_frames_and_publishes():
    async def scenario():
        bus = Bus()
        sub = bus.subscribe(kinds={"derived", "stream"})
        jpeg = cv2.imencode(".jpg", np.full((240, 320, 3), 90, np.uint8))[1].tobytes()
        det = FakeDetector()
        frames_seen = []
        logged = []
        vision = Vision(bus, FakeCamera([jpeg] * 5), fps=60, detector=det,
                        log_event=lambda d, **kw: logged.append(kw["msg"]["name"]),
                        on_frame=lambda faces, motion: frames_seen.append(len(faces)))
        task = asyncio.create_task(vision.run())
        await asyncio.sleep(0.5)
        task.cancel()
        events = []
        while sub.pending():
            events.append(sub.get_nowait().name)
        return det.shapes, frames_seen, events, logged, vision.status()

    shapes, frames_seen, events, logged, status = asyncio.run(scenario())
    assert shapes[0] == (320, 240)  # turned to portrait before detection
    assert frames_seen == [1] * 5
    assert "face_appeared" in events and "faces" in events and "visual_motion" in events
    assert logged == ["face_appeared"]  # only derived events reach the event log
    assert status["state"] == "running" and status["faces"] and status["size"] == [240, 320]
