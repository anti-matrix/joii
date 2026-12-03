// main.js: wires the face, the brain link, touch and the phone APIs together.

import { Face } from './face.js';
import { BrainLink } from './link.js';
import { attachGestures } from './gestures.js';
import * as phone from './phone.js';
import { createDevPanel } from './devpanel.js';
import { createCameraPreview } from './camera.js';
import { createSensesView } from './senses.js';

const STORAGE_KEY = 'joii.brainUrl';
const DEFAULT_TRANSITION = 400;

const face = new Face(document.getElementById('face'));

// ---- sleep ------------------------------------------------------------------
// The face sleeps while any reason holds: a `sleep` command, or a configured
// brain that is not connected. `wake` clears every reason (so the dev panel can
// wake a disconnected face for testing); a lost connection puts it back to sleep.
const sleepReasons = new Set();
const updateSleep = () => face.setAsleep(sleepReasons.size > 0);

// ---- commands -----------------------------------------------------------------

function estimateSpeechMs(text) {
  // About 14 characters per second of speech, at least half a second.
  return Math.min(30000, Math.max(500, text.length * 70));
}

function toBlend(emotion) {
  if (typeof emotion === 'string') return { [emotion]: 1 };
  if (emotion && typeof emotion === 'object') return emotion;
  return null;
}

function handleCommand(msg) {
  const d = msg.data || {};
  switch (msg.name) {
    case 'face': {
      // Canonical form: {"blend": {"happy": 0.7, "curious": 0.3}, "transition": 400}.
      // The flat form {"happy": 0.7, "curious": 0.3, "transition": 400} is accepted too.
      const blend = d.blend && typeof d.blend === 'object' ? d.blend : d;
      const t = Number(d.transition);
      face.setBlend(blend, Number.isFinite(t) ? Math.min(10000, Math.max(0, t)) : DEFAULT_TRANSITION);
      dev.syncBlend(face.blend);
      break;
    }
    case 'blink':
      face.blink();
      break;
    case 'look':
      face.look(d.x, d.y);
      break;
    case 'say': {
      const text = String(d.text ?? '');
      const ms = Number(d.ms);
      const blend = toBlend(d.emotion);
      if (blend) {
        face.setBlend(blend, 300);
        dev.syncBlend(face.blend);
      }
      face.speak(Number.isFinite(ms) && ms > 0 ? ms : estimateSpeechMs(text));
      break;
    }
    case 'vibrate':
      phone.vibrate(d.ms);
      break;
    case 'sleep':
      sleepReasons.add('command');
      updateSleep();
      break;
    case 'wake':
      sleepReasons.clear();
      updateSleep();
      break;
    case 'move':
    case 'arm':
      dev.log('err', `ignored ${msg.name}: reserved for the ESP32 body`);
      break;
    default:
      dev.log('err', `unknown command: ${msg.name}`);
  }
}

function runLocal(name, data) {
  const msg = { v: 1, kind: 'command', name, ts: Date.now(), src: 'dev-panel', data };
  dev.log('local', msg);
  handleCommand(msg);
}

// ---- brain link ---------------------------------------------------------------

const corner = document.getElementById('corner');

const link = new BrainLink({
  getCaps: async () => {
    const caps = ['face', 'touch'];
    // Only the body's own motor and battery count: a face on the PC announces neither.
    if (phone.onPhone() && 'vibrate' in navigator) caps.push('vibrate');
    if (await phone.getBattery()) caps.push('battery');
    return caps;
  },
  onCommand: handleCommand,
  onReady: () => sendBattery(),
  onStatus: (status, prev) => {
    if (status === 'open' || status === 'off') sleepReasons.delete('link');
    else if (prev === 'open' || prev === 'off') sleepReasons.add('link');
    updateSleep();
    corner.dataset.status = status;
    dev.log('info', `link: ${status}`);
  },
  onLog: (dir, item) => dev.log(dir, item),
});

function sendEvent(name, data) {
  if (!link.send(name, data)) dev.log('local', { name, data });
}

// ---- body events ----------------------------------------------------------------

let battery = null;
function sendBattery() {
  if (!battery) return;
  link.send('battery', { level: Math.round(battery.level * 100) / 100, charging: battery.charging });
}
phone.getBattery().then((b) => {
  battery = b;
  if (!b) return;
  b.addEventListener('levelchange', sendBattery);
  b.addEventListener('chargingchange', sendBattery);
});

document.addEventListener('visibilitychange', () => {
  sendEvent('visibility', { visible: document.visibilityState === 'visible' });
});

attachGestures(document.getElementById('face'), {
  onGesture: (touch) => sendEvent('touch', touch),
  onThreeFinger: () => dev.toggle(),
  onAnyDown: (e) => {
    // Fullscreen on the first tap is for the phone; on the PC the mouse leaves the window alone.
    if (e.pointerType !== 'mouse') phone.enterFullscreen();
    phone.requestWakeLock();
  },
});

phone.keepScreenOn();

// ---- dev panel and settings -------------------------------------------------------

const settings = document.getElementById('settings');
const urlInput = document.getElementById('brain-url');
const settingsNote = document.getElementById('settings-note');
const settingsDefault = document.getElementById('settings-default');

// When the page is served by the joii hub, /hub.json exists and the brain is on
// the same origin, so no settings are needed. Elsewhere (a plain static server,
// hosting later) there is no default and the face runs standalone.
let defaultUrl = '';
async function findHub() {
  try {
    const res = await fetch('hub.json', { cache: 'no-store' });
    if (!res.ok) return '';
    const info = await res.json();
    if (info.hub !== 'joii') return '';
    const url = new URL(info.ws || '/ws', location.href);
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    return url.href;
  } catch {
    return '';
  }
}

function openSettings() {
  urlInput.value = localStorage.getItem(STORAGE_KEY) || '';
  urlInput.placeholder = defaultUrl || 'wss://…';
  settingsDefault.textContent = defaultUrl
    ? `Leave it empty to use this hub: ${defaultUrl}`
    : 'Leave it empty to run the face without a brain.';
  settingsNote.textContent = '';
  settings.showModal();
}

document.getElementById('settings-save').addEventListener('click', (e) => {
  const url = urlInput.value.trim();
  if (url && !/^wss?:\/\/[^\s/]+/i.test(url)) {
    e.preventDefault();
    settingsNote.textContent = 'The address must start with wss:// (or ws:// on a plain http page).';
    return;
  }
  if (url && location.protocol === 'https:' && url.toLowerCase().startsWith('ws://')) {
    if (settingsNote.dataset.warned !== url) {
      e.preventDefault();
      settingsNote.dataset.warned = url;
      settingsNote.textContent = 'This page is https, so the browser will block a ws:// address. Use the wss:// tunnel address. Tap Save again to keep it anyway.';
      return;
    }
  }
  if (url) localStorage.setItem(STORAGE_KEY, url);
  else localStorage.removeItem(STORAGE_KEY);
  link.setUrl(url || defaultUrl);
});

function getStatusText() {
  let s = `link: ${link.status}`;
  if (link.status === 'waiting') s += ` (retry in ${Math.max(0, Math.ceil((link.retryAt - Date.now()) / 1000))}s)`;
  if (link.url) s += ` · ${link.url}`;
  s += ` · wake lock: ${phone.phoneState.wakeLock}`;
  s += ` · battery: ${battery ? `${Math.round(battery.level * 100)}%${battery.charging ? ' charging' : ''}`
    : phone.onPhone() ? 'n/a' : 'not reported (face on the PC)'}`;
  s += sleepReasons.size ? ` · asleep (${[...sleepReasons].join(', ')})` : ' · awake';
  return s;
}

const dev = createDevPanel({ runLocal, getStatusText, openSettings });
const camera = createCameraPreview();
createSensesView(camera);
corner.addEventListener('click', () => dev.toggle());

// ---- start ----------------------------------------------------------------------------

corner.dataset.status = 'off';
defaultUrl = await findHub();
link.setUrl(localStorage.getItem(STORAGE_KEY) || defaultUrl);
