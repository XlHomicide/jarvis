// AI Agent Network – six specialist agents working through one persistent shared task system (core/agent_network.py). Everything shown is read from
// the database and the live worker table: an agent is "working" only while a worker thread really is inside its model/tool loop.
import { bus, get, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn sm ${cls}`, onclick }, label);
const ST = { queued: "warn", running: "info", done: "ok", failed: "err", cancelled: "", interrupted: "err" };

export async function agentnet(root) {
  let st = null, tasks = [], projects = [], busy = false, open = new Set();
  const cards = h("div", { class: "an-agents" }), taskBox = h("div", { class: "col" }), msgBox = h("div", { class: "list" }), controls = h("div");

  async function load() {
    if (busy) return; busy = true;
    try { [st, tasks] = await Promise.all([get("/api/agentnet"), get("/api/agentnet/tasks?limit=60")]); draw(); } catch (e) { set(taskBox, h("div", { class: "banner err" }, `Agent network unavailable: ${e.message}`)); } finally { busy = false; }
  }
  function draw() {
    set(cards, st.agents.map((a) => h("div", { class: `an-agent st-${a.status}` },
      h("div", { class: "row", style: { gap: "8px" } }, h("span", { class: "an-ico" }, a.icon), h("b", {}, a.name), h("span", { style: { marginLeft: "auto" } }), pill(a.status, a.status === "working" ? "info" : a.status === "queued" ? "warn" : "")),
      h("small", { class: "muted" }, a.does),
      a.current ? h("div", { class: "an-cur" }, h("small", { class: "muted" }, "Current assignment"), h("div", {}, `#${a.current.id} ${a.current.title}`), h("small", { class: "muted" }, `running for ${Math.max(1, Math.round(Date.now() / 1000 - a.current.started_at))}s`)) : h("small", { class: "muted" }, a.last ? `Last: #${a.last.id} ${a.last.status} – ${a.last.title}` : "No tasks yet"),
      h("div", { class: "row wrap", style: { gap: "4px" } }, pill(`${a.tools} tools`, ""), ...Object.entries(a.counts).map(([k, v]) => pill(`${v} ${k}`, ST[k] || ""))))));
    set(taskBox, tasks.length ? tasks.filter((t) => t.kind !== "plan").map(taskRow) : empty("No tasks yet – delegate one above"));
    open.forEach((id) => fillLog(id));                 // a refresh must not wipe the log of a task you are reading
    set(msgBox, st.messages.length ? st.messages.map((m) => h("div", { class: "item" }, h("div", { class: "grow" }, h("div", { class: "title" }, `${m.from_role} → ${m.to_role}`), h("small", { class: "muted" }, m.content.slice(0, 220))), h("small", { class: "muted" }, ago(m.created_at)))) : empty("Agents have not exchanged messages yet"));
  }
  function taskRow(t) {
    const isOpen = open.has(t.id);
    return h("div", { class: `op-row s-${t.status}` },
      h("div", { class: "op-main" }, h("div", { class: "row wrap", style: { gap: "8px" } }, pill(t.status, ST[t.status]), pill(t.role, ""), pill(t.kind, ""), h("b", {}, `#${t.id} ${t.title}`)),
        t.depends_on.length ? h("small", { class: "muted" }, `waits for ${t.depends_on.map((d) => "#" + d).join(", ")}`) : null,
        t.error ? h("small", { style: { color: "var(--err)" } }, t.error) : null,
        isOpen ? h("div", { class: "col" }, t.result ? h("pre", { class: "out op-log" }, t.result) : null, t.actions?.length ? h("small", { class: "muted" }, "Tool calls: " + t.actions.map((a) => `${a.tool}${a.ok ? "" : a.pending_approval ? " (needs approval)" : " (failed)"}`).join(", ")) : null, h("pre", { class: "out op-log", id: `log-${t.id}` }, "loading log…")) : (t.result ? h("small", { class: "muted" }, t.result.slice(0, 160)) : null),
        h("small", { class: "muted" }, `${t.model || ""} ${t.finished_at ? "finished " + ago(t.finished_at) : t.started_at ? "started " + ago(t.started_at) : "created " + ago(t.created_at)}`)),
      h("div", { class: "row", style: { gap: "6px" } }, btn(isOpen ? "Hide" : "Details", async () => { isOpen ? open.delete(t.id) : open.add(t.id); draw(); if (!isOpen) fillLog(t.id); }),
        ["queued", "running"].includes(t.status) ? btn("Stop", () => act(`/api/agentnet/tasks/${t.id}/cancel`), "danger") : null,
        ["failed", "cancelled", "interrupted"].includes(t.status) ? btn("Retry", () => act(`/api/agentnet/tasks/${t.id}/retry`)) : null));
  }
  async function fillLog(id) { const d = await get(`/api/agentnet/tasks/${id}`).catch(() => null); const el = document.getElementById(`log-${id}`); if (el && d) el.textContent = d.logs.map((l) => `${new Date(l.ts * 1000).toLocaleTimeString()} [${l.level}] ${l.message}`).join("\n") || "(no log lines)"; }
  async function act(path) { try { await post(path); } catch (e) { toast({ title: "Not done", body: e.message, level: "error" }, 8000); } load(); }

  // delegate / plan
  const role = h("select", { class: "input" }, ["main", "coding", "research", "cyber", "sysadmin", "automation"].map((r) => h("option", { value: r }, r)));
  const instr = h("textarea", { class: "input", rows: 3, placeholder: "What should this agent do? e.g. “Summarise what changed in the repository this week”" });
  const deps = h("input", { class: "input", placeholder: "waits for task ids (optional), e.g. 4,5", style: { maxWidth: "240px" } });
  const proj = h("select", { class: "input", style: { maxWidth: "220px" } }, h("option", { value: "" }, "no project"));
  const goal = h("input", { class: "input", placeholder: "A bigger goal – JARVIS plans it across the agents and combines the results" });
  async function delegate() {
    if (!instr.value.trim()) return toast({ title: "Write the task first", level: "warning" });
    try { const r = await post("/api/agentnet/tasks", { instruction: instr.value, role: role.value, depends_on: deps.value.split(",").map((x) => +x.trim()).filter(Boolean), project_id: proj.value ? +proj.value : null });
      toast({ title: r.duplicate ? "Already queued or running" : `Task #${r.id} queued for ${r.role}` }); if (!r.duplicate) instr.value = ""; } catch (e) { toast({ title: "Could not create the task", body: e.message, level: "error" }, 8000); }
    load();
  }
  async function plan() {
    if (goal.value.trim().length < 3) return toast({ title: "Describe the goal", level: "warning" });
    try { const r = await post("/api/agentnet/plan", { goal: goal.value, project_id: proj.value ? +proj.value : null }); toast({ title: `Planned ${r.tasks.length} tasks`, body: `Combine task #${r.combine} will merge their results.` }); goal.value = ""; } catch (e) { toast({ title: "Planning failed", body: e.message, level: "error" }, 10000); }
    load();
  }
  set(controls, h("div", { class: "col" }, h("div", { class: "row wrap", style: { gap: "8px" } }, h("label", { class: "field" }, "Agent", role), h("label", { class: "field" }, "Depends on", deps), h("label", { class: "field" }, "Project", proj)), instr,
    h("div", { class: "row wrap", style: { gap: "8px" } }, btn("Delegate task", delegate, "primary"), h("span", { class: "muted" }, "or"), goal, btn("Plan across agents", plan))));
  get("/api/intel/projects").then((ps) => { projects = ps; ps.forEach((p) => proj.append(h("option", { value: p.id }, p.name))); }).catch(() => {});

  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "AI Agent Network"), h("div", { class: "sub" }, "Six specialists on one shared task system. They use your configured AI provider and the same tool permissions and approvals as everything else.")), h("div", { class: "actions" }, btn("Refresh", load))),
    cards, card("Delegate work", controls), h("div", { class: "grid g2" }, card("Shared task list", taskBox), card("Agent messages", msgBox)));
  await load();
  const poll = poller(load, 3000); poll.start();
  let t = null; const kick = () => { clearTimeout(t); t = setTimeout(load, 300); }; const evs = ["agent.task", "agent.message"]; const offs = evs.map((e) => bus.on(e, kick));
  return lifecycle(() => { poll.stop(); offs.forEach((f) => f()); }, { onShow: () => poll.start(), onHide: () => poll.stop() });
}
