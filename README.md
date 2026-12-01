# joii

joii is a small companion robot whose brain runs on a PC in Python and whose body, for now, is an Android phone: the phone shows joii's face, feels touches and reports its senses, while the PC does all the thinking (reflexes, an unconscious cerebellum, an LLM as the conscious mind, memory and nightly dreams). Later the phone will be replaced by an ESP32-based tracked robot; the brain only speaks a body-agnostic JSON protocol over WebSocket, so it never depends on which body it is in.

## Repo layout

- `face/`: the face app, a static site (HTML, canvas, vanilla JS; no framework, no build step)
- `brain/`: the PC brain, a Python package named `joii` (the body hub works; the other layers are stubs for now)
- `tools/`: helper scripts (`make_icons.py` regenerates the app icons)

## Run the hub

The hub serves the face app and the body WebSocket on one port (default 8765) and opens a console in the same terminal. It needs Python 3.11+ and `websockets`:

```sh
cd brain
python -m pip install "websockets>=14"
python -m joii
```

It prints the addresses to open, for example `http://192.168.0.8:8765/`. Open that address in Brave on the phone (or any browser on the PC); the page connects back to the hub by itself (WebSocket at `/ws`), no settings needed. Then type `help` in the console. Try `face happy 0.7 curious 0.3`, `look 0.3 -0.2`, `say Hello`, `vibrate 80`, `sleep`, `wake` and `clients`. Touches on the phone print in the console.

Options: `--port`, `--host`, `--log-dir`, `--no-console` (see `python -m joii --help`), or `JOII_HUB_PORT` / `JOII_HUB_HOST` in `.env`. Every message in and out is logged to `logs/YYYY-MM-DD.jsonl` (gitignored).

Tests: `cd brain` then `python -m pytest` (needs `pytest`; `pip install -e ".[dev]"` installs both).

The face app also runs without a brain from any static server, e.g. `python -m http.server 8000 -d face`, for working on the face alone.

Dev panel: tap the faint dot in the top-right corner, or tap with three fingers.

## Network setup

The phone and the PC must be on the same Wi-Fi network.

**Fixed PC address.** Give the PC a DHCP reservation in the router, so its LAN address (e.g. `192.168.0.8`) never changes and the address you open on the phone keeps working. Find the PC's MAC address with `ipconfig /all` (the "Physical Address" of the Wi-Fi or Ethernet adapter that has the `192.168.x.x` address; ignore virtual adapters such as `172.x` ones from WSL or Hyper-V), then add a reservation for it under the router's DHCP or LAN settings. The exact menu depends on the router.

**Secure context in Brave.** Screen Wake Lock, the Battery API and installing to the home screen only work on secure origins, and a plain `http://` LAN address is not one. Brave can treat the hub's address as secure:

1. On the phone, open `brave://flags/#unsafely-treat-insecure-origin-as-secure`.
2. Enable the flag and type the hub's address in its text box, e.g. `http://192.168.0.8:8765` (scheme, address and port, no path).
3. Tap Relaunch.

If that isn't enough, the fallback is HTTPS on the hub with an mkcert certificate and mkcert's CA installed on the phone. If touch, vibration or battery reads still fail, turn Brave Shields off for the address.

**Windows firewall.** The first time the hub starts, Windows asks whether to allow Python on networks: allow it on **private** networks, and make sure your Wi-Fi is set to the Private profile (Settings > Network & internet > Wi-Fi > your network). If you missed the prompt, run this once in an administrator PowerShell:

```powershell
New-NetFirewallRule -DisplayName "joii hub (TCP 8765)" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow -Profile Private
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
