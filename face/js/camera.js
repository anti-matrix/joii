// camera.js: the dev panel's camera preview.
//
// Shows the hub's re-stream of the phone camera (/camera.mjpg). The browser never
// connects to the phone itself: DroidCam's free version allows a single viewer,
// and that viewer is the hub. Off by default (an open stream costs CPU on both ends).
// Status (state, resolution, fps) comes from /camera.json once a second. While the
// camera is offline the preview says so, and it recovers by itself.
//
// Milestone 4 draws detection boxes on the overlay canvas with drawDetections().

const POLL_MS = 1000;
const RETRY_MS = 2000;

export function createCameraPreview() {
  const $ = (id) => document.getElementById(id);
  const box = $('camera-box');
  const img = $('camera-img');
  const overlay = $('camera-overlay');
  const offline = $('camera-offline');
  const info = $('dev-camera-info');
  const button = $('dev-camera-toggle');

  let on = false;
  let pollTimer = null;
  let retryTimer = null;
  let streaming = false;

  function connectStream() {
    clearTimeout(retryTimer);
    img.src = `camera.mjpg?t=${Date.now()}`;
  }

  function showOffline(text) {
    streaming = false;
    offline.textContent = text;
    offline.hidden = false;
  }

  async function poll() {
    let s;
    try {
      const res = await fetch('camera.json', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      s = await res.json();
    } catch {
      showOffline('camera offline: no hub');
      info.textContent = '';
      return;
    }
    if (s.state === 'streaming') {
      const size = s.width ? `${s.width}x${s.height}` : '';
      info.textContent = `${size} · ${s.fps.toFixed(1)} fps`;
      offline.hidden = true;
      if (!streaming && !img.src.includes('camera.mjpg')) connectStream();
      streaming = true;
    } else {
      info.textContent = s.state;
      showOffline(s.state === 'connecting' || s.state === 'off'
        ? 'connecting to the camera…'
        : `camera offline: ${s.detail || s.state}`);
    }
  }

  // The stream broke (hub restarted, network): retry while the preview is on.
  img.addEventListener('error', () => {
    if (!on) return;
    showOffline('camera offline: reconnecting…');
    img.removeAttribute('src');
    retryTimer = setTimeout(() => { if (on) connectStream(); }, RETRY_MS);
  });

  function setOn(value) {
    on = value;
    box.hidden = !on;
    button.textContent = on ? 'hide camera' : 'show camera';
    clearInterval(pollTimer);
    clearTimeout(retryTimer);
    if (on) {
      showOffline('connecting to the camera…');
      connectStream();
      poll();
      pollTimer = setInterval(poll, POLL_MS);
    } else {
      img.removeAttribute('src'); // closes the stream, so the hub can stop reading the phone
      info.textContent = 'off';
      streaming = false;
      clearDetections();
    }
  }

  button.addEventListener('click', () => setOn(!on));
  setOn(false);

  // ---- overlay for milestone 4 -------------------------------------------------------

  function sizeOverlay() {
    const r = img.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    overlay.width = Math.round(r.width * dpr);
    overlay.height = Math.round(r.height * dpr);
    const ctx = overlay.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w: r.width, h: r.height };
  }

  function clearDetections() {
    overlay.getContext('2d').clearRect(0, 0, overlay.width, overlay.height);
  }

  // boxes: [{x, y, w, h, label?}] in 0..1 of the image.
  function drawDetections(boxes = []) {
    const { ctx, w, h } = sizeOverlay();
    ctx.clearRect(0, 0, w, h);
    ctx.lineWidth = 2;
    ctx.strokeStyle = '#6ad49a';
    ctx.fillStyle = '#6ad49a';
    ctx.font = '11px system-ui, sans-serif';
    for (const b of boxes) {
      ctx.strokeRect(b.x * w, b.y * h, b.w * w, b.h * h);
      if (b.label) ctx.fillText(b.label, b.x * w + 3, b.y * h + 12);
    }
  }

  return { setOn, drawDetections, clearDetections };
}
