"""Settings for the brain: CLI arguments > environment variables > .env > defaults.

The .env reader is deliberately tiny (KEY=VALUE lines, # comments, optional
quotes) to avoid a dependency; .env lives at the repo root and is gitignored.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .body.camera import parse_rotate

REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8765


def read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


@dataclass(frozen=True)
class HubSettings:
    host: str
    port: int
    face_dir: Path
    log_dir: Path
    phone_host: str | None  # None: discover the phone on the USB tether
    data_dir: Path = REPO_ROOT / "data"  # local state such as the motion calibration (gitignored)
    camera_rotate: int | None = None  # CAMERA_ROTATE: 0/90/180/270, None = auto (phone orientation)


def hub_settings(host: str | None = None, port: int | None = None, face_dir: str | None = None,
                 log_dir: str | None = None, phone_host: str | None = None,
                 env_file: Path | None = None, camera_rotate: str | None = None) -> HubSettings:
    dotenv = read_dotenv(env_file or REPO_ROOT / ".env")

    def pick(cli, key, default):
        if cli is not None:
            return cli
        return os.environ.get(key) or dotenv.get(key) or default

    port_value = pick(port, "JOII_HUB_PORT", DEFAULT_PORT)
    try:
        port_int = int(port_value)
    except (TypeError, ValueError):
        raise ValueError(f"JOII_HUB_PORT must be a number, got {port_value!r}") from None
    return HubSettings(
        host=str(pick(host, "JOII_HUB_HOST", DEFAULT_HOST)),
        port=port_int,
        face_dir=Path(pick(face_dir, "JOII_FACE_DIR", REPO_ROOT / "face")),
        log_dir=Path(pick(log_dir, "JOII_LOG_DIR", REPO_ROOT / "logs")),
        phone_host=(str(pick(phone_host, "PHONE_HOST", "")).strip() or None),
        data_dir=Path(pick(None, "JOII_DATA_DIR", REPO_ROOT / "data")),
        camera_rotate=parse_rotate(pick(camera_rotate, "CAMERA_ROTATE", "auto")),
    )
