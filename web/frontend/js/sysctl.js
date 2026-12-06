// System Control Centre – live monitoring, processes, services and alerts (tabs of the System page).
// Every number shown comes from /api/system/*; nothing is estimated in the browser except per-second chart history.
import { get, put, post } from "./api.js";
import { bar, bytes, card, empty, h, pill, sparkline, toast, ago } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const rate = (v) => v == null ? "–" : `${bytes(v)}/s`;
const N = 120;                       // rolling points kept for the live charts (~6 min at 3 s)
const live = { cpu: [], mem: [], disk: [], net: [] };
const push = (k, v) => { live[k].push(v ?? 0); if (live[k].length > N) live[k].shift(); };

async function tool(name, args = {}) { return post("/api/tools/execute", { tool: name, args }); }

function tile(label, value, sub, cls = "") {
  return h("div", { class: `card sys-tile ${cls}` }, h("div", { class: "muted", style: { fontSize: "11px", letterSpacing: ".12em", textTransform: "uppercase" } }, label),
    h("div", { style: { fontSize: "24px", fontWeight: 600, marginTop: "4px" } }, value), sub ? h("div", { class: "muted", style: { fontSize: "12px" } }, sub) : null);
}
function chart(title, canvas, right) {
  return card(title, h("div", {}, canvas), right);
}

// ------------------------------------------------------------------ Monitor (default tab)
export async function monitorTab(body, alive) {
  const cpuC = h("canvas", { class: "spark tall" }), memC = h("canvas", { class: "spark tall" }),
        diskC = h("canvas", { class: "spark tall" }), netC = h("canvas", { class: "spark tall" }), histC = h("canvas", { class: "spark tall" });
  const tiles = h("div", { class: "grid g4" }), cores = h("div", { class: "col" }), temps = h("div", { class: "col" }),
        parts = h("div", { class: "col" }), gpuBox = h("div", { class: "col" }), slow = h("div", { class: "col" });
  const legend = (a, b) => h("span", { class: "muted", style: { fontSize: "12px" } }, a, b ? ` · ${b}` : "");
  const cpuL = legend(""), memL = legend(""), diskL = legend(""), netL = legend("");
  let range = 6;
  const histL = h("div", { class: "row" }, ...[1, 6, 24, 168].map((hrs) => btn(hrs < 24 ? `${hrs} h` : `${hrs / 24} d`, () => { range = hrs; history(); }, "sm")));
  async function history() {
    const rows = await get(`/api/system/history?hours=${range}`);
    sparkline(histC, rows.map((r) => r.cpu));
    histL.querySelectorAll("button").forEach((b, i) => b.classList.toggle("active", [1, 6, 24, 168][i] === range));
  }
  set(body,
    h("div", { class: "row", style: { marginBottom: "12px" } }, btn("🔍 Why is my computer slow?", async (e) => {
      e.target.disabled = true; set(slow, h("div", { class: "muted" }, "Measuring for a couple of seconds…"));
      const r = await tool("why_is_computer_slow"); e.target.disabled = false;
      if (!r.ok) return set(slow, h("div", { class: "muted" }, r.error || r.message));
      const m = r.result;
      set(slow, card("What's slowing it down", h("div", { class: "col" },
        h("ul", {}, m.findings.map((f) => h("li", {}, f))),
        h("div", { class: "grid g2" },
          h("div", {}, h("b", {}, "Busiest (CPU)"), h("ul", {}, m.top_cpu.map((p) => h("li", {}, `${p.name} – ${p.cpu_percent}%`)))),
          h("div", {}, h("b", {}, "Most memory"), h("ul", {}, m.top_memory_by_app.map((g) => h("li", {}, `${g.name} – ${g.mb} MB (${g.processes} proc.)`))))))));
    }, "primary")),
    slow, tiles, h("div", { style: { height: "12px" } }),
    h("div", { class: "grid g2" }, chart("CPU", cpuC, cpuL), chart("Memory", memC, memL), chart("Disk throughput", diskC, diskL), chart("Network", netC, netL)),
    h("div", { style: { height: "12px" } }),
    h("div", { class: "grid g3" }, card("CPU threads", cores), card("Temperatures & fans", temps), card("Graphics", gpuBox)),
    h("div", { style: { height: "12px" } }),
    card("Drives", parts), h("div", { style: { height: "12px" } }),
    card("CPU history", h("div", {}, histC), histL));
  async function tick() {
    let o;
    try { o = await get("/api/system/overview"); } catch { return; }
    const s = o.snapshot, d = o.disks, n = o.net;
    push("cpu", s.cpu); push("mem", s.mem.percent); push("disk", (d.read_bps || 0) + (d.write_bps || 0)); push("net", (n.recv_bps || 0) + (n.sent_bps || 0));
    const maxT = Math.max(0, ...Object.values(s.temps || {}));
    set(tiles,
      tile("CPU", `${s.cpu.toFixed(0)}%`, `load ${s.load.join(" / ")} on ${s.cpu_count} threads`, s.cpu > 85 ? "warn" : ""),
      tile("Memory", `${s.mem.percent.toFixed(0)}%`, `${bytes(s.mem.available)} free of ${bytes(s.mem.total)}${s.swap.total ? "" : " · no swap"}`, s.mem.percent > 85 ? "warn" : ""),
      tile("Disk activity", d.busy_percent == null ? "…" : `${d.busy_percent.toFixed(0)}% busy`, `read ${rate(d.read_bps)} · write ${rate(d.write_bps)}`, (d.busy_percent || 0) > 80 ? "warn" : ""),
      tile("Network", `↓ ${rate(n.recv_bps)}`, `↑ ${rate(n.sent_bps)}`),
      tile("Hottest sensor", maxT ? `${maxT.toFixed(0)}°C` : "–", Object.keys(s.temps || {}).length ? `${Object.keys(s.temps).length} sensors` : "no sensors", maxT >= 85 ? "warn" : ""),
      tile("Processes", s.processes, `up ${Math.floor(s.uptime / 3600)} h ${Math.floor(s.uptime % 3600 / 60)} m`),
      tile("System disk", `${s.disk.percent.toFixed(0)}%`, `${bytes(s.disk.free)} free`, s.disk.percent > 90 ? "warn" : ""),
      tile("Battery", s.battery ? `${s.battery.percent}%` : "–", s.battery ? (s.battery.plugged ? "charging / plugged in" : "on battery") : "no battery"));
    sparkline(cpuC, live.cpu); sparkline(memC, live.mem, 100, "#2fe39b");
    sparkline(diskC, live.disk, Math.max(1, ...live.disk), "#ffb547"); sparkline(netC, live.net, Math.max(1, ...live.net), "#a78bfa");
    cpuL.textContent = `${s.cpu.toFixed(0)}% now`; memL.textContent = `${bytes(s.mem.used)} used`;
    diskL.textContent = `${rate((d.read_bps || 0) + (d.write_bps || 0))} now`; netL.textContent = `${rate((n.recv_bps || 0) + (n.sent_bps || 0))} now`;
    set(cores, s.cpu_per_core.map((v, i) => h("div", { class: "row", style: { gap: "8px" } }, h("span", { class: "mono muted", style: { width: "56px" } }, `cpu${i}`), h("div", { class: "grow" }, bar(v)), h("span", { class: "mono", style: { width: "44px", textAlign: "right" } }, `${v.toFixed(0)}%`))));
    const T = o.sensors.temperatures;
    set(temps, Object.keys(T).length ? Object.entries(T).map(([k, list]) => h("div", { class: "row", style: { justifyContent: "space-between" } },
        h("span", {}, k), h("span", { class: "mono" }, `${Math.max(...list.map((e) => e.current)).toFixed(0)}°C`))) : empty("No temperature sensors readable."),
      ...Object.entries(o.sensors.fans || {}).map(([k, v]) => h("div", { class: "row", style: { justifyContent: "space-between" } }, h("span", {}, `${k} fan`), h("span", { class: "mono" }, `${v.join(", ")} rpm`))));
    const g = o.gpu;
    set(gpuBox, !g.supported ? empty(g.note) : h("div", { class: "col" }, h("b", {}, g.name || "GPU"),
      g.utilization_percent != null ? h("div", {}, bar(g.utilization_percent), `${g.utilization_percent}% used · ${g.memory_used_mb}/${g.memory_total_mb} MB · ${g.temperature}°C`) : null,
      g.clock_mhz != null ? h("div", {}, bar(100 * g.clock_mhz / g.max_clock_mhz), `clock ${g.clock_mhz} / ${g.max_clock_mhz} MHz`) : null,
      g.note ? h("div", { class: "muted", style: { fontSize: "12px" } }, g.note) : null));
    set(parts, h("table", { class: "table" }, h("tr", {}, ["Mount", "Device", "Type", "Used", "", "Free"].map((x) => h("th", {}, x))),
      d.partitions.map((p) => h("tr", {}, h("td", { class: "mono" }, p.mount), h("td", { class: "mono muted" }, p.device), h("td", { class: "muted" }, p.fstype),
        h("td", {}, `${p.percent.toFixed(0)}%`), h("td", { style: { width: "30%" } }, bar(p.percent)), h("td", {}, bytes(p.free))))));
  }
  await tick(); history();
  const t = setInterval(() => alive() ? tick() : clearInterval(t), 3000);
}

// ------------------------------------------------------------------ Processes
export async function processesTab(body, alive, refreshAfterClose) {
  let sort = "cpu", view = "process";
  const box = h("div");
  const sorter = h("div", { class: "row" },
    ...[["cpu", "CPU"], ["mem", "Memory"]].map(([k, l]) => btn(`Sort: ${l}`, () => { sort = k; view = "process"; draw(); }, "sm")),
    btn("Memory by program", () => { view = "apps"; draw(); }, "sm"), btn("⟳", () => draw(), "sm"));
  async function draw() {
    sorter.querySelectorAll("button").forEach((b, i) => b.classList.toggle("active", (view === "process" && ((i === 0 && sort === "cpu") || (i === 1 && sort === "mem"))) || (view === "apps" && i === 2)));
    if (view === "apps") {
      const g = await get("/api/system/memory-by-app");
      return set(box, h("table", { class: "table" }, h("tr", {}, ["Program", "Processes", "Memory", ""].map((x) => h("th", {}, x))),
        g.map((a) => h("tr", {}, h("td", {}, a.name), h("td", { class: "muted" }, a.processes), h("td", { class: "mono" }, `${a.mb} MB (${a.percent}%)`), h("td", { style: { width: "35%" } }, bar(a.percent))))));
    }
    const ps = await get(`/api/system/processes?sort=${sort}`);
    set(box, h("table", { class: "table" }, h("tr", {}, ["PID", "Name", "User", "State", "CPU %", "Memory", ""].map((x) => h("th", {}, x))),
      ps.map((p) => h("tr", {}, h("td", { class: "mono" }, p.pid), h("td", {}, p.name), h("td", { class: "muted" }, p.username), h("td", { class: "muted" }, p.status),
        h("td", { class: "mono" }, p.cpu_percent?.toFixed(1)), h("td", { class: "mono" }, `${p.rss_mb} MB`),
        h("td", {}, btn("Close", async () => { await tool("close_application", { name: p.name }); setTimeout(draw, 800); }, "sm"))))));
  }
  set(body, card("Processes", h("div", { class: "col" }, sorter, h("div", { class: "muted", style: { fontSize: "12px" } }, "Close asks the program to quit (SIGTERM); protected and other users' processes are refused. Refreshes every 5 s."), box)));
  await draw();
  const t = setInterval(() => alive() ? draw() : clearInterval(t), 5000);
}

// ------------------------------------------------------------------ Services
export async function servicesTab(body) {
  let scope = "system", filter = "";
  const box = h("div"), q = h("input", { class: "input", placeholder: "Filter services…", oninput: (e) => { filter = e.target.value.toLowerCase(); draw(); } });
  let rows = [];
  const scopes = h("div", { class: "row" }, ...[["system", "System"], ["user", "Your user"]].map(([k, l]) => btn(l, async () => { scope = k; await load(); }, "sm")));
  async function load() { rows = await get(`/api/system/services?scope=${scope}`); draw(); }
  function draw() {
    scopes.querySelectorAll("button").forEach((b, i) => b.classList.toggle("active", ["system", "user"][i] === scope));
    const list = rows.filter((r) => !filter || r.name.toLowerCase().includes(filter) || r.description.toLowerCase().includes(filter));
    set(box, list.length ? h("table", { class: "table" }, h("tr", {}, ["Service", "State", "Description", ""].map((x) => h("th", {}, x))),
      list.slice(0, 200).map((r) => h("tr", {}, h("td", { class: "mono" }, r.name),
        h("td", {}, pill(`${r.active} (${r.sub})`, r.active === "failed" ? "err" : r.active === "active" ? "ok" : "")),
        h("td", { class: "muted" }, r.description),
        h("td", { style: { whiteSpace: "nowrap" } }, ...(r.active === "active" ? ["restart", "stop"] : ["start"]).map((act) =>
          btn(act[0].toUpperCase() + act.slice(1), async () => {
            const res = await tool("service_control", { name: r.name, action: act, user: scope === "user" });
            toast({ title: res.ok ? `${r.name}: ${act} done` : res.pending_approval ? `Approval needed (#${res.approval_id})` : `${r.name}: ${act} failed`,
                    body: res.ok ? "" : (res.message || res.error || ""), level: res.ok ? "info" : "warning" });
            setTimeout(load, 1200);
          }, "sm")))))) : empty("No services match."));
  }
  set(body, card("Services", h("div", { class: "col" }, h("div", { class: "row" }, scopes, q),
    h("div", { class: "muted", style: { fontSize: "12px" } }, "Starting, stopping or restarting a service always needs your approval (desktop, or Face ID on the iPhone)."), box)));
  await load();
}

// ------------------------------------------------------------------ Alerts
export async function alertsTab(body) {
  const a = await get("/api/system/alerts");
  const inputs = Object.fromEntries(["cpu", "mem", "disk"].map((k) => [k, h("input", { class: "input", type: "number", min: 10, max: 100, value: a.thresholds[k], style: { width: "90px" } })]));
  set(body, card("Alert thresholds", h("div", { class: "col" },
      h("div", { class: "muted", style: { fontSize: "13px" } }, "JARVIS notifies you (desktop and iPhone) when a value stays above its threshold; at most once every 30 minutes per alert."),
      h("div", { class: "row wrap" }, ...[["cpu", "CPU %"], ["mem", "Memory %"], ["disk", "Disk full %"]].map(([k, l]) => h("label", { class: "field" }, l, inputs[k])),
        btn("Save", async () => {
          try { await put("/api/system/alerts", Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, Number(el.value)]))); toast({ title: "Thresholds saved" }); }
          catch (e) { toast({ title: "Not saved", body: e.message, level: "error" }); }
        }, "primary")))),
    h("div", { style: { height: "12px" } }),
    card("Recent system alerts", a.recent.length ? h("div", { class: "list" }, a.recent.map((n) => h("div", { class: "item" },
      pill(n.level, n.level === "critical" ? "err" : "warn"), h("div", { class: "grow" }, h("div", { class: "title" }, n.title), h("div", { class: "muted" }, n.body)), h("span", { class: "muted" }, ago(n.created_at))))) : empty("No system alerts yet.")));
}
