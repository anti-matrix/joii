// link.js: WebSocket client for the body interface protocol (docs/phone-spec.md).
//
// Envelope: {"v": 1, "kind": "event"|"command"|"stream", "name", "ts", "src", "data"}
// The face app sends `event`s and receives `command`s. On every (re)connect it
// sends `hello` with its capabilities. Reconnects with exponential backoff.

export const PROTOCOL_VERSION = 1;
export const SRC = 'phone-face';

const BACKOFF_MIN = 1000;
const BACKOFF_MAX = 30000;
const CONNECT_TIMEOUT = 10000;

// status: 'off' (no brain address) | 'connecting' | 'open' | 'waiting' (backoff before retry)
export class BrainLink {
  constructor({ getCaps, onCommand, onStatus, onReady, onLog }) {
    this.getCaps = getCaps;
    this.onReady = onReady;
    this.onCommand = onCommand;
    this.onStatus = onStatus;
    this.onLog = onLog;
    this.url = '';
    this.ws = null;
    this.status = 'off';
    this.attempt = 0;
    this.retryTimer = null;
    this.connectTimer = null;
    this.retryAt = 0;

    window.addEventListener('online', () => this.retryNow());
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') this.retryNow();
    });
  }

  setUrl(url) {
    this.url = (url || '').trim();
    this.attempt = 0;
    this._teardown();
    if (this.url) this._connect();
    else this._setStatus('off');
  }

  // Skip the remaining backoff (e.g. network came back, page visible again).
  retryNow() {
    if (this.url && this.status === 'waiting') {
      clearTimeout(this.retryTimer);
      this._connect();
    }
  }

  get isOpen() {
    return this.status === 'open';
  }

  send(name, data = {}, kind = 'event') {
    const msg = { v: PROTOCOL_VERSION, kind, name, ts: Date.now(), src: SRC, data };
    if (!this.isOpen) return false;
    this.ws.send(JSON.stringify(msg));
    this.onLog?.('out', msg);
    return true;
  }

  _setStatus(status) {
    if (status === this.status) return;
    const prev = this.status;
    this.status = status;
    this.onStatus?.(status, prev);
  }

  _teardown() {
    clearTimeout(this.retryTimer);
    clearTimeout(this.connectTimer);
    if (this.ws) {
      const ws = this.ws;
      this.ws = null;
      ws.onopen = ws.onclose = ws.onerror = ws.onmessage = null;
      try { ws.close(1000, 'client closing'); } catch { /* already closed */ }
    }
  }

  _connect() {
    this._teardown();
    this._setStatus('connecting');
    let ws;
    try {
      ws = new WebSocket(this.url);
    } catch (err) {
      this.onLog?.('err', `bad brain address: ${err.message}`);
      this._scheduleRetry();
      return;
    }
    this.ws = ws;
    this.connectTimer = setTimeout(() => {
      if (ws.readyState === WebSocket.CONNECTING) {
        this.onLog?.('err', 'connect timed out');
        this._onClosed();
      }
    }, CONNECT_TIMEOUT);

    ws.onopen = async () => {
      clearTimeout(this.connectTimer);
      this.attempt = 0;
      this._setStatus('open');
      const caps = await this.getCaps();
      if (this.send('hello', { body: 'phone', caps })) this.onReady?.();
    };
    ws.onmessage = (ev) => this._onMessage(ev.data);
    ws.onerror = () => { /* onclose follows */ };
    ws.onclose = (ev) => {
      this.onLog?.('err', `disconnected (code ${ev.code})`);
      this._onClosed();
    };
  }

  _onClosed() {
    this._teardown();
    this._scheduleRetry();
  }

  _scheduleRetry() {
    if (!this.url) return;
    const base = Math.min(BACKOFF_MAX, BACKOFF_MIN * 2 ** this.attempt);
    const delay = Math.round(base * (0.75 + Math.random() * 0.5));
    this.attempt += 1;
    this.retryAt = Date.now() + delay;
    this._setStatus('waiting');
    this.retryTimer = setTimeout(() => this._connect(), delay);
  }

  _onMessage(raw) {
    let msg;
    try {
      msg = JSON.parse(raw);
    } catch {
      this.onLog?.('err', `not JSON: ${String(raw).slice(0, 80)}`);
      return;
    }
    const valid = msg && typeof msg === 'object'
      && msg.v === PROTOCOL_VERSION
      && msg.kind === 'command'
      && typeof msg.name === 'string';
    if (!valid) {
      this.onLog?.('err', `ignored invalid message: ${String(raw).slice(0, 120)}`);
      return;
    }
    if (msg.data == null || typeof msg.data !== 'object') msg.data = {};
    this.onLog?.('in', msg);
    this.onCommand?.(msg);
  }
}
