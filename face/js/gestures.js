// gestures.js: raw touch gestures on the face, reported as protocol `touch` events.
//
//   tap         short touch without moving (released before LONG_PRESS_MS)
//   long_press  finger held still for LONG_PRESS_MS (sent while still held)
//   stroke      finger moved past the slop distance; repeats every STROKE_EVERY_MS while moving
//   release     finger lifted after a long_press or stroke (a tap has no release)
//
// x, y are the finger position in 0..1 of the screen (0,0 = top left).
// A three-finger tap is reserved for the dev panel and is not reported.
// Pointer events make a mouse behave the same: click = tap, drag = stroke,
// hold = long_press (left button only).
//
// Repeated taps on the same spot within TAP_MERGE_MS of each other are one tap.
// Seen on the PC: one click arrived as 3 or 4 separate press/release pairs about
// 180 ms apart at the very same pixel (a chattering mouse button or a fast
// double-click; the page only ever reports a tap on pointerup). The protocol has
// no double tap, so nothing is lost by merging them.

const LONG_PRESS_MS = 500;
export const TAP_MERGE_MS = 400;
const TAP_MERGE_DIST = 0.02; // in 0..1 screen units

// Returns accept(pos, tMs): false for a tap that repeats the previous one (same spot, too soon).
// The window restarts with every tap, so a burst of repeats counts once.
export function createTapFilter(mergeMs = TAP_MERGE_MS, dist = TAP_MERGE_DIST) {
  let last = null;
  return (pos, t) => {
    const repeat = last !== null && t - last.t < mergeMs && Math.hypot(pos.x - last.x, pos.y - last.y) <= dist;
    last = { t, x: pos.x, y: pos.y };
    return !repeat;
  };
}
const STROKE_EVERY_MS = 250;
const SLOP = 0.04; // fraction of the shorter screen side

export function attachGestures(el, { onGesture, onThreeFinger, onAnyDown }) {
  const pointers = new Map();
  let g = null; // the single-finger gesture in progress
  let multi = false; // a multi-finger touch is in progress: suppress everything until all lift
  let threeFired = false; // the three-finger callback already ran for this touch
  const acceptTap = createTapFilter();

  const norm = (e) => {
    const r = el.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    const y = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
    return { x: Math.round(x * 1000) / 1000, y: Math.round(y * 1000) / 1000 };
  };

  const emit = (gesture, pos) => onGesture({ gesture, x: pos.x, y: pos.y });

  const endGesture = (pos) => {
    if (!g) return;
    clearTimeout(g.timer);
    if (g.held) emit('release', pos || g.last);
    g = null;
  };

  el.addEventListener('pointerdown', (e) => {
    // A mouse stands in for a finger with its main button only (no right/middle clicks).
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    onAnyDown?.(e);
    pointers.set(e.pointerId, e);
    try { el.setPointerCapture(e.pointerId); } catch { /* ignore */ }

    if (pointers.size >= 3) {
      if (!threeFired) {
        threeFired = true;
        onThreeFinger?.();
      }
      multi = true;
      endGesture();
      return;
    }
    if (pointers.size > 1 || multi) {
      multi = true;
      endGesture();
      return;
    }

    const pos = norm(e);
    g = {
      id: e.pointerId,
      start: { x: e.clientX, y: e.clientY },
      t0: performance.now(),
      last: pos,
      moved: false,
      held: false, // a long_press or stroke was sent, so a release is owed
      lastStroke: 0,
      timer: setTimeout(() => {
        if (g && !g.moved) {
          g.held = true;
          emit('long_press', g.last);
        }
      }, LONG_PRESS_MS),
    };
  });

  el.addEventListener('pointermove', (e) => {
    if (!g || e.pointerId !== g.id || multi) return;
    g.last = norm(e);
    const slop = SLOP * Math.min(window.innerWidth, window.innerHeight);
    if (!g.moved && Math.hypot(e.clientX - g.start.x, e.clientY - g.start.y) > slop) {
      g.moved = true;
      clearTimeout(g.timer);
    }
    const now = performance.now();
    if (g.moved && now - g.lastStroke >= STROKE_EVERY_MS) {
      g.lastStroke = now;
      g.held = true;
      emit('stroke', g.last);
    }
  });

  const up = (e) => {
    pointers.delete(e.pointerId);
    if (multi) {
      if (pointers.size === 0) multi = threeFired = false;
      return;
    }
    if (!g || e.pointerId !== g.id) return;
    const pos = norm(e);
    if (!g.held && !g.moved && e.type === 'pointerup') {
      clearTimeout(g.timer);
      if (acceptTap(pos, performance.now())) emit('tap', pos);
      g = null;
      return;
    }
    endGesture(pos);
  };
  el.addEventListener('pointerup', up);
  el.addEventListener('pointercancel', up);
}
