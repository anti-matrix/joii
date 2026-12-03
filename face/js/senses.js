// senses.js: what the brain sees and hears, shown in the dev panel.
//
// Polls the hub's /senses.json while the dev panel is open (8 times a second; nothing
// when it's closed): vision's face boxes and motion region go onto the camera
// preview's overlay with the vision fps, and hearing drives the audio meter (level,
// ambient level, voice activity). Polling keeps the senses free of any viewer.

const POLL_MS = 125;
const DB_MIN = -80;
const DB_MAX = -10;

function pct(db) {
  if (db == null) return 0;
  return Math.max(0, Math.min(100, ((db - DB_MIN) / (DB_MAX - DB_MIN)) * 100));
}

export function createSensesView(camera) {
  const $ = (id) => document.getElementById(id);
  const panel = $('dev');
  const level = $('audio-level');
  const ambient = $('audio-ambient');
  const voice = $('audio-voice');
  const info = $('dev-hearing-info');
  let busy = false;

  function showVision(v) {
    if (!camera.isOn()) return;
    if (!v || v.state !== 'running') {
      camera.drawDetections([], null, v ? `vision: ${v.detector_error ? 'no detector' : v.state}` : '');
      return;
    }
    const boxes = (v.faces || []).map((f) => ({ ...f, label: `face ${Math.round(f.score * 100)}%` }));
    const m = v.motion && v.motion.box ? {
      x: v.motion.box[0], y: v.motion.box[1], w: v.motion.box[2], h: v.motion.box[3],
    } : null;
    const cpu = v.cpu_percent != null ? ` · CPU ${Math.round(v.cpu_percent)}%` : '';
    camera.drawDetections(boxes, m, `vision ${v.fps.toFixed(1)} fps · ${v.work_ms.toFixed(0)} ms${cpu}`);
  }

  function showHearing(h) {
    if (!h || h.state !== 'listening') {
      level.style.width = '0%';
      voice.classList.remove('on');
      info.textContent = h ? `hearing ${h.state}${h.detail ? `: ${h.detail}` : ''}` : 'no hub';
      return;
    }
    level.style.width = `${pct(h.db)}%`;
    ambient.style.left = `${pct(h.ambient)}%`;
    voice.classList.toggle('on', Boolean(h.voice));
    const amb = h.ambient != null ? `${Math.round(h.ambient)}` : '?';
    info.textContent = `${Math.round(h.db)} dBFS · ambient ${amb} dBFS · ${h.device}`;
  }

  async function poll() {
    if (panel.hidden || busy) return;
    busy = true;
    try {
      const res = await fetch('senses.json', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const s = await res.json();
      showVision(s.vision);
      showHearing(s.hearing);
    } catch {
      showHearing(null);
    } finally {
      busy = false;
    }
  }

  setInterval(poll, POLL_MS);
}
