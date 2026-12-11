// Client-side latency marks: tab switches, startup, chat round trip. Voice timing already exists
// (window.__lastSpeech, set by voice.js) and is read from here, not duplicated. Kept in memory only,
// shown by the Performance Monitor tab (perfmon.js) alongside the server's own numbers (/api/perf/*).
const MAX = 300;
const log = {};
const pending = new Map();

export function markStart(kind, key = "_") { pending.set(`${kind}:${key}`, performance.now()); }
export function markEnd(kind, key = "_", extra = {}) {
  const k = `${kind}:${key}`;
  const t0 = pending.get(k); if (t0 == null) return null;
  pending.delete(k);
  const ms = Math.round(performance.now() - t0);
  const list = (log[kind] ||= []);
  list.push({ ms, at: Date.now(), ...extra });
  if (list.length > MAX) list.shift();
  return ms;
}
export function recent(kind) { return log[kind] || []; }
export function all() { return log; }

const appT0 = performance.now();
let appReadyMs = null;
export function markAppReady() { if (appReadyMs == null) appReadyMs = Math.round(performance.now() - appT0); }
export function appReady() { return appReadyMs; }
