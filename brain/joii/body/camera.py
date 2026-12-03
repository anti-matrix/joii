"""Camera proxy: read DroidCam's MJPEG stream once and share it with vision and any number of viewers.

DroidCam's free version allows one viewer at a time, so nothing but this proxy
ever connects to the phone's camera. While the brain runs, the upstream stays
on (`keep_on`: vision needs it); the dev panel's preview and vision both use the
same frames.

DroidCam's stream (verified on the M15): GET http://<phone>:4747/video returns
`multipart/x-mixed-replace;boundary=--dcmjpeg`; each part has its own headers
with `Content-Length`, then the JPEG bytes. Parts are read by length; if a part
has no length, the JPEG end marker is used instead.

States: off (not started), connecting, streaming, offline (with a reason; it keeps
retrying and recovers by itself).

Rotation and mirroring: DroidCam sends frames in the camera sensor's native
orientation (landscape), never mirrored. `rotation` is how far to turn a frame
clockwise so it shows the world upright, from the phone's orientation (the
reflexes' gravity-based state) or a fixed CAMERA_ROTATE setting. The rotation
depends on which camera DroidCam uses (CAMERA_FACING): the front camera's sensor
is mounted the other way round (Android's usual sensor orientation is 270 for the
front camera, 90 for the back one). Frames from the front camera are also
mirrored after turning, so they look like a mirror: someone moving to their right
moves right in the picture (and joii's eyes follow them the same way). The preview
turns and mirrors in the browser (CSS); vision does the same to the actual frames
(OpenCV) before detecting, so the detection boxes line up with the preview.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator, Callable

DROIDCAM_PORT = 4747
VIDEO_PATH = "/video"
RETRY_S = 2.0
IDLE_STOP_S = 5.0  # keep the upstream this long after the last viewer leaves
READ_TIMEOUT_S = 5.0
MAX_FRAME = 8 * 1024 * 1024

# Clockwise rotation for each phone orientation. The sensor orientation (Android's
# CameraInfo.orientation) is usually 90 for the back camera and 270 for the front one; with the
# phone turned d degrees counter-clockwise from upright (landscape_left = 90), the back camera
# needs (90 - d) and the front camera (270 + d). face_up, face_down and tilted keep the last
# rotation: the gravity vector doesn't say.
ORIENTATION_ROTATION = {
    "back": {"upright": 90, "landscape_left": 0, "upside_down": 270, "landscape_right": 180},
    "front": {"upright": 270, "landscape_left": 0, "upside_down": 90, "landscape_right": 180},
}
ROTATIONS = (0, 90, 180, 270)
FACINGS = ("front", "back")


def parse_facing(value: str | None) -> str:
    """A CAMERA_FACING setting: front or back."""
    text = str(value or "front").strip().lower()
    if text not in FACINGS:
        raise ValueError(f"CAMERA_FACING must be front or back, got {value!r}")
    return text


def parse_rotate(value: str | int | None) -> int | None:
    """A CAMERA_ROTATE setting: 0/90/180/270, or auto (None)."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in ("", "auto"):
        return None
    try:
        degrees = int(text)
    except ValueError:
        degrees = -1
    if degrees not in ROTATIONS:
        raise ValueError(f"CAMERA_ROTATE must be 0, 90, 180, 270 or auto, got {value!r}")
    return degrees


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a JPEG's start-of-frame marker, or None."""
    if not data.startswith(b"\xff\xd8"):
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height = int.from_bytes(data[i + 5:i + 7], "big")
            width = int.from_bytes(data[i + 7:i + 9], "big")
            return width, height
        i += 2 + length
    return None


class CameraOffline(Exception):
    pass


async def read_mjpeg(reader: asyncio.StreamReader) -> AsyncIterator[bytes]:
    """Yield JPEG frames from a multipart MJPEG body (after the HTTP response headers)."""
    while True:
        # Skip to the next part's headers (the boundary line, blank lines).
        headers: dict[str, str] = {}
        while True:
            line = await asyncio.wait_for(reader.readline(), READ_TIMEOUT_S)
            if not line:
                raise CameraOffline("the camera closed the stream")
            text = line.decode("latin1").strip()
            if not text:
                if headers:
                    break
                continue
            if text.startswith("--"):
                continue
            key, sep, value = text.partition(":")
            if sep:
                headers[key.strip().lower()] = value.strip()
        length = headers.get("content-length")
        if length and length.isdigit() and 0 < int(length) <= MAX_FRAME:
            frame = await asyncio.wait_for(reader.readexactly(int(length)), READ_TIMEOUT_S)
        else:
            frame = await asyncio.wait_for(reader.readuntil(b"\xff\xd9"), READ_TIMEOUT_S)
        if frame.startswith(b"\xff\xd8"):
            yield frame


class CameraProxy:
    def __init__(self, host: str | None = None, port: int = DROIDCAM_PORT,
                 idle_stop_s: float = IDLE_STOP_S, retry_s: float = RETRY_S,
                 clock: Callable[[], float] = time.monotonic, rotate: int | None = None,
                 facing: str = "front", keep_on: bool = False) -> None:
        self.host = host
        self.rotate_setting = rotate  # fixed rotation, or None for auto (from the orientation)
        self.facing = parse_facing(facing)
        self.keep_on = keep_on  # read the camera even with no viewers (vision); start() begins
        self._started = False
        self.orientation: str | None = None
        # until the orientation is known: the phone is usually upright
        self._auto_rotation = ORIENTATION_ROTATION[self.facing]["upright"]
        self.port = port
        self.idle_stop_s = idle_stop_s
        self.retry_s = retry_s
        self.clock = clock
        self.state = "off"
        self.detail = "no viewers"
        self.frame: bytes | None = None
        self.frame_no = 0
        self.size: tuple[int, int] | None = None
        self._frame_times: deque[float] = deque()
        self._frame_event = asyncio.Event()  # replaced after every frame
        self._viewers = 0
        self._task: asyncio.Task | None = None
        self._last_viewer_left = 0.0

    def set_host(self, host: str | None) -> None:
        if host != self.host:
            self.host = host
            if self._task:  # reconnect to the new address
                self._task.cancel()
                self._task = None
            if self._viewers or self._wanted():
                self._ensure_upstream()

    def start(self) -> None:
        """Always-on mode: read the camera from now on, viewers or not (needs keep_on)."""
        self._started = True
        if self.host:
            self._ensure_upstream()

    def _wanted(self) -> bool:
        return self.keep_on and self._started

    # ---- rotation and mirroring ---------------------------------------------------

    def set_orientation(self, state: str | None) -> None:
        self.orientation = state
        table = ORIENTATION_ROTATION[self.facing]
        if state in table:
            self._auto_rotation = table[state]

    @property
    def rotation(self) -> int:
        return self.rotate_setting if self.rotate_setting is not None else self._auto_rotation

    @property
    def mirror(self) -> bool:
        return self.facing == "front"

    def transform(self) -> tuple[int, bool]:
        """(clockwise rotation, mirror) that makes the current frames upright (and mirror-like)."""
        return self.rotation, self.mirror

    def rotation_text(self) -> str:
        mirror = ", mirrored" if self.mirror else ""
        if self.rotate_setting is not None:
            return f"{self.facing} camera, rotate {self.rotate_setting} (CAMERA_ROTATE){mirror}"
        return (f"{self.facing} camera, rotate {self.rotation} "
                f"(auto, phone {self.orientation or 'orientation unknown'}){mirror}")

    # ---- status ------------------------------------------------------------------

    def fps(self) -> float:
        now = self.clock()
        while self._frame_times and now - self._frame_times[0] > 2.0:
            self._frame_times.popleft()
        return round(len(self._frame_times) / 2.0, 1)

    def status(self) -> dict:
        return {
            "state": self.state,
            "detail": self.detail,
            "source": f"http://{self.host}:{self.port}{VIDEO_PATH}" if self.host else None,
            "width": self.size[0] if self.size else None,
            "height": self.size[1] if self.size else None,
            "fps": self.fps() if self.state == "streaming" else 0.0,
            "frames": self.frame_no,
            "viewers": self._viewers,
            "rotate": self.rotation,
            "rotate_mode": "fixed" if self.rotate_setting is not None else "auto",
            "mirror": self.mirror,
            "facing": self.facing,
            "orientation": self.orientation,
        }

    def status_line(self) -> str:
        s = self.status()
        if s["state"] == "streaming":
            res = f"{s['width']}x{s['height']}" if s["width"] else "size unknown"
            return (f"streaming from {s['source']}: {res}, {s['fps']} fps, {s['viewers']} preview viewer(s), "
                    f"{self.rotation_text()}")
        if s["state"] == "off":
            when = "not started yet" if self.keep_on else "starts when someone opens the preview"
            return f"off ({when})" + (f"; source {s['source']}" if s["source"] else "")
        return f"{s['state']}: {s['detail']}" + (f" ({s['viewers']} viewer(s))" if s["viewers"] else "")

    # ---- viewers ------------------------------------------------------------------

    async def frames(self) -> AsyncIterator[bytes]:
        """Each new frame, for as long as the viewer stays."""
        self._viewers += 1
        self._ensure_upstream()
        try:
            if self.frame is not None and self.state == "streaming":
                yield self.frame  # show something at once
            while True:
                await self._frame_event.wait()  # latest-frame semantics: a slow viewer skips frames
                yield self.frame
        finally:
            self._viewers -= 1
            if self._viewers == 0:
                self._last_viewer_left = self.clock()

    async def next_frame(self, after: int = 0) -> tuple[int, bytes]:
        """The newest frame numbered above `after`, waiting for one if needed: (frame_no, jpeg).
        Not a viewer: a slow reader (vision) just skips frames."""
        while self.frame is None or self.frame_no <= after:
            await self._frame_event.wait()
        return self.frame_no, self.frame

    def _ensure_upstream(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._upstream())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    # ---- upstream -----------------------------------------------------------------

    def _idle(self) -> bool:
        if self._wanted():
            return False
        return self._viewers == 0 and self.clock() - self._last_viewer_left >= self.idle_stop_s

    async def _upstream(self) -> None:
        """Read from DroidCam while it's wanted (always-on, or anyone watches); retry every few
        seconds when it's offline."""
        while not self._idle():
            if not self.host:
                self.state, self.detail = "offline", "no phone address"
            else:
                try:
                    await self._read_from(self.host)
                except (OSError, CameraOffline, asyncio.TimeoutError, asyncio.IncompleteReadError,
                        asyncio.LimitOverrunError, ValueError) as err:
                    self.state, self.detail = "offline", _reason(err, self.port)
            if self._idle():
                break
            await asyncio.sleep(self.retry_s)
        self.state, self.detail = "off", "no viewers"

    async def _read_from(self, host: str) -> None:
        if self.state != "offline":  # while retrying, stay "offline" (with the reason) until it works
            self.state, self.detail = "connecting", f"http://{host}:{self.port}{VIDEO_PATH}"
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, self.port, limit=MAX_FRAME),
                                                READ_TIMEOUT_S)
        try:
            writer.write(f"GET {VIDEO_PATH} HTTP/1.1\r\nHost: {host}:{self.port}\r\n"
                         "Connection: keep-alive\r\n\r\n".encode())
            await writer.drain()
            status = await asyncio.wait_for(reader.readline(), READ_TIMEOUT_S)
            parts = status.decode("latin1").split()
            if len(parts) < 2 or parts[1] != "200":
                raise CameraOffline(f"DroidCam answered {status.decode('latin1').strip() or 'nothing'}"
                                    " (is another viewer connected?)")
            while (await asyncio.wait_for(reader.readline(), READ_TIMEOUT_S)) not in (b"\r\n", b"\n", b""):
                pass  # response headers
            async for frame in read_mjpeg(reader):
                if self.host != host:
                    return
                self._publish(frame)
                if self._idle():
                    return
        finally:
            writer.close()

    def _publish(self, frame: bytes) -> None:
        if self.size is None or self.frame_no % 30 == 0:
            self.size = jpeg_size(frame) or self.size
        self.frame = frame
        self.frame_no += 1
        self._frame_times.append(self.clock())
        self.state, self.detail = "streaming", ""
        event, self._frame_event = self._frame_event, asyncio.Event()
        event.set()


def _reason(err: BaseException, port: int = DROIDCAM_PORT) -> str:
    if isinstance(err, ConnectionRefusedError):
        return f"DroidCam isn't running (port {port} closed)"
    if isinstance(err, (asyncio.TimeoutError, TimeoutError)):
        return "no answer from the camera"
    if isinstance(err, CameraOffline):
        return str(err)
    return f"{type(err).__name__}: {err}"[:120]
