// API client + realtime event stream shared by every view.
const desktop = window.jarvisDesktop || null;           // injected by the Electron preload
export const isDesktop = !!desktop;
let token = desktop?.token || localStorage.getItem("jarvis_token") || "";

export function setToken(t) { token = t; if (!isDesktop) localStorage.setItem("jarvis_token", t); }
export function clearToken() { token = ""; localStorage.removeItem("jarvis_token"); }
export function hasToken() { return !!token; }
export function authToken() { return token; }

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export async function api(path, { method = "GET", body, form, raw } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const res = await fetch(path, { method, headers, body: payload, credentials: "same-origin" });
  if (res.status === 401 && !path.startsWith("/api/auth")) {
    clearToken(); bus.emit("auth.required");
    throw new ApiError(401, "Not authenticated");
  }
  if (raw) return res;
  const text = await res.text();
  let data; try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) throw new ApiError(res.status, (data && data.detail) || res.statusText);
  return data;
}

export const get = (p) => api(p);
export const post = (p, body) => api(p, { method: "POST", body: body ?? {} });
export const put = (p, body) => api(p, { method: "PUT", body });
export const patch = (p, body) => api(p, { method: "PATCH", body });
export const del = (p) => api(p, { method: "DELETE" });

// ------------------------------------------------------------- event bus + websocket
class Emitter {
  constructor() { this.h = {}; }
  on(ev, fn) { (this.h[ev] ||= new Set()).add(fn); return () => this.h[ev].delete(fn); }
  emit(ev, data) { (this.h[ev] || []).forEach((fn) => { try { fn(data); } catch (e) { console.error(e); } });
                   (this.h["*"] || []).forEach((fn) => fn(ev, data)); }
}
export const bus = new Emitter();

let ws, retry = 0, pingTimer;
export function connect() {
  if (ws && ws.readyState <= 1) return;
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(token)}`);
  ws.onopen = () => { retry = 0; bus.emit("connection", true);
    clearInterval(pingTimer); pingTimer = setInterval(() => ws.readyState === 1 && ws.send("ping"), 25000); };
  ws.onmessage = (e) => { try { const m = JSON.parse(e.data); bus.emit(m.event, m.data); } catch {} };
  ws.onclose = (e) => {
    bus.emit("connection", false); clearInterval(pingTimer);
    if (e.code === 4401) { clearToken(); bus.emit("auth.required"); return; }
    setTimeout(connect, Math.min(15000, 800 * 2 ** retry++));
  };
}
export function disconnect() { if (ws) { ws.onclose = null; ws.close(); } }
