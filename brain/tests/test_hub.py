"""End-to-end: a real hub on a free port, real HTTP and WebSocket clients."""

import asyncio
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from websockets.asyncio.client import connect

from joii.body.eventlog import EventLog
from joii.body.hub import Hub

FACE_DIR = Path(__file__).resolve().parents[2] / "face"


def hello(src="phone-face", caps=("face", "touch")):
    return json.dumps({"v": 1, "kind": "event", "name": "hello", "ts": 1, "src": src,
                       "data": {"body": "phone", "caps": list(caps)}})


def http_get(port, path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as res:
            return res.status, res.headers.get("Content-Type"), res.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers.get("Content-Type"), err.read()


async def wait_until(cond, timeout=3.0):
    for _ in range(int(timeout / 0.02)):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met in time")


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


def test_static_files_and_hub_info():
    async def scenario():
        hub = Hub(FACE_DIR)
        await hub.start("127.0.0.1", 0)
        try:
            port = hub.port
            cases = {
                "/": "text/html",
                "/index.html": "text/html",
                "/js/main.js": "text/javascript",
                "/style.css": "text/css",
                "/manifest.webmanifest": "application/manifest+json",
                "/icons/icon-192.png": "image/png",
                "/hub.json": "application/json",
            }
            for path, ctype in cases.items():
                status, got, body = await asyncio.to_thread(http_get, port, path)
                assert status == 200, path
                assert got.startswith(ctype), (path, got)
                assert body, path
            index = (await asyncio.to_thread(http_get, port, "/"))[2]
            assert index == (FACE_DIR / "index.html").read_bytes()
            info = json.loads((await asyncio.to_thread(http_get, port, "/hub.json"))[2])
            assert info == {"hub": "joii", "ws": "/ws", "v": 1}
            for path in ("/nope.js", "/../brain/pyproject.toml", "/%2e%2e/LICENSE",
                         "/..%5cLICENSE", "/.git/config"):
                assert (await asyncio.to_thread(http_get, port, path))[0] == 404, path
        finally:
            await hub.stop()

    run(scenario())


def test_websocket_roundtrip(tmp_path):
    events = []

    async def scenario():
        log = EventLog(tmp_path)
        hub = Hub(FACE_DIR, log, on_event=lambda kind, comp, payload: events.append(kind))
        await hub.start("127.0.0.1", 0)
        try:
            uri = f"ws://127.0.0.1:{hub.port}/ws"
            async with connect(uri) as phone, connect(uri) as desk:
                await phone.send(hello(caps=("face", "touch", "vibrate")))
                await desk.send(hello(caps=("face", "touch")))
                await wait_until(lambda: len(hub.registry.announced()) == 2)

                # Malformed and wrong-version messages are rejected, connection stays up.
                await phone.send("not json")
                await phone.send(json.dumps({"v": 2, "kind": "event", "name": "touch",
                                             "ts": 1, "src": "x", "data": {}}))
                await phone.send(json.dumps({"v": 1, "kind": "command", "name": "blink",
                                             "ts": 1, "src": "x", "data": {}}))
                await wait_until(lambda: events.count("rejected") == 3)

                # A face command reaches both; vibrate only the one that announced it.
                sent = await hub.send_command("face", {"blend": {"happy": 1}, "transition": 400}, "face")
                assert len(sent) == 2
                for ws in (phone, desk):
                    got = json.loads(await asyncio.wait_for(ws.recv(), 2))
                    assert got["kind"] == "command" and got["name"] == "face"
                    assert got["data"]["blend"] == {"happy": 1}
                sent = await hub.send_command("vibrate", {"ms": 80}, "vibrate")
                assert [c.src for c in sent] == ["phone-face"] and len(sent) == 1
                got = json.loads(await asyncio.wait_for(phone.recv(), 2))
                assert got["name"] == "vibrate"

                # Events from the phone are accepted.
                await phone.send(json.dumps({"v": 1, "kind": "event", "name": "touch", "ts": 2,
                                             "src": "phone-face",
                                             "data": {"gesture": "tap", "x": 0.5, "y": 0.5}}))
                await wait_until(lambda: events.count("message") == 3)

            await wait_until(lambda: len(hub.registry) == 0)
        finally:
            await hub.stop()
            log.close()

    run(scenario())
    assert events.count("connect") == 2 and events.count("disconnect") == 2

    files = list(tmp_path.glob("*.jsonl"))
    assert len(files) == 1
    records = [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]
    dirs = [r["dir"] for r in records]
    assert dirs.count("connect") == 2 and dirs.count("disconnect") == 2
    assert dirs.count("rejected") == 3
    assert dirs.count("in") == 3  # two hellos and a touch
    assert dirs.count("out") == 2
    rejected = [r for r in records if r["dir"] == "rejected"]
    assert rejected[0]["raw"] == "not json"
    assert "unsupported protocol version 2" in rejected[1]["error"]
    out = [r for r in records if r["dir"] == "out"]
    assert len(out[0]["to"]) == 2 and len(out[1]["to"]) == 1


def test_dead_connection_detected_by_ping():
    async def scenario():
        hub = Hub(FACE_DIR, ping_interval=0.2, ping_timeout=0.2, close_timeout=0.2)
        await hub.start("127.0.0.1", 0)
        try:
            # A raw TCP client that completes the handshake but never answers pings.
            reader, writer = await asyncio.open_connection("127.0.0.1", hub.port)
            writer.write(
                b"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
            await writer.drain()
            assert b"101" in await reader.readline()
            await wait_until(lambda: len(hub.registry) == 1)
            await wait_until(lambda: len(hub.registry) == 0, timeout=3)
            writer.close()
        finally:
            await hub.stop()

    run(scenario())


def test_missing_face_dir_fails_fast(tmp_path):
    with pytest.raises(FileNotFoundError):
        run(Hub(tmp_path).start("127.0.0.1", 0))
