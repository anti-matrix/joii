// face.js: joii's parametric face model and canvas renderer.
//
// PARAMETER SET
// Every expression is one flat vector of numbers. Emotions are points in this
// space, a blend is the weighted sum of points, and a transition is an eased
// interpolation between two vectors. Nothing is drawn from per-emotion art, so
// any mix of emotions produces a valid face.
//
//   eyeOpen      0..1.4  vertical eye openness (0 = closed line, 1 = normal, >1 = wide)
//   eyeSmile     0..1    lower lid pushed up: 0 = round eye, 0.5 = flat bottom, 1 = "^" arc
//   lidDrop      0..1    how far the upper lid comes down over the eye
//   lidTilt     -1..1    lid slant: + inner corners low (annoyed), - outer corners low (sad, worried)
//   eyeAsym     -1..1    one eye wider than the other (+ = right eye wider): the quizzical look
//   eyeScale   0.8..1.2  overall eye size
//   pupilSize    0..1    pupil radius relative to the eye (small = fear/shock, big = interest)
//   pupilX      -1..1    the emotion's own gaze bias, added to `look` and idle drift (+ = right)
//   pupilY      -1..1    same, vertical (+ = down)
//   mouthCurve  -1..1    + smile, - frown
//   mouthOpen    0..1    0 = single line, 1 = wide open
//   mouthWidth   0..1    narrow "o" to wide grin
//   mouthWobble  0..1    wavy mouth line (nervous)
//   blush        0..1    cheek blush (soft patch plus three little strokes)
//   headTilt    -1..1    whole-face roll; 1 = about 14 degrees (+ = clockwise)
//   faceY       -1..1    whole-face vertical shift (+ = droop down, - = perk up)
//   tremble      0..1    fast small jitter
//
// Gaze (`look`), idle drift, blinking, breathing, speaking and sleep are
// layered on top of the blended vector at render time, so they work the same
// under any emotion.

export const PARAM_KEYS = [
  'eyeOpen', 'eyeSmile', 'lidDrop', 'lidTilt', 'eyeAsym', 'eyeScale',
  'pupilSize', 'pupilX', 'pupilY',
  'mouthCurve', 'mouthOpen', 'mouthWidth', 'mouthWobble',
  'blush', 'headTilt', 'faceY', 'tremble',
];

const BASE = {
  eyeOpen: 1, eyeSmile: 0, lidDrop: 0, lidTilt: 0, eyeAsym: 0, eyeScale: 1,
  pupilSize: 0.55, pupilX: 0, pupilY: 0,
  mouthCurve: 0.3, mouthOpen: 0, mouthWidth: 0.45, mouthWobble: 0,
  blush: 0.12, headTilt: 0, faceY: 0, tremble: 0,
};
const def = (o) => Object.freeze({ ...BASE, ...o });

export const EMOTIONS = Object.freeze({
  neutral: def({}),
  happy: def({
    eyeOpen: 0.95, eyeSmile: 0.8, pupilSize: 0.6,
    mouthCurve: 1, mouthOpen: 0.35, mouthWidth: 0.8, blush: 0.8, faceY: -0.05,
  }),
  sad: def({
    eyeOpen: 0.85, lidDrop: 0.12, lidTilt: -0.7, pupilSize: 0.62, pupilY: 0.45,
    mouthCurve: -0.75, mouthWidth: 0.4, blush: 0, faceY: 0.12, headTilt: -0.15,
  }),
  curious: def({
    eyeOpen: 1.12, eyeAsym: 0.22, pupilSize: 0.68, pupilX: 0.35, pupilY: -0.25,
    mouthCurve: 0.1, mouthOpen: 0.12, mouthWidth: 0.15, headTilt: 0.6, blush: 0.1,
  }),
  surprised: def({
    eyeOpen: 1.35, eyeScale: 1.12, pupilSize: 0.34,
    mouthCurve: 0, mouthOpen: 0.75, mouthWidth: 0.12, faceY: -0.1, blush: 0.05,
  }),
  sleepy: def({
    eyeOpen: 0.8, lidDrop: 0.55, lidTilt: -0.15, pupilY: 0.35,
    mouthCurve: 0.05, mouthOpen: 0.06, mouthWidth: 0.25, headTilt: -0.3, faceY: 0.1,
  }),
  annoyed: def({
    eyeOpen: 0.9, lidDrop: 0.3, lidTilt: 0.8, pupilSize: 0.5, pupilX: -0.4,
    mouthCurve: -0.4, mouthWidth: 0.35, blush: 0, headTilt: -0.15,
  }),
  scared: def({
    eyeOpen: 1.28, lidTilt: -0.3, pupilSize: 0.22,
    mouthCurve: -0.4, mouthWidth: 0.4, mouthWobble: 1,
    blush: 0, faceY: 0.06, tremble: 1,
  }),
});

export const EMOTION_NAMES = Object.keys(EMOTIONS);

// Internal pose for the sleeping face (sleep command, or disconnected from the brain).
const ASLEEP = def({
  eyeOpen: 0, pupilSize: 0.5, mouthCurve: 0, mouthOpen: 0.14, mouthWidth: 0.08,
  blush: 0.3, faceY: 0.08, headTilt: -0.2,
});

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const lerp = (a, b, t) => a + (b - a) * t;
const easeInOutCubic = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const approach = (cur, target, rate, dt) => cur + (target - cur) * (1 - Math.exp(-rate * dt));

// Turns a commanded blend like {happy: 0.7, curious: 0.3} into normalized weights.
// Unknown names and non-positive weights are dropped. If the weights (including
// an explicit `neutral`) sum to more than 1 they are scaled down to 1; if less,
// neutral fills the remainder.
export function normalizeBlend(input) {
  const out = {};
  let sum = 0;
  for (const [name, raw] of Object.entries(input || {})) {
    const w = Number(raw);
    if (!(name in EMOTIONS) || !Number.isFinite(w) || w <= 0) continue;
    out[name] = Math.min(1, w);
    sum += out[name];
  }
  if (sum > 1) {
    for (const k of Object.keys(out)) out[k] /= sum;
    sum = 1;
  }
  out.neutral = (out.neutral || 0) + (1 - sum);
  return out;
}

export function blendToParams(blend) {
  const weights = normalizeBlend(blend);
  const p = {};
  for (const key of PARAM_KEYS) p[key] = 0;
  for (const [name, w] of Object.entries(weights)) {
    for (const key of PARAM_KEYS) p[key] += EMOTIONS[name][key] * w;
  }
  return p;
}

function cubic(a, b, c, d, t) {
  const u = 1 - t;
  return u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d;
}

// Keeps the part of a closed polygon on or below the line y = lineY(x)
// (Sutherland-Hodgman against a single edge).
function clipBelowLine(poly, lineY) {
  const out = [];
  const inside = (pt) => pt[1] >= lineY(pt[0]);
  for (let i = 0; i < poly.length; i++) {
    const a = poly[i];
    const b = poly[(i + 1) % poly.length];
    const ia = inside(a);
    const ib = inside(b);
    if (ia) out.push(a);
    if (ia !== ib) {
      const da = a[1] - lineY(a[0]);
      const db = b[1] - lineY(b[0]);
      const t = da / (da - db);
      out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
    }
  }
  return out;
}

const COLORS = {
  bg: '#0c0e13',
  line: '#eef1fb',
  mouthInside: '#1b1f2a',
  blush: '255, 143, 171',
};

export class Face {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.dpr = 1;

    this.blend = { neutral: 1 };
    this.cur = blendToParams(this.blend);
    this.from = { ...this.cur };
    this.to = { ...this.cur };
    this.tStart = 0;
    this.tDur = 0;

    this.asleep = false;
    this.sleepAmt = 0; // eased 0..1, drives dimming and the floating z's

    this.blinkStart = -1;
    this.nextBlink = performance.now() + 1500;

    this.gaze = { x: 0, y: 0 }; // last `look` target
    this.gazeCur = { x: 0, y: 0 };
    this.lastLook = -Infinity;
    this.drift = { x: 0, y: 0 };
    this.driftCur = { x: 0, y: 0 };
    this.nextDrift = 0;

    this.speakUntil = 0;
    this.talk = 0;
    this.talkTarget = 0;
    this.nextSyllable = 0;

    this.last = performance.now();
    this._resize = this._resize.bind(this);
    window.addEventListener('resize', this._resize);
    this._resize();
    this._frame = this._frame.bind(this);
    requestAnimationFrame(this._frame);
  }

  // ---- commands -----------------------------------------------------------

  setBlend(blend, transitionMs = 400) {
    this.blend = normalizeBlend(blend);
    if (!this.asleep) this._transitionTo(blendToParams(this.blend), transitionMs);
  }

  setAsleep(asleep) {
    if (asleep === this.asleep) return;
    this.asleep = asleep;
    this.speakUntil = 0;
    this._transitionTo(asleep ? ASLEEP : blendToParams(this.blend), asleep ? 1400 : 700);
    if (!asleep) this.blink();
  }

  blink() {
    if (this.asleep) return;
    this.blinkStart = performance.now();
  }

  look(x, y) {
    this.gaze.x = clamp(Number(x) || 0, -1, 1);
    this.gaze.y = clamp(Number(y) || 0, -1, 1);
    this.lastLook = performance.now();
    this.drift.x = this.drift.y = 0;
  }

  speak(ms) {
    this.speakUntil = performance.now() + Math.max(0, ms);
    this.nextSyllable = 0;
  }

  // ---- internals ----------------------------------------------------------

  _transitionTo(target, ms) {
    this.from = { ...this.cur };
    this.to = { ...target };
    this.tStart = performance.now();
    this.tDur = Math.max(0, Number(ms) || 0);
    if (this.tDur === 0) this.cur = { ...target };
  }

  _resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 3);
    const w = window.innerWidth;
    const h = window.innerHeight;
    this.dpr = dpr;
    this.w = w;
    this.h = h;
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
    this.canvas.style.width = w + 'px';
    this.canvas.style.height = h + 'px';
  }

  _update(now, dt) {
    // Expression transition
    if (this.tDur > 0) {
      const t = clamp((now - this.tStart) / this.tDur, 0, 1);
      const e = easeInOutCubic(t);
      for (const k of PARAM_KEYS) this.cur[k] = lerp(this.from[k], this.to[k], e);
      if (t >= 1) this.tDur = 0;
    }

    this.sleepAmt = approach(this.sleepAmt, this.asleep ? 1 : 0, 2.5, dt);

    // Idle blinks every 2 to 6 s, sometimes a double blink
    if (!this.asleep && now >= this.nextBlink) {
      this.blink();
      const double = Math.random() < 0.15;
      this.nextBlink = now + (double ? 260 : 2000 + Math.random() * 4000);
    }

    // Idle eye drift: only when nobody has sent `look` for a while
    const idle = now - this.lastLook > 3000 && !this.asleep;
    if (idle && now >= this.nextDrift) {
      this.drift.x = (Math.random() * 2 - 1) * 0.3;
      this.drift.y = (Math.random() * 2 - 1) * 0.18;
      this.nextDrift = now + 1500 + Math.random() * 3000;
    } else if (!idle) {
      this.drift.x = this.drift.y = 0;
    }
    this.driftCur.x = approach(this.driftCur.x, this.drift.x, 1.6, dt);
    this.driftCur.y = approach(this.driftCur.y, this.drift.y, 1.6, dt);
    this.gazeCur.x = approach(this.gazeCur.x, this.asleep ? 0 : this.gaze.x, 14, dt);
    this.gazeCur.y = approach(this.gazeCur.y, this.asleep ? 0 : this.gaze.y, 14, dt);

    // Speaking: the mouth opens and closes on random "syllables"
    if (now < this.speakUntil) {
      if (now >= this.nextSyllable) {
        this.talkTarget = Math.random() < 0.15 ? 0 : 0.12 + Math.random() * 0.4;
        this.nextSyllable = now + 80 + Math.random() * 110;
      }
    } else {
      this.talkTarget = 0;
    }
    this.talk = approach(this.talk, this.talkTarget, 22, dt);
  }

  _blinkFactor(now) {
    if (this.blinkStart < 0) return 1;
    const t = now - this.blinkStart;
    if (t < 70) return 1 - t / 70;
    if (t < 100) return 0;
    if (t < 210) return easeInOutCubic((t - 100) / 110);
    this.blinkStart = -1;
    return 1;
  }

  _frame(now) {
    const dt = Math.min(0.1, (now - this.last) / 1000);
    this.last = now;
    this._update(now, dt);
    this._draw(now);
    requestAnimationFrame(this._frame);
  }

  _draw(now) {
    const { ctx, dpr, w, h } = this;
    const p = this.cur;
    const sec = now / 1000;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = COLORS.bg;
    ctx.fillRect(0, 0, w, h);

    // Face units: the face spans roughly x -1..1, y -0.7..0.6
    const u = Math.min(w / 2.1, h / 1.35);
    const breathAmp = lerp(0.008, 0.02, this.sleepAmt);
    const breathPeriod = lerp(4, 5.5, this.sleepAmt);
    const breath = 1 + breathAmp * Math.sin((sec * 2 * Math.PI) / breathPeriod);
    const tr = p.tremble;
    const jx = tr * 0.006 * (Math.sin(sec * 53) + 0.6 * Math.sin(sec * 37 + 1.3));
    const jy = tr * 0.005 * (Math.sin(sec * 47 + 0.7) + 0.6 * Math.sin(sec * 61));

    ctx.save();
    ctx.translate(w / 2, h / 2);
    ctx.scale(u, u);
    ctx.translate(jx, 0.02 + p.faceY * 0.12 + jy);
    ctx.rotate(p.headTilt * 0.25);
    ctx.scale(breath, breath);

    ctx.globalAlpha = 1 - 0.45 * this.sleepAmt;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.strokeStyle = COLORS.line;
    ctx.fillStyle = COLORS.line;
    ctx.lineWidth = 0.034;

    const blinkF = this._blinkFactor(now);
    const gx = clamp(p.pupilX + this.gazeCur.x + this.driftCur.x, -1, 1);
    const gy = clamp(p.pupilY + this.gazeCur.y + this.driftCur.y, -1, 1);

    this._drawBlush(p);
    this._drawEye(p, -1, blinkF, gx, gy);
    this._drawEye(p, 1, blinkF, gx, gy);
    this._drawMouth(p, this.talk, sec);
    if (this.sleepAmt > 0.02) this._drawZs(sec);

    ctx.restore();
  }

  _drawEye(p, side, blinkF, gx, gy) {
    const { ctx } = this;
    const sc = p.eyeScale;
    const cx = side * 0.42;
    const cy = -0.12;
    const rx = 0.16 * sc;
    const ry0 = 0.19 * sc;
    const open = Math.max(0, p.eyeOpen * (1 + side * p.eyeAsym * 0.5) * blinkF);
    const ry = ry0 * open;
    const s = clamp(p.eyeSmile, 0, 1);
    const K = 4 / 3;
    // Nearly closed eyes bow downward (a calm "‿"), or upward ("^") when smiling.
    const closeArc = (1 - Math.min(open / 0.3, 1)) * 0.05 * sc * (1 - 2 * s);
    const topY = cy - K * ry + K * closeArc;
    const botY = cy + K * ry * (1 - 2 * s) + K * closeArc;

    // Sample the eye outline (top curve left to right, bottom curve back).
    const N = 32;
    let poly = [];
    for (let i = 0; i <= N; i++) {
      const t = i / N;
      poly.push([cubic(cx - rx, cx - rx, cx + rx, cx + rx, t), cubic(cy, topY, topY, cy, t)]);
    }
    for (let i = 1; i < N; i++) {
      const t = i / N;
      poly.push([cubic(cx + rx, cx + rx, cx - rx, cx - rx, t), cubic(cy, botY, botY, cy, t)]);
    }

    // Upper lid: a straight line across the eye. The outline is clipped against
    // it as a polygon, so the lid becomes part of one shape with round joins.
    const lidOn = p.lidDrop > 0.002 || Math.abs(p.lidTilt) > 0.002;
    if (lidOn && ry > 0.004) {
      const eyeTop = cy - ry;
      const eyeH = ry * (2 - 2 * s);
      const mean = eyeTop + p.lidDrop * eyeH;
      const innerX = cx - side * rx;
      const outerX = cx + side * rx;
      const tilt = p.lidTilt * 0.9 * ry;
      const slope = (mean - tilt - (mean + tilt)) / (outerX - innerX);
      const lidY = (x) => mean + tilt + (x - innerX) * slope;
      poly = clipBelowLine(poly, lidY);
    }

    const eye = new Path2D();
    if (poly.length < 2) return;
    eye.moveTo(poly[0][0], poly[0][1]);
    for (let i = 1; i < poly.length; i++) eye.lineTo(poly[i][0], poly[i][1]);
    eye.closePath();

    ctx.save();
    ctx.stroke(eye);

    // Pupil with two highlights, clipped to the eye shape
    ctx.clip(eye);
    const pr = rx * (0.15 + 0.75 * clamp(p.pupilSize, 0, 1));
    const px = cx + gx * (rx - pr) * 0.85;
    const py = cy + gy * Math.max(0, ry0 - pr) * 0.75;
    ctx.beginPath();
    ctx.arc(px, py, pr, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = COLORS.bg;
    ctx.beginPath();
    ctx.arc(px + pr * 0.36, py - pr * 0.36, pr * 0.3, 0, Math.PI * 2);
    ctx.fill();
    ctx.beginPath();
    ctx.arc(px - pr * 0.32, py + pr * 0.34, pr * 0.12, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  _drawMouth(p, talk, sec) {
    const { ctx } = this;
    const open = clamp(p.mouthOpen + talk, 0, 1);
    const hw = 0.045 + 0.16 * clamp(p.mouthWidth, 0, 1) + talk * 0.015;
    const c = p.mouthCurve;
    const my = 0.27;
    const yc = my - c * 0.035; // corners
    const yt = my + c * 0.1 - open * 0.13 * (1 - clamp(p.mouthWidth, 0, 1)); // top-lip control
    const wob = p.mouthWobble;
    const N = 28;
    const wave = (t) => wob * 0.009 * Math.sin(t * Math.PI * 5 + sec * 3) * Math.sin(t * Math.PI);

    const top = [];
    for (let i = 0; i <= N; i++) {
      const t = i / N;
      top.push([cubic(-hw, -hw * 0.4, hw * 0.4, hw, t), cubic(yc, yt, yt, yc, t) + wave(t)]);
    }

    ctx.beginPath();
    ctx.moveTo(top[0][0], top[0][1]);
    for (const [x, y] of top) ctx.lineTo(x, y);

    if (open > 0.02) {
      const yb = yt + open * 0.3;
      for (let i = 0; i <= N; i++) {
        const t = i / N;
        ctx.lineTo(cubic(hw, hw * 0.95, -hw * 0.95, -hw, t), cubic(yc, yb, yb, yc, t) - wave(1 - t));
      }
      ctx.closePath();
      ctx.fillStyle = COLORS.mouthInside;
      ctx.fill();
      ctx.fillStyle = COLORS.line;
    }
    ctx.stroke();
  }

  _drawBlush(p) {
    const b = clamp(p.blush, 0, 1);
    if (b < 0.03) return;
    const { ctx } = this;
    ctx.save();
    for (const side of [-1, 1]) {
      const bx = side * 0.6;
      const by = 0.13;
      ctx.fillStyle = `rgba(${COLORS.blush}, ${0.16 * b})`;
      ctx.beginPath();
      ctx.ellipse(bx, by, 0.11, 0.055, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = `rgba(${COLORS.blush}, ${0.85 * b})`;
      ctx.lineWidth = 0.018;
      for (let i = -1; i <= 1; i++) {
        const x = bx + i * 0.045;
        ctx.beginPath();
        ctx.moveTo(x + 0.012, by - 0.025);
        ctx.lineTo(x - 0.012, by + 0.025);
        ctx.stroke();
      }
    }
    ctx.restore();
  }

  _drawZs(sec) {
    const { ctx } = this;
    ctx.save();
    ctx.lineWidth = 0.022;
    for (let i = 0; i < 3; i++) {
      const phase = (sec / 3.6 + i / 3) % 1;
      const size = 0.035 + phase * 0.045;
      const x = 0.6 + phase * 0.18 + Math.sin(phase * 6 + i) * 0.03;
      const y = -0.3 - phase * 0.3;
      ctx.globalAlpha = this.sleepAmt * 0.7 * Math.sin(phase * Math.PI);
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x + size, y);
      ctx.lineTo(x, y + size);
      ctx.lineTo(x + size, y + size);
      ctx.stroke();
    }
    ctx.restore();
  }
}
