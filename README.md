# joii

joii is a small companion robot whose brain runs on a PC in Python. For now its senses come from an Android phone (camera through DroidCam, motion and light through SensorServer) and its face runs in a browser on the PC, where the mouse stands in for touch. The PC does all the thinking (reflexes, an unconscious cerebellum, an LLM as the conscious mind, memory and nightly dreams). Later an ESP32-based tracked robot becomes the body; the brain only speaks a body-agnostic JSON protocol over WebSocket, so it never depends on which body it is in.

## Repo layout

- `face/`: the face app, a static site (HTML, canvas, vanilla JS; no framework, no build step)
- `brain/`: the PC brain, a Python package named `joii` (the hub, sensors, reflexes, vision and hearing work; the higher layers are stubs for now)
- `tools/`: helper scripts (`make_icons.py` regenerates the app icons)

## Run the hub

The hub serves the face app and the body WebSocket on one port (default 8765), checks the phone, and opens a console in the same terminal. It needs Python 3.11+:

```sh
cd brain
python -m pip install -e .        # aiohttp (hub and camera stream), websockets (SensorServer client),
                                  # prompt_toolkit (console), opencv-python and numpy (vision),
                                  # sounddevice and webrtcvad-wheels (hearing); add [dev] for pytest
python -m joii
```

Open **http://localhost:8765** in a browser on the PC: that's joii's face. It connects to the hub by itself. Click it for a tap, drag for a stroke, press and hold for a long press; the touches print in the console. Type `help` in the console, then try `face happy 0.7 curious 0.3`, `look 0.3 -0.2`, `say Hello`, `sleep`, `wake`, `clients` and `phone`. Up/down arrows recall history, Tab completes commands and emotions, and `quit` or Ctrl+C stops the hub.

**Sensors and reflexes.** With SensorServer running on the phone, the hub streams its motion, light and compass readings and reacts: picked up (surprised), shaken or dropped (scared), a gentle shake (playful: happy and curious), put down (neutral), dark (drowsy), light again (curious). These derived events print in the console as they happen. Console commands:

- `sensors`: one-line live summary (motion, lux, heading, orientation)
- `calibrate [seconds]`: with the phone lying still, records its resting baseline (saved to `data/calibration.json`, gitignored). Do this once per phone.
- `reflexes on|off`: turn the face reactions on or off while testing (events are still detected and printed)
- `camera`: camera stream status (connected, resolution, fps, rotation, mirroring)
- `vision`: vision fps, time per frame, CPU use, the faces it sees and the motion
- `hearing`: sound level, ambient level, voice activity, the microphone in use
- `mics`: the PC's microphones (pick one with `MIC_DEVICE` or `--mic`)
- `snapshot`: saves the current frame, upright, to `logs/snapshots/` (gitignored), for debugging
- `record <label> [seconds]`: records raw motion and light to `logs/traces/<label>-<time>.jsonl` (gitignored). It counts down 3 s (keep the phone lying still), says GO, then records the move for `seconds` (default 4). It also lists the reflex events the recording would produce.
- `replay <file|label|all>`: runs recorded traces through the reflexes and lists the events with their times, without the phone. A label replays its newest trace; `all` replays everything. The same works offline: `python -m joii.traces pickup`.

Shaking is recognised by oscillation (several quick back-and-forth swings), not by how hard the phone moves, so picking it up or carrying it isn't a shake. A softer, quicker oscillation is a gentle shake (provisional thresholds until the calibration traces are recorded).

**Eyes.** The hub reads DroidCam all the time while it runs, and vision looks at up to 20 frames a second (`VISION_FPS`). It turns each frame upright (and mirrors the front camera's), finds faces with OpenCV's YuNet model (`brain/joii/models/`, MIT licence) and measures motion by frame differencing. While a face is visible joii's eyes follow the largest one, smoothly; when it's gone they return to the centre and the idle drift resumes. With nobody in view, something moving gets a brief glance. Someone appearing after a while alone gets a quick happy, curious face. Events: `face_appeared`, `face_lost` (after 0.7 s without a face, so a missed detection doesn't flicker), and the low-rate streams `faces` and `visual_motion`.

**Hearing.** The PC microphone gives the sound level, an ambient level that adapts (a fan or rain becomes normal after a while), voice activity (WebRTC's VAD) and loud sounds. Events: `voice_start`, `voice_end`, `loud_sound` and the `sound_level` stream. joii startles at a loud sound, looks attentive when you talk while it sees you, and gets sleepy when it's dark and quiet for a minute (darkness alone only makes it drowsy). No speech to text yet, and nothing from the microphone is saved: only the events go to the log. `MIC_DEVICE=off` turns hearing off.

**Camera facing.** joii uses DroidCam's **front** camera by default (`CAMERA_FACING=front`), since the phone stands with its screen toward you. The front camera's picture is mirrored, like a mirror: move to your right and you move right in the preview, and joii's eyes follow you that way. If DroidCam uses the back camera, set `CAMERA_FACING=back`. To check the camera setup: hold the phone upright with its screen toward you, open the preview, and raise your right hand. In the preview your head should be up, and your hand should appear on the right, as in a mirror. Then turn the phone to landscape and back: the picture should stay upright. If it's upside down or sideways, note the phone's orientation (`sensors`) and set `CAMERA_ROTATE` to fix it.

**Camera preview.** In the dev panel, click "show camera" to see DroidCam's picture with its resolution and frame rate, the face boxes (green), the motion region (dashed amber) and the vision fps and CPU. Below it, the hearing meter shows the sound level, the ambient level (amber tick) and a voice light. DroidCam sends landscape frames; the preview and vision turn them upright from the phone's orientation (upright, upside down, landscape left or right; lying flat keeps the last one). If they turn the wrong way, set `CAMERA_ROTATE` to 0, 90, 180 or 270 in `.env` (or `--camera-rotate`); `auto` is the default. The hub is DroidCam's only reader and re-serves the picture at `http://localhost:8765/camera.mjpg` (DroidCam's free version allows one viewer, so nothing else should connect to the phone directly). The preview is off by default; it shows "camera offline" when DroidCam isn't reachable and recovers by itself.

Options: `--port`, `--host`, `--phone-host`, `--camera-port`, `--sensor-port`, `--camera-facing`, `--camera-rotate`, `--vision-fps`, `--mic`, `--log-dir`, `--no-console` (see `python -m joii --help`), or `JOII_HUB_PORT`, `JOII_HUB_HOST`, `PHONE_HOST`, `CAMERA_PORT` (default 4747), `SENSOR_PORT` (default 8080), `CAMERA_FACING`, `CAMERA_ROTATE`, `VISION_FPS` and `MIC_DEVICE` in `.env` (command-line flags win, then environment variables, then `.env`). Use the port settings if DroidCam or SensorServer show a different port; the startup status lists the ports in use. Every message in and out is logged to `logs/YYYY-MM-DD.jsonl` (gitignored), along with each reflex event and a few seconds of raw sensor data around it.

Tests: `cd brain` then `python -m pytest`. Face tests (Node 18+, no packages): `node --test "face/tests/*.test.mjs"` from the repo root.

The face app also runs without a brain from any static server, e.g. `python -m http.server 8000 -d face`, for working on the face alone. Dev panel: the faint dot in the top-right corner, or a three-finger tap on a touchscreen.

## Network setup

The phone is a pure sensor feed on the home network: it's on the router's Wi-Fi, and the PC is on the same router by Ethernet.

1. **Phone on the home Wi-Fi.** Connect the phone to the router's Wi-Fi.
2. **Reserve the phone's address in the router.** In the router's DHCP or LAN settings, add a reservation for the phone so it always gets the same address (e.g. `192.168.0.4`; SensorServer shows the phone's current address). The menu name depends on the router. Android may use a randomized MAC address per network; if the reservation doesn't stick, set the phone's Wi-Fi privacy option for that network to use the device MAC.
3. **Set `PHONE_HOST`.** Copy `.env.example` to `.env` (if you haven't) and set `PHONE_HOST=192.168.0.4`.
4. **Start the phone apps.** Open DroidCam (camera, port 4747; switch it to the front camera) and SensorServer, and press Start in SensorServer (WebSocket, port 8080). Other ports: set `CAMERA_PORT` / `SENSOR_PORT`.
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
