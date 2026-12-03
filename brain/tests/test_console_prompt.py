"""The prompt_toolkit console: completion, history, quit and Ctrl+C (with a fake terminal)."""

import asyncio

from prompt_toolkit.application import create_app_session
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from joii.console import CommandCompleter, Console, Local, parse_command


def complete(text):
    return [c.text for c in CommandCompleter().get_completions(Document(text), None)]


def test_complete_command_names():
    assert complete("") == ["face", "blink", "look", "say", "vibrate", "sleep", "wake", "send",
                            "clients", "phone", "sensors", "calibrate", "reflexes", "camera", "vision", "hearing",
                            "mics", "snapshot", "record", "replay", "help", "quit"]
    assert complete("s") == ["say", "sleep", "send", "sensors", "snapshot"]
    assert complete("PH") == ["phone"]
    assert complete("reflexes ") == ["on", "off"]
    assert complete("record gen") == ["gentle_shake"]
    assert complete("replay a") == ["all"]
    assert complete("record pickup ") == []


def test_complete_emotions_after_face():
    assert complete("face ") == ["neutral", "happy", "sad", "curious", "surprised", "sleepy",
                                 "annoyed", "scared", "transition"]
    assert complete("face happy 0.7 cu") == ["curious"]
    assert complete("face s") == ["sad", "surprised", "sleepy", "scared"]


def test_complete_send_names_and_nothing_elsewhere():
    assert "move" in complete("send ") and "arm" in complete("send ")
    assert complete("send move ") == []
    assert complete("look ") == []


def test_phone_command_parses():
    assert parse_command("phone") == Local("phone")


class FakeHub:
    class registry:
        @staticmethod
        def all():
            return []


class FakeApp:
    def __init__(self):
        self.calls = []

    async def phone(self):
        self.calls.append("phone")
        return "Phone\n  phone: 10.0.0.1"

    def sensors(self):
        return "sensors: |a| 9.81 m/s2"

    async def calibrate(self, seconds):
        self.calls.append(("calibrate", seconds))
        return f"calibrated over {seconds} s"

    def set_reflexes(self, on):
        self.calls.append(("reflexes", on))
        return f"reflex reactions {'on' if on else 'off'}"

    def camera_status(self):
        return "camera: off"


def run_console(keys, app=None, history_file=None):
    """Type keys into the prompt_toolkit console; return what it printed (it must stop by itself)."""
    out = []

    async def scenario():
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            console = Console(FakeHub(), app=app, write=out.append, interactive=True, history_file=history_file)
            task = asyncio.create_task(console.run())
            await asyncio.sleep(0.2)
            pipe.send_text(keys)
            await asyncio.wait_for(task, 5)

    asyncio.run(scenario())
    return "".join(out)


def test_quit_stops_console():
    assert "no clients connected" in run_console("clients\rquit\r")


def test_ctrl_c_stops_console():
    run_console("hel\x03")  # Ctrl+C in the middle of typing


def test_ctrl_d_stops_console():
    run_console("\x04")


def test_app_commands_reach_the_app():
    app = FakeApp()
    out = run_console("phone\rsensors\rcalibrate 5\rreflexes off\rcamera\rquit\r", app=app)
    assert "checking the phone..." in out and "phone: 10.0.0.1" in out
    assert "|a| 9.81" in out and "calibrated over 5.0 s" in out
    assert "reflex reactions off" in out and "camera: off" in out
    assert app.calls == ["phone", ("calibrate", 5.0), ("reflexes", False)]


def test_app_commands_without_app():
    assert "sensors: not available" in run_console("sensors\rquit\r")


def test_history_is_saved(tmp_path):
    history = tmp_path / "console_history.txt"
    run_console("help\rquit\r", history_file=history)
    assert "+help" in history.read_text(encoding="utf-8")
