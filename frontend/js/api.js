// API + WebSocket client. The owner token arrives via the URL fragment (#token=…) from the launcher
// and is kept in localStorage; paired devices store their device token the same way.

const listeners = new Map();
let ws = null;
let wsBackoff = 1000;
let wsWanted = false;

function readStore(key) { try { return localStorage.getItem(key); } catch { return null; } }
function writeStore(key, val) { try { val === null ? localStorage.removeItem(key) : localStorage.setItem(key, val); } catch { /* storage unavailable */ } }

export const auth = {
  token: null,
  init() {
    const m = location.hash.match(/token=([^&]+)/);
    if (m) {
      this.token = decodeURIComponent(m[1]);
      writeStore("jarvis.token", this.token);
      history.replaceState(null, "", location.pathname + location.search);
    } else {
      this.token = readStore("jarvis.token");
    }
    return this.token;
  },
  set(token) { this.token = token; writeStore("jarvis.token", token); },
  clear() { this.token = null; writeStore("jarvis.token", null); },
};

export class ApiError extends Error {
  constructor(status, detail) { super(detail || `HTTP ${status}`); this.status = status; this.detail = detail; }
}

export async function api(method, path, body, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
  let payload = body;
  if (body !== undefined && !(body instanceof FormData)) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const res = await fetch(path, { method, headers, body: payload, signal: opts.signal });
  if (opts.raw) { if (!res.ok) throw new ApiError(res.status, await res.text()); return res; }
  let data = null;
  const text = await res.text();
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const detail = data && typeof data === "object" ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? data)) : String(data);
    if (res.status === 401) emit("auth.required", { detail });
    throw new ApiError(res.status, detail);
  }
  return data;
}
export const get = (p, o) => api("GET", p, undefined, o);
export const post = (p, b = {}, o) => api("POST", p, b, o);
export const patch = (p, b = {}) => api("PATCH", p, b);
export const del = (p) => api("DELETE", p);
export const tool = (name, args = {}) => post(`/api/tools/${name}`, { args });

export function on(type, fn) {
  if (!listeners.has(type)) listeners.set(type, new Set());
  listeners.get(type).add(fn);
  return () => listeners.get(type)?.delete(fn);
}
export function emit(type, data) {
  for (const key of [type, "*"]) for (const fn of listeners.get(key) || []) { try { fn(data, type); } catch (e) { console.error(e); } }
}

export function connect() {
  wsWanted = true;
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => { ws.send(JSON.stringify({ type: "auth", token: auth.token })); };
  ws.onmessage = (e) => {
    let ev;
    try { ev = JSON.parse(e.data); } catch { return; }
    if (ev.type === "hello") { wsBackoff = 1000; emit("ws.open", ev.data); }
    if (ev.type === "auth.error") { wsWanted = false; emit("auth.required", ev.data); }
    emit(ev.type, ev.data);
  };
  ws.onclose = () => {
    emit("ws.close", {});
    if (wsWanted) { setTimeout(connect, wsBackoff); wsBackoff = Math.min(wsBackoff * 1.7, 15000); }
  };
  ws.onerror = () => { try { ws.close(); } catch { /* ignore */ } };
}
export function wsSend(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }
export function disconnect() { wsWanted = false; try { ws?.close(); } catch { /* ignore */ } }
setInterval(() => wsSend({ type: "ping" }), 25000);
