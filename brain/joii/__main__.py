"""Run the body hub with its console:  python -m joii  (from the brain/ directory)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import socket
import sys

from .body.eventlog import EventLog
from .body.hub import Hub, wait_forever
from .config import hub_settings
from .console import Console


def lan_addresses() -> list[str]:
    """IPv4 addresses of this machine (no network traffic; may include virtual adapters)."""
    try:
        _, _, addrs = socket.gethostbyname_ex(socket.gethostname())
    except OSError:
        return []
    return sorted({a for a in addrs if not a.startswith("127.")})


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m joii", description="joii body hub: serves the face app and the body WebSocket.")
    p.add_argument("--host", help="address to bind (default 0.0.0.0, env JOII_HUB_HOST)")
    p.add_argument("--port", type=int, help="port (default 8765, env JOII_HUB_PORT)")
    p.add_argument("--face-dir", help="face app directory (default: the repo's face/)")
    p.add_argument("--log-dir", help="event log directory (default: the repo's logs/)")
    p.add_argument("--no-console", action="store_true", help="run without the interactive console")
    p.add_argument("--show-streams", action="store_true", help="print high-rate stream messages too")
    return p.parse_args(argv)


async def run(args: argparse.Namespace) -> None:
    settings = hub_settings(args.host, args.port, args.face_dir, args.log_dir)
    event_log = EventLog(settings.log_dir)
    hub = Hub(settings.face_dir, event_log)
    console = Console(hub, show_streams=args.show_streams, interactive=None if not args.no_console else False)
    hub.on_event = console.on_event
    await hub.start(settings.host, settings.port)

    port = hub.port
    print(f"joii hub listening on {settings.host}:{port}")
    print(f"  face app:  http://localhost:{port}/")
    for addr in lan_addresses():
        print(f"             http://{addr}:{port}/")
    print(f"  websocket: /ws    event log: {settings.log_dir}")
    print("Console disabled; Ctrl+C to stop." if args.no_console else "Type help for commands.")
    try:
        if not args.no_console:
            await console.run()
        else:
            await wait_forever()
    finally:
        await hub.stop()
        event_log.close()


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
    print("\nhub stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
