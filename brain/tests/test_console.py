import pytest

from joii.console import Local, ParseError, Send, parse_command


def test_blank_is_none():
    assert parse_command("   ") is None


@pytest.mark.parametrize("line, action", [
    ("help", "help"), ("?", "help"), ("HELP", "help"),
    ("clients", "clients"), ("quit", "quit"), ("exit", "quit"),
])
def test_local_actions(line, action):
    assert parse_command(line) == Local(action)


def test_face_blend():
    assert parse_command("face happy 0.7 curious 0.3") == Send(
        "face", {"blend": {"happy": 0.7, "curious": 0.3}, "transition": 400}, "face")


def test_face_with_transition():
    assert parse_command("face sleepy 1 transition 1200") == Send(
        "face", {"blend": {"sleepy": 1.0}, "transition": 1200}, "face")


def test_face_weight_defaults_to_one():
    assert parse_command("face happy").data["blend"] == {"happy": 1.0}
    assert parse_command("face happy curious 0.5").data["blend"] == {"happy": 1.0, "curious": 0.5}
    assert parse_command("face Happy transition 0").data == {"blend": {"happy": 1.0}, "transition": 0}


@pytest.mark.parametrize("line, match", [
    ("face", "at least one emotion"),
    ("face transition 300", "at least one emotion"),
    ("face grumpy 1", "unknown emotion"),
    ("face happy 1.5", "between 0 and 1"),
    ("face happy -0.1", "between 0 and 1"),
    ("face happy lots", "must be a number"),
    ("face happy 0.5 happy 0.2", "given twice"),
    ("face happy transition", "needs a value"),
    ("face happy transition fast", "whole number"),
    ("face happy transition 20000", "between 0 and 10000"),
])
def test_face_errors(line, match):
    with pytest.raises(ParseError, match=match):
        parse_command(line)


def test_simple_commands():
    assert parse_command("blink") == Send("blink", {}, "face")
    assert parse_command("sleep") == Send("sleep", {}, "face")
    assert parse_command("wake") == Send("wake", {}, "face")
    with pytest.raises(ParseError, match="no arguments"):
        parse_command("blink twice")


def test_look():
    assert parse_command("look 0.3 -0.2") == Send("look", {"x": 0.3, "y": -0.2}, "face")
    for bad in ("look", "look 0.3", "look 2 0", "look a b", "look 0 0 0", "look nan 0"):
        with pytest.raises(ParseError):
            parse_command(bad)


def test_say_keeps_text_as_typed():
    assert parse_command("say Hello Japeth") == Send("say", {"text": "Hello Japeth"}, "face")
    assert parse_command("say  Hi,  there!  ").data["text"] == "Hi,  there!"
    with pytest.raises(ParseError, match="usage"):
        parse_command("say")


def test_vibrate():
    assert parse_command("vibrate 80") == Send("vibrate", {"ms": 80}, "vibrate")
    for bad in ("vibrate", "vibrate 0", "vibrate 6000", "vibrate 1.5", "vibrate 1 2"):
        with pytest.raises(ParseError):
            parse_command(bad)


def test_send_raw():
    assert parse_command('send move {"left": 0.5, "right": 0.5}') == Send(
        "move", {"left": 0.5, "right": 0.5}, None)
    assert parse_command("send blink") == Send("blink", {}, "face")
    for bad in ("send", "send move {nope", "send move [1]"):
        with pytest.raises(ParseError):
            parse_command(bad)


def test_unknown_command():
    with pytest.raises(ParseError, match="unknown command"):
        parse_command("dance")


def test_phone_and_clients_take_no_arguments():
    with pytest.raises(ParseError, match="no arguments"):
        parse_command("phone now")


def test_milestone3_console_commands():
    assert parse_command("sensors") == Local("sensors")
    assert parse_command("camera") == Local("camera")
    assert parse_command("calibrate") == Local("calibrate", 3.0)
    assert parse_command("calibrate 5") == Local("calibrate", 5.0)
    assert parse_command("reflexes on") == Local("reflexes", True)
    assert parse_command("Reflexes OFF") == Local("reflexes", False)
    for bad in ("reflexes", "reflexes maybe", "calibrate 0", "calibrate 60", "calibrate x", "calibrate 1 2",
                "sensors now"):
        with pytest.raises(ParseError):
            parse_command(bad)


def test_record_and_replay_commands():
    assert parse_command("record pickup") == Local("record", ("pickup", 4.0))
    assert parse_command("record Gentle_Shake 6") == Local("record", ("gentle_shake", 6.0))
    assert parse_command("replay all") == Local("replay", "all")
    assert parse_command("replay logs/traces/pickup-20261202-153012.jsonl") == \
        Local("replay", "logs/traces/pickup-20261202-153012.jsonl")
    for bad in ("record", "record pick up 4", "record ../x", "record shake 0", "record shake 61", "replay"):
        with pytest.raises(ParseError):
            parse_command(bad)


def test_senses_console_commands():
    for cmd in ("vision", "hearing", "mics", "snapshot"):
        assert parse_command(cmd) == Local(cmd)
        with pytest.raises(ParseError):
            parse_command(f"{cmd} now")
