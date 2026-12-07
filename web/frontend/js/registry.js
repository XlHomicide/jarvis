// Tool Registry (JARVIS Tool Intelligence) – a single read-only catalogue over every capability JARVIS can draw on:
// AI tools (the orchestrator registry), integrated modules (the module manager) and installed tool binaries (OSINT and
// cybersecurity). Shows category, installation status, version, dependencies, configuration, capabilities and
// permissions. Read-only; actions live in the Modules / Cyber / OSINT screens. See core/tool_registry.py.
import { get } from "./api.js";
import { ago, card, empty, h, pill } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const riskPill = (r) => pill(r, r === "safe" ? "ok" : r === "moderate" ? "warn" : r === "dangerous" ? "err" : "");
const okPill = (ok, yes, no) => pill(ok ? yes : no, ok ? "ok" : "");

export async function registry(root) {
  const box = h("div", { class: "col" });
  set(root, box);
  const filter = h("input", { class: "input", style: "flex:1", placeholder: "filter by name, category or capability…" });

  let data = null;
  async function load() {
    try { data = await get("/api/registry/overview"); }
    catch (e) { set(box, card("Tool Registry", h("div", { class: "muted" }, `Unavailable: ${e.message}`))); return; }
    draw();
  }

  function match(txt) {
    const q = filter.value.trim().toLowerCase();
    return !q || txt.toLowerCase().includes(q);
  }

  function draw() {
    const s = data.summary;
    const stat = (label, val, sub) => h("div", { class: "stat" }, h("div", { class: "stat-num" }, String(val)),
      h("div", { class: "stat-label" }, label), sub ? h("div", { class: "muted", style: "font-size:11px" }, sub) : null);
    const summary = card("Overview", h("div", { class: "row wrap", style: "gap:18px" },
      stat("AI tools", s.ai_tools, `${s.ai_tools_available} available`),
      stat("Agents", s.agents, ""),
      stat("Modules", s.modules, `${s.modules_installed} installed · ${s.modules_operational} running`),
      stat("Tool binaries", s.binaries, `${s.binaries_installed} installed`)));

    // ---- integrated modules
    const modRows = data.modules.filter((m) => match(`${m.name} ${m.category} ${(m.capabilities || []).join(" ")}`))
      .map((m) => h("div", { class: "col", style: "border-bottom:1px solid var(--line);padding:8px 0" },
        h("div", { class: "row", style: "justify-content:space-between;align-items:center" },
          h("div", {}, h("b", {}, m.name), m.installed_version ? h("code", { style: "margin-left:6px" }, m.installed_version) : null,
            h("span", { class: "muted", style: "font-size:12px" }, ` · ${m.category}`)),
          h("div", { class: "row" }, pill(m.installation_status || "?",
            m.operational ? "ok" : m.installed ? "warn" : ""), okPill(m.enabled, "enabled", "disabled"))),
        m.description ? h("div", { class: "muted", style: "font-size:13px" }, m.description) : null,
        m.repository ? h("a", { href: m.repository, target: "_blank", rel: "noopener", style: "font-size:12px" }, m.repository) : null,
        m.dependencies ? h("div", { class: "muted", style: "font-size:12px" }, `Dependencies: ${m.dependencies}`) : null,
        (m.capabilities || []).length ? h("div", { style: "font-size:12px" }, `Capabilities: ${m.capabilities.join(", ")}`) : null,
        (m.configuration || []).length ? h("div", { class: "muted", style: "font-size:12px" },
          `Configuration: ${m.configuration.map((f) => f.label || f.key).join(", ")}`) : null,
        m.last_checked ? h("div", { class: "muted", style: "font-size:11px" }, `Last checked ${ago(m.last_checked)}`) : null));
    const modCard = card(`Integrated modules (${data.modules.length})`,
      modRows.length ? h("div", { class: "col" }, ...modRows) : empty("No modules match."));

    // ---- AI tools grouped by category (agent)
    const byCat = {};
    for (const t of data.ai_tools) (byCat[t.category] ||= []).push(t);
    const catBlocks = Object.entries(byCat).sort().map(([cat, tools]) => {
      const rows = tools.filter((t) => match(`${t.name} ${t.category} ${t.description}`)).map((t) =>
        h("div", { class: "row", style: "justify-content:space-between;align-items:flex-start;gap:8px" },
          h("div", { style: "min-width:0" }, h("code", {}, t.name),
            h("div", { class: "muted", style: "font-size:12px" }, t.description)),
          h("div", { class: "row", style: "flex:0 0 auto" }, riskPill(t.permissions.risk),
            t.permissions.desktop_only_approval === true ? pill("desktop-only", "") : null,
            okPill(t.available, "ready", "hidden"))));
      return rows.length ? h("div", { class: "col", style: "margin-bottom:8px" },
        h("div", { class: "muted", style: "font-weight:600" }, `${cat} (${rows.length})`), ...rows) : null;
    }).filter(Boolean);
    const toolCard = card(`AI tools (${data.ai_tools.length})`,
      catBlocks.length ? h("div", { class: "col" }, ...catBlocks) : empty("No tools match."));

    // ---- installed tool binaries
    const binRows = data.binaries.filter((b) => match(`${b.name} ${b.category} ${b.source} ${b.binary}`))
      .map((b) => h("div", { class: "row", style: "justify-content:space-between;align-items:center" },
        h("div", {}, h("b", {}, b.name), h("span", { class: "muted", style: "font-size:12px" }, ` · ${b.category} · ${b.source}`),
          b.repository ? h("a", { href: b.repository, target: "_blank", rel: "noopener", style: "font-size:12px;margin-left:6px" }, "repo") : null),
        okPill(b.installed, "installed", b.installation_status)));
    const binCard = card(`Installed tool binaries (${data.binaries.length})`,
      binRows.length ? h("div", { class: "col" }, ...binRows) : empty("No tools match."));

    set(box, card("Tool Registry", h("div", { class: "col" }, h("div", { class: "row" }, filter),
      h("div", { class: "muted", style: "font-size:12px" },
        "Every capability JARVIS can draw on. Read-only — install/configure modules in Modules; run tools from their centres."))),
      summary, modCard, toolCard, binCard);
  }

  filter.addEventListener("input", () => { if (data) draw(); });
  await load();
}
