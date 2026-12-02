"""The brain process: hub, event bus, sensor bridge, reflexes, camera proxy and console, wired together."""

from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime

from .body.camera import CameraProxy
from .body.eventlog import EventLog
from .body.hub import Hub, wait_forever
from .body.phone import check_phone, format_status
from .body.sensors import PORT as SENSORSERVER_PORT, SRC as SENSORS_SRC, SensorBridge
from .bus import Bus
from .config import HubSettings
from .console import Console
from .reflex import (ReflexConfig, ReflexEngine, ReflexRunner, calibration_from_samples, load_calibration,
                     save_calibration)


class Brain:
    def __init__(self, settings: HubSettings, *, show_streams: bool = False, no_console: bool = False) -> None:
        self.settings = settings
        self.no_console = no_console
        self.event_log = EventLog(settings.log_dir)
        self.bus = Bus()
        self.camera = CameraProxy()
        self.hub = Hub(settings.face_dir, self.event_log, bus=self.bus, camera=self.camera)
        self._sensors_component = None
        self.bridge = SensorBridge(self.bus, on_connect=self._sensors_up, on_disconnect=self._sensors_down)

        self.calibration_path = settings.data_dir / "calibration.json"
        config = ReflexConfig()
        self.calibration = load_calibration(self.calibration_path)
        if self.calibration:
            config.apply_calibration(self.calibration)
        self.reflex_engine = ReflexEngine(config)
        self.reflexes = ReflexRunner(self.bus, self.reflex_engine, self.hub.send_command, self.hub.log)

        self.console = Console(
            self.hub, app=self, show_streams=show_streams,
            interactive=False if no_console else None,
            history_file=settings.log_dir / "console_history.txt",
        )
        self.hub.on_event = self.console.on_event
        self._tasks: list[asyncio.Task] = []

    # ---- lifecycle ----------------------------------------------------------------

    async def run(self) -> None:
        await self.hub.start(self.settings.host, self.settings.port)
        port = self.hub.port
        print()
        print(f"  joii face:  http://localhost:{port}")
        print()
        print(f"hub listening on {self.settings.host}:{port} (websocket /ws), event log in {self.settings.log_dir}")
        cal = (f"calibrated {self.calibration['when']} (|a| at rest {self.calibration['gravity']} m/s^2)"
               if self.calibration else "not calibrated (type calibrate with the phone lying still)")
        print(f"reflexes: on, {cal}")
        self._tasks = [asyncio.create_task(t) for t in (
            self.bridge.run(), self.reflexes.run(), self._print_derived())]
        print(await self.phone())
        print("Console disabled; Ctrl+C to stop." if self.no_console
              else "Type help for commands, phone to re-check the phone, quit or Ctrl+C to stop.")
        try:
            if self.no_console:
                await wait_forever()
            else:
                await self.console.run()
        finally:
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            await self.hub.stop()
            self.event_log.close()

    # ---- sensor bridge as a hub component --------------------------------------------

    def _sensors_up(self, caps: list[str]) -> None:
        self._sensors_component = self.hub.attach_local(
            f"{self.bridge.host}:{SENSORSERVER_PORT}", SENSORS_SRC, "phone", caps)

    def _sensors_down(self) -> None:
        if self._sensors_component is not None:
            self.hub.detach_local(self._sensors_component)
            self._sensors_component = None

    async def _print_derived(self) -> None:
        sub = self.bus.subscribe(kinds={"derived"})
        try:
            async for event in sub:
                t = datetime.fromtimestamp(event.ts / 1000).strftime("%H:%M:%S")
                data = " ".join(f"{k}={v}" for k, v in event.data.items() if v is not None)
                self.console.print(f"[{t}] * {event.name}  {data}")
        finally:
            sub.close()

    # ---- console commands ---------------------------------------------------------------

    async def phone(self) -> str:
        status = await check_phone(self.settings.phone_host)
        host = status.discovery.phone_host
        self.bridge.set_host(host)
        self.camera.set_host(host)
        await asyncio.sleep(0)  # let the bridge pick up the address
        return (format_status(status, self.hub.port)
                + f"\n  sensor bridge: {self.bridge.status_line()}"
                + f"\n  camera:       {self.camera.status_line()}")

    def sensors(self) -> str:
        conv = self.bridge.converter
        eng = self.reflex_engine
        if self.bridge.state != "streaming" or conv.accel is None:
            return f"sensors: {self.bridge.status_line()}"
        ax, ay, az = conv.accel
        gx, gy, gz = conv.gyro
        parts = [
            f"|a| {math.sqrt(ax * ax + ay * ay + az * az):.2f} m/s2",
            f"|gyro| {math.sqrt(gx * gx + gy * gy + gz * gz):.2f} rad/s",
            f"lux {conv.lux:.0f}" if conv.lux is not None else "lux ?",
            f"heading {conv.heading:.0f} deg" if conv.heading is not None else "heading ?",
            f"orientation {eng.orientation or '?'}",
            f"motion {eng.motion}",
            f"light {eng.light or '?'}",
        ]
        if conv.near is not None:
            parts.append(f"proximity {'near' if conv.near else 'far'}")
        return "sensors: " + ", ".join(parts)

    async def calibrate(self, seconds: float = 3.0) -> str:
        if self.bridge.state != "streaming":
            return f"can't calibrate: sensor bridge is {self.bridge.status_line()}"
        self.console.print(f"calibrating for {seconds:.0f} s: keep the phone lying still...")
        sub = self.bus.subscribe(names={"motion"}, kinds={"stream"})
        samples = []
        try:
            deadline = time.monotonic() + seconds
            while (left := deadline - time.monotonic()) > 0:
                try:
                    event = await asyncio.wait_for(sub.get(), left)
                except (TimeoutError, asyncio.TimeoutError):
                    break
                samples.append(dict(event.data))
        finally:
            sub.close()
        try:
            cal = calibration_from_samples(samples, seconds)
        except ValueError as err:
            return f"calibration failed: {err}"
        save_calibration(self.calibration_path, cal)
        self.reflex_engine.config.apply_calibration(cal)
        self.calibration = cal
        c = self.reflex_engine.config
        return (f"calibrated: |a| at rest {cal['gravity']} m/s2 (noise {cal['accel_std']}), "
                f"gyro {cal['gyro_mean']} rad/s; stillness thresholds now accel std < {c.still_accel_std:.2f}, "
                f"gyro < {c.still_gyro:.2f}; saved to {self.calibration_path}")

    def set_reflexes(self, on: bool) -> str:
        self.reflexes.set_reactions(on)
        return f"reflex reactions {'on' if on else 'off'} (derived events are still detected and printed)"

    def camera_status(self) -> str:
        s = self.camera.status()
        return f"camera: {self.camera.status_line()}  [frames {s['frames']}]"
