// Digital Forensics Centre – read-only file examination with evidence organisation and chain-of-custody.
// Hash / identify / metadata / strings / signature-scan a file, directory integrity baselines, and evidence cases with
// exportable reports. Every operation reads the target and never modifies it; only files inside home are read. Actions
// go through /api/tools/execute (approval + audit). See core/forensics.py and agents/forensics_agent.py.
import { get, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);

async function tool(name, args = {}) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: r.message, level: "warning" });
  else if (!r.ok || r.result?.error) toast({ title: "Not done", body: r.error || r.result?.error || "", level: "error" });
  return r;
}

export async function forensics(root) {
  const box = h("div", { class: "col" });
  set(root, box);

  async function render() {
    let o;
    try { o = await get("/api/forensics/overview"); }
    catch (e) { set(box, card("Digital Forensics", h("div", { class: "muted" }, `Unavailable: ${e.message}`))); return; }

    const t = o.tools || {};
    const toolsCard = card("Examination tools", h("div", { class: "row wrap" },
      pill(`file ${t.file ? "✓" : "✗"}`, t.file ? "ok" : ""), pill(`exiftool ${t.exiftool ? "✓" : "✗"}`, t.exiftool ? "ok" : ""),
      pill(`binwalk ${t.binwalk ? "✓" : "✗"}`, t.binwalk ? "ok" : ""),
      h("div", { class: "muted", style: "font-size:12px;width:100%" },
        "All examinations are read-only and limited to files in your home directory. Originals are never modified.")));

    // ---- examine a file
    const path = h("input", { class: "input", style: "flex:1", placeholder: "~/path/to/file" });
    const op = h("select", { class: "input" },
      h("option", { value: "forensic_hash" }, "Hashes (MD5/SHA)"),
      h("option", { value: "forensic_identify" }, "Identify type"),
      h("option", { value: "forensic_metadata" }, "Metadata (exiftool)"),
      h("option", { value: "forensic_strings" }, "Strings"),
      h("option", { value: "forensic_scan" }, "Signature scan (binwalk)"));
    const runBtn = btn("Examine", async () => {
      if (!path.value.trim()) return;
      runBtn.disabled = true;
      const r = await tool(op.value, { path: path.value.trim() });
      runBtn.disabled = false;
      if (r.ok && r.result && !r.result.error) showResult(op.selectedOptions[0].text, r.result);
    }, "primary");
    const examCard = card("Examine a file", h("div", { class: "col" }, h("div", { class: "row" }, op, path, runBtn)));

    // ---- integrity
    const dir = h("input", { class: "input", style: "flex:1", placeholder: "~/path/to/directory" });
    const baseBtn = btn("Baseline", async () => { if (dir.value.trim()) { const r = await tool("forensic_baseline", { root: dir.value.trim() }); if (r.ok) showResult("Baseline", r.result); } }, "sm");
    const verBtn = btn("Verify", async () => { if (dir.value.trim()) { const r = await tool("forensic_verify", { root: dir.value.trim() }); if (r.ok && r.result && !r.result.error) showResult("Integrity verify", r.result); } }, "sm");
    const intCard = card("Directory integrity", h("div", { class: "col" }, h("div", { class: "row" }, dir, baseBtn, verBtn),
      h("div", { class: "muted", style: "font-size:12px" }, "Record a SHA-256 baseline, then verify later to detect changed/added/removed files.")));

    // ---- cases
    const cname = h("input", { class: "input", placeholder: "new case name" });
    const newCase = btn("New case", async () => { if (cname.value.trim()) { await tool("forensic_case_create", { name: cname.value.trim() }); cname.value = ""; render(); } }, "sm");
    const caseRows = (o.cases || []).length
      ? o.cases.map((c) => h("div", { class: "row", style: "justify-content:space-between;align-items:center" },
          h("div", {}, h("b", {}, `#${c.id} ${c.name}`), h("span", { class: "muted", style: "font-size:12px" },
            ` · ${c.evidence_count} item(s) · ${ago(c.updated_at)}`)),
          h("div", { class: "row" }, pill(c.status, c.status === "open" ? "ok" : ""), btn("Open", () => openCase(c.id), "sm"))))
      : [empty("No forensic cases yet.")];
    const caseCard = card("Forensic cases", h("div", { class: "col" }, h("div", { class: "row" }, cname, newCase), ...caseRows));

    set(box, toolsCard, examCard, intCard, caseCard);
  }

  function showResult(title, r) {
    const rows = [];
    for (const [k, v] of Object.entries(r)) {
      if (k === "note") continue;
      if (Array.isArray(v)) rows.push(h("div", {}, h("b", {}, k), h("pre", { style: "max-height:30vh;overflow:auto;white-space:pre-wrap" }, v.join("\n"))));
      else if (v && typeof v === "object") rows.push(h("div", {}, h("b", {}, k), h("pre", { style: "max-height:30vh;overflow:auto;white-space:pre-wrap" }, Object.entries(v).map(([a, b]) => `${a}: ${b}`).join("\n"))));
      else rows.push(h("div", { class: "row", style: "justify-content:space-between" }, h("span", { class: "muted" }, k), h("span", { style: "word-break:break-all" }, String(v))));
    }
    modal(title, h("div", { class: "col" }, ...rows, r.note ? h("div", { class: "muted", style: "font-size:12px" }, r.note) : null));
  }

  async function openCase(cid) {
    const c = await get(`/api/forensics/cases/${cid}`);
    const path = h("input", { class: "input", style: "flex:1", placeholder: "~/path/to/evidence/file" });
    const note = h("input", { class: "input", placeholder: "note (optional)" });
    const addBtn = btn("Add evidence", async () => { if (path.value.trim()) { await tool("forensic_add_evidence", { case_id: cid, path: path.value.trim(), note: note.value.trim() }); openCase(cid); render(); } }, "sm primary");
    const reportBtn = btn("Export report", async () => { const d = await get(`/api/forensics/cases/${cid}/report`); modal(`Report · ${c.name}`, h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, d.report)); }, "sm");
    const evRow = (e) => h("div", { class: "col", style: "border-bottom:1px solid var(--line);padding:6px 0" },
      h("b", {}, e.path.split("/").pop()), h("div", { class: "muted", style: "font-size:12px" }, e.path),
      h("div", { style: "font-size:12px" }, `${e.file_type || "—"} · ${e.size} bytes · ${ago(e.collected_at)}`),
      h("div", { style: "font-size:11px;word-break:break-all" }, `SHA-256: ${e.sha256}`), e.note ? h("div", { class: "muted", style: "font-size:12px" }, e.note) : null);
    modal(`Case #${cid} · ${c.name}`, h("div", { class: "col" },
      h("div", { class: "row" }, reportBtn),
      h("h4", {}, `Evidence (${(c.evidence || []).length})`),
      (c.evidence || []).length ? h("div", { class: "col" }, ...c.evidence.map(evRow)) : empty("No evidence yet."),
      h("div", { class: "row" }, path, note, addBtn),
      h("div", { class: "muted", style: "font-size:12px" }, "Adding evidence records the file's SHA-256 at collection time. The file is read, never modified.")));
  }

  await render();
}
