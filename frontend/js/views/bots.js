// Bot management centre.
import { get, on, del } from "../api.js";
import { store } from "../store.js";
import { h, clear, bytes, dur, tag, stateClass, loading, empty, md } from "../util.js";
import { confirmDialog, toast } from "../ui/overlays.js";
import { runTool, section, viewHead, btn } from "./common.js";

export function render(container) {
  const grid = h("div", { class: "grid cols-3" }, loading());
  const logTitle = h("span", { class: "panel-title" }, "Live logs");
  const logBox = h("div", { class: "term logbox" }, h("span", { class: "sys" }, "Select a bot to view its logs."));
  const diagBox = h("div");
  const discoverBox = h("div");
  let logBot = null;

  container.append(viewHead("Bots", "Discord bot management — status is verified from real processes",
    btn("Discover bots", async (e) => discover(e.currentTarget), { ic: "search" }), btn("Register bot", () => registerForm(), { ic: "plus", cls: "primary" })),
  grid, h("div", { class: "grid cols-2", style: { marginTop: "14px" } },
    h("section", { class: "panel" }, h("div", { class: "panel-head" }, logTitle, h("span", { class: "grow" }), btn("", () => loadLogs(), { cls: "sm ghost", ic: "refresh" })), h("div", { class: "panel-body" }, logBox)),
    section("Diagnosis", diagBox)), h("div", { style: { marginTop: "14px" } }, discoverBox));
  clear(diagBox, h("div", { class: "faint" }, "Run Diagnose on a bot to analyse its logs, environment and known error signatures."));

  async function load() {
    try {
      const bots = await get("/api/bots");
      if (!bots.length) { clear(grid, h("div", { class: "span-all callout" }, "No bots registered yet. Use Discover bots to scan this laptop for Discord bot projects (Omnix, PSNToolBot, Royaldee…), then register them.")); return; }
      clear(grid, bots.map(card));
    } catch (e) { clear(grid, empty(e.message)); }
  }

  function card(b) {
    const act = (name, label, cls = "") => h("button", { class: `btn sm ${cls}`, onclick: async (e) => { await runTool(e.currentTarget, name, { bot: b.name }); load(); if (logBot === b.name) loadLogs(); } }, label);
    return h("section", { class: "panel" }, h("div", { class: "panel-body bot-card" },
      h("div", { class: "row1" }, h("span", { class: `dot ${b.state === "online" ? "ok" : b.state === "degraded" || b.state === "starting" ? "warn" : "err"}` }), h("span", { class: "nm" }, b.name), tag(b.state, stateClass(b.state))),
      h("div", { class: "grid cols-2", style: { gap: "4px 12px" } },
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Control"), h("span", {}, b.mode + (b.unit ? ` · ${b.unit}` : b.container ? ` · ${b.container}` : ""))),
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Uptime"), h("span", { class: "mono" }, b.uptime_s ? dur(b.uptime_s) : "—")),
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Memory"), h("span", { class: "mono" }, b.memory_bytes ? bytes(b.memory_bytes) : "—")),
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "CPU"), h("span", { class: "mono" }, b.pids?.length ? `${b.cpu_percent}%` : "—")),
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Restarts"), h("span", { class: "mono" }, b.restarts ?? b.restarts_recent ?? 0)),
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Health"), h("span", { title: b.health?.detail }, b.health?.ok === null || b.health?.ok === undefined ? "process" : (b.health.ok ? "passing" : "failing")))),
      b.crash_looping ? h("div", { class: "callout err" }, "Crash loop detected — auto-restart suspended.") : null,
      b.error ? h("div", { class: "callout warn" }, b.error) : null,
      h("div", { class: "btn-row" }, b.state === "online" || b.state === "degraded" ? [act("restart_bot", "Restart"), act("stop_bot", "Stop", "danger")] : act("start_bot", "Start", "primary"),
        h("button", { class: "btn sm", onclick: () => { logBot = b.name; loadLogs(); } }, "Logs"),
        h("button", { class: "btn sm", onclick: (e) => diagnose(e.currentTarget, b.name) }, "Diagnose"),
        h("button", { class: "btn sm ghost", title: "Toggle auto-restart", onclick: async (e) => { await runTool(e.currentTarget, "configure_bot", { bot: b.name, auto_restart: !b.auto_restart }); load(); } }, b.auto_restart ? "Auto-restart: on" : "Auto-restart: off"),
        store.isOwner() ? h("button", { class: "btn sm ghost", onclick: async () => { if (await confirmDialog({ title: "Unregister bot", body: `Remove ${b.name} from JARVIS? (Files are not touched.)`, confirmText: "Unregister" })) { await del(`/api/bots/${encodeURIComponent(b.name)}`); load(); } } }, "Unregister") : null)));
  }

  async function loadLogs() {
    if (!logBot) return;
    logTitle.textContent = `Live logs — ${logBot}`;
    try {
      const r = await get(`/api/bots/${encodeURIComponent(logBot)}/logs?lines=300`);
      clear(logBox, h("span", { class: "sys" }, `# source: ${r.source || "none"}\n`), r.error ? h("span", { class: "err" }, r.error + "\n") : null,
        ...(r.lines || []).map((l) => h("span", { class: /error|traceback|exception|critical/i.test(l) ? "err" : "" }, l + "\n")));
      logBox.scrollTop = logBox.scrollHeight;
    } catch (e) { clear(logBox, h("span", { class: "err" }, e.message)); }
  }

  async function diagnose(button, name) {
    const r = await runTool(button, "diagnose_bot", { bot: name }, { quiet: true });
    if (!r.ok) { clear(diagBox, h("div", { class: "callout err" }, r.error)); return; }
    const d = r.data;
    clear(diagBox, h("div", { class: "md", html: md(`**${d.bot}** is **${d.status.state}** (${d.status.mode}).`) }),
      d.findings.length ? d.findings.map((f) => h("div", { class: "callout warn", style: { marginTop: "8px" } }, h("b", {}, f.kind.replace(/_/g, " ")), ` (${f.count}×): ${f.explanation}`,
        f.evidence?.length ? h("pre", { class: "code", style: { marginTop: "6px" } }, f.evidence.join("\n")) : null)) : h("div", { class: "callout", style: { marginTop: "8px" } }, "No known error signatures in recent logs."),
      d.traceback ? h("details", {}, h("summary", { style: { cursor: "pointer", color: "var(--accent)", marginTop: "8px" } }, "Latest traceback"), h("pre", { class: "code" }, d.traceback)) : null,
      h("details", {}, h("summary", { style: { cursor: "pointer", color: "var(--accent)", marginTop: "8px" } }, "Environment checks"), h("pre", { class: "code" }, JSON.stringify(d.checks, null, 2))),
      h("div", { class: "faint", style: { marginTop: "8px", fontSize: "12px" } }, "Ask JARVIS “fix my ", d.bot, " bot” to have the Development Agent propose and apply a fix (with backup and approval)."));
  }

  async function discover(button) {
    clear(discoverBox, loading("Scanning for bot projects…"));
    const r = await runTool(button, "discover_bots", {}, { quiet: true });
    if (!r.ok) { clear(discoverBox, h("div", { class: "callout err" }, r.error)); return; }
    const rows = r.data.bots;
    clear(discoverBox, section(`Discovered bot projects (${rows.length})`, rows.length ? h("table", { class: "data" },
      h("thead", {}, h("tr", {}, ["Name", "Path", "Entry", "venv", "Units / processes", ""].map((x) => h("th", {}, x)))),
      h("tbody", {}, rows.map((b) => h("tr", {}, h("td", {}, b.name), h("td", { class: "mono", style: { fontSize: "11px" } }, b.project_path), h("td", {}, b.entrypoint || "—"),
        h("td", {}, b.venv ? "yes" : "no"), h("td", { style: { fontSize: "11.5px" } }, [...b.systemd_units.map((u) => `${u.unit} (${u.scope})`), ...b.running_processes.map((p) => `pid ${p.pid}`)].join(", ") || "—"),
        h("td", {}, b.registered_as ? tag("registered", "ok") : h("button", { class: "btn sm primary", onclick: async (e) => {
          const unit = b.systemd_units[0];
          const res = await runTool(e.currentTarget, "register_bot", { name: b.name, project_path: b.project_path, systemd_unit: unit?.unit || "", systemd_scope: unit?.scope || "user" });
          if (res.ok) { load(); discover(button); }
        } }, "Register")))))) : empty("No Discord bot projects found under the scan roots (Settings → System).")));
  }

  function registerForm() {
    const f = { name: h("input", { type: "text", placeholder: "Omnix" }), project_path: h("input", { type: "text", placeholder: "~/projects/omnix" }),
      command: h("input", { type: "text", placeholder: "auto-detected (e.g. .venv/bin/python main.py)" }), systemd_unit: h("input", { type: "text", placeholder: "optional: omnix.service" }),
      systemd_scope: h("select", {}, h("option", { value: "user" }, "user"), h("option", { value: "system" }, "system")), docker_container: h("input", { type: "text", placeholder: "optional" }),
      log_path: h("input", { type: "text", placeholder: "optional" }), auto_restart: h("input", { type: "checkbox" }) };
    const ov = h("div", { class: "overlay" }, h("section", { class: "panel modal" },
      h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, "Register bot")),
      h("div", { class: "panel-body" }, h("div", { class: "form-grid" },
        Object.entries(f).map(([k, el]) => k === "auto_restart" ? h("label", { class: "inline-check" }, el, "Auto-restart on crash") : h("label", { class: "field" }, h("span", {}, k.replace(/_/g, " ")), el)))),
      h("div", { class: "modal-foot" }, h("button", { class: "btn ghost", onclick: () => ov.remove() }, "Cancel"),
        h("button", { class: "btn primary", onclick: async (e) => {
          const args = { name: f.name.value.trim(), project_path: f.project_path.value.trim(), command: f.command.value.trim(), systemd_unit: f.systemd_unit.value.trim(),
            systemd_scope: f.systemd_scope.value, docker_container: f.docker_container.value.trim(), log_path: f.log_path.value.trim(), auto_restart: f.auto_restart.checked };
          if (!args.name) { toast("Name required", "", "warning"); return; }
          const r = await runTool(e.currentTarget, "register_bot", args);
          if (r.ok) { ov.remove(); load(); }
        } }, "Register"))));
    document.body.append(ov);
  }

  load();
  const offs = [on("bot.status", load), on("bot.event", () => { load(); if (logBot) loadLogs(); })];
  const iv = setInterval(() => { load(); if (logBot) loadLogs(); }, 6000);
  return () => { offs.forEach((o) => o()); clearInterval(iv); };
}
