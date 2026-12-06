// Network Command Centre – interfaces, Wi-Fi, connections and open ports, devices on the LAN, Tailscale, diagnostics.
// All data comes from /api/network/* and the network agent's tools (same permissions and audit as voice/chat).
import { get, post } from "./api.js";
import { ago, bytes, card, empty, h, pill, sparkline, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const rate = (v) => v == null ? "–" : `${bytes(v)}/s`;
const gap = () => h("div", { style: { height: "12px" } });
const kv = (k, v) => h("div", { class: "row", style: { justifyContent: "space-between", gap: "12px" } }, h("span", { class: "muted" }, k), h("span", { class: "mono" }, v ?? "–"));
async function tool(name, args = {}) { return post("/api/tools/execute", { tool: name, args }); }
function result(r) {
  if (r.ok) return r.result;
  if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: r.message || "", level: "warning" });
  else toast({ title: "Failed", body: r.error || r.message || "", level: "error" });
  return null;
}
const expCls = (e) => e === "this computer only" ? "ok" : e === "tailnet only" ? "ok" : e === "all networks" || e === "internet-facing address" ? "err" : "warn";

export async function network(root) {
  let tab = (location.hash.split("?tab=")[1]) || "overview", gen = 0;
  const body = h("div");
  const tabs = h("div", { class: "tabs" }, [["overview", "Overview"], ["connections", "Connections & ports"], ["devices", "Devices"], ["tailscale", "Tailscale"], ["tools", "Diagnostics"]]
    .map(([t, l]) => h("button", { "data-t": t, onclick: () => { tab = t; render(); } }, l)));
  async function render() {
    tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.t === tab));
    const my = ++gen, alive = () => my === gen && document.body.contains(root);
    set(body, h("div", { class: "muted" }, "Loading…"));
    const view = h("div");                              // a slow tab must never overwrite the tab opened after it
    try { await ({ overview, connections, devices, tailscale, tools: diag })[tab](view, alive); }
    catch (e) { set(view, empty(`Couldn't load: ${e.message}`)); }
    if (alive()) set(body, view);
  }
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Network Command Centre"),
    h("div", { class: "sub" }, "Interfaces, Wi-Fi, connections, open ports, devices, Tailscale and diagnostics"))), tabs, body);
  render();
}

// ------------------------------------------------------------------ overview
const hist = { rx: [], tx: [] };
async function overview(body, alive) {
  const tiles = h("div", { class: "grid g4" }), ifs = h("div"), wifiBox = h("div", { class: "col" }), check = h("div");
  const rxC = h("canvas", { class: "spark tall" }), txC = h("canvas", { class: "spark tall" }), rxL = h("span", { class: "muted" }), txL = h("span", { class: "muted" });
  set(body,
    h("div", { class: "row" }, btn("📶 Is my internet working?", async (e) => {
      e.target.disabled = true; set(check, h("div", { class: "muted" }, "Testing router, internet and DNS…"));
      const r = result(await tool("internet_check")); e.target.disabled = false;
      if (!r) return set(check);
      const step = (label, s) => h("tr", {}, h("td", {}, label), h("td", {}, pill(s.reachable ?? s.resolved ? "ok" : "failed", s.reachable ?? s.resolved ? "ok" : "err")),
        h("td", { class: "mono" }, s.avg_ms != null ? `${s.avg_ms} ms avg, ${s.loss_percent}% loss` : s.time_ms != null ? `${s.time_ms} ms` : (s.error || "")));
      set(check, gap(), card("Internet check", h("div", { class: "col" }, h("ul", {}, r.findings.map((f) => h("li", {}, f))),
        h("table", { class: "table" }, step(`Router ${r.gateway?.ip || ""}`, r.router), step("Internet (1.1.1.1)", r.internet), step("DNS (example.com)", r.dns)))));
    }, "primary")),
    check, gap(), tiles, gap(),
    h("div", { class: "grid g2" }, card("Download (all interfaces)", h("div", {}, rxC), rxL), card("Upload (all interfaces)", h("div", {}, txC), txL)),
    gap(), h("div", { class: "grid g2" }, card("Interfaces", ifs), card("Wi-Fi", wifiBox)));
  let wifiDrawn = false, o_dns = [];
  async function tick() {
    let o; try { o = await get("/api/network/overview"); } catch { return; }
    const real = o.interfaces.filter((i) => i.kind !== "loopback" && i.kind !== "docker");
    const rx = real.reduce((a, i) => a + (i.recv_bps || 0), 0), tx = real.reduce((a, i) => a + (i.sent_bps || 0), 0);
    hist.rx.push(rx); hist.tx.push(tx); if (hist.rx.length > 120) { hist.rx.shift(); hist.tx.shift(); }
    sparkline(rxC, hist.rx, Math.max(1024, ...hist.rx)); sparkline(txC, hist.tx, Math.max(1024, ...hist.tx), "#a78bfa");
    rxL.textContent = `${rate(rx)} now`; txL.textContent = `${rate(tx)} now`;
    const w = o.wifi.current, ts = o.tailscale;
    set(tiles,
      h("div", { class: "card sys-tile" }, h("div", { class: "muted" }, "CONNECTION"), h("div", { style: { fontSize: "20px", fontWeight: 600 } }, w ? `Wi-Fi · ${w.ssid}` : real.find((i) => i.up && i.kind === "ethernet") ? "Ethernet" : "Offline"), h("div", { class: "muted" }, w ? `${w.signal}% (${o.wifi.quality}) · ${w.rate}` : "")),
      h("div", { class: "card sys-tile" }, h("div", { class: "muted" }, "ROUTER"), h("div", { style: { fontSize: "20px", fontWeight: 600 } }, o.gateway?.ip || "none"), h("div", { class: "muted" }, o.gateway ? `via ${o.gateway.interface}` : "no default route")),
      h("div", { class: "card sys-tile" }, h("div", { class: "muted" }, "TRAFFIC NOW"), h("div", { style: { fontSize: "20px", fontWeight: 600 } }, `↓ ${rate(rx)}`), h("div", { class: "muted" }, `↑ ${rate(tx)}`)),
      h("div", { class: `card sys-tile ${ts.funnel ? "warn" : ""}` }, h("div", { class: "muted" }, "TAILSCALE"), h("div", { style: { fontSize: "20px", fontWeight: 600 } }, ts.running ? "Connected" : ts.installed ? (ts.state || "Stopped") : "Not installed"),
        h("div", { class: "muted" }, ts.running ? `${ts.peers.filter((p) => p.online).length}/${ts.peers.length} devices online · Funnel ${ts.funnel ? "ON" : "off"}` : "")));
    set(ifs, h("table", { class: "table" }, h("tr", {}, ["Interface", "State", "Address", "↓", "↑", "Total"].map((x) => h("th", {}, x))),
      o.interfaces.filter((i) => i.kind !== "docker" || i.up).map((i) => h("tr", {}, h("td", {}, h("b", {}, i.name), h("div", { class: "muted", style: { fontSize: "11px" } }, i.kind)),
        h("td", {}, pill(i.up ? "up" : "down", i.up ? "ok" : "")), h("td", { class: "mono", style: { fontSize: "12px" } }, i.addresses.slice(0, 2).join("\n") || "–"),
        h("td", { class: "mono" }, rate(i.recv_bps)), h("td", { class: "mono" }, rate(i.sent_bps)), h("td", { class: "muted" }, `${bytes(i.total_recv)} / ${bytes(i.total_sent)}`)))));
    if (!wifiDrawn) {
      wifiDrawn = true;
      o_dns = o.dns; drawWifi(o.wifi);
    }
  }
  function drawWifi(wf) {
    set(wifiBox, !wf.available ? empty(wf.note) : [
      wf.current ? h("div", { class: "col" }, kv("Network", wf.current.ssid), kv("Signal", `${wf.current.signal}% (${wf.quality})`), kv("Channel", wf.current.channel),
        kv("Link rate", wf.current.rate), kv("Security", wf.current.security), kv("DNS servers", o_dns.join(", "))) : empty("Not connected to Wi-Fi."),
      h("div", { class: "row", style: { justifyContent: "space-between", marginTop: "10px" } }, h("b", {}, "Nearby networks"),
        btn("Rescan", async (e) => { e.target.disabled = true; const r = result(await tool("wifi_networks", { rescan: true })); if (r) drawWifi(r); }, "sm")),
      h("table", { class: "table" }, wf.networks.map((n) => h("tr", {}, h("td", {}, n.ssid, n.connected ? " ✓" : ""), h("td", { class: "mono" }, `${n.signal}%`),
        h("td", { class: "muted" }, `ch ${n.channel}`), h("td", { class: "muted" }, n.security))))]);
  }
  await tick();
  const t = setInterval(() => alive() ? tick() : clearInterval(t), 3000);
}

// ------------------------------------------------------------------ connections & ports
async function connections(body, alive) {
  const c = await get("/api/network/connections");
  set(body,
    card("Open ports reachable from other machines", c.exposed.length ? h("div", { class: "col" },
      h("div", { class: "muted", style: { fontSize: "13px" } }, "These services accept connections from your Wi-Fi/LAN (or any network). JARVIS itself stays on this computer and your tailnet."),
      h("table", { class: "table" }, h("tr", {}, ["Port", "Program", "Reachable from"].map((x) => h("th", {}, x))),
        c.exposed.map((x) => h("tr", {}, h("td", { class: "mono" }, `${x.port}/${x.proto}`), h("td", {}, x.program), h("td", {}, pill(x.reachable_from, expCls(x.reachable_from)))))))
      : empty("Nothing on this computer is reachable from the local network.")),
    gap(),
    h("div", { class: "grid g2" },
      card("Connections by program", c.by_program.length ? h("table", { class: "table" }, c.by_program.map((p) => h("tr", {}, h("td", {}, p.program), h("td", { class: "mono" }, p.connections)))) : empty("No active connections.")),
      card("All listening ports", h("table", { class: "table" }, h("tr", {}, ["Port", "Address", "Program", "Reachable from"].map((x) => h("th", {}, x))),
        c.listening.map((x) => h("tr", {}, h("td", { class: "mono" }, `${x.port}/${x.proto}`), h("td", { class: "mono muted" }, x.address), h("td", {}, x.program), h("td", {}, pill(x.reachable_from, expCls(x.reachable_from)))))))),
    gap(),
    card(`Established connections (${c.established.length})`, h("table", { class: "table" }, h("tr", {}, ["Program", "Remote", "Local"].map((x) => h("th", {}, x))),
      c.established.slice(0, 150).map((e) => h("tr", {}, h("td", {}, e.program), h("td", { class: "mono" }, `${e.remote_ip}:${e.remote_port}`), h("td", { class: "mono muted" }, e.local)))),
      btn("⟳", () => connections(body, alive), "sm")));
}

// ------------------------------------------------------------------ devices
async function devices(body) {
  const box = h("div");
  const draw = (d) => set(box, h("div", { class: "muted", style: { fontSize: "13px", marginBottom: "8px" } },
      `Subnet ${d.subnet || "unknown"} · this computer ${d.this_computer.join(", ")}`, d.scan ? ` · last scan: ${d.scan.hosts_up} hosts answered` : ""),
    d.devices.length ? h("table", { class: "table" }, h("tr", {}, ["IP", "Name", "Maker", "MAC", "State"].map((x) => h("th", {}, x))),
      d.devices.map((x) => h("tr", {}, h("td", { class: "mono" }, x.ip, x.router ? " (router)" : ""), h("td", {}, x.name || "–"), h("td", { class: "muted" }, x.vendor || "unknown"),
        h("td", { class: "mono muted" }, x.mac), h("td", {}, pill(x.state, x.state === "reachable" ? "ok" : ""))))) : empty("No devices seen yet – try a scan."));
  set(body, card("Devices on your network", h("div", { class: "col" },
    h("div", { class: "row" }, btn("Scan network", async (e) => {
      e.target.disabled = true; e.target.textContent = "Scanning (up to 2 min)…";
      const r = result(await tool("lan_devices", { scan: true })); e.target.disabled = false; e.target.textContent = "Scan network";
      if (r) draw(r);
    }, "primary"), h("span", { class: "muted", style: { fontSize: "12px" } }, "A ping sweep of your own subnet only – no port scanning. From the iPhone it needs approval.")),
    box)));
  draw(await get("/api/network/devices"));
}

// ------------------------------------------------------------------ Tailscale
async function tailscale(body) {
  const r = result(await tool("tailscale_status"));
  if (!r) return set(body);
  if (!r.installed) return set(body, card("Tailscale", empty("Tailscale isn't installed.")));
  set(body,
    card("This computer", h("div", { class: "col" }, kv("State", r.state), kv("Name", r.self?.dns), kv("Addresses", (r.self?.ips || []).join(", ")),
      kv("Tailnet", r.tailnet), kv("Serve (tailnet HTTPS)", r.serve ? "on" : "off"), kv("Funnel (public internet)", r.funnel ? "ON" : "off"),
      h("div", { class: r.funnel ? "" : "muted", style: { marginTop: "6px", color: r.funnel ? "var(--warn)" : "" } }, r.note),
      h("div", { class: "muted", style: { fontSize: "12px" } }, "Read-only: JARVIS never changes Tailscale settings or enables Funnel."))),
    gap(),
    card(`Devices on the tailnet (${r.peers.length})`, r.peers.length ? h("table", { class: "table" }, h("tr", {}, ["Device", "OS", "Address", "Status", "Path", "Traffic"].map((x) => h("th", {}, x))),
      r.peers.map((p) => h("tr", {}, h("td", {}, h("b", {}, p.name), h("div", { class: "muted", style: { fontSize: "11px" } }, p.dns)), h("td", {}, p.os), h("td", { class: "mono" }, p.ip),
        h("td", {}, pill(p.online ? "online" : "offline", p.online ? "ok" : ""), p.online ? "" : h("div", { class: "muted", style: { fontSize: "11px" } }, p.last_seen ? `seen ${ago(p.last_seen)}` : "")),
        h("td", { class: "muted" }, p.online ? (p.direct ? "direct" : `relay ${p.relay || ""}`) : "–"), h("td", { class: "muted" }, `↓ ${bytes(p.rx)} ↑ ${bytes(p.tx)}`)))) : empty("No other devices.")));
}

// ------------------------------------------------------------------ diagnostics
async function diag(body) {
  const host = h("input", { class: "input", placeholder: "Host or IP, e.g. google.com or 192.168.0.1", style: { minWidth: "320px" } });
  const out = h("div");
  const run = (name, label) => btn(label, async () => {
    if (!host.value.trim()) return toast({ title: "Enter a host first", level: "warning" });
    set(out, h("div", { class: "muted" }, `${label} ${host.value}…`));
    const r = result(await tool(name, { host: host.value.trim() }));
    if (!r) return set(out);
    if (name === "ping_host") set(out, card(`Ping ${r.host}`, h("div", { class: "col" }, kv("Reachable", r.reachable ? "yes" : "no"), kv("Packet loss", r.loss_percent != null ? `${r.loss_percent}%` : "–"),
      kv("Latency (min / avg / max)", r.avg_ms != null ? `${r.min_ms} / ${r.avg_ms} / ${r.max_ms} ms` : "–"), kv("Jitter", r.jitter_ms != null ? `${r.jitter_ms} ms` : "–"), r.error ? h("div", { class: "muted" }, r.error) : null)));
    else if (name === "dns_lookup") set(out, card(`DNS ${r.name}`, h("div", { class: "col" }, kv("Resolved", r.resolved ? "yes" : "no"), kv("Addresses", (r.addresses || []).join(", ") || r.error),
      kv("Lookup time", r.time_ms != null ? `${r.time_ms} ms` : "–"), kv("DNS servers", r.servers.join(", ")))));
    else set(out, card(`Route to ${r.host}`, r.hops?.length ? h("table", { class: "table" }, h("tr", {}, ["Hop", "Address", "Latency"].map((x) => h("th", {}, x))),
      r.hops.map((x) => h("tr", {}, h("td", {}, x.hop), h("td", { class: "mono" }, x.ip || "* (no reply)"), h("td", { class: "mono" }, x.ms != null ? `${x.ms} ms` : "–")))) : empty(r.error || "No route data.")));
  });
  set(body, card("Diagnostics", h("div", { class: "col" }, h("div", { class: "row wrap" }, host, run("ping_host", "Ping"), run("dns_lookup", "DNS lookup"), run("traceroute", "Traceroute")),
    h("div", { class: "muted", style: { fontSize: "12px" } }, "You can also just ask: \"JARVIS, ping google\", \"is my internet down?\", \"what's connected to my network?\""))), gap(), out);
}
