// AI Development Centre – surface JARVIS's existing development capability, plus whole-project analysis.
// Read-only overview (developer tools, orchestration, repo manager, local models, build history) and a project
// analyzer. Acting on code happens through Developer Studio / the Developer tools. See core/aidev.py.
import { get, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);

async function tool(name, args = {}) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (!r.ok || r.result?.error) toast({ title: "Not done", body: r.error || r.result?.error || "", level: "error" });
  return r;
}

export async function aidev(root) {
  const box = h("div", { class: "col" });
  set(root, box);

  let o;
  try { o = await get("/api/aidev/overview"); }
  catch (e) { set(box, card("AI Development", h("div", { class: "muted" }, `Unavailable: ${e.message}`))); return; }

  // ---- project analyzer
  const path = h("input", { class: "input", style: "flex:1", placeholder: "~/path/to/project" });
  const analyzeBtn = btn("Analyse", async () => {
    if (!path.value.trim()) return;
    analyzeBtn.disabled = true; analyzeBtn.textContent = "Analysing…";
    const r = await tool("aidev_analyze_project", { path: path.value.trim() });
    analyzeBtn.disabled = false; analyzeBtn.textContent = "Analyse";
    if (r.ok && r.result && !r.result.error) showProject(r.result);
  }, "primary");
  const analyzeCard = card("Analyse a project", h("div", { class: "col" },
    h("div", { class: "row" }, path, analyzeBtn),
    h("div", { class: "muted", style: "font-size:12px" }, "Read-only: languages, size, lines, tests and git state. Edit/run/commit via Developer Studio.")));

  // ---- local models
  const lm = o.local_models || {};
  const lmCard = card("Local models", h("div", { class: "row wrap" },
    pill(`Ollama: ${lm.status || "unknown"}`, lm.operational ? "ok" : lm.installed ? "warn" : ""),
    btn("Open Modules", () => { location.hash = "#/modules"; }, "sm")));

  // ---- capability summary
  const devTools = o.developer_tools || [];
  const orch = o.orchestration_tools || [];
  const capCard = card("Development capability", h("div", { class: "col" },
    h("div", {}, h("b", {}, `Developer tools (${o.developer_tool_count || devTools.length})`),
      h("div", { class: "muted", style: "font-size:12px" }, devTools.join(", "))),
    h("div", {}, h("b", {}, "Multi-agent orchestration"),
      h("div", { class: "muted", style: "font-size:12px" }, orch.join(", ") || "delegate / coordinate")),
    h("div", {}, h("b", {}, "Repository analysis"), h("div", { class: "muted", style: "font-size:12px" }, o.repo_manager || "")),
    h("div", {}, h("b", {}, "Studio"), h("div", { class: "muted", style: "font-size:12px" }, o.studio || "")),
    h("div", { class: "row wrap" },
      btn("Open Developer Studio", () => { location.hash = "#/devstudio"; }, "sm"),
      btn("Open GitHub Manager", () => { location.hash = "#/github"; }, "sm"),
      btn("Open Evolution", () => { location.hash = "#/evolution"; }, "sm"))));

  // ---- recent build missions
  const missions = o.recent_build_missions || [];
  const mRows = missions.length
    ? missions.map((m) => h("div", { class: "row", style: "justify-content:space-between" },
        h("div", {}, h("b", {}, m.title || m.goal || `mission #${m.id}`),
          m.status ? pill(m.status, m.status === "done" ? "ok" : m.status === "error" ? "err" : "") : null),
        m.created_at ? h("span", { class: "muted", style: "font-size:12px" }, ago(m.created_at)) : null))
    : [empty("No build missions recorded yet.")];
  const mCard = card("Recent build missions", h("div", { class: "col" }, ...mRows));

  set(box, analyzeCard, capCard, lmCard, mCard);

  function showProject(p) {
    const line = (l, v) => h("div", { class: "row", style: "justify-content:space-between" },
      h("span", { class: "muted" }, l), h("span", {}, String(v)));
    const langs = (p.languages || []).map((x) => `${x.ext} ${x.files}`).join("  ");
    const g = p.git || {};
    modal(`Project · ${p.name}`, h("div", { class: "col" },
      line("Path", p.path), line("Files", p.total_files), line("Lines of code", p.lines_of_code),
      line("Size", `${p.size_mb} MB`), line("Has tests", p.has_tests ? "yes" : "no"),
      line("Manifests", (p.manifests || []).join(", ") || "—"),
      line("Git", g.is_repo ? `${g.branch} @ ${g.rev} · ${g.dirty_files} dirty` : "not a repo"),
      h("div", {}, h("b", {}, "Languages"), h("div", { class: "muted", style: "font-size:12px" }, langs)),
      h("div", { class: "row wrap" },
        btn("Analyse code (AI)", async () => { const r = await tool("analyse_code", { path: p.path }); if (r.ok) modal("Code analysis", h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, JSON.stringify(r.result, null, 2))); }, "sm"),
        btn("Run tests", async () => { const r = await tool("run_tests", { path: p.path }); if (r.ok) modal("Tests", h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, JSON.stringify(r.result, null, 2))); }, "sm")),
      h("div", { class: "muted", style: "font-size:12px" }, p.note || "")));
  }
}
