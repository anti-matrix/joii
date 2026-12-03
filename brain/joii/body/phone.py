"""Phone discovery and reachability probes for its apps (DroidCam, SensorServer).

Primary link: the home network. The phone is on the router's Wi-Fi, the PC on
the same router by Ethernet, and the phone's address is given by PHONE_HOST
(reserved in the router so it doesn't change).

Fallback: Samsung "USB tethering". The PC then sees an extra Ethernet adapter
("Remote NDIS based Internet Sharing Device") and the phone is that network's
default gateway. Tether addresses change whenever tethering is toggled or the
cable is replugged, so they are looked up, never stored.

Order: PHONE_HOST if it is set and the phone answers there; otherwise the
tether gateway, if a tether adapter exists. "Answers" means at least one probe
got a reply from the host (an open port or a refused connection); a host that
times out on both ports is unreachable.

On Windows the adapter list comes from .NET's NetworkInterface API, called
through PowerShell and returned as JSON: structured, independent of the display
language (`ipconfig` output is localized) and fast (under a second; the
Get-NetIPConfiguration cmdlet took about 6 s). No extra dependency.

Probes: DroidCam must answer HTTP on port 4747; SensorServer must have port
8080 open (its WebSocket server).
"""

from __future__ import annotations

import asyncio
import json
import re
import socket
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any

from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

DROIDCAM_PORT = 4747
SENSORSERVER_PORT = 8080
PROBE_TIMEOUT = 4.0  # seconds per probe (Windows retries a refused connect for about 2 s)

# Adapter descriptions that mean "a phone sharing its connection over USB".
TETHER_PATTERN = re.compile(r"remote ndis|rndis|internet sharing|usb tether", re.IGNORECASE)

# Every "Up" interface with its name, description, IPv4 addresses and IPv4 gateways.
POWERSHELL_QUERY = " ".join([
    "[System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()",
    "| Where-Object { $_.OperationalStatus -eq 'Up' }",
    "| ForEach-Object {",
    "  $p = $_.GetIPProperties();",
    "  [pscustomobject]@{",
    "    alias = $_.Name;",
    "    description = $_.Description;",
    "    ipv4 = @($p.UnicastAddresses | Where-Object { $_.Address.AddressFamily -eq 'InterNetwork' }"
    " | ForEach-Object { $_.Address.ToString() });",
    "    gateways = @($p.GatewayAddresses | Where-Object { $_.Address.AddressFamily -eq 'InterNetwork' }"
    " | ForEach-Object { $_.Address.ToString() })",
    "  } }",
    "| ConvertTo-Json -Depth 3 -Compress",
])

SET_PHONE_HOST_HINT = ("set PHONE_HOST to the phone's address on the home network (SensorServer shows it, "
                       "e.g. 192.168.0.4) in .env or with --phone-host, then type phone")
TETHER_HINT = ("or, as a fallback, turn on USB tethering on the phone (Settings > Connections > "
               "Mobile Hotspot and Tethering > USB tethering), then type phone")


@dataclass(frozen=True)
class Adapter:
    alias: str
    description: str
    ipv4: tuple[str, ...] = ()
    gateways: tuple[str, ...] = ()

    @property
    def is_tether(self) -> bool:
        return bool(TETHER_PATTERN.search(self.description))


@dataclass
class Discovery:
    """Result of the tether lookup (or of PHONE_HOST)."""
    phone_host: str | None = None
    source: str | None = None  # "PHONE_HOST" or "tether"
    adapter: Adapter | None = None  # the tether adapter, if one was found
    problem: str | None = None  # why there is no address, with a hint

    @property
    def pc_tether_ip(self) -> str | None:
        return self.adapter.ipv4[0] if self.adapter and self.adapter.ipv4 else None


@dataclass
class Probe:
    name: str
    port: int
    ok: bool
    state: str  # "ok", "closed", "no answer", "not http"
    hint: str | None = None

    @property
    def host_answered(self) -> bool:
        return self.state != "no answer"


@dataclass
class PhoneStatus:
    discovery: Discovery  # the address in use (or why there is none)
    probes: list[Probe] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # e.g. "PHONE_HOST not answering, using the tether"
    pc_ip: str | None = None  # the PC's address on the route to the phone (for the optional phone face)


# ---- tether lookup ------------------------------------------------------------

def _as_list(value: Any) -> list:
    # ConvertTo-Json turns one-element arrays into scalars and empty ones into null.
    if value is None:
        return []
    if isinstance(value, list):
        return [v for v in value if v]
    return [value] if value else []


def parse_adapters(raw_json: str) -> list[Adapter]:
    data = json.loads(raw_json) if raw_json.strip() else []
    items = data if isinstance(data, list) else [data]
    adapters = []
    for item in items:
        if not isinstance(item, dict):
            continue
        adapters.append(Adapter(
            alias=str(item.get("alias") or "?"),
            description=str(item.get("description") or ""),
            ipv4=tuple(str(a) for a in _as_list(item.get("ipv4"))),
            gateways=tuple(str(g) for g in _as_list(item.get("gateways"))),
        ))
    return adapters


def pick_tether(adapters: list[Adapter]) -> Discovery:
    """Choose the tether adapter and take its gateway as the phone's address."""
    tethers = [a for a in adapters if a.is_tether]
    for adapter in tethers:
        if adapter.gateways:
            return Discovery(phone_host=adapter.gateways[0], source="tether", adapter=adapter)
    if tethers:
        return Discovery(adapter=tethers[0], problem=(
            f"tether adapter '{tethers[0].alias}' has no gateway yet: wait a few seconds, then type phone "
            "(or toggle USB tethering off and on)"))
    return Discovery(problem="no USB tether adapter either")


def list_adapters_windows() -> list[Adapter]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", POWERSHELL_QUERY],
        capture_output=True, text=True, timeout=20, creationflags=flags,
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or f"PowerShell exited with {out.returncode}")
    return parse_adapters(out.stdout)


def find_tether() -> Discovery:
    """Look for the USB tether fallback (Windows only)."""
    if sys.platform != "win32":
        return Discovery(problem="USB tether lookup only works on Windows")
    try:
        return pick_tether(list_adapters_windows())
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as err:
        return Discovery(problem=f"could not list network adapters ({err})")


def local_ip_towards(host: str) -> str | None:
    """The PC's own address on the route to host. A UDP connect sends no packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((host, 9))
            return s.getsockname()[0]
    except OSError:
        return None


# ---- probes ----------------------------------------------------------------------

async def _connect(host: str, port: int, timeout: float):
    """Returns (reader, writer) or a state string: "closed" or "no answer"."""
    try:
        return await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except ConnectionRefusedError:
        return "closed"
    except (TimeoutError, asyncio.TimeoutError, OSError):
        return "no answer"


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass


async def probe_droidcam(host: str, port: int = DROIDCAM_PORT, timeout: float = PROBE_TIMEOUT) -> Probe:
    conn = await _connect(host, port, timeout)
    if isinstance(conn, str):
        hint = (f"open DroidCam on the phone (it listens on {port} while the app is open; "
                "if DroidCam shows another port, set CAMERA_PORT)"
                if conn == "closed" else None)
        return Probe("DroidCam", port, False, conn, hint)
    reader, writer = conn
    try:
        writer.write(f"GET / HTTP/1.0\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n".encode())
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout)
    except (TimeoutError, asyncio.TimeoutError, OSError):
        line = b""
    finally:
        await _close(writer)
    if line.startswith(b"HTTP/"):
        return Probe("DroidCam", port, True, "ok")
    return Probe("DroidCam", port, False, "not http",
                 f"port {port} is open but did not answer like DroidCam: restart DroidCam on the phone")


async def probe_sensorserver(host: str, port: int = SENSORSERVER_PORT, timeout: float = PROBE_TIMEOUT,
                             over_tether: bool = False) -> Probe:
    """A real WebSocket handshake on a path SensorServer doesn't serve: it answers with close
    code 4002 ("unsupported request"), which proves the server is SensorServer without
    starting any sensor. A bare TCP connect can't tell it from anything else on the port."""
    conn = await _connect(host, port, timeout)
    if isinstance(conn, str):
        hint = None
        if conn == "closed":
            hint = (f"open SensorServer and press Start (port {port}; if it shows another port, set "
                    "SENSOR_PORT); if it already shows this address, press Stop and Start again "
                    "(it binds once, when started)")
            if over_tether:
                hint += ("; over the tether, also enable \"Listen on 0.0.0.0\" in its settings "
                         "(otherwise it only listens on Wi-Fi)")
        return Probe("SensorServer", port, False, conn, hint)
    await _close(conn[1])
    try:
        async with ws_connect(f"ws://{host}:{port}/joii-probe", open_timeout=timeout,
                              close_timeout=1) as ws:
            await asyncio.wait_for(ws.recv(), timeout)
    except ConnectionClosed:
        return Probe("SensorServer", port, True, "ok")  # 4002, as expected
    except (OSError, TimeoutError, asyncio.TimeoutError, InvalidHandshake, InvalidURI):
        pass
    return Probe("SensorServer", port, False, "not sensorserver",
                 f"port {port} is open but did not answer like SensorServer: restart SensorServer")


async def probe_host(host: str, over_tether: bool = False, camera_port: int = DROIDCAM_PORT,
                     sensor_port: int = SENSORSERVER_PORT) -> list[Probe]:
    return list(await asyncio.gather(
        probe_droidcam(host, camera_port), probe_sensorserver(host, sensor_port, over_tether=over_tether)))


async def check_phone(phone_host: str | None = None, camera_port: int = DROIDCAM_PORT,
                      sensor_port: int = SENSORSERVER_PORT) -> PhoneStatus:
    """PHONE_HOST first; the USB tether gateway as fallback. Probes both apps on the chosen address."""
    notes: list[str] = []
    ports = {"camera_port": camera_port, "sensor_port": sensor_port}
    if phone_host:
        probes = await probe_host(phone_host, **ports)
        if any(p.host_answered for p in probes):
            return PhoneStatus(Discovery(phone_host, "PHONE_HOST"), probes, notes, local_ip_towards(phone_host))
        notes.append(f"PHONE_HOST {phone_host} is not answering (is the phone on the home Wi-Fi?)")

    tether = await asyncio.to_thread(find_tether)
    if tether.phone_host:
        if phone_host:
            notes.append(f"using the USB tether fallback at {tether.phone_host}")
        else:
            notes.append(f"PHONE_HOST is not set, so using the USB tether fallback at {tether.phone_host}; "
                         f"for the home network, {SET_PHONE_HOST_HINT}")
        probes = await probe_host(tether.phone_host, over_tether=True, **ports)
        return PhoneStatus(tether, probes, notes, tether.pc_tether_ip)

    if phone_host:
        # Nothing better: report PHONE_HOST as unreachable.
        tether_note = tether.problem or "no USB tether adapter"
        notes.append(f"no tether fallback: {tether_note}")
        return PhoneStatus(Discovery(phone_host, "PHONE_HOST"), probes, notes, local_ip_towards(phone_host))
    problem = f"PHONE_HOST is not set: {SET_PHONE_HOST_HINT}"
    if tether.adapter is not None and tether.problem:
        problem += f"; {tether.problem}"
    else:
        problem += f"; {TETHER_HINT}"
    return PhoneStatus(Discovery(problem=problem), [], notes)


# ---- report ----------------------------------------------------------------------

def format_status(status: PhoneStatus, hub_port: int | None = None) -> str:
    d = status.discovery
    lines = ["Phone"]
    for note in status.notes:
        lines.append(f"  note: {note}")
    if not d.phone_host:
        lines.append("  phone:        NOT FOUND")
        lines.append(f"    -> {d.problem}")
        return "\n".join(lines)

    origin = "home network, from PHONE_HOST" if d.source == "PHONE_HOST" else "USB tether gateway, fallback"
    lines.append(f"  phone:        {d.phone_host}  ({origin})")
    if d.source == "tether" and d.adapter:
        ip = f", PC {d.pc_tether_ip}" if d.pc_tether_ip else ""
        lines.append(f"  adapter:      {d.adapter.alias} ({d.adapter.description}{ip})")

    for p in status.probes:
        mark = "OK " if p.ok else "-- "
        where = f"http://{d.phone_host}:{p.port}" if p.name == "DroidCam" else f"port {p.port}"
        state = "reachable" if p.ok else {"closed": "not running (port closed)",
                                         "no answer": "no answer",
                                         "not http": "unexpected answer",
                                         "not sensorserver": "unexpected answer"}.get(p.state, p.state)
        lines.append(f"  {p.name + ':':<13} {mark}{state}  {where}")
        if p.hint:
            lines.append(f"    -> {p.hint}")

    if status.probes and not any(p.host_answered for p in status.probes):
        if d.source == "tether":
            lines.append(f"    -> the phone is not answering at {d.phone_host}: check the cable and that USB "
                         "tethering is still on, then type phone")
        else:
            lines.append(f"    -> the phone is not answering at {d.phone_host}: check that it is on the home "
                         "Wi-Fi with this address (reserved in the router), then type phone")
    if hub_port and status.pc_ip:
        lines.append(f"  phone face (optional): http://{status.pc_ip}:{hub_port}  "
                     "(needs the Brave flag and a firewall rule)")
    return "\n".join(lines)
