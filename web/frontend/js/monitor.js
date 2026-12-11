// JARVIS components tab (inside System Monitor): the real state of every JARVIS component, from /api/monitor.
// CPU / memory / disk / processes live in the Monitor and Processes tabs; this adds backend, voice, modules,
// terminals, downloads, VPN and network throughput.
import { get } from "./api.js";
import { bar, bytes, card, duration, h, pill } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const stat = (label, value, cls = "") => h("div", { class: `stat ${cls}` }, h("small", {}, label), h("b", {}, value ?? "–"));
const OK = { operational: "ok", running: "ok", served: "ok" };

export async function componentsTab(body, alive) {
  const box = h("div", { class: "col" });
  set(body, box);
  let last = null;
  async function paint() {
    const m = await get("/api/monitor"), s = m.snapshot;
    let rx = null, tx = null;
    if (last) { const dt = Math.max(0.5, s.ts - last.ts); rx = (s.net.recv - last.net.recv) / dt; tx = (s.net.sent - last.net.sent) / dt; }
    last = s;
    const term = m.terminal.sessions.filter((x) => x.alive);
    set(box,
      card("JARVIS components", h("div", { class: "statbox" },
        stat("Backend", `${m.backend.status} · v${m.backend.version}`, "ok"), stat("Backend uptime", duration(m.backend.uptime_s)), stat("Backend memory", bytes(m.backend.rss)), stat("Live clients", String(m.backend.ws_clients)),
        stat("Frontend", m.frontend.status, "ok"), stat("Voice (Kokoro)", m.voice.status, OK[m.voice.status] || "warn"),
        stat("Terminals", term.length ? `${term.length} open` : "none open"), stat("Downloads", m.downloads.active ? `${m.downloads.active} active` : "idle"),
        stat("VPN", m.vpn.error ? "unavailable" : m.vpn.connected ? `connected: ${m.vpn.profile}` : "disconnected", m.vpn.connected ? "ok" : ""),
        stat("Network ↓", rx == null ? "measuring…" : `${bytes(rx)}/s`), stat("Network ↑", tx == null ? "measuring…" : `${bytes(tx)}/s`))),
      card("Modules", h("div", { class: "row wrap" }, m.modules.map((x) => pill(`${x.name}: ${x.status.replace("_", " ")}`, !x.enabled ? "" : x.status === "operational" ? "ok" : x.status === "unchecked" ? "" : "warn")))),
      m.downloads.items.length ? card("Download activity", m.downloads.items.map((d) => h("div", { class: "col" }, h("div", {}, d.filename, "  ", h("span", { class: "muted" }, `${bytes(d.downloaded_bytes)}${d.total_bytes ? ` / ${bytes(d.total_bytes)}` : ""}${d.speed_bps ? ` · ${bytes(d.speed_bps)}/s` : ""}`)), bar(d.total_bytes ? (d.downloaded_bytes / d.total_bytes) * 100 : 0)))) : null);
  }
  await paint();
  const t = setInterval(() => { if (!alive()) return clearInterval(t); paint().catch(() => {}); }, 3000);
}
