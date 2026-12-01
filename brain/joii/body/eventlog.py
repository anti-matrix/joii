"""Append-only JSONL event log, one file per local day (logs/YYYY-MM-DD.jsonl).

Every message in and out of the hub is recorded, plus connects, disconnects and
rejected messages. This is the raw material the cerebellum and the dream cycle
will replay later.

Record fields: "logged" (ms since epoch, when written), "dir" ("in", "out",
"rejected", "connect", "disconnect"), and as relevant "conn", "peer", "src",
"to" (connection ids a command went to), "msg", "raw", "error".
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, TextIO

RAW_LIMIT = 2000  # characters of a rejected frame to keep


class EventLog:
    def __init__(self, directory: Path, clock: Callable[[], float] = time.time) -> None:
        self.directory = Path(directory)
        self.clock = clock
        self._day: str | None = None
        self._file: TextIO | None = None

    def path_for(self, day: str) -> Path:
        return self.directory / f"{day}.jsonl"

    def write(self, direction: str, **fields: Any) -> None:
        now = self.clock()
        record = {"logged": int(now * 1000), "dir": direction}
        for key, value in fields.items():
            if value is None:
                continue
            if key == "raw" and isinstance(value, (bytes, bytearray)):
                value = value.decode("utf-8", "replace")
            if key == "raw" and isinstance(value, str) and len(value) > RAW_LIMIT:
                value = value[:RAW_LIMIT] + "...(truncated)"
            record[key] = value
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        self._file_for(now).write(line + "\n")
        self._file.flush()

    def _file_for(self, now: float) -> TextIO:
        day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        if day != self._day or self._file is None:
            self.close()
            self.directory.mkdir(parents=True, exist_ok=True)
            self._file = open(self.path_for(day), "a", encoding="utf-8", newline="\n")
            self._day = day
        return self._file

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
            self._day = None
