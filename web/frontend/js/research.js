// Research & Data Intelligence Centre – research projects with sourced findings and reports, plus CSV/text/PDF tools.
// Web research is the Research agent (web_research); this screen organises findings and runs dependency-free data
// analysis. File tools are read-only and home-confined. Actions go through /api/tools/execute. See core/research.py.
import { get, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);

async function tool(name, args = {}) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (!r.ok || r.result?.error) toast({ title: "Not done", body: r.error || r.result?.error || "", level: "error" });
  return r;
}

export async function research(root) {
  const box = h("div", { class: "col" });
  set(root, box);

  async function render() {
    let o;
    try { o = await get("/api/research/overview"); }
    catch (e) { set(box, card("Research Centre", h("div", { class: "muted" }, `Unavailable: ${e.message}`))); return; }

    // ---- web research
    const q = h("input", { class: "input", style: "flex:1", placeholder: "research a question on the web…" });
    const webBtn = btn("Research", async () => {
      if (!q.value.trim()) return;
      webBtn.disabled = true; webBtn.textContent = "Researching…";
      const r = await tool("web_research", { query: q.value.trim() });
      webBtn.disabled = false; webBtn.textContent = "Research";
      if (r.ok && r.result) modal(`Research · ${q.value.trim()}`, h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, typeof r.result === "string" ? r.result : JSON.stringify(r.result, null, 2)));
    }, "primary");
    const webCard = card("Web research", h("div", { class: "row" }, q, webBtn));

    // ---- data intelligence
    const dataIn = h("input", { class: "input", style: "flex:1", placeholder: "~/path to .csv / .pdf" });
    const csvBtn = btn("CSV summary", async () => { if (dataIn.value.trim()) { const r = await tool("research_csv", { path: dataIn.value.trim() }); if (r.ok && r.result && !r.result.error) showCsv(r.result); } }, "sm");
    const pdfBtn = btn("PDF extract", async () => { if (dataIn.value.trim()) { const r = await tool("research_pdf", { path: dataIn.value.trim() }); if (r.ok && r.result && !r.result.error) modal("PDF text", h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, r.result.text)); } }, "sm");
    const txt = h("textarea", { class: "input", rows: "3", style: "width:100%", placeholder: "paste text to analyse (top terms, entities, URLs…)" });
    const txtBtn = btn("Analyse text", async () => { if (txt.value.trim()) { const r = await tool("research_text", { text: txt.value }); if (r.ok && r.result && !r.result.error) showText(r.result); } }, "sm");
    const dataCard = card("Data intelligence", h("div", { class: "col" },
      h("div", { class: "row" }, dataIn, csvBtn, pdfBtn), txt, h("div", { class: "row" }, txtBtn),
      h("div", { class: "muted", style: "font-size:12px" }, `PDF extraction: ${o.status?.pdf_extraction ? "available" : "needs poppler-utils"}. Files must be in your home directory.`)));

    // ---- projects
    const title = h("input", { class: "input", placeholder: "new research title" });
    const question = h("input", { class: "input", placeholder: "question (optional)" });
    const newBtn = btn("New project", async () => { if (title.value.trim()) { await tool("research_project_create", { title: title.value.trim(), question: question.value.trim() }); title.value = question.value = ""; render(); } }, "sm");
    const rows = (o.projects || []).length
      ? o.projects.map((p) => h("div", { class: "row", style: "justify-content:space-between;align-items:center" },
          h("div", {}, h("b", {}, `#${p.id} ${p.title}`), h("span", { class: "muted", style: "font-size:12px" }, ` · ${p.source_count} source(s) · ${ago(p.updated_at)}`)),
          h("div", { class: "row" }, pill(p.status, p.status === "open" ? "ok" : ""), btn("Open", () => openProject(p.id), "sm"))))
      : [empty("No research projects yet.")];
    const projCard = card("Research projects", h("div", { class: "col" }, h("div", { class: "row wrap" }, title, question, newBtn), ...rows));

    set(box, webCard, dataCard, projCard);
  }

  function showCsv(r) {
    const stats = (r.stats || []).map((s) => h("div", { style: "font-size:12px" },
      h("b", {}, s.column), ` · ${s.non_empty} non-empty` + (s.is_numeric ? ` · num min ${s.min} max ${s.max} mean ${s.mean}` : "")));
    modal(`CSV · ${r.rows} rows × ${r.column_count} cols`, h("div", { class: "col" },
      h("div", { class: "muted" }, (r.columns || []).join(", ")), ...stats,
      h("h4", {}, "Sample"), h("pre", { style: "max-height:30vh;overflow:auto;white-space:pre-wrap" }, (r.sample || []).map((x) => JSON.stringify(x)).join("\n"))));
  }
  function showText(r) {
    const terms = (r.top_terms || []).map((t) => `${t.term} (${t.count})`).join(", ");
    const ents = (r.entities || []).map((e) => `${e.text} (${e.count})`).join(", ");
    modal(`Text · ${r.word_count} words`, h("div", { class: "col" },
      h("div", {}, h("b", {}, "Top terms"), h("div", { class: "muted", style: "font-size:12px" }, terms)),
      h("div", {}, h("b", {}, "Entities"), h("div", { class: "muted", style: "font-size:12px" }, ents || "—")),
      (r.urls || []).length ? h("div", {}, h("b", {}, "URLs"), h("pre", { style: "max-height:20vh;overflow:auto;white-space:pre-wrap" }, r.urls.join("\n"))) : null,
      h("div", { class: "muted", style: "font-size:12px" }, r.note || "")));
  }

  async function openProject(pid) {
    const p = await get(`/api/research/projects/${pid}`);
    const sum = h("input", { class: "input", style: "flex:1", placeholder: "finding summary" });
    const url = h("input", { class: "input", placeholder: "source URL (optional)" });
    const stitle = h("input", { class: "input", placeholder: "source title (optional)" });
    const ver = h("input", { type: "checkbox" });
    const addBtn = btn("Add source", async () => { if (sum.value.trim()) { await tool("research_add_source", { project_id: pid, summary: sum.value.trim(), url: url.value.trim(), title: stitle.value.trim(), verified: ver.checked }); openProject(pid); render(); } }, "sm primary");
    const reportBtn = btn("Export report", async () => { const d = await get(`/api/research/projects/${pid}/report`); modal(`Report · ${p.title}`, h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, d.report)); }, "sm");
    const srcRow = (s) => h("div", { class: "row", style: "justify-content:space-between" },
      h("div", {}, s.verified ? pill("verified", "ok") : pill("provisional", "warn"), ` ${s.summary} `,
        s.url ? h("a", { href: s.url, target: "_blank", rel: "noopener" }, s.title || "source") : null),
      h("span", { class: "muted", style: "font-size:12px" }, ago(s.created_at)));
    modal(`Project #${pid} · ${p.title}`, h("div", { class: "col" },
      h("div", { class: "muted" }, p.question || ""), h("div", { class: "row" }, reportBtn),
      h("h4", {}, `Findings (${(p.sources || []).length})`),
      (p.sources || []).length ? h("div", { class: "col" }, ...p.sources.map(srcRow)) : empty("No findings yet."),
      h("div", { class: "row wrap", style: "align-items:center" }, sum, stitle, url,
        h("label", { class: "row", style: "gap:4px;align-items:center" }, ver, "verified"), addBtn)));
  }

  await render();
}
