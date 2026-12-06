// Cybersecurity Centre – authorized security testing through HexStrike, under JARVIS's scope and approval controls.
// Service status & controls, target scope, the tool catalogue, run a tool, passive assessments, findings and history.
// Every action goes through /api/tools/execute, so approvals and audit apply exactly as elsewhere. The HexStrike
// server is loopback-only; this screen never exposes it. See core/hexstrike.py (authorization) and modules/hexstrike.py.
import { get, isDesktop, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);

async function tool(name, args = {}) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: r.message, level: "warning" });
  else if (!r.ok || r.result?.error) toast({ title: "Not done", body: r.error || r.result?.error || "", level: "error" });
  return r;
}

const clsPill = (c) => pill(c, c === "passive" ? "ok" : "warn");

export async function cyber(root) {
  const box = h("div", { class: "col" });
  set(root, box);

  async function render() {
    let o;
    try { o = await get("/api/cyber/overview"); }
    catch (e) { set(box, card("Cybersecurity", h("div", { class: "muted" }, `Unavailable: ${e.message}`))); return; }

    // ---- service status + controls
    const status = o.operational ? pill("HexStrike running", "ok")
      : o.module?.status === "disabled" || !o.module?.installed ? pill("not installed", "")
      : pill(o.module?.status || "stopped", "err");
    const svc = (action, label, cls = "") => btn(label, async () => { await tool("cyber_service", { action }); setTimeout(render, 1500); }, `sm ${cls}`);
    const controls = isDesktop ? h("div", { class: "row wrap" },
      o.operational ? svc("restart", "Restart") : svc("start", "Start service", "primary"),
      o.operational ? svc("stop", "Stop", "danger") : null,
      !o.module?.installed ? btn("Install in Modules", () => location.hash = "#/modules", "sm") : null) : null;

    // ---- scope
    const scopeInput = h("input", { class: "input", placeholder: "host, domain, IP or CIDR you are authorised to test" });
    const addScope = async () => {
      if (!scopeInput.value.trim()) return;
      await tool("cyber_add_target", { target: scopeInput.value.trim() }); scopeInput.value = ""; setTimeout(render, 500);
    };
    const scopeCard = card("Approved target scope", h("div", { class: "col" },
      h("div", { class: "muted", style: { fontSize: "12.5px" } }, "This machine (loopback) is always in scope. Active scans run only against targets listed here — add only systems you own or have explicit written permission to test."),
      o.scope.length ? h("div", { class: "row wrap" }, o.scope.map((s) => h("span", { class: "chip" }, h("span", { class: "mono" }, s),
        isDesktop ? h("button", { class: "x", title: "Remove", onclick: async () => { await tool("cyber_remove_target", { target: s }); setTimeout(render, 400); } }, "✕") : null))) : empty("No targets approved yet"),
      isDesktop ? h("div", { class: "row" }, scopeInput, btn("Add target", addScope, "primary")) : null));

    // ---- run a tool
    const tools = Object.entries(o.catalogue.categories || {}).flatMap(([cat, ts]) => ts.map((t) => ({ ...t, cat })));
    const sel = h("select", { class: "input", style: { maxWidth: "260px" } },
      tools.map((t) => h("option", { value: t.key }, `${t.name} — ${t.classification} (${t.cat})`)));
    const tgt = h("input", { class: "input", placeholder: "target (host / URL / domain / file path)" });
    const runOut = h("pre", { class: "out", style: { maxHeight: "260px", overflow: "auto", display: "none" } });
    const runBtn = btn("Run tool", async () => {
      const key = sel.value; const t = tools.find((x) => x.key === key);
      if (t?.target_kind !== "none" && !tgt.value.trim()) { toast({ title: "Target needed", body: `${t.name} needs a target.`, level: "warning" }); return; }
      runBtn.disabled = true; runOut.style.display = "none";
      try {
        const r = await tool("run_security_tool", { tool: key, target: tgt.value.trim() });
        if (r.ok && r.result && !r.result.error) {
          runOut.textContent = `${r.result.name} (${r.result.status}, ${r.result.ms} ms)\n\n${r.result.output || r.result.summary || "(no output)"}`;
          runOut.style.display = ""; setTimeout(render, 600);
        }
      } finally { runBtn.disabled = false; }
    }, "primary");
    const runCard = card("Run a security tool", h("div", { class: "col" },
      h("div", { class: "muted", style: { fontSize: "12.5px" } }, "Passive tools run immediately. Active scans need an in-scope target (and approval from a remote device). Credential attacks and destructive tools are not offered."),
      h("div", { class: "row wrap" }, sel, tgt, runBtn), runOut));

    // ---- assessment
    const aGoal = h("input", { class: "input", placeholder: "what to assess, e.g. my staging web app" });
    const aTgt = h("input", { class: "input", placeholder: "target (host / URL / domain)" });
    const aAnalyse = h("input", { type: "checkbox", checked: true });
    const aBtn = btn("Run passive assessment", async () => {
      if (!aTgt.value.trim()) { toast({ title: "Target needed", level: "warning" }); return; }
      aBtn.disabled = true;
      try {
        const r = await tool("security_assessment", { target: aTgt.value.trim(), goal: aGoal.value.trim(), analyse: aAnalyse.checked });
        if (r.ok && r.result?.assessment_id) { toast({ title: `Assessment #${r.result.assessment_id}`, body: "Passive recon done." }); setTimeout(render, 600); }
      } finally { aBtn.disabled = false; }
    }, "primary");
    const assessCard = card("Security assessment", h("div", { class: "col" },
      h("div", { class: "muted", style: { fontSize: "12.5px" } }, "Runs all passive reconnaissance now and returns the active-scan plan for your approval. Nothing intrusive runs without approval."),
      h("div", { class: "row wrap" }, aGoal, aTgt), h("div", { class: "row wrap" }, h("label", { class: "switch" }, aAnalyse, "AI writes up findings"), aBtn)));

    // ---- catalogue (agents / capabilities by category)
    const cat = card("Tools & specialist capabilities", h("div", { class: "col" },
      Object.entries(o.catalogue.categories || {}).map(([c, ts]) => h("details", {},
        h("summary", {}, h("b", {}, c), " ", h("span", { class: "muted" }, `${ts.length}`)),
        h("div", { class: "col", style: { marginTop: "6px" } }, ts.map((t) => h("div", { class: "row" },
          clsPill(t.classification), h("b", {}, t.name), t.requires_heavy ? pill("needs heavy deps", "") : null,
          h("span", { class: "muted", style: { fontSize: "12px" } }, t.desc))))))));

    // ---- history / findings
    const viewRun = async (rid) => {
      const r = await get(`/api/cyber/runs/${rid}`);
      modal(`${r.tool} on ${r.target || "—"}`, h("div", { class: "col" },
        h("div", { class: "row wrap" }, clsPill(r.classification), pill(r.status, r.status === "ok" ? "ok" : "err"), pill(r.category || "")),
        r.error ? h("div", { class: "muted" }, r.error) : null,
        h("pre", { class: "out", style: { maxHeight: "50vh", overflow: "auto" } }, r.output || "(no output)")), [{ label: "Close" }]);
    };
    const hist = card("Execution log & findings", o.runs.length ? h("table", { class: "table" },
      h("tr", {}, ["When", "Tool", "Target", "Class", "Status", ""].map((x) => h("th", {}, x))),
      o.runs.map((r) => h("tr", {}, h("td", { class: "muted" }, ago(r.created_at)), h("td", {}, r.tool),
        h("td", { class: "mono", style: { fontSize: "12px" } }, r.target || "—"), h("td", {}, clsPill(r.classification)),
        h("td", {}, pill(r.status, r.status === "ok" ? "ok" : "err")), h("td", {}, btn("View", () => viewRun(r.id), "sm"))))) : empty("No tool runs yet"));

    const assessments = card("Assessments", o.assessments.length ? h("div", { class: "list" },
      o.assessments.map((a) => h("div", { class: "item" }, h("div", { class: "grow" }, h("b", {}, a.goal || "Assessment"),
        " ", h("span", { class: "mono muted", style: { fontSize: "12px" } }, a.target)), pill(a.status, a.status === "passive_done" ? "ok" : ""),
        btn("Open", async () => { const d = await get(`/api/cyber/assessments/${a.id}`); modal(`Assessment #${a.id}`, h("div", { class: "col" },
          h("div", { class: "muted" }, `${d.target} · ${d.status}`), d.report ? h("pre", { class: "out" }, d.report) : null,
          h("table", { class: "table" }, h("tr", {}, ["Tool", "Status", "Summary"].map((x) => h("th", {}, x))),
            (d.runs || []).map((r) => h("tr", {}, h("td", {}, r.tool), h("td", {}, pill(r.status, r.status === "ok" ? "ok" : "err")),
              h("td", { class: "muted", style: { fontSize: "12px" } }, r.summary || ""))))), [{ label: "Close" }]); }, "sm")))) : empty("No assessments yet"));

    set(box,
      h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Cybersecurity"),
        h("div", { class: "sub" }, o.detail)), h("div", { class: "row wrap" }, status, controls)),
      !o.operational ? card("", h("div", { class: "muted" },
        o.module?.installed ? "The HexStrike service is installed but not running — start it above. Scope, the catalogue and history are available while it is stopped."
          : "HexStrike is not installed yet. Install it in JARVIS → Modules (it stays loopback-only and disabled until you enable it). You can set the approved scope now.")) : null,
      scopeCard,
      o.operational ? runCard : null,
      o.operational ? assessCard : null,
      cat, assessments, hist);
  }

  await render();
  return box;
}
