"""Camera proxy: DroidCam's real stream format, offline and recovery, idle stop, and the hub endpoints."""

import asyncio
import json
from pathlib import Path

import aiohttp
import pytest

from joii.body.camera import CameraProxy, jpeg_size, parse_facing, read_mjpeg
from joii.body.hub import Hub

FACE_DIR = Path(__file__).resolve().parents[2] / "face"


def fake_jpeg(width=640, height=480, n=0):
    """A minimal JPEG: SOI, a start-of-frame segment with the size, some filler, EOI."""
    sof = b"\xff\xc0" + (17).to_bytes(2, "big") + b"\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big") \
        + b"\x03" + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + sof \
        + bytes([n % 256]) * 50 + b"\xff\xd9"


def test_jpeg_size():
    assert jpeg_size(fake_jpeg(640, 480)) == (640, 480)
    assert jpeg_size(fake_jpeg(1280, 720)) == (1280, 720)
    assert jpeg_size(b"not a jpeg") is None


def test_read_mjpeg_with_and_without_content_length():
    async def scenario():
        reader = asyncio.StreamReader()
        a, b = fake_jpeg(n=1), fake_jpeg(n=2)
        # DroidCam's format (captured from the phone), then a part without Content-Length.
        reader.feed_data(b"--dcmjpeg\r\nAccess-Control-Allow-Origin: *\r\nContent-Type: image/jpeg\r\n"
                         + f"Content-Length: {len(a)}\r\n\r\n".encode() + a + b"\r\n"
                         + b"--dcmjpeg\r\nContent-Type: image/jpeg\r\n\r\n" + b + b"\r\n")
        reader.feed_eof()
        frames = []
        with pytest.raises(Exception):
            async for frame in read_mjpeg(reader):
                frames.append(frame)
        return frames, a, b

    frames, a, b = asyncio.run(scenario())
    assert frames == [a, b]


class FakeDroidCam:
    """Serves /video like DroidCam: multipart/x-mixed-replace;boundary=--dcmjpeg at about 25 fps."""

    def __init__(self, busy=False):
        self.busy = busy
        self.server = None
        self.clients = 0

    async def handle(self, reader, writer):
        request = await reader.readline()
        while (await reader.readline()) not in (b"\r\n", b""):
            pass
        if self.busy or b"/video" not in request:
            writer.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            writer.close()
            return
        self.clients += 1
        writer.write(b"HTTP/1.1 200 OK\r\nAccess-Control-Allow-Origin: *\r\n"
                     b"Content-Type: multipart/x-mixed-replace;boundary=--dcmjpeg\r\nConnection: Keep-Alive\r\n\r\n")
        try:
            n = 0
            while True:
                frame = fake_jpeg(640, 480, n)
                writer.write(b"--dcmjpeg\r\nContent-Type: image/jpeg\r\n"
                             + f"Content-Length: {len(frame)}\r\n\r\n".encode() + frame + b"\r\n")
                await writer.drain()
                n += 1
                await asyncio.sleep(0.04)
        except (ConnectionError, OSError):
            pass
        finally:
            self.clients -= 1
            writer.close()

    async def start(self, port=0):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", port)
        return self.server.sockets[0].getsockname()[1]

    async def stop(self):
        self.server.close()
        # Drop open streams too, like the app closing.
        await asyncio.sleep(0)


async def watch(cam, seconds):
    frames = []

    async def viewer():
        async for frame in cam.frames():
            frames.append(frame)

    task = asyncio.create_task(viewer())
    await asyncio.sleep(seconds)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    return frames


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 30))


def test_streams_frames_and_reports_status():
    async def scenario():
        cam_srv = FakeDroidCam()
        port = await cam_srv.start()
        cam = CameraProxy("127.0.0.1", port=port, retry_s=0.2)
        frames = await watch(cam, 1.0)
        status = cam.status()
        line = cam.status_line()
        await cam.close()
        await cam_srv.stop()
        return frames, status, line

    frames, status, line = run(scenario())
    assert len(frames) >= 10
    assert status["state"] == "streaming" and (status["width"], status["height"]) == (640, 480)
    assert 10 <= status["fps"] <= 30
    assert "640x480" in line


def test_offline_then_recovers_by_itself():
    async def scenario():
        cam_srv = FakeDroidCam()
        port = await cam_srv.start()
        await cam_srv.stop()  # DroidCam not running yet: port closed
        cam = CameraProxy("127.0.0.1", port=port, retry_s=0.2)
        frames = []

        async def viewer():
            async for frame in cam.frames():
                frames.append(frame)

        task = asyncio.create_task(viewer())
        await asyncio.sleep(2.6)  # Windows takes about 2 s to report a refused connection
        offline = cam.status()
        await cam_srv.start(port)  # the app opens: the proxy reconnects on its own
        await asyncio.sleep(1.0)
        recovered = cam.status()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await cam.close()
        await cam_srv.stop()
        return offline, recovered, len(frames)

    offline, recovered, n = run(scenario())
    assert offline["state"] == "offline" and "isn't running" in offline["detail"]
    assert recovered["state"] == "streaming" and n >= 5


def test_busy_camera_is_reported():
    async def scenario():
        cam_srv = FakeDroidCam(busy=True)
        port = await cam_srv.start()
        cam = CameraProxy("127.0.0.1", port=port, retry_s=0.2)
        await watch(cam, 0.5)
        status = cam.status()
        await cam.close()
        await cam_srv.stop()
        return status

    status = run(scenario())
    assert status["state"] == "offline" and "503" in status["detail"]


def test_upstream_stops_when_nobody_watches():
    async def scenario():
        cam_srv = FakeDroidCam()
        port = await cam_srv.start()
        cam = CameraProxy("127.0.0.1", port=port, retry_s=0.1, idle_stop_s=0.3)
        await watch(cam, 0.5)
        during = cam_srv.clients
        await asyncio.sleep(1.0)  # viewer gone for longer than idle_stop_s
        after = (cam_srv.clients, cam.status()["state"])
        await cam.close()
        await cam_srv.stop()
        return during, after

    during, after = run(scenario())
    assert during == 1  # one upstream connection, however many viewers
    assert after == (0, "off")


def test_no_phone_address():
    async def scenario():
        cam = CameraProxy(None, retry_s=0.1)
        await watch(cam, 0.3)
        status = cam.status()
        await cam.close()
        return status

    status = run(scenario())
    assert status["state"] in ("offline", "off") and status["source"] is None


def test_hub_serves_the_camera():
    async def scenario():
        cam_srv = FakeDroidCam()
        port = await cam_srv.start()
        cam = CameraProxy("127.0.0.1", port=port, retry_s=0.2)
        hub = Hub(FACE_DIR, camera=cam)
        await hub.start("127.0.0.1", 0)
        try:
            async with aiohttp.ClientSession() as http:
                base = f"http://127.0.0.1:{hub.port}"
                async with http.get(f"{base}/camera.json") as res:
                    before = await res.json()
                async with http.get(f"{base}/camera.mjpg") as res:
                    ctype = res.headers["Content-Type"]
                    data = b""
                    while data.count(b"\xff\xd9") < 3:
                        data += await res.content.read(4096)
                async with http.get(f"{base}/camera.json") as res:
                    during = await res.json()
            # A second viewer shares the same upstream connection.
            return before, ctype, data, during, cam_srv.clients
        finally:
            await hub.stop()
            await cam_srv.stop()

    before, ctype, data, during, upstream = run(scenario())
    assert before["state"] == "off"
    assert ctype.startswith("multipart/x-mixed-replace; boundary=joiiframe")
    assert data.startswith(b"--joiiframe\r\nContent-Type: image/jpeg\r\nContent-Length: ")
    assert during["state"] == "streaming" and during["width"] == 640
    assert upstream == 1


def test_hub_without_camera():
    async def scenario():
        hub = Hub(FACE_DIR)
        await hub.start("127.0.0.1", 0)
        try:
            async with aiohttp.ClientSession() as http:
                async with http.get(f"http://127.0.0.1:{hub.port}/camera.json") as res:
                    status = json.loads(await res.text())
                async with http.get(f"http://127.0.0.1:{hub.port}/camera.mjpg") as res:
                    code = res.status
            return status, code
        finally:
            await hub.stop()

    status, code = run(scenario())
    assert status["state"] == "off" and code == 503


def test_back_camera_rotation_follows_the_phone_orientation():
    cam = CameraProxy("127.0.0.1", facing="back")
    assert cam.rotation == 90 and not cam.mirror  # before any orientation: assume upright
    for state, degrees in (("landscape_left", 0), ("upside_down", 270), ("landscape_right", 180),
                           ("upright", 90)):
        cam.set_orientation(state)
        assert cam.rotation == degrees and cam.status()["rotate"] == degrees
    cam.set_orientation("face_up")  # lying flat: gravity doesn't say, keep the last rotation
    assert cam.rotation == 90 and cam.status()["orientation"] == "face_up"
    assert "auto" in cam.rotation_text()


def test_front_camera_turns_the_other_way_and_mirrors():
    cam = CameraProxy("127.0.0.1")  # front is the default
    assert cam.facing == "front" and cam.mirror and cam.status()["mirror"] is True
    assert cam.rotation == 270  # upright, before any orientation
    for state, degrees in (("landscape_left", 0), ("upside_down", 90), ("landscape_right", 180),
                           ("upright", 270)):
        cam.set_orientation(state)
        assert cam.transform() == (degrees, True)
    assert "front camera" in cam.rotation_text() and "mirrored" in cam.rotation_text()


def test_fixed_rotation_overrides_orientation():
    cam = CameraProxy("127.0.0.1", rotate=180)
    cam.set_orientation("upright")
    assert cam.rotation == 180
    assert cam.status()["rotate_mode"] == "fixed"
    assert "CAMERA_ROTATE" in cam.rotation_text()


def test_parse_facing():
    assert parse_facing(" Back ") == "back" and parse_facing(None) == "front"
    with pytest.raises(ValueError, match="CAMERA_FACING"):
        parse_facing("side")


def test_always_on_reads_without_viewers():
    async def scenario():
        cam_srv = FakeDroidCam()
        port = await cam_srv.start()
        cam = CameraProxy("127.0.0.1", port=port, retry_s=0.1, idle_stop_s=0.0, keep_on=True)
        assert cam.state == "off" and "not started" in cam.status_line()
        cam.start()
        try:
            no, frame = await asyncio.wait_for(cam.next_frame(), 3)
            no2, _ = await asyncio.wait_for(cam.next_frame(no), 3)
            await asyncio.sleep(0.3)  # no viewers, yet it keeps reading
            return no, no2, frame[:2], cam.state, cam.status()["viewers"]
        finally:
            await cam.close()
            await cam_srv.stop()

    no, no2, head, state, viewers = run(scenario())
    assert no2 > no >= 1 and head == bytes([0xFF, 0xD8]) and state == "streaming" and viewers == 0
