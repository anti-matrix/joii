import json
import math

import pytest

from joii.body.protocol import (
    PROTOCOL_VERSION, ProtocolError, make_command, make_message, parse_message,
    validate_hello, validate_message,
)


def msg(**over):
    m = {"v": 1, "kind": "event", "name": "touch", "ts": 1764150000123,
         "src": "phone-face", "data": {"gesture": "tap", "x": 0.5, "y": 0.5}}
    m.update(over)
    return m


def test_valid_message_passes_unchanged():
    m = msg()
    assert validate_message(m) is m


def test_spec_examples_are_valid():
    validate_message(json.loads(
        '{"v": 1, "kind": "event", "name": "touch", "ts": 1764150000123, "src": "phone-face",'
        ' "data": {"gesture": "stroke", "x": 0.42, "y": 0.61}}'))
    validate_message(json.loads(
        '{"v": 1, "kind": "event", "name": "hello", "ts": 1764150000123, "src": "phone-face",'
        ' "data": {"body": "phone", "caps": ["face", "touch", "vibrate"]}}'))


def test_extra_fields_are_tolerated():
    validate_message(msg(extra="ok"))


@pytest.mark.parametrize("field", ["v", "kind", "name", "ts", "src", "data"])
def test_missing_field_rejected(field):
    m = msg()
    del m[field]
    with pytest.raises(ProtocolError, match="missing field"):
        validate_message(m)


@pytest.mark.parametrize("bad, match", [
    ({"v": 2}, "unsupported protocol version 2"),
    ({"v": 0}, "unsupported protocol version"),
    ({"v": "1"}, "v must be an integer"),
    ({"v": True}, "v must be an integer"),
    ({"v": 1.0}, "v must be an integer"),
    ({"kind": "query"}, "kind must be one of"),
    ({"name": ""}, "name must be"),
    ({"name": 5}, "name must be"),
    ({"ts": "now"}, "ts must be"),
    ({"ts": -1}, "ts must be"),
    ({"ts": True}, "ts must be"),
    ({"ts": math.inf}, "ts must be"),
    ({"src": ""}, "src must be"),
    ({"src": None}, "src must be"),
    ({"data": []}, "data must be a JSON object"),
    ({"data": None}, "data must be a JSON object"),
])
def test_bad_fields_rejected(bad, match):
    with pytest.raises(ProtocolError, match=match):
        validate_message(msg(**bad))


@pytest.mark.parametrize("raw", [[], "hello", 3, None])
def test_non_object_rejected(raw):
    with pytest.raises(ProtocolError, match="JSON object"):
        validate_message(raw)


def test_parse_message_text_and_bytes():
    raw = json.dumps(msg())
    assert parse_message(raw)["name"] == "touch"
    assert parse_message(raw.encode())["name"] == "touch"


@pytest.mark.parametrize("raw, match", [
    ("not json", "not valid JSON"),
    ("{", "not valid JSON"),
    (b"\xff\xfe", "not UTF-8"),
    ("[1, 2]", "JSON object"),
])
def test_parse_message_rejects_garbage(raw, match):
    with pytest.raises(ProtocolError, match=match):
        parse_message(raw)


def test_validate_hello():
    m = msg(name="hello", data={"body": "phone", "caps": ["face", "touch", "face"]})
    assert validate_hello(m) == ("phone", ("face", "touch"))


@pytest.mark.parametrize("data", [
    {"caps": ["face"]},
    {"body": "", "caps": ["face"]},
    {"body": "phone"},
    {"body": "phone", "caps": "face"},
    {"body": "phone", "caps": ["face", ""]},
    {"body": "phone", "caps": [1]},
])
def test_bad_hello_rejected(data):
    with pytest.raises(ProtocolError, match="hello"):
        validate_hello(msg(name="hello", data=data))


def test_make_command_is_valid_envelope():
    m = make_command("face", {"blend": {"happy": 1}, "transition": 400})
    assert m["v"] == PROTOCOL_VERSION and m["kind"] == "command" and m["src"] == "brain"
    assert isinstance(m["ts"], int) and m["ts"] > 1_700_000_000_000
    validate_message(m)


def test_make_message_refuses_invalid():
    with pytest.raises(ProtocolError):
        make_message("nonsense", "x")
