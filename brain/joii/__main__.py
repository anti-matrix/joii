"""Run the body hub with its console:  python -m joii  (from the brain/ directory)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .app import Brain
from .config import hub_settings


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m joii",
                                description="joii body hub: serves the face app and the body WebSocket.")
    p.add_argument("--host", help="address to bind (default 0.0.0.0, env JOII_HUB_HOST)")
    p.add_argument("--port", type=int, help="port (default 8765, env JOII_HUB_PORT)")
    p.add_argument("--phone-host", help="the phone's address (default: found on the USB tether, env PHONE_HOST)")
    p.add_argument("--face-dir", help="face app directory (default: the repo's face/)")
    p.add_argument("--log-dir", help="event log directory (default: the repo's logs/)")
    p.add_argument("--camera-rotate", help="camera rotation (preview and vision): 0, 90, 180, 270 or auto "
                                           "(default auto: from the phone's orientation, env CAMERA_ROTATE)")
    p.add_argument("--camera-facing", choices=("front", "back"),
                   help="which phone camera DroidCam streams (default front, mirrored; env CAMERA_FACING)")
    p.add_argument("--camera-port", type=int, help="DroidCam's port on the phone (default 4747, env CAMERA_PORT)")
    p.add_argument("--sensor-port", type=int,
                   help="SensorServer's port on the phone (default 8080, env SENSOR_PORT)")
    p.add_argument("--vision-fps", type=float, help="target rate of face and motion detection "
                                                    "(default 20, env VISION_FPS)")
    p.add_argument("--mic", help="microphone: an index or part of its name, or off "
                                 "(default: the system default, env MIC_DEVICE; type mics in the console)")
    p.add_argument("--no-console", action="store_true", help="run without the interactive console")
    p.add_argument("--show-streams", action="store_true", help="print high-rate stream messages too")
    return p.parse_args(argv)


async def run(args: argparse.Namespace) -> None:
    settings = hub_settings(args.host, args.port, args.face_dir, args.log_dir, args.phone_host,
                            camera_rotate=args.camera_rotate, camera_facing=args.camera_facing,
                            camera_port=args.camera_port, sensor_port=args.sensor_port,
                            vision_fps=args.vision_fps, mic=args.mic)
    await Brain(settings, show_streams=args.show_streams, no_console=args.no_console).run()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print("hub stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
