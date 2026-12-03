# joii work log

A running log of every work session, newest first. Updated at the end of each session, before the final commit.

---

## Pending

- Record the calibration traces (8 labels × 3, as listed in the milestone 3 session) when a recalibration is needed; then tune on them, commit a sample as fixtures and make test_real_traces.py pass. gentle_shake becomes its own reflex event (playful nudge, curious/playful face), separate from shaken (scared). (The event exists since session 7 with provisional thresholds; only the tuning waits for the recordings.)

---

## 2026-12-03 (session 7): Milestone 4a (eyes: detection and tracking) and raw hearing

**Done**
- Task 0: a Pending section (above). New reflex `gentle_shake`: the shake detector's swing counting became a reusable `SwingCounter`, run at the shaken amplitude and at a gentle one (5 reversals within 1 s, swings beyond 1.5 m/s^2 and all below the shaken amplitude; not within 1.5 s after a shake). Reaction: happy 0.6 + curious 0.4, back to neutral after 2 s. `test_real_traces.py` now expects `gentle_shake` (and no `shaken`) for that label.
- Ports: `--camera-port` / `CAMERA_PORT` (4747) and `--sensor-port` / `SENSOR_PORT` (8080), used by the probes, the camera proxy and the sensor bridge; the hints and the startup status name the ports in use.
- Camera: `CAMERA_FACING` (front/back, default front). The front camera's rotation table (upright 270, landscape_left 0, upside_down 90, landscape_right 180) and mirroring after turning, in the preview (CSS) and in vision (OpenCV). The hub is DroidCam's only reader and keeps it always on; vision takes frames with `next_frame()`, skipping when behind.
- Vision (`body/vision.py`): decode at half size, `upright()` (turn, then mirror), YuNet face detection (OpenCV DNN, CPU, model committed in `brain/joii/models/` with its MIT licence), motion by frame differencing, `FaceTracker` (`face_appeared`; `face_lost` after a 0.7 s grace; `faces` and `visual_motion` streams at 2 Hz), a meter for real fps, ms per frame and the process's CPU. The detector is pluggable; `onnx_providers()`/`onnx_session()` prepare ONNX Runtime with DirectML then CPU for 4c, with no dependency added.
- Attention reflexes (`attention.py`, pure engine + runner): eyes follow the largest face (exponential smoothing 0.2 s, sent only on a 0.04 change, at most 10/s); back to centre 1 s after `face_lost`; glance at motion when nobody is visible; greeting after 30 s alone (cooldown 120 s); startle on `loud_sound`; attentive (curious) on `voice_start` with a face visible; sleepy when dark and quiet for 60 s.
- Hearing (`body/audio.py`): PC mic in 30 ms frames at 16 kHz (48 kHz fallback), dBFS level, ambient level (fast down 2 s, slow up 30 s), WebRTC VAD with hysteresis (`voice_start`, `voice_end`), `loud_sound` on the rising edge 25 dB above ambient, `sound_level` stream at 5 Hz. `--mic` / `MIC_DEVICE` (index, part of a name, or off). Nothing is recorded.
- Hub: `/senses.json` (vision and hearing status). Dev panel: face boxes, motion region and vision fps/CPU over the preview; audio meter with ambient tick and voice light (new `face/js/senses.js`).
- Console: `vision`, `hearing`, `mics`, `snapshot` (to `logs/snapshots/`, gitignored); `reflexes on|off` also covers the attention reactions.
- Spec v0.6 (local): milestone 4 split into 4a/4b/4c; all of the above recorded. README and `.env.example` updated.
- Tests: 256 Python pass (1 skipped until real traces exist), 5 JS pass. New: `test_vision.py` (rotation and mirroring for every angle, decoding, motion, grace logic, streams, meter, a runner end to end), `test_attention.py`, `test_audio.py` (ambient, loud, VAD event logic on synthetic audio).
- Checked live: a fake DroidCam sent a face picture in the front sensor's orientation (sideways, unmirrored); the hub turned and mirrored it, YuNet found the face, `face_appeared` printed, the eyes followed it, and headless Edge showed the box on the face in the upright, mirrored preview. The real PC microphone opened at 16 kHz.

**Measured** (fake 640x480 stream at 25 fps, this PC): vision 19.8 to 20 fps at the 20 fps target, about 15 ms of work per frame (YuNet about 13 ms on one core at 240x320), the whole brain process (camera proxy, vision, mic, hub) 22 to 36% of one core.

**Commits**
- The commit that adds this entry ("Milestone 4a: eyes (YuNet faces, motion, eyes follow) and raw hearing").

**Decisions**
- YuNet instead of MediaPipe (the user's pick this session; MediaPipe on Python 3.14 only works through its Tasks API with a separate model download). The earlier downloaded `data/models/blaze_face_short_range.tflite` (gitignored) is unused.
- WebRTC VAD (`webrtcvad-wheels`, prebuilt for Python 3.14): no model, no torch, well under 1 ms a frame. Silero is better but needs onnxruntime or torch.
- `visual_motion`, not `motion`: that name is taken by the accelerometer stream.
- Detection at a longer side of 320 px on one thread: upscaling the 240x320 portrait frame to 320 wide cost 25 ms; fitting it costs 13 ms. One thread uses the least CPU per frame.
- `loud_sound` fires on the rising edge only and needs -25 dBFS: in the first version ordinary talking near the mic counted as loud, and a noise that started and stayed fired every 2 s.
- The dark reflex alone now makes joii drowsy (sleepy 0.5); darkness plus 60 s of silence makes it fully sleepy (`sleepy` event).
- Vision gives attention every frame by callback (eyes need 20 Hz), while the bus `faces` stream stays at 2 Hz as asked.

**Open issues / next**
- Test on the phone: DroidCam on the front camera; check rotation and mirroring (README, "Camera facing"); check the eyes follow you; the greeting, glance, startle (clap), attentive (talk while in view) and sleepy (dark room, quiet a minute).
- The front-camera rotation table assumes Android's usual 270 sensor orientation and that DroidCam doesn't mirror its stream; if the preview is wrong, CAMERA_ROTATE fixes it and the table gets corrected.
- Hearing thresholds (loud, voice) are first guesses; tune on the real mic.
- Pending: the calibration traces.
- Next: milestone 4b (face recognition) when the user approves.

---

## 2026-12-02 (session 6): Real-phone fixes: shake as oscillation, traces, camera rotation, repeated taps

**Done**
- The user tested milestone 3 on the phone. Shake fired on ordinary pickups (calibration couldn't help: it only measures the phone at rest), the camera preview was landscape with the phone upright, and one click sometimes gave 2 to 4 taps.
- Traces: `record <label> [seconds]` saves raw motion and light to `logs/traces/` after a 3 s still countdown and lists the reflex events it would produce. `replay <file|label|all>` runs traces through the reflexes (also offline: `python -m joii.traces`). New module `traces.py`. `tests/test_real_traces.py` holds the expected events per label and is skipped until real traces are copied to `brain/tests/fixtures/traces/`.
- Shake redesigned as oscillation: the acceleration is high-passed (a 0.3 s running average per axis is the gravity estimate). A reversal is a swing from beyond +4 m/s^2 to beyond -4 (or 20x the calibrated noise) on one axis. 4 reversals within 0.8 s = shaken; none within 1 s after picked_up or freefall. Event data: reversals, axis, peak, gyro peak.
- Checked against the 138 raw windows the hub logged during the user's test (receive-time stamps): the new rule fires on none of the 18 windows the old rule called a shake, and real pickups reach at most 2 reversals even at half the amplitude. These windows have no ground truth; the labelled traces will.
- Motion timing: over Wi-Fi about 65% of readings arrive under 5 ms apart (bursts of 3 or 4). Motion `ts` now comes from SensorServer's own per-reading timestamp, mapped onto the PC clock with the smallest latency seen.
- Camera rotation: orientation now has `landscape_left`/`landscape_right` instead of `on_side`. The hub reports the clockwise rotation in `/camera.json` (upright 90, landscape_left 0, upside_down 270, landscape_right 180; lying flat keeps the last). The preview turns the picture with CSS and the box takes the rotated shape; the detection overlay stays upright. `CAMERA_ROTATE` (0/90/180/270/auto, default auto) overrides it: CLI `--camera-rotate` > environment > `.env`. Checked in headless Edge with a fake DroidCam serving a real JPEG.
- Repeated taps: in the logs, the extras were separate press/release pairs 175 to 185 ms apart at the very same pixel; the page only reports a tap on `pointerup` and has no `click` handler. One real mouse click in headless Edge gave exactly one tap. So the repeats come from the input (a chattering button or a fast double-click). Fix: taps on the same spot within 400 ms of the previous one are merged. First JS tests: `face/tests/gestures.test.mjs` (`node --test`, no packages).
- Spec v0.5 (local): shake, traces, motion timing, orientation states, camera rotation (milestone 4 rotates frames in OpenCV before detection), repeated taps. README: new commands, camera rotation, dependencies, SensorServer Stop/Start and "Listen on 0.0.0.0".
- 194 Python tests pass (1 skipped until real traces exist), 5 JS tests pass.

**Commits**
- The commit that adds this entry ("Reflex tuning tools, shake as oscillation, camera rotation, tap merge").

**Decisions**
- 4 reversals in 0.8 s rather than 3: walking with the phone gives a bounce at about 2 Hz (a reversal every 0.25 s), so 3 could fire while carrying. To be tuned on the `carry` and `shake` traces.
- Gyro is reported as evidence in the shaken event, not used as a trigger, until the traces show whether it helps.
- The camera rotation for upright (90) assumes the back camera with Android's usual sensor mounting; if the preview turns the wrong way, CAMERA_ROTATE fixes it and the table gets corrected.
- Merged taps: the protocol has no double tap, so nothing is lost.

**Open issues / next**
- The user records the traces; then tune pickup, put_down and shake on them, copy samples into `brain/tests/fixtures/traces/`, and decide what `gentle_shake` should produce.
- Check the camera rotation direction on the real phone.
- Then milestone 4 (Eyes).

---

## 2026-12-01 (session 5): Spec v0.4, phone fixes, camera preview, milestone 3 (sensors + reflexes)

**Done**
- Spec v0.4 (local): new milestone table, genesis dream and storage notes, the vibrate rule, the `heading` stream, the event bus, the reflexes, the camera, and session 4's approved decisions.
- Face app: `vibrate` is announced only on the phone. New camera preview in the dev panel: off by default, resolution and fps, a "camera offline" state that recovers by itself, and an overlay canvas for milestone 4's detection boxes.
- SensorServer: researched the source. It binds one address when Start is pressed and never re-binds, so the fix for a "closed" port is Stop then Start (or "Listen on 0.0.0.0" over the tether). The probe is now a real WebSocket handshake (SensorServer answers close code 4002). The status says when the tether fallback was used because PHONE_HOST wasn't set.
- Hub moved to aiohttp (approved) to stream `/camera.mjpg`; `/camera.json` gives the status. Camera proxy (`body/camera.py`) reads DroidCam's real format (`boundary=--dcmjpeg`, Content-Length per part) only while someone watches.
- Milestone 3:
  - `bus.py`: typed async pub/sub.
  - `body/sensors.py`: SensorServer bridge, verified live (motion 50 Hz, light and heading 2 Hz, proximity present).
  - `reflex.py`: picked_up, shaken, freefall, put_down, dark/bright, orientation; cooldowns, face reactions, and a raw motion window of about 2 s before to 1 s after each event in the JSONL log.
  - Console: `sensors`, `calibrate`, `reflexes on|off`, `camera`.
- 176 tests pass.

**Commits**
- The commit that adds this entry ("Milestone 3: sensor bridge, event bus, reflexes, camera preview").

**Decisions**
- aiohttp for the hub (approved): `websockets` can't stream an endless response.
- Shake = spread of the acceleration vector across all three axes, sustained 0.3 s, without free-fall samples. |a| alone is dominated by gravity.
- A pickup needs 2 consecutive samples above the threshold and |a| above the free-fall level. Put-down = still for a full 1 s window plus 0.5 s.
- High-rate streams aren't in the JSONL log. Each reflex event logs a small raw window instead (the user agreed).
- Heading is computed from the accelerometer and magnetic field (Android's getRotationMatrix math), matching the phone's own reading within 1°. `ts` is the PC's receive time (SensorServer's timestamps are nanoseconds since the phone booted).

**Open issues / next**
- The phone stopped answering on 192.168.0.4 near the end of the session, so the reflexes, calibration and live camera frames haven't been tested on the real phone.
- README updated afterwards (camera preview, sensors and reflexes, new console commands, SensorServer Stop/Start tip); the camera preview's offline state was checked in a headless browser.
- Next: physical tests, then milestone 4.

---

## 2026-12-01 (session 4): Real setup: phone as sensor feed, face on the PC

**Done**
- Milestone 2 approved, including all eight decisions. Milestone 3 not started.
- New setup:
  - The phone (on the home router's Wi-Fi at reserved 192.168.0.4) runs only DroidCam and SensorServer.
  - The PC (on the same router by Ethernet, no Wi-Fi adapter) shows the face in a browser at http://localhost:8765, with the mouse as touch.
  - USB tethering is the fallback. The face on the phone is optional.
- `docs/phone-spec.md` (local) is now v0.3:
  - The home network is the primary link, with a DHCP reservation for the phone; USB tethering is a documented fallback, including SensorServer's all-interfaces option and turning mobile data off.
  - The phone is a sensor feed and the face is on the PC; mouse = touch; the phone face is optional, with the Brave flag and firewall rule.
  - New battery rule, and the eight milestone 2 decisions are recorded. Milestone 2 is marked done.
- Phone discovery (`brain/joii/body/phone.py`):
  - `PHONE_HOST` first; the USB tether gateway as fallback.
  - DroidCam (HTTP 4747) and SensorServer (port 8080) probes, a startup status block with hints, and a console command `phone`.
  - Startup prints `http://localhost:8765` first.
- Console on prompt_toolkit: events print above the input line, with history and Tab completion. Tested in a real Windows console: a half-typed line survives incoming events, and Ctrl+C and `quit` exit with code 0.
- Face app: mouse input checked with real mouse events in headless Edge (tap, stroke every 250 ms, release, long_press). Fixed: right-clicks counted as taps, and mouse clicks triggered fullscreen. The battery capability and events are now sent only when the face runs on a phone.
- README: rewritten Network setup (home network, tether fallback, optional phone face). `.env.example`: `PHONE_HOST=192.168.0.4`.
- Tests: 113 pass.

**Commits**
- `b526791` Adapt the hub to the real setup: phone as sensor feed, face on the PC
- The commit that adds this entry: "Update WORKLOG for session 4".

**Decisions**
- **Adapter list through .NET's `NetworkInterface` API via PowerShell**: no new dependency and under a second. `ipconfig` output is localized (Portuguese here), and `Get-NetIPConfiguration` took about 6 s.
- **Discovery order**: `PHONE_HOST` counts as reachable if the phone answers at all, even with a closed port. Otherwise the tether gateway, if a tether adapter exists. No subnet scan when `PHONE_HOST` is unset; the hint says to set it.
- **Probe timeout 4 s**: Windows retries a refused connection for a steady 2.02 s, so 1.5 s (and then 3 s) misread "app closed" as "no answer".
- **"Is this the phone?" = mobile browser** (`navigator.userAgentData.mobile`, or the user agent as fallback). The face only reports battery there.
- **Mouse = touch** with the left button only, and no fullscreen on mouse clicks (fullscreen on the first tap is for the phone).
- **Console history file** at `logs/console_history.txt` (gitignored with logs/), so history survives restarts.
- **prompt_toolkit only in a real terminal**: with piped input the console reads plain lines, as before (used in tests).

**Open issues / next**
- Not yet seen: DroidCam answering on 192.168.0.4 while open (it was closed during the checks; it did answer over the tether earlier).
- Not yet tried: the optional phone-face mode (Brave flag and firewall); SensorServer over the tether with the all-interfaces option.
- The face on the PC still announces `vibrate`, which does nothing on a desktop. Harmless, but the brain may think it can vibrate the body.
- Next: milestone 3 (SensorServer bridge: motion, light, compass; first reflexes).

---

## 2026-12-01 (session 3): Local-first spec, milestone 2 (the hub)

**Done**
- Updated `docs/phone-spec.md` (local, gitignored) to v0.2, local-first. The hub serves the face app and `/ws` on one port. A Brave flag (with mkcert as fallback) provides the secure context, and a DHCP reservation keeps the PC's address fixed. The face app is served by the PC, not hosted. Milestone 1 is marked done and milestone 2 is now "Hub". A new milestone 10, "Remote access", holds the tunnel and hosting, and the decisions table moved to match. The protocol section now records the milestone 1 message details.
- Built the hub (`python -m joii` from `brain/`):
  - Static files at `/`, plus `/hub.json`, plus the WebSocket at `/ws`, all on port 8765.
  - Envelope validation and a capability registry, with several clients at once.
  - Capability-filtered commands and keepalive pings.
  - A daily JSONL event log in `logs/`.
  - An interactive console.
- Face app: when `/hub.json` exists, the brain address defaults to the same-origin hub; settings stay as an override. The settings dialog copy changed to match. Nothing else in the face app changed.
- 79 pytest tests: validation, registry, console parsing, plus end-to-end hub tests (static files and MIME types, path traversal, multiple clients, rejection, cap filtering, event log, dead-peer detection).
- Live check in desktop Chrome with two tabs: no settings needed, console commands reached both, touches printed in the console, disconnects noticed, `quit` clean. A plain static server still gives standalone mode.
- README: how to run the hub, and a Network setup section (Brave flag, DHCP reservation, Windows firewall).

**Commits**
- `efbdd85` Milestone 2: body hub serving the face app and /ws on one port
- The commit that adds this entry: "Update WORKLOG for session 3".

**Decisions**
- **`websockets` alone, no aiohttp.** Its `process_request` hook answers plain HTTP GETs with any status, headers and body, which is all static files need. No new runtime dependency; the minimum is raised to `websockets>=14` for that API. `pytest` is declared as a `[dev]` extra only.
- **`/hub.json` for discovery.** The face app can't tell from inside the page whether the hub served it, so the hub serves a tiny `/hub.json` (`{"hub": "joii", "ws": "/ws", "v": 1}`). If it's missing (a plain static server, or hosting later), the face stays standalone.
- **Keepalive 3 s / 3 s plus `close_timeout` 1 s.** websockets waits `close_timeout` (10 s by default) for a dead peer's close frame after a ping times out. A test caught it, so it's lowered: worst-case detection is about 7 s.
- **One component per WebSocket connection.** A repeated `hello` on the same connection replaces its caps. Components that haven't sent `hello` get no commands.
- **Bodies may not send `command`s.** Such messages are rejected and logged, and the connection stays up.
- **Console `send <name> [json]`** for any command, including the reserved `move`/`arm`. With no known capability, it goes to every component that sent `hello`.
- **The console prints events, not streams.** Streams (50 Hz motion, coming in milestone 3) are logged but only printed with `--show-streams`.
- **Explicit MIME types.** Windows' `mimetypes` can map `.js` to `text/plain`, which breaks ES modules. `Cache-Control: no-cache` makes face edits show up on reload.
- **Tiny built-in `.env` reader** instead of python-dotenv: no dependency. Precedence is CLI > environment > `.env` > defaults.
- **Event log** records `connect`, `disconnect`, `in`, `out` (with recipient connection ids) and `rejected` (with the reason and the raw frame, truncated to 2000 characters).

**Open issues / next**
- Not yet tried on the phone: firewall prompt, Brave flag, wake lock, Battery API, vibration, install, real multi-touch over the LAN.
- Ctrl+C was not exercised in a real Windows terminal (`quit` was). Typing while events print redraws the prompt but can visually split a half-typed line.
- Next: milestone 3 (SensorServer bridge, first reflexes).

---

## 2026-12-01 (session 2): Work log, GPL-3.0 license, GitHub repo

**Done**
- Created this WORKLOG.md and backfilled session 1.
- Added the GPL-3.0 license: full text in `LICENSE`, `license = "GPL-3.0-or-later"` in `brain/pyproject.toml`, and a License section in README.
- Verified that `docs/`, `CLAUDE.md` and `.env` are not tracked and never appear in any commit on any branch, and that `.gitignore` covers all three.
- Created the public GitHub repo https://github.com/anti-matrix/joii and pushed `main` with upstream tracking.
- CLAUDE.md (local): added the repo URL, the work-log rule, and the new push rule.

**Commits**
- `44ce732` Add GPL-3.0-or-later license
- The commit that adds this file: "Add WORKLOG.md". A commit can't contain its own hash; see `git log`.

**Decisions**
- **LICENSE text from GitHub's license API** (`gh api licenses/gpl-3.0`), which serves the canonical FSF text unchanged.
- **`setuptools>=77`** as the build requirement (was `>=68`). Older setuptools rejects a plain SPDX string in `license` (PEP 639). Checked by building a wheel: its metadata reads `License-Expression: GPL-3.0-or-later`.
- **Repo is public**, as the user chose. The design docs, CLAUDE.md and secrets are not in the history.
- **New push rule**: push only when the user asks for it in the prompt. Deploying (e.g. Vercel) still always needs explicit approval.

**Open issues / next**
- Milestone 1 still needs testing on the real phone (Brave on the Galaxy M15); see session 1.
- Vercel deployment is waiting for the user's approval (Root Directory `face`, preset "Other", no build command).
- Next milestone: 2 (hub and tunnel).

---

## 2026-12-01 (session 1): Project setup and milestone 1, the face app

**Done**
- Read both design docs (`docs/outline.md`, `docs/phone-spec.md`); no conflicts with the task.
- Wrote CLAUDE.md (local, gitignored): summary, doc pointers, principles, structure, conventions, workflow, rules, current state.
- Scaffolded the repo: `.gitignore`, `.env.example`, README, the `brain/` package `joii` with docstring-only stubs for the 11 PC-brain modules plus `pyproject.toml` (only dependency: `websockets`), and `tools/make_icons.py` (standard-library icon generator).
- Built the face app in `face/`: parametric face (17 parameters) with 8 blendable emotions and eased transitions; idle blinks, eye drift and breathing; sleeping face; body-protocol WebSocket client (hello, commands, touch/battery/visibility events, validation, exponential backoff 1 to 30 s); touch gestures; wake lock; fullscreen on tap; PWA manifest and icons; hidden dev panel; brain address in localStorage.
- Tested in desktop Chrome against a throwaway local WebSocket server: every emotion, hello, battery, all four gestures, every command, invalid messages, disconnect into sleep, reconnect and wake. Found and fixed a bug where the three-finger tap never opened the dev panel.

**Commits**
- `dce3f33` Scaffold joii and build the milestone 1 face app

**Decisions** (all pending the user's review)
1. **`face` data shape**: `{"blend": {"happy": 0.7, "curious": 0.3}, "transition": 400}`. The flat form `{"happy": 0.7, "transition": 400}` is accepted too. Weights summing over 1 are scaled down to 1; under 1, neutral fills the rest. *Why:* the spec gives the blend and the transition but not the field names. Nesting keeps the emotion names apart from the other fields.
2. **`say` takes an optional `ms`**. Without it, duration is estimated at about 70 ms per character (at least 500 ms). *Why:* the mouth needs a duration. The brain will know the real TTS length once audio exists; until then an estimate works.
3. **`release` only after a `long_press` or `stroke`** (a tap has no release), and **`stroke` repeats every 250 ms** while the finger moves. *Why:* a tap is complete in itself. Repeated strokes let the brain tell a long petting motion from a swipe without a high event rate.
4. **Sleep rules**: the face sleeps after a `sleep` command, or while a configured brain is disconnected. With no brain address set it runs on its own and stays awake. `wake` (including the dev panel's wake button) clears every reason; losing the connection again puts it back to sleep. *Why:* the spec wants a sleeping face while disconnected, but milestone 1 has to work without any brain.
5. **Touch does not wake the face locally**; waking is left to the brain's reflexes. *Why:* the spec lists "wake on touch" under `reflex.py` and says derived reactions stay in the brain, so bodies only report raw senses.
6. **`hello` carries `ts`** like every other message, and **one `battery` reading is sent right after `hello`**. *Why:* the envelope defines `ts` for all messages. Battery events otherwise arrive only on change, so the brain would start without a level.
7. **No service worker.** *Why:* Chrome no longer requires one to install, the app needs the network anyway, and a cache would make deploys stale. Add one only if install fails without it.

**Open issues / next**
- Not yet tested on the phone in Brave: vibration, the Battery API, wake lock over HTTPS, install to home screen, real multi-touch.
- Over plain `http://` on the LAN, wake lock and install don't work; they need the HTTPS deployment.
- Vercel deployment waiting for the user's approval.
- Next: milestone 2 (hub and tunnel).
