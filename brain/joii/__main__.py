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
    p.add_argument("--camera-rotate", help="camera preview rotation: 0, 90, 180, 270 or auto "
                                           "(default auto: from the phone's orientation, env CAMERA_ROTATE)")
    p.add_argument("--no-console", action="store_true", help="run without the interactive console")
    p.add_argument("--show-streams", action="store_true", help="print high-rate stream messages too")
    return p.parse_args(argv)


async def run(args: argparse.Namespace) -> None:
    settings = hub_settings(args.host, args.port, args.face_dir, args.log_dir, args.phone_host,
                            camera_rotate=args.camera_rotate)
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
