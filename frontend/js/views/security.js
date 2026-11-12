// Security centre: emergency stop, automation switch, approvals, grants, audit log, devices, command analyser.
import { get, post, del } from "../api.js";
import { store } from "../store.js";
import { h, clear, tag, empty, time, ago, debounce } from "../util.js";
import { confirmDialog, toast } from "../ui/overlays.js";
import { section, viewHead, btn } from "./common.js";

export function render(container) {
  const audit = h("div", { class: "table-wrap", style: { maxHeight: "460px" } });
  const devices = h("div");
  const grants = h("div");
  const history = h("div", { class: "table-wrap", style: { maxHeight: "300px" } });
  const pairBox = h("div");
  const cmd = h("input", { type: "text", placeholder: "Type a command to analyse, e.g. sudo rm -rf /var/log/old", class: "mono" });
  const analysis = h("div", { style: { marginTop: "8px" } });
  const filter = h("select", { style: { width: "auto" }, onchange: loadAudit }, ["", "low", "medium", "high"].map((r) => h("option", { value: r }, r || "all risks")));
  const auto = h("input", { type: "checkbox", checked: true });

  container.append(viewHead("Security", "Permissions, approvals, audit trail and remote devices"),
    h("div", { class: "grid cols-3" },
      section("Controls", h("div", { style: { display: "grid", gap: "12px" } },
        h("div", { class: "btn-row" },
          btn(store.emergency ? "Emergency stop ACTIVE" : "Emergency stop", async () => { await post("/api/security/emergency-stop"); }, { cls: "danger" }),
          btn("Resume operations", async () => { try { await post("/api/security/resume"); toast("Operations resumed", "", "success"); } catch (e) { toast("Failed", e.message, "error"); } })),
        h("label", { class: "switch" }, auto, h("span", { class: "track" }), h("span", {}, "Automation enabled (off = read-only)")),
        h("div", { class: "faint", style: { fontSize: "12px" } }, "Emergency stop cancels all tasks, kills running commands, denies pending approvals and blocks every action until resumed."),
        btn("Rotate owner token", async () => {
          if (!(await confirmDialog({ title: "Rotate owner token", body: "A new token is generated; this window keeps working, other open HUD windows must be reopened with `jarvis ui`.", confirmText: "Rotate", danger: true }))) return;
          const r = await post("/api/security/rotate-owner-token");
          const { auth } = await import("../api.js");
          auth.set(r.token);
          toast("Owner token rotated", "", "success");
        }, { cls: "sm" }))),
      section("Command analyser", h("div", {}, cmd, analysis, h("div", { class: "faint", style: { fontSize: "12px", marginTop: "6px" } }, "The same analyser gates every command JARVIS runs."))),
      section("Remembered approvals", grants)),
    h("div", { class: "grid cols-2", style: { marginTop: "14px" } },
      section("Remote devices", h("div", {}, h("div", { class: "btn-row", style: { marginBottom: "10px" } }, btn("Pair new device", pair, { cls: "primary", ic: "link" })), pairBox, devices)),
      section("Approval history", history)),
    h("div", { style: { marginTop: "14px" } }, section("Audit log", audit, { actions: [filter, btn("", loadAudit, { cls: "sm ghost", ic: "refresh" })] })));

  auto.addEventListener("change", async () => {
    try { await post("/api/security/automation", { enabled: auto.checked }); toast(auto.checked ? "Automation enabled" : "Automation disabled — read-only mode", "", auto.checked ? "success" : "warning"); }
    catch (e) { toast("Failed", e.message, "error"); auto.checked = !auto.checked; }
  });
  cmd.addEventListener("input", debounce(async () => {
    if (!cmd.value.trim()) { clear(analysis); return; }
    try {
      const a = await post("/api/security/analyze-command", { command: cmd.value });
      clear(analysis, h("div", { class: "btn-row" }, tag(`${a.risk} risk`, `risk-${a.risk}`), a.privileged ? tag("privileged", "err") : null, a.interactive ? tag("interactive", "warn") : null, a.network ? tag("network", "info") : null),
        a.reasons.length ? h("ul", { style: { margin: "6px 0 0", paddingLeft: "18px", fontSize: "12.5px" } }, a.reasons.map((r) => h("li", {}, r))) : h("div", { class: "faint", style: { fontSize: "12px", marginTop: "4px" } }, "Read-only / informational."));
    } catch (e) { clear(analysis, e.message); }
  }, 250));

  async function loadAudit() {
    try {
      const rows = await get(`/api/security/audit?limit=300&risk=${filter.value}`);
      clear(audit, rows.length ? h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Time", "Action", "Target", "Actor", "Origin", "Risk", "Outcome"].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows.map((r) => h("tr", { title: r.detail ? JSON.stringify(r.detail) : "" }, h("td", { class: "dim", style: { whiteSpace: "nowrap" } }, time(r.ts)), h("td", { class: "mono", style: { fontSize: "11.5px" } }, r.action),
          h("td", { style: { maxWidth: "280px", wordBreak: "break-word" } }, r.target), h("td", {}, r.actor), h("td", {}, r.origin), h("td", {}, r.risk ? tag(r.risk, `risk-${r.risk}`) : ""), h("td", {}, r.outcome))))) : empty("No audit records."));
    } catch (e) { clear(audit, empty(e.message)); }
  }
  async function loadDevices() {
    try {
      const rows = await get("/api/devices");
      clear(devices, rows.length ? h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Device", "Scopes", "Last seen", ""].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows.map((d) => h("tr", {}, h("td", {}, d.name, d.revoked ? tag("revoked", "err") : null), h("td", { style: { fontSize: "11.5px" } }, d.scopes.join(", ")),
          h("td", { class: "dim" }, `${ago(d.last_seen)} ${d.last_ip || ""}`), h("td", {}, d.revoked ? null : h("button", { class: "btn sm danger", onclick: async () => {
            if (await confirmDialog({ title: "Revoke device", body: `${d.name} will immediately lose access.`, confirmText: "Revoke", danger: true })) { await post(`/api/devices/${d.id}/revoke`); loadDevices(); }
          } }, "Revoke")))))) : empty("No paired devices."));
    } catch (e) { clear(devices, empty(e.message)); }
  }
  async function loadGrants() {
    try {
      const rows = await get("/api/permissions/grants");
      clear(grants, rows.length ? rows.map((g) => h("div", { class: "stat-row" }, h("span", {}, `${g.tool} · ${g.scope}${g.expires_at ? ` · expires ${new Date(g.expires_at * 1000).toLocaleTimeString()}` : ""}`),
        h("button", { class: "btn sm ghost", onclick: async () => { await del(`/api/permissions/grants/${g.id}`); loadGrants(); } }, "Revoke"))) : empty("None. Medium-risk approvals can be remembered for a task."));
      const hist = await get("/api/approvals/history?limit=100");
      clear(history, hist.length ? h("table", { class: "data" }, h("tbody", {}, hist.map((a) => h("tr", {}, h("td", { class: "dim", style: { whiteSpace: "nowrap" } }, time(a.created_at)),
        h("td", {}, a.summary || a.tool), h("td", {}, tag(a.risk, `risk-${a.risk}`)), h("td", {}, tag(a.status, a.status === "approved" ? "ok" : a.status === "pending" ? "info" : "warn")), h("td", { class: "dim" }, a.decided_by || ""))))) : empty("No approvals yet."));
    } catch (e) { clear(grants, empty(e.message)); }
  }
  async function pair() {
    try {
      const r = await post("/api/auth/pair/start");
      const url = `${location.protocol}//${location.host}/`;
      clear(pairBox, h("div", { class: "callout", style: { marginBottom: "10px" } },
        h("div", {}, "On your iPhone open JARVIS (via Tailscale HTTPS — see docs/REMOTE_ACCESS.md) and enter this code:"),
        h("div", { class: "mono", style: { fontSize: "28px", letterSpacing: ".2em", margin: "8px 0", color: "var(--accent)" } }, r.code),
        h("div", { class: "faint" }, `Single use · expires in ${Math.round(r.ttl_s / 60)} minutes · this page: ${url}`)));
    } catch (e) { toast("Pairing failed", e.message, "error"); }
  }
  (async () => { try { const s = await get("/api/settings"); auto.checked = s.settings.security.automation_enabled; } catch { /* ignore */ } })();
  loadAudit(); loadDevices(); loadGrants();
}
