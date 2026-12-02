"""Run the body hub with its console:  python -m joii  (from the brain/ directory)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .body.eventlog import EventLog
from .body.hub import Hub, wait_forever
from .body.phone import check_phone, format_status
from .config import hub_settings
from .console import Console


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m joii",
                                description="joii body hub: serves the face app and the body WebSocket.")
    p.add_argument("--host", help="address to bind (default 0.0.0.0, env JOII_HUB_HOST)")
    p.add_argument("--port", type=int, help="port (default 8765, env JOII_HUB_PORT)")
    p.add_argument("--phone-host", help="the phone's address (default: found on the USB tether, env PHONE_HOST)")
    p.add_argument("--face-dir", help="face app directory (default: the repo's face/)")
    p.add_argument("--log-dir", help="event log directory (default: the repo's logs/)")
    p.add_argument("--no-console", action="store_true", help="run without the interactive console")
    p.add_argument("--show-streams", action="store_true", help="print high-rate stream messages too")
    return p.parse_args(argv)


async def run(args: argparse.Namespace) -> None:
    settings = hub_settings(args.host, args.port, args.face_dir, args.log_dir, args.phone_host)
    event_log = EventLog(settings.log_dir)
    hub = Hub(settings.face_dir, event_log)

    async def phone_report() -> str:
        return format_status(await check_phone(settings.phone_host), hub.port)

    console = Console(
        hub,
        phone_check=phone_report,
        show_streams=args.show_streams,
        interactive=False if args.no_console else None,
        history_file=settings.log_dir / "console_history.txt",
    )
    hub.on_event = console.on_event
    await hub.start(settings.host, settings.port)

    print()
    print(f"  joii face:  http://localhost:{hub.port}")
    print()
    print(f"hub listening on {settings.host}:{hub.port} (websocket /ws), event log in {settings.log_dir}")
    print(await phone_report())
    print("Console disabled; Ctrl+C to stop." if args.no_console
          else "Type help for commands, phone to re-check the phone, quit or Ctrl+C to stop.")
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
    print("hub stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
