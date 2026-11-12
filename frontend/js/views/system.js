// System view: processes, services, Docker, storage, USB/persistence, network, diagnostics.
import { get, on } from "../api.js";
import { store } from "../store.js";
import { h, clear, bytes, rate, dur, tag, stateClass, loading, empty } from "../util.js";
import { confirmDialog } from "../ui/overlays.js";
import { runTool, section, viewHead, btn, resultBox } from "./common.js";

export function render(container) {
  const cores = h("div");
  const procBody = h("div", { class: "table-wrap", style: { maxHeight: "420px" } }, loading());
  const svcBody = h("div", { class: "table-wrap", style: { maxHeight: "420px" } }, loading());
  const dockerBody = h("div", {}, loading());
  const storageBody = h("div", {}, loading());
  const usbBody = h("div", {}, loading());
  const netBody = h("div", {}, loading());
  const diagBody = h("div");
  let sort = "memory";
  let scope = "user";

  const sortSel = h("select", { style: { width: "auto" }, onchange: (e) => { sort = e.target.value; loadProcs(); } },
    h("option", { value: "memory" }, "By memory"), h("option", { value: "cpu" }, "By CPU"));
  const scopeSel = h("select", { style: { width: "auto" }, onchange: (e) => { scope = e.target.value; loadServices(); } },
    h("option", { value: "user" }, "User services"), h("option", { value: "system" }, "System services"));

  container.append(viewHead("System", "Live telemetry and control of this laptop",
    btn("Diagnose slowness", async (e) => { const r = await runTool(e.currentTarget, "diagnose_slowness", {}, { quiet: true });
      clear(diagBody, r.ok ? h("ul", {}, r.data.findings.map((f) => h("li", {}, tag(f.severity, f.severity === "high" ? "err" : f.severity === "medium" ? "warn" : ""), " ", h("b", {}, f.area), ": ", f.detail))) : resultBox(r)); }, { ic: "search" }),
    btn("System report", async (e) => { const r = await runTool(e.currentTarget, "system_report", {}, { quiet: true }); clear(diagBody, reportView(r)); }, { ic: "tasks" })),
  h("div", { class: "grid cols-3" },
    section("CPU cores", cores, { cls: "span-all hide-mobile" }),
    section("Diagnostics", diagBody, { cls: "span-all" }),
    section("Processes", procBody, { cls: "span-2", actions: [sortSel, btn("", loadProcs, { cls: "sm ghost", ic: "refresh", title: "Refresh" })] }),
    section("Storage", storageBody),
    section("Services", svcBody, { cls: "span-2", actions: [scopeSel, btn("", loadServices, { cls: "sm ghost", ic: "refresh" })] }),
    section("Docker", dockerBody, { actions: [btn("", loadDocker, { cls: "sm ghost", ic: "refresh" })] }),
    section("USB & persistence", usbBody, { actions: [btn("", loadUsb, { cls: "sm ghost", ic: "refresh" })] }),
    section("Network", netBody, { cls: "span-2" })));
  clear(diagBody, h("div", { class: "faint" }, "Run a diagnosis or a consolidated system report."));

  function renderCores(m) {
    if (!m) return;
    clear(cores, h("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(90px, 1fr))", gap: "8px 14px" } },
      m.cpu.per_core.map((p, i) => h("div", {}, h("div", { class: "stat-row", style: { border: "none", padding: "0" } }, h("span", { class: "k" }, `Core ${i}`), h("span", { class: "mono" }, `${Math.round(p)}%`)),
        h("div", { class: `bar ${p > 90 ? "err" : p > 75 ? "warn" : ""}` }, h("i", { style: { width: `${p}%` } }))))),
    h("div", { class: "dim", style: { marginTop: "8px", fontSize: "12px" } }, `${m.cpu.cores} logical cores · ${m.cpu.freq_mhz || "?"} MHz · load ${(m.cpu.load || []).join(" / ")} · ${m.processes} processes · up ${dur(m.uptime_s)} · disk I/O ${rate(m.disk_io.read_bps)} read, ${rate(m.disk_io.write_bps)} write`));
    clear(storageBody, m.disks.map((d) => h("div", { class: "disk" },
      h("div", { class: "top" }, h("span", { class: "path" }, d.mount), h("span", { class: "mono dim" }, `${bytes(d.used)} / ${bytes(d.total)}`)),
      h("div", { class: `bar ${d.percent >= 92 ? "err" : d.percent >= 85 ? "warn" : ""}` }, h("i", { style: { width: `${d.percent}%` } })),
      h("div", { class: "faint", style: { fontSize: "11px" } }, `${d.device} · ${d.fstype} · ${bytes(d.free)} free${d.removable ? " · removable" : ""}`))),
    h("div", { class: "btn-row", style: { marginTop: "8px" } }, h("a", { class: "btn sm", href: "#files" }, "Analyse storage")));
  }

  async function loadProcs() {
    try {
      const rows = await get(`/api/system/processes?sort=${sort}&limit=30`);
      clear(procBody, h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Process", "PID", "User", "CPU", "Memory", ""].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows.map((p) => h("tr", {}, h("td", { title: p.cmdline }, p.name), h("td", { class: "num" }, p.pid), h("td", {}, p.user),
          h("td", { class: "num" }, `${p.cpu}%`), h("td", { class: "num" }, bytes(p.rss)),
          h("td", {}, store.isOwner() ? h("button", { class: "btn sm ghost", onclick: async (e) => {
            if (await confirmDialog({ title: "Terminate process", body: `Send SIGTERM to ${p.name} (pid ${p.pid})?`, confirmText: "Terminate", danger: true })) {
              await runTool(e.currentTarget, "kill_process", { pid: p.pid }); loadProcs();
            } } }, "End") : null))))));
    } catch (e) { clear(procBody, empty(e.message)); }
  }
  async function loadServices() {
    try {
      const d = await get(`/api/system/services?scope=${scope}`);
      const failed = [...(d.failed?.system || []).map((u) => ({ ...u, scope: "system" })), ...(d.failed?.user || []).map((u) => ({ ...u, scope: "user" }))];
      const rows = d.services.sort((a, b) => (a.active === "failed" ? -1 : 0) - (b.active === "failed" ? -1 : 0) || a.unit.localeCompare(b.unit));
      if (!d.failed?.available && !rows.length) { clear(svcBody, empty("systemd is not available here.")); return; }
      clear(svcBody, failed.length ? h("div", { class: "callout err", style: { marginBottom: "8px" } }, `${failed.length} failed unit(s): ${failed.map((f) => `${f.unit} (${f.scope})`).join(", ")}`) : null,
        h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Unit", "State", "Description", ""].map((x) => h("th", {}, x)))),
          h("tbody", {}, rows.slice(0, 200).map((s) => h("tr", {}, h("td", { class: "mono", style: { fontSize: "11.5px" } }, s.unit),
            h("td", {}, tag(`${s.active}/${s.sub}`, s.active === "active" ? "ok" : s.active === "failed" ? "err" : "")), h("td", { class: "dim" }, s.description),
            h("td", {}, h("div", { class: "btn-row" }, ["restart", s.active === "active" ? "stop" : "start"].map((a) => h("button", { class: "btn sm ghost", onclick: async (e) => {
              await runTool(e.currentTarget, "control_service", { unit: s.unit, action: a, user: scope === "user" }); loadServices(); } }, a)))))))));
    } catch (e) { clear(svcBody, empty(e.message)); }
  }
  async function loadDocker() {
    try {
      const d = await get("/api/system/docker");
      if (!d.available) { clear(dockerBody, h("div", { class: "callout warn" }, d.error)); return; }
      clear(dockerBody, d.containers.length ? d.containers.map((c) => h("div", { class: "mini-list" }, h("div", { class: "row" },
        h("span", { class: `dot ${c.state === "running" ? "ok" : "err"}` }), h("span", { class: "name", title: c.image }, c.name), h("span", { class: "dim" }, c.status)),
        h("div", { class: "btn-row", style: { margin: "2px 0 8px 15px" } }, (c.state === "running" ? ["restart", "stop", "logs"] : ["start", "logs"]).map((a) =>
          h("button", { class: "btn sm ghost", onclick: async (e) => { const r = await runTool(e.currentTarget, "docker_control", { container: c.name, action: a }, { quiet: a === "logs" }); if (a === "logs") dockerBody.append(h("pre", { class: "code" }, r.data || r.error)); else loadDocker(); } }, a))))) : empty("No containers."));
    } catch (e) { clear(dockerBody, empty(e.message)); }
  }
  async function loadUsb() {
    try {
      const d = await get("/api/system/usb");
      const p = d.persistence || {};
      clear(usbBody, d.devices.length ? d.devices.map((u) => h("div", { class: "disk" }, h("div", { class: "top" }, h("span", { class: "path" }, `${u.label || u.name} ${u.model ? "· " + u.model : ""}`), h("span", { class: "mono dim" }, bytes(u.size))),
        u.percent != null ? h("div", { class: `bar ${u.percent > 90 ? "err" : ""}` }, h("i", { style: { width: `${u.percent}%` } })) : null,
        h("div", { class: "faint", style: { fontSize: "11px" } }, `${u.path} · ${u.fstype || "?"} · ${u.mount || "not mounted"}${u.free != null ? ` · ${bytes(u.free)} free` : ""}`))) : empty("No removable drives connected."),
      h("div", { class: "stat-row" }, h("span", { class: "k" }, "Live system"), h("span", {}, p.live_system ? "yes" : "no")),
      h("div", { class: "stat-row" }, h("span", { class: "k" }, "Persistence"), h("span", {}, p.persistence ? "active" : "not detected")),
      (p.mounts || []).map((m) => h("div", { class: "stat-row" }, h("span", { class: "k" }, m.mount), h("span", { class: "mono" }, m.total ? `${bytes(m.free)} free · ${m.percent}%` : m.fstype))));
    } catch (e) { clear(usbBody, empty(e.message)); }
  }
  async function loadNet() {
    try {
      const d = await get("/api/system/network");
      clear(netBody, h("div", { class: "grid cols-2" },
        h("div", {}, h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Interface", "State", "Addresses", "RX / TX"].map((x) => h("th", {}, x)))),
          h("tbody", {}, d.interfaces.map((i) => h("tr", {}, h("td", { class: "mono" }, i.name), h("td", {}, tag(i.up ? "up" : "down", i.up ? "ok" : "")),
            h("td", { class: "mono", style: { fontSize: "11px" } }, i.addresses.join(" ")), h("td", { class: "num" }, `${bytes(i.rx)} / ${bytes(i.tx)}`)))))),
        h("div", {}, h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Listening", "Process"].map((x) => h("th", {}, x)))),
          h("tbody", {}, d.listening.slice(0, 40).map((l) => h("tr", {}, h("td", { class: "mono" }, `${l.address}:${l.port}`), h("td", {}, l.process || "—"))))))));
    } catch (e) { clear(netBody, empty(e.message)); }
  }

  renderCores(store.metrics);
  const off = on("store.metrics", renderCores);
  loadProcs(); loadServices(); loadDocker(); loadUsb(); loadNet();
  const iv = setInterval(loadProcs, 8000);
  return () => { off(); clearInterval(iv); };
}

export function reportView(r) {
  if (!r.ok) return resultBox(r);
  const d = r.data;
  return h("div", {},
    h("div", { class: `callout ${d.issues.length ? "warn" : ""}` }, d.issues.length ? h("ul", { style: { margin: 0, paddingLeft: "18px" } }, d.issues.map((i) => h("li", {}, i))) : "No issues detected."),
    h("div", { class: "grid cols-3", style: { marginTop: "10px" } },
      h("div", {}, h("div", { class: "panel-title" }, "Bots"), d.bots.length ? d.bots.map((b) => h("div", { class: "stat-row" }, h("span", {}, b.name), tag(b.state, stateClass(b.state)))) : h("div", { class: "faint" }, "none registered")),
      h("div", {}, h("div", { class: "panel-title" }, "Projects"), d.projects.map((p) => h("div", { class: "stat-row" }, h("span", {}, p.name), tag(p.exists ? (p.healthy ? "healthy" : "errors") : "missing", p.exists && p.healthy ? "ok" : "err")))),
      h("div", {}, h("div", { class: "panel-title" }, "Disks"), d.disks.map((x) => h("div", { class: "stat-row" }, h("span", { class: "mono" }, x.mount), h("span", {}, `${x.free} free`))))));
}
