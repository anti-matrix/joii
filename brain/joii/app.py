"""The brain process: hub, event bus, sensor bridge, reflexes, camera, vision, hearing, attention
and console, wired together."""

from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime

from .attention import AttentionEngine, AttentionRunner
from .body.audio import Hearing, describe_devices, input_devices
from .body.camera import CameraProxy
from .body.eventlog import EventLog
from .body.hub import Hub, wait_forever
from .body.phone import check_phone, format_status
from .body.sensors import SRC as SENSORS_SRC, SensorBridge
from .body.vision import Vision
from .bus import Bus
from .config import HubSettings
from .console import Console
from .reflex import (ReflexConfig, ReflexEngine, ReflexRunner, calibration_from_samples, load_calibration,
                     save_calibration)
from .traces import RECORDED, describe_replay, find_traces, read_trace, replay, replay_config, trace_path, \
    write_trace

COUNTDOWN_S = 3


class Brain:
    def __init__(self, settings: HubSettings, *, show_streams: bool = False, no_console: bool = False) -> None:
        self.settings = settings
        self.no_console = no_console
        self.event_log = EventLog(settings.log_dir)
        self.bus = Bus()
        # The hub is DroidCam's only reader, always on: vision and the preview share the frames.
        self.camera = CameraProxy(rotate=settings.camera_rotate, facing=settings.camera_facing,
                                  port=settings.camera_port, keep_on=True)
        self.hub = Hub(settings.face_dir, self.event_log, bus=self.bus, camera=self.camera,
                       senses=self.senses)
        self._sensors_component = None
        self.bridge = SensorBridge(self.bus, port=settings.sensor_port,
                                   on_connect=self._sensors_up, on_disconnect=self._sensors_down)

        self.calibration_path = settings.data_dir / "calibration.json"
        self.traces_dir = settings.log_dir / "traces"
        config = ReflexConfig()
        self.calibration = load_calibration(self.calibration_path)
        if self.calibration:
            config.apply_calibration(self.calibration)
        self.reflex_engine = ReflexEngine(config)
        self.reflexes = ReflexRunner(self.bus, self.reflex_engine, self.hub.send_command, self.hub.log)

        self.attention = AttentionRunner(self.bus, AttentionEngine(), self.hub.send_command, self.hub.log)
        self.vision = Vision(self.bus, self.camera, fps=settings.vision_fps, log_event=self.hub.log,
                             on_frame=self.attention.on_frame)
        self.hearing = Hearing(self.bus, device=settings.mic_device, log_event=self.hub.log)
        self.snapshots_dir = settings.log_dir / "snapshots"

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
        print(f"camera: {self.camera.rotation_text()}; vision target {self.settings.vision_fps:g} fps"
              + (f"; NO FACE DETECTOR: {self.vision.detector_error}" if self.vision.detector_error else ""))
        print("hearing: " + ("off (MIC_DEVICE=off)" if not self.hearing.enabled
                             else f"mic {self.settings.mic_device or 'system default'} (type mics to list)"))
        self.camera.start()
        self._tasks = [asyncio.create_task(t) for t in (
            self.bridge.run(), self.reflexes.run(), self._print_derived(),
            self.vision.run(), self.hearing.run(), self.attention.run())]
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
            f"{self.bridge.host}:{self.bridge.port}", SENSORS_SRC, "phone", caps)

    def _sensors_down(self) -> None:
        if self._sensors_component is not None:
            self.hub.detach_local(self._sensors_component)
            self._sensors_component = None

    async def _print_derived(self) -> None:
        sub = self.bus.subscribe(kinds={"derived"})
        try:
            async for event in sub:
                if event.name == "orientation":
                    self.camera.set_orientation(event.data.get("state"))
                t = datetime.fromtimestamp(event.ts / 1000).strftime("%H:%M:%S")
                data = " ".join(f"{k}={v}" for k, v in event.data.items() if v is not None)
                self.console.print(f"[{t}] * {event.name}  {data}")
        finally:
            sub.close()

    # ---- console commands ---------------------------------------------------------------

    async def phone(self) -> str:
        s = self.settings
        status = await check_phone(s.phone_host, camera_port=s.camera_port, sensor_port=s.sensor_port)
        host = status.discovery.phone_host
        self.bridge.set_host(host)
        self.camera.set_host(host)
        await asyncio.sleep(0)  # let the bridge pick up the address
        return (format_status(status, self.hub.port)
                + f"\n  ports:        DroidCam {s.camera_port} (CAMERA_PORT), "
                  f"SensorServer {s.sensor_port} (SENSOR_PORT)"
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
        self.attention.reactions_on = on
        return (f"reflex reactions {'on' if on else 'off'}, eyes follow included "
                "(derived events are still detected and printed)")

    def camera_status(self) -> str:
        s = self.camera.status()
        return f"camera: {self.camera.status_line()}  [frames {s['frames']}]"

    # ---- senses -----------------------------------------------------------------------------

    def senses(self) -> dict:
        """What vision and hearing perceive right now (the hub serves it at /senses.json)."""
        return {"vision": self.vision.status(), "hearing": self.hearing.status()}

    def vision_status(self) -> str:
        line = self.vision.status_line()
        faces = self.vision.status()["faces"]
        if faces:
            line += "\n  " + "  ".join(f"face at x={f['x'] + f['w'] / 2:.2f} y={f['y'] + f['h'] / 2:.2f} "
                                         f"size {f['w']:.2f} (score {f['score']:.2f})" for f in faces)
        return line

    def hearing_status(self) -> str:
        return self.hearing.status_line()

    def mics(self) -> str:
        try:
            devices = input_devices()
        except OSError as err:
            return f"mics: can't list audio devices ({err})"
        return describe_devices(devices, self.hearing.device if self.hearing.state == "listening" else None)

    def snapshot(self) -> str:
        path = self.vision.snapshot(self.snapshots_dir)
        if path is None:
            return "snapshot: no frame yet (is the camera streaming? type camera)"
        return f"snapshot saved: {path} (upright, as vision sees it)"

    # ---- traces ---------------------------------------------------------------------------

    async def record(self, label: str, seconds: float = 4.0) -> str:
        """Record motion and light: a countdown with the phone still, then `seconds` of the move."""
        if self.bridge.state != "streaming":
            return f"can't record: sensor bridge is {self.bridge.status_line()}"
        sub = self.bus.subscribe(names=set(RECORDED), kinds={"stream"}, maxsize=100_000)
        started = time.time()
        try:
            self.console.print(f"recording '{label}': keep the phone still for the countdown")
            for n in range(COUNTDOWN_S, 0, -1):
                self.console.print(f"  {n}...")
                await asyncio.sleep(1)
            go_ts = int(time.time() * 1000)
            self.console.print(f"  GO: {label} now ({seconds:.0f} s)")
            whole, rest = int(seconds), seconds - int(seconds)
            for left in range(whole, 0, -1):
                await asyncio.sleep(1)
                if left > 1:
                    self.console.print(f"  {left - 1}...")
            await asyncio.sleep(rest + 0.2)  # the last readings still on their way
            events = []
            while sub.pending():
                events.append(sub.get_nowait())
        finally:
            sub.close()
        motion = sum(1 for e in events if e.name == "motion")
        if motion < 10:
            return f"recording failed: only {motion} motion samples arrived (is the sensor bridge streaming?)"
        path = trace_path(self.traces_dir, label, started)
        write_trace(path, {"label": label, "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)),
                           "go_ts": go_ts, "seconds": seconds, "countdown_s": COUNTDOWN_S,
                           "calibration": self.calibration}, events)
        light = len(events) - motion
        dropped = f", {sub.dropped} dropped" if sub.dropped else ""
        trace = read_trace(path)
        return (f"  stop. saved {path} ({motion} motion, {light} light{dropped})\n"
                + describe_replay(trace, replay(trace, replay_config(trace, self.calibration))))

    def replay(self, target: str) -> str:
        paths = find_traces(target, self.traces_dir)
        if not paths:
            return f"replay: no trace matches {target!r} in {self.traces_dir}"
        out = []
        for path in paths:
            try:
                trace = read_trace(path)
            except (OSError, ValueError, KeyError) as err:
                out.append(f"{path.name}: can't read it ({err})")
                continue
            out.append(describe_replay(trace, replay(trace, replay_config(trace, self.calibration))))
        return "\n".join(out)
