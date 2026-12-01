# joii

joii is a small companion robot whose brain runs on a PC in Python and whose body, for now, is an Android phone: the phone shows joii's face, feels touches and reports its senses, while the PC does all the thinking (reflexes, an unconscious cerebellum, an LLM as the conscious mind, memory and nightly dreams). Later the phone will be replaced by an ESP32-based tracked robot; the brain only speaks a body-agnostic JSON protocol over WebSocket, so it never depends on which body it is in.

## Repo layout

- `face/`: the face app, a static site (HTML, canvas, vanilla JS; no framework, no build step)
- `brain/`: the PC brain, a Python package named `joii` (stubs for now)
- `tools/`: helper scripts (`make_icons.py` regenerates the app icons)

## Run the face app locally

The face app uses ES modules, so it must be served over HTTP (opening `index.html` as a file will not work). From the repo root:

```sh
python -m http.server 8000 --bind 0.0.0.0 -d face
```

Then open http://localhost:8000 on the PC. To look at it on a phone on the same Wi-Fi, find the PC's LAN address (`ipconfig` on Windows, the "IPv4 Address" line) and open `http://<that address>:8000` on the phone. Windows may ask to allow Python through the firewall the first time; allow it on private networks.

Over plain `http://` on the LAN, the browser disables HTTPS-only features (screen wake lock, home-screen install, possibly vibration and battery). Everything else works. The full experience needs HTTPS, which the Vercel deployment will provide.

Dev panel: tap the faint dot in the top-right corner, or tap with three fingers.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
