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
                            "clients", "phone", "help", "quit"]
    assert complete("s") == ["say", "sleep", "send"]
    assert complete("PH") == ["phone"]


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


def run_console(keys, phone_check=None, history_file=None):
    """Type keys into the prompt_toolkit console; return what it printed and whether it stopped."""
    out = []

    async def scenario():
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            console = Console(FakeHub(), phone_check=phone_check, write=out.append,
                              interactive=True, history_file=history_file)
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


def test_phone_command_runs_check():
    async def check():
        return "Phone (USB tether)\n  phone: 10.0.0.1"
    out = run_console("phone\rquit\r", phone_check=check)
    assert "checking the phone..." in out and "phone: 10.0.0.1" in out


def test_history_is_saved(tmp_path):
    history = tmp_path / "console_history.txt"
    run_console("help\rquit\r", history_file=history)
    assert "+help" in history.read_text(encoding="utf-8")
