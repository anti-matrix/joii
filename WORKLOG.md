# joii work log

A running log of every work session, newest first. Updated at the end of each session, before the final commit.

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
