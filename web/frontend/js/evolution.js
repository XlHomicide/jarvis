// Evolution Centre – self-development, Agent Factory, extensions, updates, testing, security, history.
import { bus, del, get, isDesktop, post, put } from "./api.js";
import { ago, card, empty, fmtTime, form, h, modal, pill, toast } from "./ui.js";

const TABS = [["dashboard", "Dashboard"], ["roadmap", "Roadmap"], ["capabilities", "Capabilities"], ["discovery", "Discovery"],
  ["development", "Development"], ["extensions", "Extensions"], ["agents", "AI Agents"], ["updates", "Updates"],
  ["testing", "Testing"], ["security", "Security"], ["history", "History"]];
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const statusCls = (s) => ({ active: "ok", installed: "ok", passed: "ok", ready: "ok", verified: "ok", done: "ok", implemented: "ok", approved: "ok",
  proposed: "info", running: "info", developing: "info", planning: "info", in_development: "info", created: "info",
  postponed: "warning", degraded: "warning", not_configured: "warning", disabled: "warning", inactive: "warning",
  failed: "error", error: "error", rejected: "error", removed: "error", missing: "error", deploy_failed: "error" }[s] || "");
const st = (s) => pill(s ?? "–", statusCls(s));

async function call(fn, okMsg) {
  try {
    const r = await fn();
    if (r && r.pending_approval) toast({ title: "Approval requested", body: r.message, level: "warning" }, 8000);
    else if (r && r.job_id) toast({ title: "Started", body: "Running in the background – progress appears here." });
    else if (r && r.ok === false) toast({ title: "Failed", body: r.error || "See details", level: "error" }, 9000);
    else if (okMsg) toast({ title: okMsg });
    return r;
  } catch (e) { toast({ title: "Error", body: e.message, level: "error" }, 9000); return null; }
}
const table = (cols, rows) => h("table", { class: "table" }, h("tr", {}, cols.map((c) => h("th", { class: c.hideSm ? "hide-sm" : "" }, c.label))),
  rows.map((r) => h("tr", {}, cols.map((c) => h("td", { class: c.hideSm ? "hide-sm" : "" }, c.render ? c.render(r) : (r[c.key] ?? ""))))));
const kv = (pairs) => h("div", { class: "col" }, pairs.map(([k, v]) => h("div", { class: "row" }, h("span", { class: "muted", style: { minWidth: "150px" } }, k), h("span", {}, v))));
// replaceChildren() renders null/false as text – filter them out first
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const pre = (text) => h("pre", { class: "out" }, typeof text === "string" ? text : JSON.stringify(text, null, 2));

export async function evolution(root) {
  let tab = (location.hash.split("?tab=")[1]) || "dashboard";
  const body = h("div");
  const jobsBox = h("div", { class: "col" });
  const tabs = h("div", { class: "tabs" }, TABS.map(([t, l]) => h("button", { "data-t": t, onclick: () => { tab = t; render(); } }, l)));
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Evolution Centre"),
    h("div", { class: "sub" }, "JARVIS's self-development: capabilities, roadmap, Agent Factory, extensions, updates and security")),
    h("div", { class: "actions" }, btn("Analyse JARVIS", analyse, "primary"))), tabs, jobsBox, body);

  const jobs = {};
  function showJobs() {
    const now = Date.now() / 1000;   // running jobs + those finished in the last 2 minutes
    const list = Object.values(jobs).filter((j) => j.status === "running" || (j.finished && now - j.finished < 120)).slice(-4).reverse();
    set(jobsBox, ...list.map((j) => h("div", { class: "card", style: { padding: "10px 14px", marginBottom: "8px" } },
      h("div", { class: "row" }, st(j.status), h("b", {}, j.title), h("span", { class: "muted" }, j.error || (j.line || "")),
        h("span", { style: { marginLeft: "auto" } }, j.status !== "running" ? btn("Dismiss", () => { delete jobs[j.id]; showJobs(); }, "sm") : "")))));
  }
  async function analyse() {
    const f = await form("Self-analysis", [{ name: "focus", label: "Focus (optional)", placeholder: "e.g. reliability, voice, file management" },
      { name: "count", label: "Number of proposals", value: "5", type: "number" }], "Analyse");
    if (f) await call(() => post("/api/evolution/analyse", { focus: f.focus, count: Number(f.count) || 5 }));
  }

  async function render() {
    tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.t === tab));
    set(body, card(null, empty("Loading…")));
    try { await RENDER[tab](body); } catch (e) { set(body, card("Error", h("div", { class: "muted" }, e.message))); }
  }

  const RENDER = {
    async dashboard(el) {
      const o = await get("/api/evolution/overview");
      const s = o.capabilities.summary;
      const counts = ["tool", "agent", "extension", "integration"].map((k) => h("div", { class: "card" },
        h("h3", {}, k + "s"), h("div", { class: "stat" }, s[k]?.active ?? 0, h("small", {}, `/ ${s[k]?.total ?? 0} active`))));
      set(el, 
        h("div", { class: "grid g4" }, counts),
        h("div", { class: "grid g2", style: { marginTop: "16px" } },
          card("Autonomy", h("div", { class: "col" }, h("div", { class: "stat" }, `Mode ${o.autonomy.mode}`, h("small", {}, o.autonomy.name)),
            h("div", { class: "muted" }, o.autonomy.description), h("div", {}, btn("Change…", () => { tab = "security"; render(); }, "sm")))),
          card("Roadmap", kv(Object.entries(o.proposals).map(([k, v]) => [k, String(v)])).childElementCount ? kv(Object.entries(o.proposals).map(([k, v]) => [k, String(v)])) : empty("No proposals yet – run an analysis."))),
        o.pending_approvals.length ? card("Waiting for your approval", table([{ label: "#", key: "id" }, { label: "Action", key: "action" },
          { label: "Risk", render: (r) => pill(r.risk, r.risk) }, { label: "", render: (r) => h("a", { href: "#/approvals" }, "Review →") }], o.pending_approvals)) : null,
        h("div", { class: "grid g2", style: { marginTop: "16px" } },
          card("Development tasks", o.tasks.length ? table([{ label: "#", key: "id" }, { label: "Task", key: "title" }, { label: "Kind", key: "kind", hideSm: true },
            { label: "Status", render: (r) => st(r.status) }], o.tasks) : empty("No development tasks.")),
          card("Recent test runs", o.test_runs.length ? table([{ label: "#", key: "id" }, { label: "Target", key: "target" },
            { label: "Result", render: (r) => st(r.passed ? "passed" : "failed") }, { label: "When", render: (r) => ago(r.created_at), hideSm: true }], o.test_runs) : empty("No test runs yet."))),
        card("Recent development history", historyTable(o.history)));
    },

    async roadmap(el) {
      const ps = await get("/api/evolution/proposals");
      const decide = async (p, decision) => {
        let revisit_days = null;
        if (decision === "postponed") { const f = await form("Postpone", [{ name: "d", label: "Revisit in days", value: "14", type: "number" }]); if (!f) return; revisit_days = Number(f.d); }
        if (await call(() => post(`/api/evolution/proposals/${p.id}/decision`, { decision, revisit_days }), `Proposal ${decision}`)) render();
      };
      const add = async () => {
        const f = await form("New proposal", [{ name: "title", label: "Title" }, { name: "description", label: "Description", type: "textarea" },
          { name: "benefit", label: "Benefit" }, { name: "delivery", label: "Delivery", type: "select", options: ["core_change", "extension", "agent", "configuration"] },
          { name: "priority", label: "Priority (1 = highest)", value: "3", type: "number" }]);
        if (f && await call(() => post("/api/evolution/proposals", { ...f, priority: Number(f.priority) || 3 }), "Added")) render();
      };
      set(el, h("div", { class: "row", style: { marginBottom: "12px" } }, btn("Add proposal", add), btn("Analyse JARVIS", analyse, "primary")),
        ps.length ? h("div", { class: "col" }, ps.map((p) => card(null, h("div", { class: "col" },
          h("div", { class: "row wrap" }, h("b", {}, `#${p.id} ${p.title}`), st(p.status), pill(`P${p.priority ?? "?"}`), pill(`risk ${p.risk || "?"}`, p.risk === "high" ? "error" : p.risk === "medium" ? "warning" : "ok"),
            pill(p.complexity || "?"), h("span", { class: "muted" }, p.source || "")),
          p.description ? h("div", {}, p.description) : null,
          kv([["Reason", p.reason || "–"], ["Benefit", p.benefit || "–"], ["Plan", p.plan || "–"], ["Security impact", p.security_impact || "–"],
            ["Delivery", (p.evidence && p.evidence.delivery) || "core_change"]]),
          p.evidence && (p.evidence.evidence || Array.isArray(p.evidence)) ? h("details", {}, h("summary", { class: "muted" }, "Evidence"), pre(p.evidence.evidence || p.evidence)) : null,
          h("div", { class: "row wrap" },
            ["proposed", "postponed"].includes(p.status) ? [btn("Approve", () => decide(p, "approved"), "ok sm"), btn("Postpone", () => decide(p, "postponed"), "sm"), btn("Reject", () => decide(p, "rejected"), "danger sm")] : null,
            p.status === "approved" ? btn("Start development", async () => { if (await call(() => post(`/api/evolution/proposals/${p.id}/implement`))) render(); }, "primary sm") : null,
            p.status === "rejected" ? btn("Revisit", () => decide(p, "postponed"), "sm") : null))))) : card(null, empty("The roadmap is empty. Run a self-analysis or add a proposal.")));
    },

    async capabilities(el) {
      let kind = "";
      const box = h("div");
      const load = async () => {
        const rows = await get(`/api/evolution/capabilities${kind ? `?kind=${kind}` : ""}`);
        set(box, card(`${rows.length} capabilities`, table([{ label: "Capability", render: (r) => h("div", {}, h("b", {}, r.name), h("div", { class: "muted mono" }, r.id)) },
          { label: "Kind", key: "kind", hideSm: true }, { label: "Status", render: (r) => st(r.status) }, { label: "Version", key: "version", hideSm: true },
          { label: "Tests", key: "test_coverage", hideSm: true }, { label: "Notes", render: (r) => r.limitations || r.description || "" }], rows)));
      };
      const sel = h("select", { class: "input", style: { maxWidth: "220px" }, onchange: (e) => { kind = e.target.value; load(); } },
        ["", "tool", "agent", "extension", "integration", "service", "dependency", "module"].map((k) => h("option", { value: k }, k || "All kinds")));
      set(el, h("div", { class: "row", style: { marginBottom: "12px" } }, sel,
        btn("Re-discover", async () => { await call(() => post("/api/evolution/discover"), "Capability registry refreshed"); load(); })), box);
      await load();
    },

    async discovery(el) {
      const [rep, ev] = await Promise.all([post("/api/evolution/discover"), get("/api/evolution/evidence")]);
      const r = rep.report;
      set(el, h("div", { class: "grid g2" },
        card("Coverage", kv([["Tools tested", `${r.coverage.tools_tested} / ${r.coverage.tools_total}`], ["Memory retrieval", `${ev.measured.memory_retrieval_ms} ms`],
          ["Memories", String(ev.measured.memory_count)], ["Database", `${ev.measured.db_size_mb} MB`], ["Voice latency", ev.measured.voice_latency],
          ["UI responsiveness", ev.measured.ui_responsiveness]])),
        card("Limitations", r.limitations.length ? h("ul", {}, r.limitations.map((l) => h("li", {}, l))) : empty("No known limitations."))),
        h("div", { class: "grid g2", style: { marginTop: "16px" } },
          card("Tool errors (7 days)", ev.tool_errors.length ? table([{ label: "Tool", key: "action" }, { label: "Count", key: "n" }, { label: "Example", render: (x) => (x.example || "").slice(0, 120), hideSm: true }], ev.tool_errors) : empty("No tool errors recorded.")),
          card("Slowest agent operations", ev.agent_performance.length ? table([{ label: "Tool", key: "tool" }, { label: "Runs", key: "runs" }, { label: "Avg ms", key: "avg_ms" }, { label: "Errors", key: "errors" }], ev.agent_performance) : empty("No runs recorded."))),
        card("Static analysis", h("div", { class: "col" }, kv(Object.entries(ev.static_analysis.issue_counts).map(([k, v]) => [k, String(v)])),
          ev.static_analysis.examples.length ? pre(ev.static_analysis.examples.join("\n")) : null)),
        card("Log errors", ev.log_errors.available ? (ev.log_errors.top_errors.length ? pre(ev.log_errors.top_errors.map(([m, n]) => `${n}×  ${m}`).join("\n")) : empty("No errors in the log.")) : empty("Log not available.")),
        card("Untested tools", r.untested_tools.length ? h("div", { class: "row wrap" }, r.untested_tools.map((t) => pill(t))) : empty("Every tool is covered by tests.")));
    },

    async development(el) {
      const tasks = await get("/api/evolution/tasks");
      const errs = await get("/api/evolution/errors");
      const upgrade = async () => {
        const f = await form("Prepare an upgrade", [{ name: "goal", label: "What should change?", type: "textarea", placeholder: "Describe the improvement" },
          { name: "files", label: "Files (optional, comma separated)", placeholder: "backend/services/briefing.py" }], "Develop");
        if (f && f.goal) await call(() => post("/api/evolution/upgrade", { goal: f.goal, files: f.files ? f.files.split(",").map((s) => s.trim()).filter(Boolean) : null }));
      };
      const showTask = async (t) => {
        const d = await get(`/api/evolution/tasks/${t.id}`);
        const actions = [];
        if (d.status === "ready" && ["extension", "agent"].includes(d.kind)) actions.push({ label: "Install / activate", value: "install" }, { label: "Generate more tests", value: "tests", class: "" });
        else if (d.status === "ready") actions.push({ label: "Deploy (approval)", value: "deploy" });
        const choice = await modal(`Task #${d.id}: ${d.title}`, h("div", { class: "col" },
          kv([["Kind", d.kind], ["Status", st(d.status)], ["Branch", d.branch || "–"], ["Workspace", d.workspace || "–"], ["Attempts", String(d.attempts || 0)]]),
          d.result ? pre(d.result) : null, h("b", {}, "Log"), pre(d.log || ""), d.diff ? [h("b", {}, "Diff"), pre(d.diff)] : null), actions);
        if (choice === "install") await call(() => post(`/api/evolution/tasks/${d.id}/install`), "Installed");
        if (choice === "tests") await call(() => post(`/api/evolution/tasks/${d.id}/tests`));
        if (choice === "deploy") await call(() => post(`/api/evolution/tasks/${d.id}/deploy`), "Deployment started");
        render();
      };
      set(el, h("div", { class: "row wrap", style: { marginBottom: "12px" } }, btn("Prepare upgrade", upgrade, "primary"),
        btn("Repair an error", async () => {
          const f = await form("Self-repair", [{ name: "error", label: "Error / traceback", type: "textarea" }], "Investigate & repair");
          if (f && f.error) await call(() => post("/api/evolution/errors/repair", { error: f.error }));
        })),
        card("Development tasks", tasks.length ? table([{ label: "#", key: "id" }, { label: "Task", render: (t) => h("a", { href: "#", onclick: (e) => { e.preventDefault(); showTask(t); } }, t.title) },
          { label: "Kind", key: "kind", hideSm: true }, { label: "Status", render: (t) => st(t.status) }, { label: "Branch", key: "branch", hideSm: true },
          { label: "Updated", render: (t) => ago(t.updated_at), hideSm: true }], tasks) : empty("No development tasks yet.")),
        card("Recent errors (self-repair)", errs.length ? h("div", { class: "col" }, errs.slice(-8).reverse().map((e) => h("div", { class: "col" },
          h("div", { class: "row" }, pill(e.source), h("span", { class: "muted" }, e.ts ? ago(e.ts) : ""),
            h("span", { style: { marginLeft: "auto" } }, btn("Investigate", () => call(() => post("/api/evolution/errors/investigate", { error: e.text })), "sm"),
              btn("Repair", () => call(() => post("/api/evolution/errors/repair", { error: e.text })), "sm"))),
          pre(e.text.slice(-1200))))) : empty("No errors recorded – nothing to repair.")));
    },

    async extensions(el) {
      const [inst, market, repos] = await Promise.all([get("/api/evolution/extensions"), get("/api/evolution/marketplace"), get("/api/evolution/repositories")]);
      const create = async () => {
        const f = await form("Create an extension", [{ name: "request", label: "What should it do?", type: "textarea" },
          { name: "category", label: "Category", type: "select", options: market.categories }], "Build & test");
        if (f && f.request) await call(() => post("/api/evolution/extensions/create", f));
      };
      const editRepos = async () => {
        const f = await form("Extension repositories", [{ name: "r", label: "Index URLs (https, one per line). Downloads are hash-verified, quarantined and validated – never trusted automatically.", type: "textarea", value: repos.repositories.join("\n") }]);
        if (f && await call(() => put("/api/evolution/repositories", { repositories: f.r.split("\n").map((s) => s.trim()).filter(Boolean) }), "Saved")) render();
      };
      set(el, h("div", { class: "row wrap", style: { marginBottom: "12px" } }, btn("Create extension", create, "primary"),
        isDesktop ? btn("Repositories…", editRepos) : null),
        card("Installed", inst.length ? table([{ label: "Extension", render: (e) => h("div", {}, h("b", {}, e.name), h("div", { class: "muted mono" }, `${e.id} ${e.version}`)) },
          { label: "Status", render: (e) => h("div", { class: "row wrap" }, st(e.status), e.integrity_ok ? pill("integrity ok", "ok") : pill("integrity FAILED", "error")) },
          { label: "Permissions", render: (e) => h("div", { class: "row wrap" }, e.permissions_granted.map((p) => pill(p))), hideSm: true },
          { label: "", render: (e) => h("div", { class: "row wrap" },
            e.status === "installed" ? btn("Disable", () => call(() => post(`/api/evolution/extensions/${e.id}/enabled`, { enabled: false }), "Disabled").then(render), "sm") : null,
            e.status === "disabled" ? btn("Enable", () => call(() => post(`/api/evolution/extensions/${e.id}/enabled`, { enabled: true }), "Enabled").then(render), "sm") : null,
            e.status !== "removed" ? btn("Validate", () => call(() => post(`/api/evolution/extensions/${e.id}/validate`)), "sm") : null,
            e.previous_version ? btn(`Roll back to ${e.previous_version}`, () => call(() => post(`/api/evolution/extensions/${e.id}/rollback`)).then(render), "sm") : null,
            e.status !== "removed" ? btn("Remove", () => call(() => post(`/api/evolution/extensions/${e.id}/remove`)).then(render), "danger sm") : null) }], inst) : empty("No extensions installed.")),
        card("Marketplace", h("div", { class: "col" },
          Object.keys(market.repository_errors).length ? h("div", { class: "muted" }, "Repository errors: " + JSON.stringify(market.repository_errors)) : null,
          market.extensions.length ? table([{ label: "Extension", render: (e) => h("div", {}, h("b", {}, e.name || e.id), h("div", { class: "muted" }, e.description || e.error || "")) },
            { label: "Version", key: "version", hideSm: true }, { label: "Source", render: (e) => pill(e.trusted ? "trusted library" : "external", e.trusted ? "ok" : "warning") },
            { label: "Permissions", render: (e) => h("div", { class: "row wrap" }, (e.permissions || []).map((p) => pill(p, (e.sensitive_permissions || []).includes(p) ? "warning" : ""))), hideSm: true },
            { label: "", render: (e) => !e.compatible ? pill("incompatible", "error") : e.update_available ? btn(`Update to ${e.version}`, () => call(() => post(`/api/evolution/extensions/${e.id}/update?source=${encodeURIComponent(e.source)}`)), "sm primary")
              : e.installed_version ? pill(`installed ${e.installed_version}`, "ok") : btn("Install", () => call(() => post("/api/evolution/extensions/install", { extension_id: e.id, source: e.source })), "sm primary") }],
            market.extensions) : empty("No extensions available."))));
    },

    async agents(el) {
      const agents = await get("/api/evolution/agents");
      const design = async () => {
        const f = await form("Agent Factory – design a new agent", [{ name: "request", label: "What should the agent be responsible for?", type: "textarea", placeholder: "e.g. monitor my Docker containers and summarise problems each morning" }], "Design");
        if (f && f.request) await call(() => post("/api/evolution/agents/design", f));
      };
      const build = async () => {
        const f = await form("Agent Factory – build an agent", [{ name: "request", label: "Agent responsibility", type: "textarea" }, { name: "proposal_id", label: "From approved proposal # (optional)", type: "number" }], "Build & test");
        if (f && f.request) await call(() => post("/api/evolution/agents/create", { request: f.request, proposal_id: f.proposal_id ? Number(f.proposal_id) : null }));
      };
      const coordinate = async () => {
        const f = await form("Delegate a task", [{ name: "task", label: "Task", type: "textarea" }, { name: "agents", label: "Agents (comma separated, in order)", placeholder: agents.map((a) => a.key).slice(0, 3).join(", ") }], "Run");
        if (f && f.task) await call(() => post("/api/evolution/agents/coordinate", { task: f.task, agents: f.agents.split(",").map((s) => s.trim()).filter(Boolean) }));
      };
      set(el, h("div", { class: "row wrap", style: { marginBottom: "12px" } }, btn("Design agent", design), btn("Build agent", build, "primary"), btn("Delegate / coordinate", coordinate)),
        h("div", { class: "grid g2" }, agents.map((a) => card(null, h("div", { class: "col" },
          h("div", { class: "row wrap" }, h("b", {}, a.name), pill(a.origin, a.origin === "core" ? "info" : "ok"), a.version ? pill(a.version) : null, h("span", { class: "muted mono" }, a.key)),
          h("div", { class: "muted" }, a.description),
          h("div", { class: "row wrap" }, a.tools.slice(0, 18).map((t) => pill(t)), a.tools.length > 18 ? h("span", { class: "muted" }, `+${a.tools.length - 18} more`) : null))))));
    },

    async updates(el) {
      const u = await get("/api/evolution/updates");
      const save = async (body) => { if (await call(() => put("/api/evolution/updates/settings", body), "Saved")) render(); };
      set(el, h("div", { class: "grid g2" },
        card("Channel & policy", h("div", { class: "col" },
          h("label", { class: "field" }, "Update channel", h("select", { class: "input", onchange: (e) => save({ channel: e.target.value }) },
            Object.entries(u.channels).map(([k, d]) => h("option", { value: k, selected: k === u.channel }, `${k} – ${d}`)))),
          h("label", { class: "field" }, "Update policy", h("select", { class: "input", onchange: (e) => save({ policy: e.target.value }) },
            Object.entries(u.policies).map(([k, d]) => h("option", { value: k, selected: k === u.policy }, `${k} – ${d}`)))),
          h("div", { class: "muted" }, "Every update is staged in a separate worktree, tested, backed up, applied, health-checked after restart and rolled back automatically on failure."))),
        card("Status", h("div", { class: "col" }, kv([["Version", `${u.version} (${u.commit || "?"})`], ["Branch", u.branch || "–"], ["Target", u.target || "–"],
          ["Behind / ahead", `${u.behind} / ${u.ahead}`], ["Checked", u.checked_at ? ago(u.checked_at) : "–"]]),
          u.error ? h("div", { class: "muted" }, u.error) : null,
          h("div", { class: "row wrap" }, btn("Check now", async () => { await get("/api/evolution/updates?refresh=true"); render(); }),
            u.available ? btn("Apply update (approval)", () => call(() => post("/api/tools/execute", { tool: "apply_update", args: {} })), "primary") : null)))),
        u.changes ? card("Incoming changes", pre(u.changes.join("\n"))) : null,
        card("Update history", u.history.length ? table([{ label: "#", key: "id" }, { label: "From", key: "from_version" }, { label: "To", key: "to_version" },
          { label: "Kind", key: "kind", hideSm: true }, { label: "Status", render: (r) => st(r.status) }, { label: "When", render: (r) => fmtTime(r.created_at), hideSm: true }], u.history) : empty("No updates applied yet.")));
    },

    async testing(el) {
      const runs = await get("/api/evolution/tests");
      const show = (r) => modal(`Test run #${r.id} – ${r.target}`, h("div", { class: "col" }, r.results.map((s) => h("div", { class: "col" },
        h("div", { class: "row" }, st(s.passed ? "passed" : "failed"), h("b", {}, s.stage), h("span", { class: "muted" }, s.detail)),
        s.data && s.data.output ? pre(s.data.output.slice(-3000)) : null))));
      set(el, h("div", { class: "row", style: { marginBottom: "12px" } }, btn("Run core regression suite", () => call(() => post("/api/evolution/tests/core")), "primary")),
        card("Test runs", runs.length ? table([{ label: "#", key: "id" }, { label: "Target", render: (r) => h("a", { href: "#", onclick: (e) => { e.preventDefault(); show(r); } }, r.target) },
          { label: "Kind", key: "target_kind", hideSm: true }, { label: "Result", render: (r) => st(r.passed ? "passed" : "failed") },
          { label: "Stages", render: (r) => h("div", { class: "row wrap" }, r.results.map((s) => pill(s.stage, s.passed ? "ok" : "error"))), hideSm: true },
          { label: "Duration", render: (r) => `${(r.duration_ms / 1000).toFixed(1)}s`, hideSm: true }, { label: "When", render: (r) => ago(r.created_at) }], runs) : empty("No test runs yet.")));
    },

    async security(el) {
      const [s, a, win, hunt] = await Promise.all([get("/api/evolution/security"), get("/api/evolution/autonomy"),
        get("/api/evolution/maintenance-window"), get("/api/evolution/hunt")]);
      const setMode = async (m) => { if (await call(() => put("/api/evolution/autonomy", { mode: m }), `Autonomy mode ${m}`)) render(); };
      const saveWindow = async () => {
        const f = await form("Maintenance window", [
          { name: "start", label: "Start (HH:MM, 24h – blank = always allowed)", value: win.start, placeholder: "22:00" },
          { name: "end", label: "End (HH:MM, 24h)", value: win.end, placeholder: "07:00" }], "Save");
        if (f && await call(() => put("/api/evolution/maintenance-window", { start: f.start || null, end: f.end || null }), "Saved")) render();
      };
      const startHunt = async () => {
        const f = await form("Start an overnight error hunt", [{ name: "hours", label: "Run for how many hours?", value: "8", type: "number" }], "Start");
        if (f) await call(() => post("/api/evolution/hunt/start", { hours: Number(f.hours) || 8 }), "Overnight hunt started").then(render);
      };
      const stopHunt = async () => { if (await call(() => post("/api/evolution/hunt/stop"), "Hunt stopped")) render(); };
      const runAudit = async (kind, title, path) => {
        const started = await call(() => post(path));
        if (!started || !started.job_id) return;
        const poll = setInterval(async () => {
          const j = await get(`/api/evolution/jobs/${started.job_id}`);
          if (j.status === "running") return;
          clearInterval(poll);
          if (j.status === "error") { toast({ title: `${title} failed`, body: j.error || "", level: "error" }, 9000); return; }
          modal(title, h("div", { class: "col" }, (j.result.findings_summary || []).length
            ? h("ul", {}, j.result.findings_summary.map((f) => h("li", {}, f))) : empty("Nothing found."),
            h("details", {}, h("summary", { class: "muted" }, "Full report"), pre(j.result))));
        }, 1500);
      };
      const hc = hunt.current;
      set(el, card("Autonomy mode", h("div", { class: "col" },
        Object.entries(a.modes).map(([k, m]) => h("div", { class: "row wrap" }, Number(k) === a.mode ? pill("current", "ok") : btn(`Use mode ${k}`, () => setMode(Number(k)), "sm"),
          h("b", {}, `${k}. ${m.name}`), h("span", { class: "muted" }, m.description))),
        !isDesktop ? h("div", { class: "muted" }, "Increasing autonomy is only possible from the desktop app.") : null,
        h("div", { class: "muted" }, "No mode can bypass security. These always need your explicit approval: " + s.always_require_approval.join(", ") + "."))),
        h("div", { class: "grid g2", style: { marginTop: "16px" } },
          card("Sandbox", kv([["Backend", s.sandbox.backend], ["Network isolated", s.sandbox.network_isolated ? "yes" : "NO"]])),
          card("Protected paths (approval from desktop)", h("div", { class: "row wrap" }, s.protected_paths.map((p) => pill(p, "warning"))))),
        h("div", { class: "grid g2", style: { marginTop: "16px" } },
          card("Maintenance window", h("div", { class: "col" },
            kv([["Window", win.start && win.end ? `${win.start}–${win.end}` : "Always allowed (unset)"]]),
            h("div", {}, btn("Change…", saveWindow, "sm")))),
          card("Overnight error hunt", h("div", { class: "col" },
            hc && hc.status !== "none" ? kv([["Status", st(hc.status)], ["Cycles", String(hc.cycles ?? 0)],
              ["Started", hc.started_at ? ago(hc.started_at) : "–"], ["Deadline", hc.deadline ? fmtTime(hc.deadline) : "–"]]) : empty("No hunt running."),
            h("div", { class: "row wrap" }, hc && hc.status === "running" ? btn("Stop hunt", stopHunt, "danger sm") : btn("Start overnight hunt…", startHunt, "sm primary"))))),
        card("Live audits", h("div", { class: "row wrap" },
          btn("Run security audit", () => runAudit("security_audit", "Security audit", "/api/evolution/security/audit"), "sm"),
          btn("Run performance audit", () => runAudit("performance_audit", "Performance audit", "/api/evolution/performance/audit"), "sm"))),
        card("Extension integrity", s.extensions.length ? table([{ label: "Extension", render: (e) => `${e.id} ${e.version}` }, { label: "Integrity", render: (e) => st(e.integrity_ok ? "passed" : "failed") },
          { label: "Permissions", render: (e) => e.permissions.join(", ") }, { label: "SHA-256", render: (e) => h("span", { class: "mono" }, (e.sha256 || "").slice(0, 16) + "…"), hideSm: true }], s.extensions) : empty("No extensions installed.")),
        card("Permissions", table([{ label: "Permission", key: "k" }, { label: "Meaning", key: "v" }, { label: "", render: (r) => s.permissions.sensitive.includes(r.k) ? pill("sensitive", "warning") : "" }],
          Object.entries(s.permissions.known).map(([k, v]) => ({ k, v })))),
        card("Evolution audit log", s.recent_operations.length ? table([{ label: "#", key: "id" }, { label: "Action", key: "action" }, { label: "Status", render: (r) => st(r.status) },
          { label: "By", render: (r) => `${r.actor}@${r.source}`, hideSm: true }, { label: "When", render: (r) => ago(r.created_at) }], s.recent_operations) : empty("No evolution operations yet.")));
    },

    async history(el) {
      set(el, card("Development history", historyTable(await get("/api/evolution/history?limit=200"))));
    },
  };

  function historyTable(rows) {
    return rows.length ? table([{ label: "When", render: (r) => ago(r.created_at) }, { label: "Kind", render: (r) => pill(r.kind) },
      { label: "Event", render: (r) => h("div", {}, r.title, r.details ? h("details", {}, h("summary", { class: "muted" }, "details"), pre(r.details)) : null) },
      { label: "Outcome", render: (r) => st(r.outcome) }], rows) : empty("No development history yet.");
  }

  const offs = [
    bus.on("evolution.job", (j) => { jobs[j.id] = { ...(jobs[j.id] || {}), ...j }; showJobs();
      if (j.status !== "running") { toast({ title: `${j.title}: ${j.status === "done" && j.ok !== false ? "finished" : "failed"}`, body: j.error || "", level: j.status === "done" && j.ok !== false ? "info" : "error" }, 7000); render(); } }),
    bus.on("evolution.task", (t) => { const j = Object.values(jobs).find((x) => x.status === "running"); if (j && t.line) { j.line = t.line; showJobs(); } }),
    bus.on("evolution.extension", () => { if (["extensions", "dashboard", "agents"].includes(tab)) render(); }),
    bus.on("evolution.proposal", () => { if (["roadmap", "dashboard"].includes(tab)) render(); }),
  ];
  const ov = await get("/api/evolution/overview");
  ov.jobs.forEach((j) => { jobs[j.id] = j; });
  showJobs();
  await render();
  return () => offs.forEach((off) => typeof off === "function" && off());
}
