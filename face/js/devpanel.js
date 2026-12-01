// devpanel.js: hidden test panel (three-finger tap or the corner button).
// Emotion sliders, look, blink/say/sleep/wake, settings, and a message log.

import { EMOTION_NAMES, normalizeBlend } from './face.js';

const LOG_MAX = 80;
const $ = (id) => document.getElementById(id);

export function createDevPanel({ runLocal, getStatusText, openSettings }) {
  const panel = $('dev');
  const logEl = $('dev-log');
  const statusEl = $('dev-status');
  const emotionsEl = $('dev-emotions');
  const transitionEl = $('dev-transition');
  const lines = [];
  const sliders = {};
  let neutralOut = null;
  let statusTimer = null;

  // Emotion weight sliders (neutral is shown, not set: it fills the remainder)
  for (const name of EMOTION_NAMES) {
    const row = document.createElement('label');
    row.className = 'slider';
    const label = document.createElement('span');
    label.textContent = name;
    const out = document.createElement('output');
    out.textContent = name === 'neutral' ? '1.00' : '0.00';
    row.append(label);
    if (name === 'neutral') {
      neutralOut = out;
      const bar = document.createElement('span');
      bar.className = 'neutral-note';
      bar.textContent = 'fills the remainder';
      row.append(bar);
    } else {
      const input = document.createElement('input');
      input.type = 'range';
      input.min = '0';
      input.max = '1';
      input.step = '0.01';
      input.value = '0';
      input.addEventListener('input', () => {
        out.textContent = Number(input.value).toFixed(2);
        sendBlend();
      });
      sliders[name] = { input, out };
      row.append(input);
    }
    row.append(out);
    emotionsEl.append(row);
  }

  function currentBlend() {
    const blend = {};
    for (const [name, { input }] of Object.entries(sliders)) {
      const w = Number(input.value);
      if (w > 0) blend[name] = w;
    }
    return blend;
  }

  function showNeutral(blend) {
    neutralOut.textContent = normalizeBlend(blend).neutral.toFixed(2);
  }

  function sendBlend() {
    const blend = currentBlend();
    showNeutral(blend);
    runLocal('face', { blend, transition: Number(transitionEl.value) || 0 });
  }

  // Reflect a face command from the brain in the sliders.
  function syncBlend(blend) {
    for (const [name, s] of Object.entries(sliders)) {
      const w = blend[name] || 0;
      s.input.value = String(w);
      s.out.textContent = w.toFixed(2);
    }
    showNeutral(blend);
  }

  $('dev-reset').addEventListener('click', () => {
    syncBlend({});
    runLocal('face', { blend: { neutral: 1 }, transition: Number(transitionEl.value) || 0 });
  });

  // Look
  const lookX = $('dev-look-x');
  const lookY = $('dev-look-y');
  const sendLook = () => runLocal('look', { x: Number(lookX.value), y: Number(lookY.value) });
  lookX.addEventListener('input', sendLook);
  lookY.addEventListener('input', sendLook);
  $('dev-look-center').addEventListener('click', () => {
    lookX.value = '0';
    lookY.value = '0';
    sendLook();
  });

  // Buttons
  $('dev-blink').addEventListener('click', () => runLocal('blink', {}));
  $('dev-sleep').addEventListener('click', () => runLocal('sleep', {}));
  $('dev-wake').addEventListener('click', () => runLocal('wake', {}));
  $('dev-vibrate').addEventListener('click', () => runLocal('vibrate', { ms: 120 }));
  $('dev-say').addEventListener('click', () => runLocal('say', { text: $('dev-say-text').value }));
  $('dev-settings').addEventListener('click', openSettings);
  $('dev-close').addEventListener('click', () => toggle(false));

  // Log
  function log(dir, item) {
    const t = new Date();
    const time = t.toTimeString().slice(0, 8) + '.' + String(t.getMilliseconds()).padStart(3, '0');
    const arrow = { out: '→', in: '←', local: '·', info: '~', err: '!' }[dir] || '?';
    let text;
    if (typeof item === 'string') text = item;
    else text = `${item.name} ${JSON.stringify(item.data ?? {})}`;
    lines.unshift(`${time} ${arrow} ${text}`);
    if (lines.length > LOG_MAX) lines.length = LOG_MAX;
    if (!panel.hidden) logEl.textContent = lines.join('\n');
  }

  function refreshStatus() {
    statusEl.textContent = getStatusText();
  }

  function toggle(force) {
    const show = force ?? panel.hidden;
    panel.hidden = !show;
    clearInterval(statusTimer);
    if (show) {
      logEl.textContent = lines.join('\n');
      refreshStatus();
      statusTimer = setInterval(refreshStatus, 500);
    }
  }

  return { log, toggle, syncBlend, refreshStatus };
}
