"""Settings for the brain: CLI arguments > environment variables > .env > defaults.

The .env reader is deliberately tiny (KEY=VALUE lines, # comments, optional
quotes) to avoid a dependency; .env lives at the repo root and is gitignored.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .body.camera import DROIDCAM_PORT, parse_facing, parse_rotate
from .body.sensors import PORT as SENSORSERVER_PORT

REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8765
DEFAULT_VISION_FPS = 20.0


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
    camera_facing: str = "front"  # CAMERA_FACING: which phone camera DroidCam streams (front is mirrored)
    camera_port: int = DROIDCAM_PORT  # CAMERA_PORT: DroidCam's HTTP port on the phone
    sensor_port: int = SENSORSERVER_PORT  # SENSOR_PORT: SensorServer's WebSocket port on the phone
    vision_fps: float = DEFAULT_VISION_FPS  # VISION_FPS: target rate of face and motion detection
    mic_device: str | None = None  # MIC_DEVICE: input device index or name part; None = default; "off" = no mic


def _int_setting(value, key: str, lo: int = 1, hi: int = 65535) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number, got {value!r}") from None
    if not lo <= number <= hi:
        raise ValueError(f"{key} must be between {lo} and {hi}, got {number}")
    return number


def _fps_setting(value) -> float:
    try:
        fps = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"VISION_FPS must be a number, got {value!r}") from None
    if not 1 <= fps <= 60:
        raise ValueError(f"VISION_FPS must be between 1 and 60, got {value!r}")
    return fps


def hub_settings(host: str | None = None, port: int | None = None, face_dir: str | None = None,
                 log_dir: str | None = None, phone_host: str | None = None,
                 env_file: Path | None = None, camera_rotate: str | None = None,
                 camera_facing: str | None = None, camera_port: int | str | None = None,
                 sensor_port: int | str | None = None, vision_fps: float | str | None = None,
                 mic: str | None = None) -> HubSettings:
    dotenv = read_dotenv(env_file or REPO_ROOT / ".env")

    def pick(cli, key, default):
        if cli is not None:
            return cli
        return os.environ.get(key) or dotenv.get(key) or default

    port_int = _int_setting(pick(port, "JOII_HUB_PORT", DEFAULT_PORT), "JOII_HUB_PORT", 0)
    mic_value = str(pick(mic, "MIC_DEVICE", "")).strip()
    return HubSettings(
        host=str(pick(host, "JOII_HUB_HOST", DEFAULT_HOST)),
        port=port_int,
        face_dir=Path(pick(face_dir, "JOII_FACE_DIR", REPO_ROOT / "face")),
        log_dir=Path(pick(log_dir, "JOII_LOG_DIR", REPO_ROOT / "logs")),
        phone_host=(str(pick(phone_host, "PHONE_HOST", "")).strip() or None),
        data_dir=Path(pick(None, "JOII_DATA_DIR", REPO_ROOT / "data")),
        camera_rotate=parse_rotate(pick(camera_rotate, "CAMERA_ROTATE", "auto")),
        camera_facing=parse_facing(pick(camera_facing, "CAMERA_FACING", "front")),
        camera_port=_int_setting(pick(camera_port, "CAMERA_PORT", DROIDCAM_PORT), "CAMERA_PORT"),
        sensor_port=_int_setting(pick(sensor_port, "SENSOR_PORT", SENSORSERVER_PORT), "SENSOR_PORT"),
        vision_fps=_fps_setting(pick(vision_fps, "VISION_FPS", DEFAULT_VISION_FPS)),
        mic_device=mic_value or None,
    )
