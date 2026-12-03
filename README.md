# joii

joii is a small companion robot whose brain runs on a PC in Python. For now its senses come from an Android phone (camera through DroidCam, motion and light through SensorServer) and its face runs in a browser on the PC, where the mouse stands in for touch. The PC does all the thinking (reflexes, an unconscious cerebellum, an LLM as the conscious mind, memory and nightly dreams). Later an ESP32-based tracked robot becomes the body; the brain only speaks a body-agnostic JSON protocol over WebSocket, so it never depends on which body it is in.

## Repo layout

- `face/`: the face app, a static site (HTML, canvas, vanilla JS; no framework, no build step)
- `brain/`: the PC brain, a Python package named `joii` (the body hub works; the other layers are stubs for now)
- `tools/`: helper scripts (`make_icons.py` regenerates the app icons)

## Run the hub

The hub serves the face app and the body WebSocket on one port (default 8765), checks the phone, and opens a console in the same terminal. It needs Python 3.11+:

```sh
cd brain
python -m pip install -e .        # aiohttp (hub and camera stream), websockets (SensorServer client),
                                  # prompt_toolkit (console); add [dev] for pytest
python -m joii
```

Open **http://localhost:8765** in a browser on the PC: that's joii's face. It connects to the hub by itself. Click it for a tap, drag for a stroke, press and hold for a long press; the touches print in the console. Type `help` in the console, then try `face happy 0.7 curious 0.3`, `look 0.3 -0.2`, `say Hello`, `sleep`, `wake`, `clients` and `phone`. Up/down arrows recall history, Tab completes commands and emotions, and `quit` or Ctrl+C stops the hub.

**Sensors and reflexes.** With SensorServer running on the phone, the hub streams its motion, light and compass readings and reacts: picked up (surprised), shaken or dropped (scared), put down (neutral), dark (sleepy), light again (curious). These derived events print in the console as they happen. Console commands:

- `sensors`: one-line live summary (motion, lux, heading, orientation)
- `calibrate [seconds]`: with the phone lying still, records its resting baseline (saved to `data/calibration.json`, gitignored). Do this once per phone.
- `reflexes on|off`: turn the face reactions on or off while testing (events are still detected and printed)
- `camera`: camera stream status (connected, resolution, fps, rotation)
- `record <label> [seconds]`: records raw motion and light to `logs/traces/<label>-<time>.jsonl` (gitignored). It counts down 3 s (keep the phone lying still), says GO, then records the move for `seconds` (default 4). It also lists the reflex events the recording would produce.
- `replay <file|label|all>`: runs recorded traces through the reflexes and lists the events with their times, without the phone. A label replays its newest trace; `all` replays everything. The same works offline: `python -m joii.traces pickup`.

Shaking is recognised by oscillation (several quick back-and-forth swings), not by how hard the phone moves, so picking it up or carrying it isn't a shake.

**Camera preview.** In the dev panel, click "show camera" to see DroidCam's picture with its resolution and frame rate. DroidCam sends landscape frames; the preview turns them upright from the phone's orientation (upright, upside down, landscape left or right; lying flat keeps the last one). If it turns the wrong way, set `CAMERA_ROTATE` to 0, 90, 180 or 270 in `.env` (or `--camera-rotate`); `auto` is the default. The hub reads the phone's camera once and re-serves it at `http://localhost:8765/camera.mjpg` (DroidCam's free version allows one viewer, so nothing else should connect to the phone directly). It's off by default to save CPU, shows "camera offline" when DroidCam isn't reachable, and recovers by itself.

Options: `--port`, `--host`, `--phone-host`, `--camera-rotate`, `--log-dir`, `--no-console` (see `python -m joii --help`), or `JOII_HUB_PORT`, `JOII_HUB_HOST`, `PHONE_HOST` and `CAMERA_ROTATE` in `.env` (command-line flags win, then environment variables, then `.env`). Every message in and out is logged to `logs/YYYY-MM-DD.jsonl` (gitignored), along with each reflex event and a few seconds of raw sensor data around it.

Tests: `cd brain` then `python -m pytest`. Face tests (Node 18+, no packages): `node --test "face/tests/*.test.mjs"` from the repo root.

The face app also runs without a brain from any static server, e.g. `python -m http.server 8000 -d face`, for working on the face alone. Dev panel: the faint dot in the top-right corner, or a three-finger tap on a touchscreen.

## Network setup

The phone is a pure sensor feed on the home network: it's on the router's Wi-Fi, and the PC is on the same router by Ethernet.

1. **Phone on the home Wi-Fi.** Connect the phone to the router's Wi-Fi.
2. **Reserve the phone's address in the router.** In the router's DHCP or LAN settings, add a reservation for the phone so it always gets the same address (e.g. `192.168.0.4`; SensorServer shows the phone's current address). The menu name depends on the router. Android may use a randomized MAC address per network; if the reservation doesn't stick, set the phone's Wi-Fi privacy option for that network to use the device MAC.
3. **Set `PHONE_HOST`.** Copy `.env.example` to `.env` (if you haven't) and set `PHONE_HOST=192.168.0.4`.
4. **Start the phone apps.** Open DroidCam (camera, port 4747) and SensorServer, and press Start in SensorServer (WebSocket, port 8080).
   SensorServer picks its network address once, when you press Start. If the hub says port 8080 is closed while the app shows it running (e.g. it was started while USB tethering was on, or before the phone joined the Wi-Fi), press **Stop and then Start** again on the current network.
5. **Run the hub** (`cd brain`, `python -m joii`). The startup status shows whether the phone, DroidCam and SensorServer are reachable, with a hint for anything that isn't. After changing something on the phone, type `phone` to check again.
6. **Open http://localhost:8765** on the PC.

### Fallback: USB tethering

If the home network isn't available, link the phone by cable:

1. Plug the phone into the PC and turn on **USB tethering** (Settings > Connections > Mobile Hotspot and Tethering). Windows adds a network adapter ("Remote NDIS based Internet Sharing Device") and the phone becomes its gateway.
2. Turn **mobile data off** on the phone during the session, so Windows doesn't send internet traffic through the phone.
3. In SensorServer's settings, enable **Listen on 0.0.0.0** (all interfaces); by default it only listens on its Wi-Fi address, so the tether can't reach it. Then press Stop and Start.
4. Run the hub. If `PHONE_HOST` doesn't answer (or isn't set), it finds the phone as the tether's gateway by itself. Tether addresses change whenever tethering is toggled or the cable is replugged; type `phone` to look again.

### Optional: the face on the phone

The face can also run on the phone instead of the PC. Open `http://<pc-address>:8765` in Brave on the phone (the PC's home-network address, e.g. `http://192.168.0.8:8765`; the hub prints it as "phone face"). Then:

- **Firewall:** the phone must be able to reach the PC. Set the PC's network to the Private profile (Settings > Network & internet > Ethernet > your network) and allow Python on private networks when Windows asks, or run this once in an administrator PowerShell:

  ```powershell
  New-NetFirewallRule -DisplayName "joii hub (TCP 8765)" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow -Profile Private
  ```

  Over the tether fallback, mark the tether network as Private too.
- **Secure context:** Screen Wake Lock, the Battery API and installing to the home screen need it. On the phone, open `brave://flags/#unsafely-treat-insecure-origin-as-secure`, enable it, type the PC's address with port (e.g. `http://192.168.0.8:8765`) and tap Relaunch. If that isn't enough, the fallback is HTTPS on the hub with an mkcert certificate and mkcert's CA installed on the phone.

Only the face running on the phone reports the phone's battery; the face on the PC never reports a battery, because the PC's battery isn't joii's.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
