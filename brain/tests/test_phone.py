import asyncio
import json

import pytest
from websockets.asyncio.server import serve as ws_serve

from joii.body import phone
from joii.body.phone import (
    Adapter, Discovery, PhoneStatus, Probe, check_phone, format_status, parse_adapters, pick_tether,
    probe_droidcam, probe_sensorserver,
)

# What the PowerShell query printed on the dev PC with the phone tethered.
REAL_OUTPUT = json.dumps([
    {"alias": "Ethernet", "description": "Realtek PCIe GbE Family Controller",
     "ipv4": ["192.168.0.8"], "gateways": ["192.168.0.1"]},
    {"alias": "Ethernet 2", "description": "Remote NDIS based Internet Sharing Device",
     "ipv4": ["10.27.135.201"], "gateways": ["10.27.135.132"]},
    {"alias": "Loopback Pseudo-Interface 1", "description": "Software Loopback Interface 1",
     "ipv4": ["127.0.0.1"], "gateways": []},
    {"alias": "vEthernet (WSL (Hyper-V firewall))", "description": "Hyper-V Virtual Ethernet Adapter",
     "ipv4": ["172.17.224.1"], "gateways": []},
])

OK = [Probe("DroidCam", 4747, True, "ok"), Probe("SensorServer", 8080, True, "ok")]
CLOSED = [Probe("DroidCam", 4747, False, "closed"), Probe("SensorServer", 8080, False, "closed")]
SILENT = [Probe("DroidCam", 4747, False, "no answer"), Probe("SensorServer", 8080, False, "no answer")]


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


# ---- tether lookup ----------------------------------------------------------------

def test_real_output_finds_the_tethered_phone():
    d = pick_tether(parse_adapters(REAL_OUTPUT))
    assert d.phone_host == "10.27.135.132"
    assert d.source == "tether"
    assert d.adapter.alias == "Ethernet 2"
    assert d.pc_tether_ip == "10.27.135.201"


def test_home_ethernet_and_wsl_are_not_tethers():
    adapters = [a for a in parse_adapters(REAL_OUTPUT) if a.alias != "Ethernet 2"]
    d = pick_tether(adapters)
    assert d.phone_host is None and d.adapter is None


def test_powershell_json_quirks():
    # A single adapter comes out as an object, one-element arrays as scalars, empty ones as null.
    single = json.dumps({"alias": "Ethernet 5", "description": "Remote NDIS based Internet Sharing Device",
                         "ipv4": "10.0.0.2", "gateways": "10.0.0.1"})
    assert pick_tether(parse_adapters(single)).phone_host == "10.0.0.1"
    assert parse_adapters(json.dumps({"alias": "x", "description": "y", "ipv4": None, "gateways": None})) == [
        Adapter("x", "y", (), ())]
    assert parse_adapters("") == []


def test_tether_without_gateway_yet():
    d = pick_tether([Adapter("Ethernet 2", "Remote NDIS based Internet Sharing Device", ("10.0.0.2",), ())])
    assert d.phone_host is None and d.adapter is not None
    assert "no gateway yet" in d.problem


@pytest.mark.parametrize("description, is_tether", [
    ("Remote NDIS based Internet Sharing Device", True),
    ("Remote NDIS Compatible Device", True),
    ("SAMSUNG Mobile USB Remote NDIS Network Device", True),
    ("Realtek PCIe GbE Family Controller", False),
    ("Hyper-V Virtual Ethernet Adapter", False),
    ("Intel(R) Wi-Fi 6 AX201 160MHz", False),
])
def test_tether_pattern(description, is_tether):
    assert Adapter("a", description).is_tether is is_tether


def test_find_tether_reports_powershell_failure(monkeypatch):
    def boom():
        raise RuntimeError("no powershell")
    monkeypatch.setattr(phone, "list_adapters_windows", boom)
    monkeypatch.setattr(phone.sys, "platform", "win32")
    d = phone.find_tether()
    assert d.phone_host is None and "could not list" in d.problem


# ---- discovery order: PHONE_HOST first, tether fallback ---------------------------

@pytest.fixture
def fake_network(monkeypatch):
    """answers: host -> probe results; tether: what find_tether returns. Records probed hosts."""
    state = {"answers": {}, "tether": Discovery(problem="no USB tether adapter either"), "probed": [],
             "tether_looked_up": False}

    async def fake_probe_host(host, over_tether=False, camera_port=4747, sensor_port=8080):
        state["probed"].append((host, over_tether))
        state["ports"] = (camera_port, sensor_port)
        return state["answers"].get(host, SILENT)

    def fake_find_tether():
        state["tether_looked_up"] = True
        return state["tether"]

    monkeypatch.setattr(phone, "probe_host", fake_probe_host)
    monkeypatch.setattr(phone, "find_tether", fake_find_tether)
    monkeypatch.setattr(phone, "local_ip_towards", lambda host: "192.168.0.8")
    return state


TETHER = pick_tether(parse_adapters(REAL_OUTPUT))


def test_phone_host_answering_is_used_without_tether_lookup(fake_network):
    fake_network["answers"]["192.168.0.4"] = OK
    fake_network["tether"] = TETHER
    s = run(check_phone("192.168.0.4"))
    assert s.discovery.phone_host == "192.168.0.4" and s.discovery.source == "PHONE_HOST"
    assert not fake_network["tether_looked_up"]
    assert s.pc_ip == "192.168.0.8" and s.notes == []


def test_phone_host_with_apps_closed_still_counts_as_reachable(fake_network):
    fake_network["answers"]["192.168.0.4"] = CLOSED
    fake_network["tether"] = TETHER
    s = run(check_phone("192.168.0.4"))
    assert s.discovery.source == "PHONE_HOST"
    assert not fake_network["tether_looked_up"]


def test_phone_host_silent_falls_back_to_tether(fake_network):
    fake_network["tether"] = TETHER
    fake_network["answers"]["10.27.135.132"] = OK
    s = run(check_phone("192.168.0.4"))
    assert s.discovery.phone_host == "10.27.135.132" and s.discovery.source == "tether"
    assert fake_network["probed"] == [("192.168.0.4", False), ("10.27.135.132", True)]
    assert any("not answering" in n for n in s.notes)
    assert any("tether fallback" in n for n in s.notes)
    assert s.pc_ip == "10.27.135.201"


def test_phone_host_silent_and_no_tether(fake_network):
    s = run(check_phone("192.168.0.4"))
    assert s.discovery.phone_host == "192.168.0.4"
    assert s.probes == SILENT
    text = format_status(s)
    assert "not answering" in text and "home Wi-Fi" in text


def test_no_phone_host_uses_tether(fake_network):
    fake_network["tether"] = TETHER
    fake_network["answers"]["10.27.135.132"] = CLOSED
    s = run(check_phone(None))
    assert s.discovery.source == "tether"
    assert fake_network["probed"] == [("10.27.135.132", True)]


def test_nothing_found_hints_at_phone_host_then_tether(fake_network):
    s = run(check_phone(None))
    text = format_status(s)
    assert "NOT FOUND" in text
    assert "set PHONE_HOST" in text and "USB tethering" in text


# ---- probes against local servers -----------------------------------------------

def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_probes_closed_ports():
    port = _free_port()

    async def both():
        return await asyncio.gather(probe_droidcam("127.0.0.1", port),
                                    probe_sensorserver("127.0.0.1", port),
                                    probe_sensorserver("127.0.0.1", port, over_tether=True))

    d, s, t = run(both())
    assert (d.ok, d.state) == (False, "closed") and "open DroidCam" in d.hint
    assert (s.ok, s.state) == (False, "closed") and "press Start" in s.hint and "Stop and Start" in s.hint
    assert "0.0.0.0" not in s.hint and "Listen on 0.0.0.0" in t.hint
    assert d.host_answered and s.host_answered


def test_probes_open_ports():
    async def scenario():
        async def http(reader, writer):
            await reader.readline()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            writer.close()

        async def silent(reader, writer):
            await asyncio.sleep(5)
            writer.close()

        async def sensorserver(ws):
            # Like SensorServer: accept the handshake, then close 4002 for an unknown path.
            await ws.close(4002, "unsupported request")

        http_srv = await asyncio.start_server(http, "127.0.0.1", 0)
        silent_srv = await asyncio.start_server(silent, "127.0.0.1", 0)
        ws_srv = await ws_serve(sensorserver, "127.0.0.1", 0)
        try:
            hp = http_srv.sockets[0].getsockname()[1]
            sp = silent_srv.sockets[0].getsockname()[1]
            wp = ws_srv.sockets[0].getsockname()[1]
            assert (await probe_droidcam("127.0.0.1", hp)).ok
            assert (await probe_sensorserver("127.0.0.1", wp)).ok
            not_ss = await probe_sensorserver("127.0.0.1", sp, timeout=0.5)
            assert (not_ss.ok, not_ss.state) == (False, "not sensorserver") and not_ss.host_answered
            not_ss = await probe_sensorserver("127.0.0.1", hp, timeout=0.5)  # an HTTP server isn't it either
            assert not_ss.state == "not sensorserver"
            wrong = await probe_droidcam("127.0.0.1", sp, timeout=0.3)
            assert (wrong.ok, wrong.state) == (False, "not http")
        finally:
            http_srv.close()
            silent_srv.close()
            ws_srv.close()

    run(scenario())


def test_local_ip_towards_loopback():
    assert phone.local_ip_towards("127.0.0.1") == "127.0.0.1"


# ---- report ------------------------------------------------------------------------

def test_format_status_home_network_all_good():
    s = PhoneStatus(Discovery("192.168.0.4", "PHONE_HOST"), OK, [], "192.168.0.8")
    text = format_status(s, 8765)
    assert "192.168.0.4  (home network, from PHONE_HOST)" in text
    assert "DroidCam:     OK reachable  http://192.168.0.4:4747" in text
    assert "SensorServer: OK reachable  port 8080" in text
    assert "->" not in text
    assert "phone face (optional): http://192.168.0.8:8765" in text


def test_format_status_tether_fallback():
    s = PhoneStatus(TETHER, SILENT, ["PHONE_HOST 192.168.0.4 is not answering"], "10.27.135.201")
    text = format_status(s)
    assert "note: PHONE_HOST 192.168.0.4 is not answering" in text
    assert "USB tether gateway, fallback" in text
    assert "Ethernet 2 (Remote NDIS based Internet Sharing Device, PC 10.27.135.201)" in text
    assert "check the cable" in text


def test_configured_ports_are_probed(fake_network):
    fake_network["answers"]["192.168.0.4"] = SILENT
    run(check_phone("192.168.0.4", camera_port=4748, sensor_port=8081))
    assert fake_network["ports"] == (4748, 8081)


def test_probe_hints_name_the_configured_port():
    async def closed():
        import socket
        with socket.socket() as s:  # a free port that nothing listens on
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        return await phone.probe_droidcam("127.0.0.1", port, 5), await phone.probe_sensorserver("127.0.0.1", port, 5), port

    cam, sensors, port = run(closed())
    assert cam.state == "closed" and f"listens on {port}" in cam.hint and "CAMERA_PORT" in cam.hint
    assert sensors.state == "closed" and f"port {port}" in sensors.hint and "SENSOR_PORT" in sensors.hint
