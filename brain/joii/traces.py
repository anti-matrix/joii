"""Labelled sensor traces: record real motion and light, replay them through the reflexes.

A trace is a JSONL file: one header line, then one line per stream event.

    {"trace": 1, "label": "pickup", "started": "2026-12-02 15:30:12", "go_ts": <ms>,
     "seconds": 4, "calibration": {...} | null}
    {"name": "motion", "ts": <ms>, "data": {"ax": ..., "ay": ..., "az": ..., "gx": ..., "gy": ..., "gz": ...}}
    {"name": "light", "ts": <ms>, "data": {"lux": ...}}

The countdown before "go" is part of the trace (the phone lies still during it,
which the reflexes need before a pickup counts). Recorded traces go to
logs/traces/ (gitignored); copies used as test fixtures live in
brain/tests/fixtures/traces/ (committed).

Replay from the console (`replay <file|label|all>`) or without the hub:
    python -m joii.traces [files or labels ...]
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .bus import BusEvent
from .reflex import Derived, ReflexConfig, ReflexEngine, load_calibration

TRACE_VERSION = 1
RECORDED = ("motion", "light")
LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


@dataclass
class Trace:
    path: Path
    header: dict
    events: list[BusEvent]

    @property
    def label(self) -> str:
        return str(self.header.get("label", self.path.stem))

    @property
    def go_ts(self) -> int:
        return int(self.header.get("go_ts") or (self.events[0].ts if self.events else 0))


def check_label(label: str) -> str:
    label = label.strip().lower()
    if not LABEL_RE.match(label):
        raise ValueError("a label is letters, digits, _ or - (up to 40), e.g. pickup or gentle_shake")
    return label


def trace_path(folder: Path, label: str, when: float | None = None) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(when))
    return folder / f"{label}-{stamp}.jsonl"


def write_trace(path: Path, header: dict, events: list[BusEvent]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"trace": TRACE_VERSION, **header}, separators=(",", ":")) + "\n")
        for ev in events:
            f.write(json.dumps({"name": ev.name, "ts": ev.ts, "data": ev.data}, separators=(",", ":")) + "\n")


def read_trace(path: Path) -> Trace:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        raise ValueError(f"{path.name} is empty")
    header = json.loads(lines[0])
    if header.get("trace") != TRACE_VERSION:
        raise ValueError(f"{path.name} is not a joii trace")
    events = []
    for line in lines[1:]:
        if line.strip():
            m = json.loads(line)
            events.append(BusEvent("stream", m["name"], m["data"], int(m["ts"]), "trace"))
    return Trace(path, header, events)


def find_traces(arg: str, folder: Path) -> list[Path]:
    """A file path, `all` (every trace in the folder), or a label (its newest trace)."""
    if arg == "all":
        return sorted(folder.glob("*.jsonl"))
    p = Path(arg)
    for candidate in (p, folder / p, folder / f"{arg}.jsonl"):
        if candidate.is_file():
            return [candidate]
    matches = sorted(folder.glob(f"{arg}-*.jsonl"), key=lambda q: q.stat().st_mtime)
    return matches[-1:]


def replay(trace: Trace, config: ReflexConfig | None = None) -> list[Derived]:
    """Run a trace through a fresh reflex engine; the derived events it produces."""
    engine = ReflexEngine(config or ReflexConfig())
    out: list[Derived] = []
    for ev in trace.events:
        out += engine.process(ev)
    return out


def describe_replay(trace: Trace, derived: list[Derived], *, orientation: bool = False) -> str:
    motion = [e for e in trace.events if e.name == "motion"]
    span = (motion[-1].ts - motion[0].ts) / 1000 if len(motion) > 1 else 0.0
    head = f"{trace.path.name}: label {trace.label}, {len(motion)} motion samples over {span:.1f} s"
    shown = [d for d in derived if orientation or d.name != "orientation"]
    if not shown:
        return head + "\n  no events"
    lines = [head]
    for d in shown:
        data = " ".join(f"{k}={v}" for k, v in d.data.items() if v is not None)
        lines.append(f"  {(d.ts - trace.go_ts) / 1000:+6.2f} s  {d.name}  {data}")
    return "\n".join(lines)


def replay_config(trace: Trace, calibration: dict | None) -> ReflexConfig:
    """The current thresholds, with the trace's own calibration if it has one, else the given one."""
    config = ReflexConfig()
    cal = trace.header.get("calibration") or calibration
    if cal:
        config.apply_calibration(cal)
    return config


def main(argv: list[str] | None = None) -> int:
    from .config import REPO_ROOT
    args = argv if argv is not None else sys.argv[1:]
    folder = REPO_ROOT / "logs" / "traces"
    calibration = load_calibration(REPO_ROOT / "data" / "calibration.json")
    paths = [p for a in (args or ["all"]) for p in find_traces(a, folder)]
    if not paths:
        print(f"no traces found (looked in {folder})")
        return 1
    for path in paths:
        trace = read_trace(path)
        print(describe_replay(trace, replay(trace, replay_config(trace, calibration))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
