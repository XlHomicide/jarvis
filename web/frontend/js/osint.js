// OSINT Research Centre – lawful research of publicly available information, under JARVIS's approval and audit controls.
// Collector catalogue (username / domain / infrastructure), a run panel, investigation cases with evidence and
// confidence ratings, and exportable Markdown reports. Every action goes through /api/tools/execute, so approvals and
// audit apply exactly as elsewhere. See core/osint.py and agents/osint_agent.py.
import { get, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const confPill = (c) => pill(c, c === "high" ? "ok" : c === "medium" ? "warn" : "");

async function tool(name, args = {}) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: r.message, level: "warning" });
  else if (!r.ok || r.result?.error) toast({ title: "Not done", body: r.error || r.result?.error || "", level: "error" });
  return r;
}

export async function osint(root) {
  const box = h("div", { class: "col" });
  set(root, box);

  async function render() {
    let o;
    try { o = await get("/api/osint/overview"); }
    catch (e) { set(box, card("OSINT Centre", h("div", { class: "muted" }, `Unavailable: ${e.message}`))); return; }

    // ---- collector catalogue
    const cats = o.tools?.categories || {};
    const catBlocks = Object.entries(cats).map(([name, tools]) =>
      h("div", { class: "col", style: "margin-bottom:10px" },
        h("div", { class: "muted", style: "font-weight:600" }, name),
        h("div", { class: "row wrap" }, ...tools.map((t) =>
          h("span", { class: "chip", title: t.description },
            `${t.name} `, pill(t.available ? "installed" : "missing", t.available ? "ok" : ""))))));
    const catCard = card(`Collectors (${o.tools?.available_count || 0}/${o.tools?.total || 0} installed)`,
      h("div", { class: "col" }, ...catBlocks,
        h("div", { class: "muted", style: "font-size:12px" },
          "Public-information research only. Source URLs are unverified leads until confirmed.")));

    // ---- run a collector
    const subj = h("input", { class: "input", placeholder: "username or domain" });
    const kind = h("select", { class: "input" },
      h("option", { value: "osint_username::sherlock" }, "Username → Sherlock"),
      h("option", { value: "osint_domain::theharvester" }, "Domain → theHarvester"),
      h("option", { value: "osint_domain::amass" }, "Domain → Amass (passive)"),
      h("option", { value: "osint_domain::fierce" }, "Domain → fierce"),
      h("option", { value: "osint_domain::dnsenum" }, "Domain → dnsenum"),
      h("option", { value: "osint_domain::whois" }, "Domain → WHOIS"),
      h("option", { value: "osint_domain::dig" }, "Domain → dig (DNS)"));
    const caseSel = h("select", { class: "input" }, h("option", { value: "" }, "— no case —"),
      ...(o.cases || []).map((c) => h("option", { value: String(c.id) }, `#${c.id} ${c.subject}`)));
    const runBtn = btn("Run", async () => {
      const v = subj.value.trim(); if (!v) return;
      const [name, t] = kind.value.split("::");
      const args = name === "osint_username" ? { username: v } : { tool: t, domain: v };
      if (caseSel.value) args.case_id = Number(caseSel.value);
      runBtn.disabled = true; runBtn.textContent = "Running…";
      const r = await tool(name, args);
      runBtn.disabled = false; runBtn.textContent = "Run";
      if (r.ok && r.result && !r.result.error) showRun(r.result);
      render();
    }, "primary");
    const runCard = card("Run a collector", h("div", { class: "col" },
      h("div", { class: "row wrap" }, kind, subj, caseSel, runBtn),
      h("div", { class: "muted", style: "font-size:12px" },
        "Only research subjects you are lawfully entitled to investigate. Username searches need approval from a remote device.")));

    // ---- investigation cases
    const newSubj = h("input", { class: "input", placeholder: "new investigation subject" });
    const newGoal = h("input", { class: "input", placeholder: "goal (optional)" });
    const newCase = btn("New case", async () => {
      if (!newSubj.value.trim()) return;
      await tool("osint_case_create", { subject: newSubj.value.trim(), goal: newGoal.value.trim() });
      newSubj.value = newGoal.value = ""; render();
    }, "sm");
    const caseRows = (o.cases || []).length
      ? (o.cases).map((c) => h("div", { class: "row", style: "justify-content:space-between;align-items:center" },
          h("div", {}, h("b", {}, `#${c.id} ${c.subject}`),
            h("span", { class: "muted", style: "font-size:12px" },
              ` · ${c.run_count} run(s), ${c.finding_count} finding(s) · ${ago(c.updated_at)}`)),
          h("div", { class: "row" }, pill(c.status, c.status === "open" ? "ok" : ""),
            btn("Open", () => openCase(c.id), "sm"))))
      : [empty("No investigation cases yet.")];
    const caseCard = card("Investigation cases", h("div", { class: "col" },
      h("div", { class: "row wrap" }, newSubj, newGoal, newCase), ...caseRows));

    // ---- recent runs
    const runRows = (o.runs || []).length
      ? o.runs.map((r) => h("div", { class: "row", style: "justify-content:space-between" },
          h("div", {}, h("code", {}, r.tool), ` ${r.subject} `,
            pill(r.status, r.status === "ok" ? "ok" : "err")),
          h("div", { class: "muted", style: "font-size:12px" },
            `${r.lead_count} lead(s) · ${ago(r.created_at)}`, btn("View", async () => {
              const d = await get(`/api/osint/runs/${r.id}`); showRun(d); }, "sm"))))
      : [empty("No collection runs yet.")];
    const histCard = card("Recent collection", h("div", { class: "col" }, ...runRows));

    set(box, catCard, runCard, caseCard, histCard);
  }

  function showRun(r) {
    const leads = (r.leads || []).length
      ? h("div", { class: "col" }, ...(r.leads).map((u) => h("a", { href: u, target: "_blank", rel: "noopener" }, u)))
      : empty("No source URLs found.");
    modal(`${r.name || r.tool} · ${r.subject}`, h("div", { class: "col" },
      h("div", { class: "muted" }, r.note || ""),
      h("h4", {}, `Leads (${r.lead_count ?? (r.leads || []).length})`), leads,
      h("h4", {}, "Raw output"),
      h("pre", { style: "max-height:40vh;overflow:auto;white-space:pre-wrap" }, r.output || "")));
  }

  async function openCase(cid) {
    const c = await get(`/api/osint/cases/${cid}`);
    const sum = h("input", { class: "input", placeholder: "finding / evidence summary" });
    const src = h("input", { class: "input", placeholder: "source URL (optional)" });
    const conf = h("select", { class: "input" }, ...["low", "medium", "high"].map((x) => h("option", { value: x }, x)));
    const ver = h("input", { type: "checkbox" });
    const addBtn = btn("Add finding", async () => {
      if (!sum.value.trim()) return;
      await tool("osint_add_finding", { case_id: cid, summary: sum.value.trim(), source_url: src.value.trim(),
        confidence: conf.value, verified: ver.checked });
      openCase(cid); render();
    }, "sm primary");
    const findingRow = (f) => h("div", { class: "row", style: "justify-content:space-between" },
      h("div", {}, confPill(f.confidence), f.verified ? pill("verified", "ok") : pill("lead", "warn"), ` ${f.summary} `,
        f.source_url ? h("a", { href: f.source_url, target: "_blank", rel: "noopener" }, "source") : null),
      h("span", { class: "muted", style: "font-size:12px" }, ago(f.created_at)));
    const reportBtn = btn("Export report", async () => {
      const d = await get(`/api/osint/cases/${cid}/report`);
      modal(`Report · ${c.subject}`, h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, d.report));
    }, "sm");
    modal(`Case #${cid} · ${c.subject}`, h("div", { class: "col" },
      h("div", { class: "muted" }, c.goal || ""),
      h("div", { class: "row wrap" }, reportBtn,
        btn(c.status === "open" ? "Close case" : "Reopen", async () => { render(); }, "sm")),
      h("h4", {}, `Findings (${(c.findings || []).length})`),
      (c.findings || []).length ? h("div", { class: "col" }, ...c.findings.map(findingRow)) : empty("No findings yet."),
      h("div", { class: "row wrap", style: "align-items:center" }, sum, src, conf,
        h("label", { class: "row", style: "gap:4px;align-items:center" }, ver, "verified"), addBtn),
      h("h4", {}, `Collection runs (${(c.runs || []).length})`),
      (c.runs || []).length ? h("div", { class: "col" }, ...c.runs.map((r) =>
        h("div", { class: "row", style: "justify-content:space-between" },
          h("div", {}, h("code", {}, r.tool), ` ${r.subject}`),
          h("span", { class: "muted", style: "font-size:12px" }, `${r.lead_count} lead(s) · ${ago(r.created_at)}`))))
        : empty("No runs recorded for this case.")));
  }

  await render();
}
