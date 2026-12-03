// camera.js: the dev panel's camera preview.
//
// Shows the hub's re-stream of the phone camera (/camera.mjpg). The browser never
// connects to the phone itself: DroidCam's free version allows a single viewer,
// and that viewer is the hub. Off by default (an open stream costs CPU on both ends).
// Status (state, resolution, fps, rotation) comes from /camera.json once a second.
// While the camera is offline the preview says so, and it recovers by itself.
//
// Rotation: DroidCam sends frames in the camera sensor's orientation (landscape).
// The hub says how far to turn them clockwise ("rotate", from the phone's
// orientation or the CAMERA_ROTATE setting) and whether to mirror them ("mirror",
// the front camera); the picture is turned, then mirrored, with a CSS transform and
// the box takes the rotated shape. The overlay stays upright: vision turns and
// mirrors the frames the same way before detecting, so its boxes line up.
//
// senses.js draws the face boxes and the motion region with drawDetections().

const POLL_MS = 1000;
const RETRY_MS = 2000;

export function createCameraPreview() {
  const $ = (id) => document.getElementById(id);
  const box = $('camera-box');
  const frame = $('camera-frame');
  const img = $('camera-img');
  const overlay = $('camera-overlay');
  const offline = $('camera-offline');
  const info = $('dev-camera-info');
  const button = $('dev-camera-toggle');

  let on = false;
  let pollTimer = null;
  let retryTimer = null;
  let streaming = false;
  let shown = ''; // the rotation and size currently applied

  // deg: clockwise 0/90/180/270; w, h: the camera's frame size (landscape until known);
  // mirror: flip left-right after turning (the front camera).
  function applyRotation(deg, w, h, mirror) {
    const iw = w || 4;
    const ih = h || 3;
    const key = `${deg}:${iw}x${ih}:${mirror}`;
    if (key === shown) return;
    shown = key;
    const sideways = deg === 90 || deg === 270;
    const [bw, bh] = sideways ? [ih, iw] : [iw, ih]; // the box takes the rotated shape
    box.style.aspectRatio = `${bw} / ${bh}`;
    box.classList.toggle('portrait', bh > bw);
    // The frame keeps the camera's shape: sideways, its width is the box's height and vice versa.
    frame.style.width = sideways ? `${(iw / ih) * 100}%` : '100%';
    frame.style.height = sideways ? `${(ih / iw) * 100}%` : '100%';
    frame.style.setProperty('--camera-rotate', `${deg}deg`);
    frame.style.setProperty('--camera-mirror', mirror ? '-1' : '1');
  }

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
    applyRotation(Number(s.rotate) || 0, s.width, s.height, Boolean(s.mirror));
    if (s.state === 'streaming') {
      const size = s.width ? `${s.width}x${s.height}` : '';
      const turn = s.rotate ? ` · turned ${s.rotate}°${s.rotate_mode === 'fixed' ? ' (fixed)' : ''}` : '';
      const facing = s.facing ? ` · ${s.facing}${s.mirror ? ', mirrored' : ''}` : '';
      info.textContent = `${size} · ${s.fps.toFixed(1)} fps${turn}${facing}`;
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

  // ---- overlay: what vision sees ------------------------------------------------------

  // The overlay covers the box, which has the upright picture's shape.
  function sizeOverlay() {
    const w = box.clientWidth;
    const h = box.clientHeight;
    const dpr = window.devicePixelRatio || 1;
    overlay.width = Math.round(w * dpr);
    overlay.height = Math.round(h * dpr);
    const ctx = overlay.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  function clearDetections() {
    overlay.getContext('2d').clearRect(0, 0, overlay.width, overlay.height);
  }

  // boxes: [{x, y, w, h, label?}] in 0..1 of the upright (turned and mirrored) picture;
  // motion: {x, y, w, h} or null, drawn dashed; text: a corner label (the vision fps).
  function drawDetections(boxes = [], motion = null, text = '') {
    if (!on || box.hidden) return;
    const { ctx, w, h } = sizeOverlay();
    ctx.clearRect(0, 0, w, h);
    ctx.font = '11px system-ui, sans-serif';
    if (motion) {
      ctx.setLineDash([4, 3]);
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = '#e3b35a';
      ctx.strokeRect(motion.x * w, motion.y * h, motion.w * w, motion.h * h);
      ctx.setLineDash([]);
    }
    ctx.lineWidth = 2;
    ctx.strokeStyle = '#6ad49a';
    ctx.fillStyle = '#6ad49a';
    for (const b of boxes) {
      ctx.strokeRect(b.x * w, b.y * h, b.w * w, b.h * h);
      if (b.label) ctx.fillText(b.label, b.x * w + 3, b.y * h + 12);
    }
    if (text) {
      ctx.fillStyle = 'rgba(5, 6, 10, 0.6)';
      ctx.fillRect(4, h - 20, ctx.measureText(text).width + 8, 16);
      ctx.fillStyle = '#e8ebf3';
      ctx.fillText(text, 8, h - 8);
    }
  }

  return { setOn, drawDetections, clearDetections, isOn: () => on };
}
