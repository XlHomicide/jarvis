// Client-side state fed by the WebSocket event stream.
import { on, emit } from "./api.js";

export const store = {
  principal: null,
  health: null,
  ai: null,
  metrics: null,
  history: { cpu: [], mem: [], rx: [], tx: [] },
  agents: new Map(),
  tasks: new Map(),
  approvals: new Map(),
  notifications: [],
  voice: { state: "off", detail: "", enabled: false },
  conversationId: null,
  connected: false,
  emergency: false,
  isOwner() { return this.principal?.kind === "owner"; },
};

function pushHist(arr, v, max = 90) { arr.push(v); if (arr.length > max) arr.shift(); }

on("hello", (d) => {
  store.principal = d.principal;
  store.health = d.health;
  store.ai = d.ai;
  store.emergency = !!d.health?.emergency_stop;
  store.voice = d.voice || store.voice;
  store.agents = new Map((d.agents || []).map((a) => [a.name, a]));
  store.tasks = new Map((d.tasks || []).map((t) => [t.id, t]));
  store.approvals = new Map((d.approvals || []).map((a) => [a.id, a]));
  store.notifications = d.notifications || [];
  if (d.metrics) applyMetrics(d.metrics);
  store.connected = true;
  emit("store.reset", store);
});
on("ws.close", () => { store.connected = false; emit("store.connection", false); });
on("ws.open", () => emit("store.connection", true));

function applyMetrics(m) {
  store.metrics = m;
  pushHist(store.history.cpu, m.cpu?.percent ?? 0);
  pushHist(store.history.mem, m.memory?.percent ?? 0);
  pushHist(store.history.rx, m.network?.rx_bps ?? 0);
  pushHist(store.history.tx, m.network?.tx_bps ?? 0);
}
on("metrics", (m) => { applyMetrics(m); emit("store.metrics", m); });
on("agent.update", (a) => {
  const cur = store.agents.get(a.agent) || { name: a.agent };
  store.agents.set(a.agent, { ...cur, ...a, name: a.agent });
  emit("store.agents", store.agents);
});
on("task.update", (t) => { store.tasks.set(t.id, t); emit("store.tasks", store.tasks); });
on("approval.request", (a) => { store.approvals.set(a.id, a); emit("store.approvals", store.approvals); });
on("approval.resolved", (a) => { store.approvals.delete(a.id); emit("store.approvals", store.approvals); });
on("notification", (n) => { store.notifications.unshift(n); store.notifications.length = Math.min(store.notifications.length, 200); emit("store.notifications", n); });
on("voice.state", (v) => { store.voice = { ...store.voice, ...v }; emit("store.voice", store.voice); });
on("system.emergency", (d) => { store.emergency = d.active; emit("store.emergency", d.active); });
