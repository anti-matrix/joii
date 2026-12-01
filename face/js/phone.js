// phone.js: browser APIs that make the phone a body: wake lock, fullscreen,
// vibration, battery. Every function degrades quietly when an API is missing
// (most need HTTPS; Brave may also block some behind Shields).

export const phoneState = {
  wakeLock: 'off', // 'off' | 'on' | 'unsupported' | 'error'
};

let wakeLock = null;

export async function requestWakeLock() {
  if (!('wakeLock' in navigator)) {
    phoneState.wakeLock = 'unsupported';
    return;
  }
  if (wakeLock || document.visibilityState !== 'visible') return;
  try {
    wakeLock = await navigator.wakeLock.request('screen');
    phoneState.wakeLock = 'on';
    wakeLock.addEventListener('release', () => {
      wakeLock = null;
      phoneState.wakeLock = 'off';
    });
  } catch {
    phoneState.wakeLock = 'error';
  }
}

// The lock is dropped by the browser whenever the page is hidden: take it back.
export function keepScreenOn() {
  requestWakeLock();
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') requestWakeLock();
  });
}

export function enterFullscreen() {
  const el = document.documentElement;
  if (document.fullscreenElement || !document.fullscreenEnabled || !el.requestFullscreen) return;
  el.requestFullscreen({ navigationUI: 'hide' }).catch(() => {});
}

export function vibrate(ms) {
  const n = Math.max(0, Math.min(5000, Math.round(Number(ms) || 0)));
  if (!n || !('vibrate' in navigator)) return false;
  return navigator.vibrate(n);
}

// Resolves to the BatteryManager, or null if the Battery API is unavailable or blocked.
let batteryPromise = null;
export function getBattery() {
  if (!batteryPromise) {
    batteryPromise = (async () => {
      if (typeof navigator.getBattery !== 'function') return null;
      try {
        const b = await navigator.getBattery();
        return b && typeof b.level === 'number' ? b : null;
      } catch {
        return null;
      }
    })();
  }
  return batteryPromise;
}
