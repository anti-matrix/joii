// Gesture tests: node --test face/tests   (Node 18+, no dependencies)
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.window = { innerWidth: 1000, innerHeight: 800 };
const { attachGestures, createTapFilter, TAP_MERGE_MS } = await import('../js/gestures.js');

// A stand-in for the face canvas: real EventTarget, fixed 1000x800 box at the origin.
function fakeFace() {
  const el = new EventTarget();
  el.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 800 });
  el.setPointerCapture = () => {};
  const taps = [];
  attachGestures(el, { onGesture: (g) => taps.push(g) });
  const pointer = (type, x, y, extra = {}) => {
    const e = new Event(type);
    Object.assign(e, { pointerId: 1, pointerType: 'mouse', button: 0, clientX: x, clientY: y, ...extra });
    el.dispatchEvent(e);
  };
  const click = (x, y) => { pointer('pointerdown', x, y); pointer('pointerup', x, y); };
  return { taps, pointer, click };
}

let clock = 0;
performance.now = () => clock; // the gestures read time from performance.now()

test('one click is one tap', () => {
  const f = fakeFace();
  clock += 10_000;
  f.click(500, 400);
  assert.deepEqual(f.taps, [{ gesture: 'tap', x: 0.5, y: 0.5 }]);
});

test('a burst of repeated clicks on the same spot is one tap (the bug seen in the logs)', () => {
  const f = fakeFace();
  for (let i = 0; i < 4; i++) {
    clock += 180; // the 175-185 ms spacing seen in logs/2026-12-02.jsonl
    f.click(670, 358);
  }
  assert.equal(f.taps.length, 1);
});

test('clicks after the merge window, or elsewhere, are new taps', () => {
  const f = fakeFace();
  clock += 10_000;
  f.click(500, 400);
  clock += TAP_MERGE_MS + 50;
  f.click(500, 400);
  clock += 100;
  f.click(800, 200);
  assert.equal(f.taps.length, 3);
});

test('right and middle clicks are not taps', () => {
  const f = fakeFace();
  clock += 10_000;
  f.pointer('pointerdown', 500, 400, { button: 2 });
  f.pointer('pointerup', 500, 400, { button: 2 });
  assert.equal(f.taps.length, 0);
});

test('tap filter', () => {
  const accept = createTapFilter(400, 0.02);
  assert.equal(accept({ x: 0.5, y: 0.5 }, 0), true);
  assert.equal(accept({ x: 0.505, y: 0.5 }, 300), false); // same spot, too soon
  assert.equal(accept({ x: 0.5, y: 0.5 }, 650), false); // the window restarts with each repeat
  assert.equal(accept({ x: 0.5, y: 0.5 }, 1100), true);
  assert.equal(accept({ x: 0.9, y: 0.5 }, 1150), true); // elsewhere
});
