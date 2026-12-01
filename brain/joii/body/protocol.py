"""Body interface protocol: message validation and construction.

Every body component (phone face app now, ESP32 boards later) speaks the same
JSON envelope over WebSocket (docs/phone-spec.md, "Body interface protocol"):

    {"v": 1, "kind": "event", "name": "touch", "ts": 1764150000123,
     "src": "phone-face", "data": {"gesture": "stroke", "x": 0.42, "y": 0.61}}

`kind` is "event" (body to brain), "command" (brain to body) or "stream"
(high-rate sensor data). `ts` is milliseconds since the epoch, `src` names the
sending component. Extra top-level fields are tolerated and ignored, so a newer
body can add fields without breaking an older brain.
"""

from __future__ import annotations

import json
import math
import time
from typing import Any

PROTOCOL_VERSION = 1
KINDS = ("event", "command", "stream")
FIELDS = ("v", "kind", "name", "ts", "src", "data")
BRAIN_SRC = "brain"

# Emotions the face understands (face/js/face.js). `neutral` fills any remainder.
EMOTIONS = ("neutral", "happy", "sad", "curious", "surprised", "sleepy", "annoyed", "scared")


class ProtocolError(ValueError):
    """A message that does not follow the protocol. The text says why."""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_message(obj: Any) -> dict:
    """Check an already-decoded message against the envelope. Returns it unchanged."""
    if not isinstance(obj, dict):
        raise ProtocolError("message must be a JSON object")
    missing = [f for f in FIELDS if f not in obj]
    if missing:
        raise ProtocolError(f"missing field(s): {', '.join(missing)}")

    v = obj["v"]
    if not isinstance(v, int) or isinstance(v, bool):
        raise ProtocolError(f"v must be an integer, got {v!r}")
    if v != PROTOCOL_VERSION:
        raise ProtocolError(f"unsupported protocol version {v} (expected {PROTOCOL_VERSION})")
    if obj["kind"] not in KINDS:
        raise ProtocolError(f"kind must be one of {', '.join(KINDS)}, got {obj['kind']!r}")
    if not isinstance(obj["name"], str) or not obj["name"]:
        raise ProtocolError("name must be a non-empty string")
    ts = obj["ts"]
    if not _is_number(ts) or not math.isfinite(ts) or ts < 0:
        raise ProtocolError(f"ts must be a non-negative number of milliseconds, got {ts!r}")
    if not isinstance(obj["src"], str) or not obj["src"]:
        raise ProtocolError("src must be a non-empty string")
    if not isinstance(obj["data"], dict):
        raise ProtocolError("data must be a JSON object")
    return obj


def parse_message(raw: str | bytes) -> dict:
    """Decode a WebSocket frame and validate it. Raises ProtocolError."""
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ProtocolError("binary frame is not UTF-8 text") from None
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, RecursionError):
        raise ProtocolError("not valid JSON") from None
    return validate_message(obj)


def validate_hello(msg: dict) -> tuple[str, tuple[str, ...]]:
    """Return (body, caps) from a validated `hello` event."""
    data = msg["data"]
    body = data.get("body")
    caps = data.get("caps")
    if not isinstance(body, str) or not body:
        raise ProtocolError("hello: data.body must be a non-empty string")
    if not isinstance(caps, list) or not all(isinstance(c, str) and c for c in caps):
        raise ProtocolError("hello: data.caps must be a list of non-empty strings")
    return body, tuple(dict.fromkeys(caps))  # dedupe, keep order


def now_ms() -> int:
    return int(time.time() * 1000)


def make_message(kind: str, name: str, data: dict | None = None, *, src: str = BRAIN_SRC,
                 ts: int | None = None) -> dict:
    """Build a valid envelope (validated, so the brain can't send a malformed one)."""
    msg = {
        "v": PROTOCOL_VERSION,
        "kind": kind,
        "name": name,
        "ts": now_ms() if ts is None else ts,
        "src": src,
        "data": {} if data is None else data,
    }
    return validate_message(msg)


def make_command(name: str, data: dict | None = None) -> dict:
    return make_message("command", name, data)
