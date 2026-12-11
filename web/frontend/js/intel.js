// Intelligence & Memory – project-aware persistent memory (core/intelligence_memory.py): projects with their own context, decisions, to-do items and memories;
// recall of previous instructions; search across everything; unfinished work; and a preview of the context JARVIS retrieves BEFORE it starts new work.
import { del, get, patch, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";
import { lifecycle } from "./lifecycle.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn sm ${cls}`, onclick }, label);
const field = (label, el) => h("label", { class: "field" }, label, el);
const run = async (fn, ok) => { try { const r = await fn(); if (ok) toast({ title: ok }); return r ?? true; } catch (e) { toast({ title: "Not done", body: e.message, level: "error" }, 8000); return null; } };

export async function intel(root) {
  let tab = sessionStorage.getItem("jarvis_intel_tab") || "projects", sel = null;
  const tabs = h("div", { class: "tabs" }), body = h("div");
  const TABS = [["projects", "Projects"], ["unfinished", "Unfinished work"], ["search", "Search"], ["instructions", "Previous instructions"], ["context", "Context preview"]];
  const drawTabs = () => set(tabs, TABS.map(([k, l]) => h("button", { class: `tab ${tab === k ? "active" : ""}`, onclick: () => { tab = k; sessionStorage.setItem("jarvis_intel_tab", k); drawTabs(); mount(); } }, l)),
    h("a", { class: "btn sm", style: { marginLeft: "auto" }, href: "#/memory" }, "All memories →"));
  const mount = () => ({ projects, unfinished, search, instructions, context })[tab]();

  // ---------------------------------------------------------------- projects
  async function projects() {
    const list = await get("/api/intel/projects");
    const nm = h("input", { class: "input", placeholder: "New project name" });
    const left = card("Projects", h("div", { class: "col" }, list.length ? list.map((p) => h("button", { class: `tc-card ${sel === p.id ? "on" : ""}`, onclick: () => { sel = p.id; projects(); } },
      h("b", {}, p.name), h("small", { class: "muted" }, `${p.status} · ${p.open_items} open · ${p.decisions} decisions · ${p.memories} memories`))) : empty("No projects yet"),
      h("div", { class: "row", style: { gap: "6px" } }, nm, btn("Create", async () => { const r = await run(() => post("/api/intel/projects", { name: nm.value }), "Project created"); if (r?.id) { sel = r.id; projects(); } }, "primary"))));
    const right = h("div");
    set(body, h("div", { class: "grid g2" }, left, right));
    if (sel && list.some((p) => p.id === sel)) detail(right, await get(`/api/intel/projects/${sel}`)); else set(right, card("Project", empty("Select or create a project")));
  }
  function detail(box, p) {
    const desc = h("textarea", { class: "input", rows: 2 }, p.description || ""), ctx = h("textarea", { class: "input", rows: 4, placeholder: "Project context JARVIS should always know: stack, conventions, goals…" }, p.context || "");
    const status = h("select", { class: "input", style: { maxWidth: "150px" } }, ["active", "paused", "done", "archived"].map((s) => h("option", { value: s, selected: s === p.status }, s)));
    const dec = h("input", { class: "input", placeholder: "A decision you made, e.g. “Use SQLite for storage”" }), why = h("input", { class: "input", placeholder: "Why (optional)" });
    const item = h("input", { class: "input", placeholder: "New to-do for this project" }), mem = h("input", { class: "input", placeholder: "Remember something about this project" });
    const again = async () => detail(box, await get(`/api/intel/projects/${p.id}`));
    set(box, h("div", { class: "col" },
      card(p.name, h("div", { class: "col" }, field("Description", desc), field("Context (retrieved before work on this project)", ctx), h("div", { class: "row wrap", style: { gap: "8px" } }, field("Status", status),
        btn("Save", async () => { await run(() => patch(`/api/intel/projects/${p.id}`, { description: desc.value, context: ctx.value, status: status.value }), "Saved"); sel = p.id; projects(); }, "primary"),
        btn("Delete project", async () => { if (await modal("Delete project?", h("div", {}, `“${p.name}” and its decisions and to-dos are removed. Its memories stay, unlinked.`), [{ label: "Delete", class: "danger" }])) { await run(() => del(`/api/intel/projects/${p.id}`), "Deleted"); sel = null; projects(); } }, "danger")))),
      card("Decisions", h("div", { class: "col" }, p.decisions.length ? p.decisions.map((d) => h("div", { class: "item" }, h("div", { class: "grow" }, h("div", { class: "title" }, d.decision), d.rationale ? h("small", { class: "muted" }, `because ${d.rationale}`) : null, h("small", { class: "muted" }, ` · ${ago(d.created_at)}`)), btn("✕", async () => { await run(() => del(`/api/intel/decisions/${d.id}`)); again(); }))) : empty("No decisions recorded"),
        h("div", { class: "row wrap", style: { gap: "6px" } }, dec, why, btn("Record", async () => { await run(() => post("/api/intel/decisions", { project_id: p.id, decision: dec.value, rationale: why.value })); again(); }, "primary")))),
      card("To-do items", h("div", { class: "col" }, p.items.length ? p.items.map((i) => h("div", { class: "item" }, h("input", { type: "checkbox", checked: i.status === "done", onchange: async (e) => { await run(() => patch(`/api/intel/items/${i.id}`, { status: e.target.checked ? "done" : "open" })); again(); } }), h("div", { class: "grow", style: { textDecoration: i.status === "done" ? "line-through" : "", opacity: i.status === "done" ? .6 : 1 } }, i.title), btn("✕", async () => { await run(() => del(`/api/intel/items/${i.id}`)); again(); }))) : empty("Nothing to do"),
        h("div", { class: "row", style: { gap: "6px" } }, item, btn("Add", async () => { await run(() => post(`/api/intel/projects/${p.id}/items`, { title: item.value })); again(); }, "primary")))),
      card("Project memories", h("div", { class: "col" }, p.memories.length ? p.memories.map((m) => h("div", { class: "item" }, h("div", { class: "grow" }, m.content), pill(m.kind, ""))) : empty("No memories linked"),
        h("div", { class: "row", style: { gap: "6px" } }, mem, btn("Remember", async () => { await run(() => post("/api/intel/remember", { content: mem.value, kind: "note", project_id: p.id })); again(); }, "primary")))),
      p.tasks.length ? card("Agent tasks for this project", h("div", { class: "list" }, p.tasks.map((t) => h("div", { class: "item" }, h("div", { class: "grow" }, `#${t.id} ${t.title}`), pill(t.role, ""), pill(t.status, t.status === "done" ? "ok" : t.status === "failed" ? "err" : "warn"))))) : null));
  }

  // ---------------------------------------------------------------- unfinished / search / instructions / context
  async function unfinished() {
    const u = await get("/api/intel/unfinished");
    const sec = (title, rows, f) => card(`${title} (${rows.length})`, rows.length ? h("div", { class: "list" }, rows.map((r) => h("div", { class: "item" }, f(r)))) : empty("Nothing outstanding"));
    set(body, h("div", { class: "grid g2" },
      sec("Project to-dos", u.project_items, (i) => [h("div", { class: "grow" }, i.title, h("small", { class: "muted" }, ` · ${i.project}`))]),
      sec("Agent tasks to resolve", u.agent_tasks, (t) => [h("div", { class: "grow" }, `#${t.id} ${t.title}`, t.error ? h("small", { style: { color: "var(--err)" } }, ` ${t.error}`) : null), pill(t.role, ""), pill(t.status, t.status === "running" ? "info" : "warn"), h("a", { class: "btn sm", href: "#/operations" }, "Open")]),
      sec("Your to-dos", u.todos, (t) => [h("div", { class: "grow" }, t.title), h("a", { class: "btn sm", href: "#/tasks" }, "Open")]),
      sec("Waiting for your approval", u.approvals, (a) => [h("div", { class: "grow" }, `#${a.id} ${a.action}`, h("small", { class: "muted" }, ` · ${a.agent || ""}`)), h("a", { class: "btn sm primary", href: "#/approvals" }, "Review")]),
      sec("Workflow runs in progress", u.workflow_runs, (r) => [h("div", { class: "grow" }, `${r.name}`), pill(r.status, "warn")])));
  }
  async function search() {
    const q = h("input", { class: "input", placeholder: "Search memories, projects, decisions, tasks and previous instructions…" }), out = h("div", { class: "col" });
    const go = async () => { if (q.value.trim().length < 2) return; const r = await run(() => get(`/api/intel/search?q=${encodeURIComponent(q.value)}`)); if (!r) return;
      const sec = (t, rows, f) => rows.length ? card(`${t} (${rows.length})`, h("div", { class: "list" }, rows.map((x) => h("div", { class: "item" }, f(x))))) : null;
      set(out, sec("Memories", r.memories, (m) => [h("div", { class: "grow" }, m.content), pill(m.kind, "")]), sec("Projects", r.projects, (p) => [h("div", { class: "grow" }, p.name), pill(p.status, "")]),
        sec("Decisions", r.decisions, (d) => [h("div", { class: "grow" }, d.decision, h("small", { class: "muted" }, ` · ${d.project || "no project"}`))]), sec("Agent tasks", r.tasks, (t) => [h("div", { class: "grow" }, `#${t.id} ${t.title}`), pill(t.status, "")]),
        sec("Previous instructions", r.instructions, (i) => [h("div", { class: "grow" }, i.content.slice(0, 220)), h("small", { class: "muted" }, ago(i.created_at))]));
      if (!out.children.length) set(out, empty("Nothing matches")); };
    q.addEventListener("keydown", (e) => e.key === "Enter" && go());
    set(body, card("Search everything JARVIS remembers", h("div", { class: "col" }, h("div", { class: "row", style: { gap: "6px" } }, q, btn("Search", go, "primary")), out)));
  }
  async function instructions() {
    const q = h("input", { class: "input", placeholder: "Filter what you told JARVIS before…" }), out = h("div", { class: "list" });
    const go = async () => { const rows = await get(`/api/intel/instructions?q=${encodeURIComponent(q.value)}&limit=60`).catch(() => []); set(out, rows.length ? rows.map((r) => h("div", { class: "item" }, h("div", { class: "grow" }, r.content.slice(0, 300), h("small", { class: "muted" }, ` · ${r.conversation || "chat"} · ${ago(r.created_at)}`)), btn("Remember", () => run(() => post("/api/intel/remember", { content: r.content.slice(0, 400), kind: "instruction" }), "Saved as an instruction memory")))) : empty("No matching instructions")); };
    q.addEventListener("input", () => { clearTimeout(go.t); go.t = setTimeout(go, 300); });
    set(body, card("Previous instructions (from your conversations)", h("div", { class: "col" }, q, out))); await go();
  }
  async function context() {
    const q = h("input", { class: "input", placeholder: "Describe new work, e.g. “continue the Apollo telemetry parser”" }), out = h("pre", { class: "out op-log" }, "Type a task to see what JARVIS would retrieve before starting it.");
    const go = async () => { const r = await run(() => get(`/api/intel/context?q=${encodeURIComponent(q.value)}`)); if (r) out.textContent = r.context || "Nothing relevant is stored yet for that."; };
    q.addEventListener("keydown", (e) => e.key === "Enter" && go());
    set(body, card("Context retrieved before work starts", h("div", { class: "col" }, h("div", { class: "muted" }, "This exact text is given to every agent-network task before it runs."), h("div", { class: "row", style: { gap: "6px" } }, q, btn("Preview", go, "primary")), out)));
  }

  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Intelligence & Memory"), h("div", { class: "sub" }, "Projects, decisions, previous instructions and unfinished work – stored permanently and retrieved before new work starts."))), tabs, body);
  drawTabs(); await mount();
  return lifecycle(() => {}, { onShow: () => mount() });
}
