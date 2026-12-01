"""Interactive hub console: type commands for the body, watch its events.

Parsing is a pure function (`parse_command`) so it can be unit tested; the
`Console` class reads lines from stdin on a daemon thread (so Ctrl+C always
exits) and prints events as they arrive. Output is ASCII only so it works in
any Windows console code page.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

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
  help                        this text
  quit                        stop the hub (Ctrl+C works too)"""

# Capability a component must have announced to receive each command.
COMMAND_CAPS = {
    "face": "face", "blink": "face", "look": "face", "say": "face",
    "sleep": "face", "wake": "face", "vibrate": "vibrate",
}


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
    """A console-only action: help, clients or quit."""
    action: str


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
    if cmd == "clients":
        _no_args(cmd, args)
        return Local("clients")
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


# ---- console ------------------------------------------------------------------

class Console:
    def __init__(self, hub: Hub, write: Callable[[str], None] | None = None,
                 show_streams: bool = False, interactive: bool | None = None) -> None:
        self.hub = hub
        self.show_streams = show_streams
        self._write = write or self._stdout
        # Interactive: redraw the prompt after each printed line (stdin is a terminal).
        if interactive is None:
            interactive = sys.stdin is not None and sys.stdin.isatty()
        self._interactive = interactive

    @staticmethod
    def _stdout(text: str) -> None:
        sys.stdout.write(_ascii(text))
        sys.stdout.flush()

    def print(self, line: str) -> None:
        # Clear the prompt line, print, then redraw the prompt.
        if self._interactive:
            self._write(f"\r{line}\n{PROMPT}")
        else:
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
        """Read and execute lines until quit. On end of input, keep the hub running."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | None] = asyncio.Queue()

        def reader() -> None:
            while True:
                try:
                    line = sys.stdin.readline()
                except (OSError, ValueError):
                    line = ""
                if not line:
                    loop.call_soon_threadsafe(queue.put_nowait, None)
                    return
                loop.call_soon_threadsafe(queue.put_nowait, line)

        threading.Thread(target=reader, name="console-stdin", daemon=True).start()
        if self._interactive:
            self._write(PROMPT)
        while True:
            line = await queue.get()
            if line is None:
                self.print("console input closed; the hub keeps running (Ctrl+C to stop)")
                await asyncio.Event().wait()
            if not await self.execute(line):
                return
            if self._interactive and not line.strip():
                self._write(PROMPT)
