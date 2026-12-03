"""Vision (senses): faces and motion from the phone camera.

The camera proxy (`body/camera.py`) is the only reader of DroidCam; vision takes
its newest frame, skipping frames when it falls behind, at most VISION_FPS times
a second. Each frame is:

1. decoded (at half size when the frame is 640 wide or more: enough for detection, and faster),
2. turned upright and, for the front camera, mirrored (`upright`), with the same
   rotation the preview uses (the phone's orientation, or CAMERA_ROTATE),
3. searched for faces (`FaceDetector`; YuNet through OpenCV's DNN module on the CPU),
4. compared with the previous frame for motion (`MotionDetector`, frame differencing).

All positions are fractions 0..1 of the upright picture (x right, y down), the
same frame the preview's overlay draws in.

The tracker (`FaceTracker`, pure, driven by timestamps) turns detections into
bus events:
- face_appeared   derived; the first face after none (data: count, largest face)
- face_lost       derived; no face for `grace_s` (so a missed detection or a blink doesn't flicker)
- faces           stream, 2 Hz while faces are visible: count and the boxes
- visual_motion   stream, 2 Hz: amount (fraction of the picture that changed) and where.
                  Not `motion`: that name is the accelerometer stream from SensorServer.

Model backends: a detector is anything with `name` and `detect(bgr) -> list[Face]`.
YuNet runs on OpenCV's DNN module (CPU). Heavier models later (milestone 4c) can run
on ONNX Runtime with DirectML (the AMD GPU; no CUDA), falling back to the CPU:
`onnx_providers` picks the providers; onnxruntime is not a dependency until a model
uses it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import cv2
import numpy as np

from ..bus import Bus, BusEvent

log = logging.getLogger(__name__)

SRC = "vision"
MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
YUNET_MODEL = MODELS_DIR / "face_detection_yunet_2023mar.onnx"

STREAM_HZ = 2.0  # faces and visual_motion streams
METER_WINDOW_S = 3.0  # fps and CPU are measured over this window


# ---- frames --------------------------------------------------------------------------

_ROTATE = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}


def upright(frame: np.ndarray, rotation: int, mirror: bool) -> np.ndarray:
    """Turn a frame `rotation` degrees clockwise, then mirror it left-right if asked.
    Same order as the preview's CSS (rotate, then scaleX(-1))."""
    if rotation in _ROTATE:
        frame = cv2.rotate(frame, _ROTATE[rotation])
    elif rotation != 0:
        raise ValueError(f"rotation must be 0, 90, 180 or 270, got {rotation}")
    if mirror:
        frame = cv2.flip(frame, 1)
    return frame


def decode(jpeg: bytes, reduce: bool = True) -> np.ndarray | None:
    """JPEG bytes to a BGR image; at half size when it's 640 wide or more and `reduce`."""
    buf = np.frombuffer(jpeg, np.uint8)
    if reduce:
        img = cv2.imdecode(buf, cv2.IMREAD_REDUCED_COLOR_2)
        if img is not None and img.shape[1] >= 320:
            return img
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


# ---- detection -----------------------------------------------------------------------

@dataclass(frozen=True)
class Face:
    """A face box in 0..1 of the upright picture, with the detector's confidence."""
    x: float
    y: float
    w: float
    h: float
    score: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def area(self) -> float:
        return self.w * self.h

    def to_dict(self) -> dict:
        return {"x": round(self.x, 3), "y": round(self.y, 3), "w": round(self.w, 3), "h": round(self.h, 3),
                "score": round(self.score, 2)}


class FaceDetector(Protocol):
    name: str

    def detect(self, bgr: np.ndarray) -> list[Face]: ...


class YuNetDetector:
    """OpenCV's YuNet (opencv_zoo, MIT licence, 230 KB). Runs on the CPU through cv2.dnn;
    the picture is scaled so its longer side is `size` pixels (320: about 13 ms per frame on one
    core here; faces a few metres away still show). Never scaled up: that only costs time."""

    name = "yunet (opencv dnn, cpu)"

    def __init__(self, model: Path = YUNET_MODEL, score: float = 0.7, size: int = 320) -> None:
        if not Path(model).is_file():
            raise FileNotFoundError(f"face model not found: {model}")
        self.size = size
        self._size = (size, size * 3 // 4)
        try:  # OpenCV 5 warns that DNN targets aren't supported by its new engine: harmless on the CPU
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        except AttributeError:
            pass
        self._net = cv2.FaceDetectorYN.create(str(model), "", self._size, score, 0.3, 50)

    def detect(self, bgr: np.ndarray) -> list[Face]:
        h, w = bgr.shape[:2]
        scale = min(1.0, self.size / max(w, h))
        small = cv2.resize(bgr, (max(1, round(w * scale)), max(1, round(h * scale))),
                           interpolation=cv2.INTER_AREA) if scale < 1 else bgr
        sh, sw = small.shape[:2]
        if (sw, sh) != self._size:
            self._size = (sw, sh)
            self._net.setInputSize(self._size)
        _, rows = self._net.detect(small)
        faces = []
        for r in rows if rows is not None else []:
            x, y, fw, fh = (float(v) for v in r[:4])
            x0, y0 = max(0.0, x), max(0.0, y)
            x1, y1 = min(float(sw), x + fw), min(float(sh), y + fh)
            if x1 > x0 and y1 > y0:
                faces.append(Face(x0 / sw, y0 / sh, (x1 - x0) / sw, (y1 - y0) / sh, float(r[-1])))
        return faces


def onnx_providers(available: list[str]) -> list[str]:
    """ONNX Runtime execution providers in order of preference: DirectML (any DirectX 12 GPU,
    such as the AMD RX 550) when present, then the CPU. For milestone 4c's heavier models."""
    preferred = [p for p in ("DmlExecutionProvider",) if p in available]
    return preferred + ["CPUExecutionProvider"]


def onnx_session(model: Path):
    """An onnxruntime session on the best provider. onnxruntime (onnxruntime-directml for the
    GPU) is not a dependency yet: install it when the first model needs it."""
    import onnxruntime as ort  # noqa: PLC0415  (optional until milestone 4c)
    return ort.InferenceSession(str(model), providers=onnx_providers(ort.get_available_providers()))


# ---- motion --------------------------------------------------------------------------

@dataclass(frozen=True)
class Motion:
    amount: float  # fraction of the picture that changed, 0..1
    box: tuple[float, float, float, float] | None  # x, y, w, h of the changed area (0..1), if any
    cx: float | None = None  # centre of the change (weighted), 0..1
    cy: float | None = None

    def to_dict(self) -> dict:
        return {"amount": round(self.amount, 4),
                "box": [round(v, 3) for v in self.box] if self.box else None,
                "x": round(self.cx, 3) if self.cx is not None else None,
                "y": round(self.cy, 3) if self.cy is not None else None}


class MotionDetector:
    """Frame differencing on a small blurred grey copy: pixels that changed by more than
    `threshold` grey levels since the previous frame."""

    def __init__(self, width: int = 160, threshold: int = 25, min_amount: float = 0.002) -> None:
        self.width = width
        self.threshold = threshold
        self.min_amount = min_amount  # below this, no region is reported (sensor noise)
        self._prev: np.ndarray | None = None

    def reset(self) -> None:
        self._prev = None

    def update(self, bgr: np.ndarray) -> Motion:
        h, w = bgr.shape[:2]
        small = cv2.resize(bgr, (self.width, max(1, round(h * self.width / w))), interpolation=cv2.INTER_AREA)
        grey = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        prev, self._prev = self._prev, grey
        if prev is None or prev.shape != grey.shape:
            return Motion(0.0, None)
        _, mask = cv2.threshold(cv2.absdiff(grey, prev), self.threshold, 255, cv2.THRESH_BINARY)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))  # drop speckles
        changed = int(cv2.countNonZero(mask))
        gh, gw = mask.shape
        amount = changed / (gw * gh)
        if amount < self.min_amount:
            return Motion(amount, None)
        bx, by, bw, bh = cv2.boundingRect(mask)
        m = cv2.moments(mask, binaryImage=True)
        return Motion(amount, (bx / gw, by / gh, bw / gw, bh / gh), m["m10"] / m["m00"] / gw, m["m01"] / m["m00"] / gh)


# ---- tracking (pure) -------------------------------------------------------------------

@dataclass
class TrackerConfig:
    grace_s: float = 0.7  # no face this long = face_lost
    stream_hz: float = STREAM_HZ


@dataclass
class FaceTracker:
    """Detections in, events out; driven only by the timestamps it is given (seconds)."""
    config: TrackerConfig = field(default_factory=TrackerConfig)
    present: bool = False
    last_seen: float | None = None
    since: float | None = None  # when the current face appeared
    faces: list[Face] = field(default_factory=list)
    _last_stream: float = float("-inf")
    _last_motion_stream: float = float("-inf")

    @property
    def largest(self) -> Face | None:
        return max(self.faces, key=lambda f: f.area) if self.faces else None

    def update(self, t: float, faces: list[Face], motion: Motion | None = None) -> list[tuple[str, str, dict]]:
        """Returns (kind, name, data) events for the bus."""
        out: list[tuple[str, str, dict]] = []
        if faces:
            self.faces = faces
            self.last_seen = t
            if not self.present:
                self.present = True
                self.since = t
                out.append(("derived", "face_appeared", {"count": len(faces), "face": self.largest.to_dict()}))
        elif self.present and self.last_seen is not None and t - self.last_seen >= self.config.grace_s:
            self.present = False
            seen = round(self.last_seen - (self.since or self.last_seen), 1)
            self.faces = []
            out.append(("derived", "face_lost", {"seen_s": seen}))
        interval = 1 / self.config.stream_hz
        if self.present and t - self._last_stream >= interval:
            self._last_stream = t
            out.append(("stream", "faces", {"count": len(self.faces),
                                            "faces": [f.to_dict() for f in self.faces[:5]]}))
        if motion is not None and t - self._last_motion_stream >= interval:
            self._last_motion_stream = t
            out.append(("stream", "visual_motion", motion.to_dict()))
        return out


# ---- meter -------------------------------------------------------------------------------

class Meter:
    """Frames per second, work per frame and the process's CPU use, over a sliding window."""

    def __init__(self, window_s: float = METER_WINDOW_S, clock: Callable[[], float] = time.monotonic,
                 cpu_clock: Callable[[], float] = time.process_time) -> None:
        self.window_s = window_s
        self.clock = clock
        self.cpu_clock = cpu_clock
        self.frames: deque[tuple[float, float]] = deque()  # (t, ms of vision work)
        self._cpu_mark = (clock(), cpu_clock())
        self.cpu_percent: float | None = None  # whole process, % of one core

    def frame(self, work_ms: float) -> None:
        now = self.clock()
        self.frames.append((now, work_ms))
        self._trim(now)
        t0, c0 = self._cpu_mark
        if now - t0 >= self.window_s:
            self.cpu_percent = 100 * (self.cpu_clock() - c0) / (now - t0)
            self._cpu_mark = (now, self.cpu_clock())

    def _trim(self, now: float) -> None:
        while self.frames and now - self.frames[0][0] > self.window_s:
            self.frames.popleft()

    @property
    def fps(self) -> float:
        self._trim(self.clock())
        if len(self.frames) < 2:
            return 0.0
        span = self.frames[-1][0] - self.frames[0][0]
        return (len(self.frames) - 1) / span if span > 0 else 0.0

    @property
    def work_ms(self) -> float:
        return sum(ms for _, ms in self.frames) / len(self.frames) if self.frames else 0.0


# ---- the runner -------------------------------------------------------------------------

class Vision:
    """Reads frames from the camera proxy and publishes faces and motion on the bus."""

    def __init__(self, bus: Bus, camera: Any, fps: float = 20.0, detector: FaceDetector | None = None,
                 log_event: Callable[..., None] | None = None,
                 on_frame: Callable[[list[Face], Motion], None] | None = None) -> None:
        self.bus = bus
        self.on_frame = on_frame  # every processed frame (attention: eyes follow, glance)
        self.camera = camera  # body.camera.CameraProxy: next_frame(), transform()
        self.target_fps = fps
        self.log_event = log_event
        self.detector = detector
        self.detector_error: str | None = None
        if detector is None:
            try:
                self.detector = YuNetDetector()
            except (FileNotFoundError, cv2.error) as err:
                self.detector_error = str(err)
        self.motion = MotionDetector()
        self.tracker = FaceTracker()
        self.meter = Meter()
        self.state = "starting"
        self.last_motion: Motion | None = None
        self.last_jpeg: bytes | None = None
        self.last_transform: tuple[int, bool] = (0, False)
        self.frame_size: tuple[int, int] | None = None  # upright (w, h) as decoded
        self._last_frame_at: float | None = None

    async def run(self) -> None:
        cv2.setNumThreads(1)  # one core is plenty at 320 px; keeps the cost predictable
        frame_no = 0
        interval = 1 / self.target_fps
        next_at = time.monotonic()
        while True:
            try:
                frame_no, jpeg = await asyncio.wait_for(self.camera.next_frame(frame_no), 5.0)
            except (TimeoutError, asyncio.TimeoutError):
                self.state = "waiting for the camera"
                self.motion.reset()
                self._publish(self.tracker.update(time.time(), []))  # face_lost if one was there
                continue
            transform = self.camera.transform()
            started = time.perf_counter()
            try:
                faces, motion, size = await asyncio.to_thread(self._process, jpeg, transform)
            except Exception as err:  # a bad frame mustn't stop vision
                log.warning("vision: frame failed: %s", err)
                continue
            self.meter.frame((time.perf_counter() - started) * 1000)
            self.state = "running"
            self.last_jpeg, self.last_transform, self.frame_size = jpeg, transform, size
            self.last_motion = motion
            self._publish(self.tracker.update(time.time(), faces, motion))
            if self.on_frame:
                self.on_frame(faces, motion)
            next_at = max(next_at + interval, time.monotonic())
            await asyncio.sleep(max(0.0, next_at - time.monotonic()))

    def _process(self, jpeg: bytes, transform: tuple[int, bool]):
        img = decode(jpeg)
        if img is None:
            raise ValueError("not a JPEG")
        img = upright(img, *transform)
        faces = self.detector.detect(img) if self.detector else []
        motion = self.motion.update(img)
        return faces, motion, (img.shape[1], img.shape[0])

    def _publish(self, events: list[tuple[str, str, dict]]) -> None:
        ts = int(time.time() * 1000)
        for kind, name, data in events:
            ev = BusEvent(kind, name, data, ts, SRC)
            self.bus.publish(ev)
            if kind == "derived" and self.log_event:
                self.log_event("derived", msg=ev.to_dict())

    # ---- status ---------------------------------------------------------------------

    def status(self) -> dict:
        m = self.last_motion
        return {
            "state": self.state,
            "detector": self.detector.name if self.detector else None,
            "detector_error": self.detector_error,
            "fps": round(self.meter.fps, 1),
            "target_fps": self.target_fps,
            "work_ms": round(self.meter.work_ms, 1),
            "cpu_percent": round(self.meter.cpu_percent, 1) if self.meter.cpu_percent is not None else None,
            "size": list(self.frame_size) if self.frame_size else None,
            "faces": [f.to_dict() for f in self.tracker.faces] if self.tracker.present else [],
            "motion": m.to_dict() if m else None,
        }

    def status_line(self) -> str:
        s = self.status()
        if s["detector_error"]:
            return f"vision: no face detector ({s['detector_error']})"
        if s["state"] != "running":
            return f"vision: {s['state']}"
        cpu = f"{s['cpu_percent']:.0f}% of one core (whole brain process)" if s["cpu_percent"] is not None \
            else "measuring"
        size = f"{s['size'][0]}x{s['size'][1]}" if s["size"] else "?"
        faces = len(s["faces"])
        motion = f"{s['motion']['amount'] * 100:.1f}%" if s["motion"] else "-"
        return (f"vision: {s['fps']:.1f} fps (target {s['target_fps']:g}), {s['work_ms']:.1f} ms/frame "
                f"at {size}, CPU {cpu}; faces {faces}, motion {motion}; {s['detector']}")

    def snapshot(self, folder: Path) -> Path | None:
        """Save the newest frame, upright and full size, as JPEG (for debugging)."""
        if self.last_jpeg is None:
            return None
        img = decode(self.last_jpeg, reduce=False)
        if img is None:
            return None
        img = upright(img, *self.last_transform)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / time.strftime("snapshot-%Y%m%d-%H%M%S.jpg")
        cv2.imwrite(str(path), img)
        return path
