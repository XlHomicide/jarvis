// Remote Command Centre – the laptop as seen and driven from your other devices, over Tailscale only (core/remote.py). Device status comes from
// `tailscale status`, metrics from the machine itself, application status from the same live data as JARVIS City, commands from the database.
import { bus, get, post } from "./api.js";
import { ago, bar, bytes, card, duration, empty, h, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn sm ${cls}`, onclick }, label);
const CP = { done: "ok", running: "info", failed: "err", cancelled: "", interrupted: "err" };
const rate = (b) => (b == null ? "–" : `${bytes(b)}/s`);

export async function remote(root) {
  let ov = null, busy = false, open = new Set();
  const status = h("div", { class: "col" }), devices = h("div", { class: "list" }), metrics = h("div", { class: "grid g4" }), apps = h("div", { class: "rc-apps" }), hist = h("div", { class: "col" }), banner = h("div");

  async function loadOverview() {
    try { ov = await get("/api/remote/overview"); } catch (e) { return set(status, h("div", { class: "banner err" }, `Cannot read remote status: ${e.message}`)); }
    const t = ov.tailnet, l = ov.laptop;
    set(banner, t.public_exposure ? h("div", { class: "banner err" }, h("b", {}, "PUBLIC EXPOSURE: "), "Tailscale Funnel is ON – something on this laptop is published to the public internet. JARVIS should only be reachable inside your tailnet. Turn it off with ", h("code", {}, "tailscale funnel reset"), ".") : !t.installed ? h("div", { class: "banner warn" }, t.note) : null);
    set(status, h("div", { class: "row wrap", style: { gap: "8px" } }, pill(l.online ? `${l.hostname} ONLINE` : "OFFLINE", l.online ? "ok" : "err"), pill(`up ${duration(l.uptime_s)}`, ""),
      pill(l.loopback_only ? "JARVIS listens on loopback only" : `listens on ${l.jarvis_listens_on}`, l.loopback_only ? "ok" : "warn"),
      pill(t.installed ? (t.running ? "Tailscale running" : `Tailscale ${t.state || "stopped"}`) : "Tailscale not installed", t.running ? "ok" : "err"),
      t.installed ? pill(l.tailscale.reachable_from_tailnet ? "reachable from your tailnet (Serve)" : "not served to the tailnet", l.tailscale.reachable_from_tailnet ? "ok" : "warn") : null, pill(`${l.live_clients} live client(s)`, ""),
      pill(`you are on: ${ov.viewer.client}`, "info")));
    set(devices, t.installed ? (t.devices.length ? t.devices.map((d) => h("div", { class: "item" }, h("span", { class: `dot ${d.online ? "ok" : "err"}` }), h("div", { class: "grow" }, h("div", { class: "title" }, d.name), h("small", { class: "muted" }, `${d.os || "?"} · ${d.ip || ""} · ${d.online ? (d.direct ? "direct" : d.relay ? `relay ${d.relay}` : "online") : `offline, last seen ${d.last_seen && d.last_seen.startsWith("0001") ? "never" : d.last_seen || "?"}`}`)), pill(d.online ? "online" : "offline", d.online ? "ok" : ""))) : empty("No other devices on this tailnet")) : empty("Tailscale is not installed"));
  }
  async function loadMetrics() {
    const [m, a] = await Promise.all([get("/api/remote/metrics").catch(() => null), get("/api/remote/apps").catch(() => null)]);
    if (m) set(metrics, h("div", { class: "stat" }, h("small", {}, "CPU"), h("b", {}, `${m.cpu.toFixed(0)}%`), bar(m.cpu), h("small", { class: "muted" }, `load ${m.load.join(" ")}`)), h("div", { class: "stat" }, h("small", {}, "Memory"), h("b", {}, `${m.mem.percent.toFixed(0)}%`), bar(m.mem.percent), h("small", { class: "muted" }, `${bytes(m.mem.used)} / ${bytes(m.mem.total)}`)),
      h("div", { class: "stat" }, h("small", {}, "Storage"), h("b", {}, `${m.disk.percent.toFixed(0)}%`), bar(m.disk.percent), h("small", { class: "muted" }, `${bytes(m.disk.free)} free`)), h("div", { class: "stat" }, h("small", {}, "Network"), h("b", {}, `↓ ${rate(m.net.down_bps)}`), h("small", { class: "muted" }, `↑ ${rate(m.net.up_bps)}`)));
    if (a) set(apps, Object.entries(a.apps).map(([k, v]) => h("a", { class: "rc-app", href: `#/${k === "headquarters" ? "headquarters" : k}`, title: v.task || v.status }, h("span", { class: `jc-dot s-${v.status}` }), h("span", {}, k), h("small", { class: "muted" }, v.status))));
  }
  async function loadHist() {
    const rows = await get("/api/remote/commands?limit=30").catch(() => []);
    set(hist, rows.length ? rows.map((c) => h("div", { class: `op-row s-${c.status.startsWith("waiting") ? "pending" : c.status === "done" ? "completed" : c.status}` },
      h("div", { class: "op-main" }, h("div", { class: "row wrap", style: { gap: "8px" } }, pill(c.status, c.status.startsWith("waiting") ? "warn" : CP[c.status]), pill(c.kind, ""), h("b", { class: "mono" }, c.command.slice(0, 120))),
        h("small", { class: "muted" }, `${c.device || c.created_via} · ${c.finished_at ? "finished " + ago(c.finished_at) : "started " + ago(c.started_at)}${c.error ? " · " + c.error : ""}`),
        c.status.startsWith("waiting") ? h("div", { class: "banner warn" }, "This command needs approval on the desktop (or Face ID on your phone) before it runs. ", h("a", { href: "#/approvals" }, "Open approvals")) : null,
        open.has(c.id) && c.result != null ? h("pre", { class: "out op-log" }, typeof c.result === "string" ? c.result : JSON.stringify(c.result, null, 2)) : null),
      h("div", { class: "row", style: { gap: "6px" } }, c.result != null ? btn(open.has(c.id) ? "Hide result" : "Result", () => { open.has(c.id) ? open.delete(c.id) : open.add(c.id); loadHist(); }) : null,
        !c.finished_at ? btn("Cancel", async () => { try { await post(`/api/remote/commands/${c.id}/cancel`); } catch (e) { toast({ title: "Not cancelled", body: e.message, level: "error" }); } loadHist(); }, "danger") : null))) : empty("No remote commands yet"));
  }
  const kind = h("select", { class: "input", style: { maxWidth: "260px" } }, h("option", { value: "task" }, "Ask JARVIS (agent task)"), h("option", { value: "shell" }, "Shell command on this laptop"));
  const cmd = h("input", { class: "input", placeholder: "e.g. “How much disk space is left?”  or  df -h /", style: { flex: "1" } });
  async function send() {
    if (!cmd.value.trim()) return;
    try { const r = await post("/api/remote/commands", { kind: kind.value, command: cmd.value, device: navigator.platform || null }); toast({ title: r.duplicate ? "Already running" : "Command sent", body: kind.value === "shell" ? "Remote shell commands wait for desktop approval." : "" }); cmd.value = ""; } catch (e) { toast({ title: "Not sent", body: e.message, level: "error" }, 8000); }
    loadHist();
  }
  cmd.addEventListener("keydown", (e) => e.key === "Enter" && send());
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Remote Command Centre"), h("div", { class: "sub" }, "Reach and drive this laptop from your other devices – only through your Tailscale network. Nothing here opens a public port.")), h("div", { class: "actions" }, btn("Refresh", () => { loadOverview(); loadMetrics(); loadHist(); }))),
    banner, card("Laptop", status), h("div", { class: "grid g2" }, card("Tailnet devices", devices), card("Live system", h("div", { class: "col" }, metrics))), card("Applications", apps),
    card("Send a command", h("div", { class: "col" }, h("div", { class: "row wrap", style: { gap: "8px" } }, kind, cmd, btn("Send", send, "primary")), h("small", { class: "muted" }, "Questions go to JARVIS’s agent network. Shell commands run in a real shell, and from a remote device they always wait for approval on the desktop first."))), card("Command history & results", hist));
  await Promise.all([loadOverview(), loadMetrics(), loadHist()]);
  const p1 = poller(() => { loadMetrics(); loadHist(); }, 3000), p2 = poller(loadOverview, 12000); p1.start(); p2.start();
  const off = bus.on("remote.command", () => loadHist());
  return lifecycle(() => { p1.stop(); p2.stop(); off(); }, { onShow: () => { p1.start(); p2.start(); }, onHide: () => { p1.stop(); p2.stop(); } });
}
