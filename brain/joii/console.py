"""Interactive hub console: type commands for the body, watch its events.

Parsing is a pure function (`parse_command`) so it can be unit tested. In a
terminal, the `Console` uses prompt_toolkit: events print above the input line
without breaking what is being typed, with history (up/down arrows) and tab
completion. When stdin is not a terminal (piped input, tests), it reads plain
lines on a daemon thread instead. Output is ASCII only so it works in any
Windows console code page.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.history import FileHistory, History, InMemoryHistory
from prompt_toolkit.patch_stdout import patch_stdout

from .body.hub import Hub
from .body.protocol import EMOTIONS
from .body.registry import Component

DEFAULT_TRANSITION = 400
PROMPT = "joii> "

HELP = """\
Commands (sent to every connected component that announced the capability):
  face <emotion> [weight] ... [transition <ms>]   e.g. face happy 0.7 curious 0.3
                                                  e.g. face sleepy 1 transition 1200
      emotions: neutral happy sad curious surprised sleepy annoyed scared
      weight 0..1 (default 1); weights under 1 are filled with neutral
  blink                       blink once
  look <x> <y>                look somewhere, x and y in -1..1 (+y is down)
  say <text>                  animate the mouth for the text (audio comes later)
  vibrate <ms>                vibrate 1..5000 ms
  sleep / wake                sleeping face / wake up
  send <name> [json-object]   send any command, e.g. send move {"left": 0.5, "right": 0.5}

Console:
  clients                     list connected components and their caps
  phone                       find the phone again, probe DroidCam/SensorServer, show bridge and camera
  sensors                     one-line live summary: motion, lux, heading, orientation
  calibrate [seconds]         record the phone lying still as the stillness baseline (default 3 s)
  reflexes on|off             turn reflex reactions on or off: faces, eyes following (events still print)
  camera                      camera stream status (connected, resolution, fps, rotation, mirroring)
  vision                      vision fps, time per frame, CPU use, faces and motion
  hearing                     sound level, ambient level, voice activity, microphone
  mics                        list the microphones (pick one with MIC_DEVICE or --mic)
  snapshot                    save the current camera frame (upright) to logs/snapshots/
  record <label> [seconds]    record raw motion and light to logs/traces/ (default 4 s, after a
                              3 s countdown with the phone still), e.g. record pickup
  replay <file|label|all>     run a recorded trace through the reflexes and list the events
  help                        this text
  quit                        stop the hub (Ctrl+C works too)
Up/down arrows: history. Tab: complete commands and emotions."""

# Capability a component must have announced to receive each command.
COMMAND_CAPS = {
    "face": "face", "blink": "face", "look": "face", "say": "face",
    "sleep": "face", "wake": "face", "vibrate": "vibrate",
}

CONSOLE_COMMANDS = ("face", "blink", "look", "say", "vibrate", "sleep", "wake", "send",
                    "clients", "phone", "sensors", "calibrate", "reflexes", "camera", "vision", "hearing",
                    "mics", "snapshot", "record", "replay", "help", "quit")
# Labels suggested after `record` (any label works).
TRACE_LABELS = ("still", "pickup", "putdown", "carry", "shake", "gentle_shake", "tap_table", "drop_on_bed")
# Protocol command names offered after `send` (move and arm are reserved for the ESP32 body).
SEND_NAMES = ("face", "blink", "look", "say", "vibrate", "sleep", "wake", "move", "arm")


class ParseError(ValueError):
    pass


@dataclass(frozen=True)
class Send:
    """A protocol command to send. cap=None means every announced component."""
    name: str
    data: dict = field(default_factory=dict)
    cap: str | None = None


@dataclass(frozen=True)
class Local:
    """A console-only action: help, clients, phone, sensors, calibrate, reflexes, camera, vision,
    hearing, mics, snapshot, record, replay or quit."""
    action: str
    arg: Any = None  # calibrate: seconds; reflexes: True/False; record: (label, seconds); replay: target


def _number(token: str, what: str) -> float:
    try:
        value = float(token)
    except ValueError:
        raise ParseError(f"{what} must be a number, got {token!r}") from None
    if value != value or value in (float("inf"), float("-inf")):
        raise ParseError(f"{what} must be a finite number")
    return value


def _int(token: str, what: str, lo: int, hi: int) -> int:
    try:
        value = int(token)
    except ValueError:
        raise ParseError(f"{what} must be a whole number, got {token!r}") from None
    if not lo <= value <= hi:
        raise ParseError(f"{what} must be between {lo} and {hi}")
    return value


def _no_args(cmd: str, args: list[str]) -> None:
    if args:
        raise ParseError(f"{cmd} takes no arguments")


def _parse_face(args: list[str]) -> Send:
    blend: dict[str, float] = {}
    transition = DEFAULT_TRANSITION
    i = 0
    while i < len(args):
        tok = args[i].lower()
        if tok == "transition":
            if i + 1 >= len(args):
                raise ParseError("transition needs a value in ms")
            transition = _int(args[i + 1], "transition", 0, 10000)
            i += 2
        elif tok in EMOTIONS:
            if tok in blend:
                raise ParseError(f"{tok} given twice")
            weight = 1.0
            if i + 1 < len(args) and args[i + 1].lower() not in EMOTIONS and args[i + 1].lower() != "transition":
                weight = _number(args[i + 1], f"weight of {tok}")
                if not 0 <= weight <= 1:
                    raise ParseError(f"weight of {tok} must be between 0 and 1")
                i += 1
            blend[tok] = weight
            i += 1
        else:
            raise ParseError(f"unknown emotion {args[i]!r} (known: {' '.join(EMOTIONS)})")
    if not blend:
        raise ParseError("face needs at least one emotion, e.g. face happy 0.7")
    return Send("face", {"blend": blend, "transition": transition}, COMMAND_CAPS["face"])


def parse_command(line: str) -> Send | Local | None:
    """Turn a console line into a Send or Local action. None for a blank line."""
    line = line.strip()
    if not line:
        return None
    head, _, rest = line.partition(" ")
    cmd = head.lower()
    args = rest.split()

    if cmd in ("help", "?", "h"):
        return Local("help")
    if cmd in ("clients", "phone", "sensors", "camera", "vision", "hearing", "mics", "snapshot"):
        _no_args(cmd, args)
        return Local(cmd)
    if cmd == "calibrate":
        if len(args) > 1:
            raise ParseError("usage: calibrate [seconds]")
        seconds = _number(args[0], "seconds") if args else 3.0
        if not 1 <= seconds <= 30:
            raise ParseError("calibrate takes 1 to 30 seconds")
        return Local("calibrate", seconds)
    if cmd == "reflexes":
        if len(args) != 1 or args[0].lower() not in ("on", "off"):
            raise ParseError("usage: reflexes on|off")
        return Local("reflexes", args[0].lower() == "on")
    if cmd == "record":
        if not 1 <= len(args) <= 2:
            raise ParseError("usage: record <label> [seconds], e.g. record pickup 4")
        label = args[0].lower()
        if not re.match(r"^[a-z0-9][a-z0-9_-]{0,39}$", label):
            raise ParseError("a label is letters, digits, _ or - (up to 40), e.g. gentle_shake")
        seconds = _number(args[1], "seconds") if len(args) > 1 else 4.0
        if not 1 <= seconds <= 60:
            raise ParseError("record takes 1 to 60 seconds")
        return Local("record", (label, seconds))
    if cmd == "replay":
        target = rest.strip()
        if not target:
            raise ParseError("usage: replay <file|label|all>, e.g. replay pickup")
        return Local("replay", target)
    if cmd in ("quit", "exit"):
        return Local("quit")

    if cmd == "face":
        return _parse_face(args)
    if cmd in ("blink", "sleep", "wake"):
        _no_args(cmd, args)
        return Send(cmd, {}, COMMAND_CAPS[cmd])
    if cmd == "look":
        if len(args) != 2:
            raise ParseError("usage: look <x> <y>, both in -1..1")
        x, y = _number(args[0], "x"), _number(args[1], "y")
        if not (-1 <= x <= 1 and -1 <= y <= 1):
            raise ParseError("x and y must be between -1 and 1")
        return Send("look", {"x": x, "y": y}, COMMAND_CAPS["look"])
    if cmd == "say":
        text = rest.strip()
        if not text:
            raise ParseError("usage: say <text>")
        return Send("say", {"text": text}, COMMAND_CAPS["say"])
    if cmd == "vibrate":
        if len(args) != 1:
            raise ParseError("usage: vibrate <ms>")
        return Send("vibrate", {"ms": _int(args[0], "ms", 1, 5000)}, COMMAND_CAPS["vibrate"])
    if cmd == "send":
        name, _, payload = rest.strip().partition(" ")
        if not name:
            raise ParseError('usage: send <name> [json-object], e.g. send move {"left": 0.5, "right": 0.5}')
        data: Any = {}
        if payload.strip():
            try:
                data = json.loads(payload)
            except json.JSONDecodeError as err:
                raise ParseError(f"data is not valid JSON: {err.msg}") from None
            if not isinstance(data, dict):
                raise ParseError("data must be a JSON object")
        return Send(name, data, COMMAND_CAPS.get(name))
    raise ParseError(f"unknown command {head!r} (type help)")


# ---- formatting -------------------------------------------------------------

def _clock() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _ascii(text: str) -> str:
    return text.encode("ascii", "backslashreplace").decode("ascii")


def describe_message(msg: dict) -> str:
    """One readable line for an incoming event."""
    name, d = msg["name"], msg["data"]
    if name == "hello":
        return f"hello  body={d.get('body')} caps={','.join(d.get('caps', []))}"
    if name == "touch":
        return f"touch  {d.get('gesture')}  x={d.get('x')} y={d.get('y')}"
    if name == "battery":
        level = d.get("level")
        pct = f"{round(level * 100)}%" if isinstance(level, (int, float)) else "?"
        return f"battery  {pct}{' charging' if d.get('charging') else ''}"
    if name == "visibility":
        return f"visibility  {'visible' if d.get('visible') else 'hidden'}"
    return f"{msg['kind']} {name}  {json.dumps(d, separators=(',', ':'))}"


def describe_clients(components: list[Component]) -> str:
    if not components:
        return "no clients connected"
    lines = []
    for c in components:
        since = datetime.fromtimestamp(c.connected_at).strftime("%H:%M:%S")
        if c.announced:
            lines.append(f"  {c.label}  body={c.body}  caps={','.join(c.caps) or '-'}  from {c.peer}  since {since}")
        else:
            lines.append(f"  #{c.conn_id} (no hello yet)  from {c.peer}  since {since}")
    return "\n".join(lines)


# ---- completion -----------------------------------------------------------------

class CommandCompleter(Completer):
    """Tab completion: command names first, then emotions after `face`, names after `send`."""

    def get_completions(self, document: Document, complete_event) -> Iterable[Completion]:
        text = document.text_before_cursor
        words = text.split()
        if not words or text.endswith(" "):
            current, index = "", len(words)
        else:
            current, index = words[-1], len(words) - 1
        if index == 0:
            options: Iterable[str] = CONSOLE_COMMANDS
        elif words[0].lower() == "face":
            options = (*EMOTIONS, "transition")
        elif words[0].lower() == "send" and index == 1:
            options = SEND_NAMES
        elif words[0].lower() == "reflexes" and index == 1:
            options = ("on", "off")
        elif words[0].lower() == "record" and index == 1:
            options = TRACE_LABELS
        elif words[0].lower() == "replay" and index == 1:
            options = ("all", *TRACE_LABELS)
        else:
            return
        prefix = current.lower()
        for option in options:
            if option.startswith(prefix):
                yield Completion(option, start_position=-len(current))


# ---- console ------------------------------------------------------------------

class Console:
    """`app` provides the console-only commands: async phone() and calibrate(seconds) -> str,
    sensors() -> str, set_reflexes(on) -> str, camera_status() -> str, vision_status(), hearing_status(),
    mics() and snapshot() -> str, async record(label, seconds) -> str and replay(target) -> str
    (joii.app.Brain)."""

    def __init__(self, hub: Hub, *, app: Any = None,
                 write: Callable[[str], None] | None = None, show_streams: bool = False,
                 interactive: bool | None = None, history_file: Path | None = None) -> None:
        self.hub = hub
        self.app = app
        self.show_streams = show_streams
        self._write = write or self._stdout
        # Interactive = a real terminal: use prompt_toolkit. Otherwise plain line reading.
        if interactive is None:
            interactive = all(s is not None and s.isatty() for s in (sys.stdin, sys.stdout))
        self.interactive = interactive
        self.history_file = history_file

    @staticmethod
    def _stdout(text: str) -> None:
        # While prompt_toolkit runs, sys.stdout is its proxy: text appears above the input line.
        sys.stdout.write(_ascii(text))
        sys.stdout.flush()

    def print(self, line: str) -> None:
        self._write(f"{line}\n")

    def on_event(self, kind: str, comp: Component | None, payload: Any) -> None:
        t = _clock()
        if kind == "connect":
            self.print(f"[{t}] + #{comp.conn_id} connected from {comp.peer}")
        elif kind == "disconnect":
            self.print(f"[{t}] - {comp.label} disconnected")
        elif kind == "rejected":
            self.print(f"[{t}] ! {comp.label} rejected message: {payload}")
        elif kind == "message":
            if payload["kind"] == "stream" and not self.show_streams:
                return
            self.print(f"[{t}] < {comp.label}  {describe_message(payload)}")

    async def execute(self, line: str) -> bool:
        """Run one console line. Returns False when the console should stop."""
        try:
            action = parse_command(line)
        except ParseError as err:
            self.print(f"error: {err}")
            return True
        if action is None:
            return True
        if isinstance(action, Local):
            if action.action == "help":
                self.print(HELP)
            elif action.action == "clients":
                self.print(describe_clients(self.hub.registry.all()))
            elif action.action == "quit":
                return False
            elif self.app is None:
                self.print(f"{action.action}: not available")
            elif action.action == "phone":
                self.print("checking the phone...")
                self.print(await self.app.phone())
            elif action.action == "sensors":
                self.print(self.app.sensors())
            elif action.action == "calibrate":
                self.print(await self.app.calibrate(action.arg))
            elif action.action == "reflexes":
                self.print(self.app.set_reflexes(action.arg))
            elif action.action == "camera":
                self.print(self.app.camera_status())
            elif action.action == "vision":
                self.print(self.app.vision_status())
            elif action.action == "hearing":
                self.print(self.app.hearing_status())
            elif action.action == "mics":
                self.print(self.app.mics())
            elif action.action == "snapshot":
                self.print(self.app.snapshot())
            elif action.action == "record":
                self.print(await self.app.record(*action.arg))
            elif action.action == "replay":
                self.print(self.app.replay(action.arg))
            return True
        sent = await self.hub.send_command(action.name, action.data, action.cap)
        if sent:
            names = ", ".join(c.label for c in sent)
            self.print(f"[{_clock()}] > {action.name} {json.dumps(action.data, separators=(',', ':'))}  to {names}")
        else:
            need = f"with cap '{action.cap}'" if action.cap else "that sent hello"
            self.print(f"not sent: no connected client {need} (type clients)")
        return True

    async def run(self) -> None:
        """Read and execute lines until quit (or Ctrl+C / Ctrl+D in a terminal)."""
        if self.interactive:
            await self._run_prompt()
        else:
            await self._run_plain()

    def _history(self) -> History:
        if self.history_file is None:
            return InMemoryHistory()
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            return FileHistory(str(self.history_file))
        except OSError:
            return InMemoryHistory()

    async def _run_prompt(self) -> None:
        session: PromptSession[str] = PromptSession(
            history=self._history(), completer=CommandCompleter(), complete_while_typing=False)
        with patch_stdout():
            while True:
                try:
                    line = await session.prompt_async(PROMPT)
                except (KeyboardInterrupt, EOFError):  # Ctrl+C, Ctrl+D
                    return
                if not await self.execute(line):
                    return

    async def _run_plain(self) -> None:
        """Piped input: read lines on a daemon thread; at end of input keep the hub running."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | None] = asyncio.Queue()

        def reader() -> None:
            while True:
                try:
                    line = sys.stdin.readline()
                except (OSError, ValueError):
                    line = ""
                loop.call_soon_threadsafe(queue.put_nowait, line or None)
                if not line:
                    return

        threading.Thread(target=reader, name="console-stdin", daemon=True).start()
        while True:
            line = await queue.get()
            if line is None:
                self.print("console input closed; the hub keeps running (Ctrl+C to stop)")
                await asyncio.Event().wait()
            if not await self.execute(line):
                return
