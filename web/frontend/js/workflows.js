// Workflow Studio – the visual part of the Automation Studio. A canvas of connected steps (action / condition / delay / notify), a trigger, and live
// run tracking. Workflows are saved permanently on the backend (core/workflows.py) and run there; this page only edits, starts, observes and controls them.
import { del, get, post, put } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn sm ${cls}`, onclick }, label);
const field = (label, el) => h("label", { class: "field" }, label, el);
const NS = "http://www.w3.org/2000/svg", W = 176, HT = 62;
const COLORS = { "": "#27d7ff", true: "#2fe39b", false: "#ff4d6a", error: "#ffb02e" };
const ICON = { action: "▶", condition: "◆", delay: "⏱", notify: "✉" };
const RISK = { safe: "ok", moderate: "warn", dangerous: "err", forbidden: "err", depends: "" };
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const EXAMPLE = { name: "Internet check", description: "Checks the connection and tells you the result.", trigger: { type: "manual" }, graph: {
  nodes: [{ id: "a", type: "action", x: 30, y: 40, label: "Check internet", params: { tool: "internet_check", args: {}, on_error: "continue", retries: 0 } },
    { id: "c", type: "condition", x: 270, y: 40, label: "Online?", params: { left: "{steps.a.ok}", op: "truthy", right: "" } },
    { id: "y", type: "notify", x: 520, y: 0, label: "Say OK", params: { message: "Internet is reachable." } }, { id: "n", type: "notify", x: 520, y: 110, label: "Say down", params: { message: "Internet check failed: {steps.a.error}" } }],
  edges: [{ from: "a", to: "c", label: "" }, { from: "c", to: "y", label: "true" }, { from: "c", to: "n", label: "false" }] } };

export async function workflowStudio(root) {
  let list = [], cur = null, selected = null, connectFrom = null, tools = [], runId = null, runData = null, risks = [], dirty = false, drag = null;
  const listBox = h("div", { class: "list" }), canvas = h("div", { class: "wf-canvas" }), svg = document.createElementNS(NS, "svg"), side = h("div", { class: "col" }), trigBox = h("div", { class: "col" }), runBox = h("div", { class: "col" }), histBox = h("div", { class: "list" });
  svg.setAttribute("class", "wf-edges"); canvas.append(svg);
  const connLabel = h("select", { class: "input", style: { maxWidth: "150px" }, title: "Label for the next connection" }, ["auto", "next", "true", "false", "error"].map((x) => h("option", { value: x }, x)));
  const name = h("input", { class: "input", placeholder: "Workflow name" }), desc = h("input", { class: "input", placeholder: "What it does" });

  async function loadList() { list = await get("/api/workflows").catch(() => []); drawList(); }
  function drawList() {
    set(listBox, list.length ? list.map((w) => h("div", { class: `item wf-li ${cur?.id === w.id ? "on" : ""}`, onclick: () => open(w) }, h("div", { class: "grow" }, h("div", { class: "title" }, w.name), h("small", { class: "muted" }, `${w.describe}${w.last_status ? ` · last: ${w.last_status}` : ""}`)),
      w.running_run ? pill("running", "info") : null, pill(w.enabled ? "on" : "off", w.enabled ? "ok" : ""))) : empty("No workflows yet"));
  }
  function open(w) { if (dirty && w !== cur) toast({ title: "Unsaved changes discarded", level: "warning" }); cur = JSON.parse(JSON.stringify({ id: w.id, name: w.name, description: w.description || "", trigger: w.trigger, graph: w.graph, enabled: w.enabled })); selected = null; connectFrom = null; runId = null; runData = null; risks = []; dirty = false; name.value = cur.name; desc.value = cur.description; drawAll(); drawList(); loadRuns(); }
  function blank(ex) { cur = ex ? JSON.parse(JSON.stringify({ ...EXAMPLE, id: null })) : { id: null, name: "New workflow", description: "", trigger: { type: "manual" }, graph: { nodes: [], edges: [] }, enabled: true }; selected = null; connectFrom = null; runId = null; runData = null; risks = []; dirty = true; name.value = cur.name; desc.value = cur.description; drawAll(); drawList(); set(histBox, empty("Save the workflow to run it")); }

  // ---------------------------------------------------------------- canvas
  const nid = () => { let i = 1; const ids = new Set(cur.graph.nodes.map((n) => n.id)); while (ids.has(`n${i}`)) i++; return `n${i}`; };
  function addNode(type) {
    if (!cur) blank(false);
    const n = { id: nid(), type, x: 30 + (cur.graph.nodes.length % 4) * 210, y: 30 + Math.floor(cur.graph.nodes.length / 4) * 100, label: "", params: type === "action" ? { tool: tools[0]?.name || "", args: {}, on_error: "stop", retries: 0 } : type === "condition" ? { left: "{steps.n1.ok}", op: "truthy", right: "" } : type === "delay" ? { seconds: 5 } : { message: "Hello from a workflow" } };
    cur.graph.nodes.push(n); selected = n.id; dirty = true; drawAll();
  }
  const incoming = (id) => cur.graph.edges.some((e) => e.to === id);
  function connect(from, to) {
    if (from === to) return;
    const src = cur.graph.nodes.find((n) => n.id === from); let label = connLabel.value;
    if (label === "auto") label = src.type === "condition" ? (cur.graph.edges.some((e) => e.from === from && e.label === "true") ? "false" : "true") : "";
    if (label === "next") label = "";
    if (cur.graph.edges.some((e) => e.from === from && e.label === label)) return toast({ title: `${from} already has a “${label || "next"}” connection`, body: "Delete it first (click the line).", level: "warning" });
    cur.graph.edges.push({ from, to, label }); dirty = true; connectFrom = null; drawAll();
  }
  function drawAll() { drawCanvas(); drawSide(); drawTrigger(); drawRun(); }
  function nodeEl(n) {
    const st = runData?.trace?.find((t) => t.node === n.id), live = runData && !runData.finished_at && runData.current_node === n.id;
    const cls = ["wf-node", `t-${n.type}`, selected === n.id ? "sel" : "", connectFrom === n.id ? "from" : "", st ? (st.ok ? "ran-ok" : "ran-bad") : "", live ? "live" : "", !incoming(n.id) ? "start" : ""].join(" ");
    const el = h("div", { class: cls, style: { left: `${n.x}px`, top: `${n.y}px`, width: `${W}px`, height: `${HT}px` }, "data-node": n.id },
      h("div", { class: "wf-port in", title: "connect here", onclick: (e) => { e.stopPropagation(); if (connectFrom) connect(connectFrom, n.id); } }),
      h("div", { class: "wf-body" }, h("b", {}, `${ICON[n.type]} ${n.label || (n.type === "action" ? n.params.tool : n.type)}`), h("small", { class: "muted" }, n.type === "condition" ? `${n.params.left} ${n.params.op} ${n.params.right}`.slice(0, 40) : n.type === "delay" ? `${n.params.seconds}s` : n.type === "notify" ? n.params.message.slice(0, 40) : (st?.detail || n.id).slice(0, 40))),
      h("div", { class: "wf-port out", title: "start a connection", onclick: (e) => { e.stopPropagation(); connectFrom = connectFrom === n.id ? null : n.id; drawCanvas(); } }));
    el.addEventListener("pointerdown", (e) => { if (e.target.classList.contains("wf-port")) return; drag = { id: n.id, dx: e.clientX - n.x, dy: e.clientY - n.y, moved: false }; el.setPointerCapture(e.pointerId); });
    el.addEventListener("pointermove", (e) => { if (!drag || drag.id !== n.id) return; n.x = Math.max(0, Math.round(e.clientX - drag.dx)); n.y = Math.max(0, Math.round(e.clientY - drag.dy)); drag.moved = true; el.style.left = `${n.x}px`; el.style.top = `${n.y}px`; drawEdges(); });
    el.addEventListener("pointerup", () => { if (drag && !drag.moved) { if (connectFrom && connectFrom !== n.id) connect(connectFrom, n.id); else { selected = n.id; drawCanvas(); drawSide(); } } else if (drag?.moved) dirty = true; drag = null; });
    return el;
  }
  function drawEdges() {
    svg.replaceChildren();
    for (const e of cur?.graph.edges || []) {
      const a = cur.graph.nodes.find((n) => n.id === e.from), b = cur.graph.nodes.find((n) => n.id === e.to); if (!a || !b) continue;
      const x1 = a.x + W, y1 = a.y + HT / 2, x2 = b.x, y2 = b.y + HT / 2, c = Math.max(40, Math.abs(x2 - x1) / 2), col = COLORS[e.label];
      const p = document.createElementNS(NS, "path"); p.setAttribute("d", `M${x1},${y1} C${x1 + c},${y1} ${x2 - c},${y2} ${x2},${y2}`); p.setAttribute("stroke", col); p.setAttribute("class", "wf-edge"); p.setAttribute("fill", "none");
      p.addEventListener("click", async () => { if (await modal("Delete connection?", h("div", {}, `${e.from} → ${e.to} (${e.label || "next"})`), [{ label: "Delete", class: "danger" }])) { cur.graph.edges = cur.graph.edges.filter((x) => x !== e); dirty = true; drawAll(); } });
      const t = document.createElementNS(NS, "text"); t.setAttribute("x", (x1 + x2) / 2); t.setAttribute("y", (y1 + y2) / 2 - 6); t.setAttribute("fill", col); t.setAttribute("class", "wf-elabel"); t.textContent = e.label || "";
      svg.append(p, t);
    }
  }
  function drawCanvas() {
    canvas.querySelectorAll(".wf-node").forEach((x) => x.remove());
    if (!cur) return;
    cur.graph.nodes.forEach((n) => canvas.append(nodeEl(n)));
    const mx = Math.max(900, ...cur.graph.nodes.map((n) => n.x + W + 60)), my = Math.max(340, ...cur.graph.nodes.map((n) => n.y + HT + 60));
    svg.setAttribute("width", mx); svg.setAttribute("height", my); canvas.style.minHeight = `${my}px`; drawEdges();
  }

  // ---------------------------------------------------------------- editor panel
  function drawSide() {
    const n = cur?.graph.nodes.find((x) => x.id === selected);
    if (!n) return set(side, h("div", { class: "muted" }, cur ? "Click a step to edit it. Use the ● at a step's right edge, then the ● or body of another step, to connect them." : "Pick a workflow or create one."));
    const lab = h("input", { class: "input", value: n.label || "", placeholder: "Step name" }); lab.oninput = () => { n.label = lab.value; dirty = true; };
    const bind = (el, key, num) => { el.oninput = () => { n.params[key] = num ? +el.value : el.value; dirty = true; }; return el; };
    let ed = [];
    if (n.type === "action") {
      const sel = h("select", { class: "input" }, tools.map((t) => h("option", { value: t.name, selected: t.name === n.params.tool }, `${t.agent} · ${t.name} [${t.risk}]`)));
      const info = h("small", { class: "muted" }, tools.find((t) => t.name === n.params.tool)?.description || "");
      sel.onchange = () => { n.params.tool = sel.value; const t = tools.find((x) => x.name === sel.value); info.textContent = t?.description || ""; if (t && !Object.keys(n.params.args || {}).length) { n.params.args = Object.fromEntries((t.parameters.required || []).map((k) => [k, ""])); args.value = JSON.stringify(n.params.args, null, 1); } dirty = true; drawCanvas(); };
      const args = h("textarea", { class: "input mono", rows: 5 }, JSON.stringify(n.params.args || {}, null, 1)); args.oninput = () => { try { n.params.args = JSON.parse(args.value || "{}"); args.style.borderColor = ""; dirty = true; } catch { args.style.borderColor = "var(--err)"; } };
      const oe = h("select", { class: "input" }, ["stop", "continue", "retry"].map((x) => h("option", { value: x, selected: n.params.on_error === x }, x))); oe.onchange = () => { n.params.on_error = oe.value; dirty = true; };
      const rt = bind(h("input", { class: "input", type: "number", min: 0, max: 3, value: n.params.retries || 0 }), "retries", true);
      ed = [field("Tool", sel), info, field("Arguments (JSON) – use {steps.<id>.result} and {ctx.file}", args), field("If this step fails", oe), field("Retries (when “retry”)", rt)];
    } else if (n.type === "condition") {
      const op = h("select", { class: "input" }, ["==", "!=", ">", "<", ">=", "<=", "contains", "truthy"].map((x) => h("option", { value: x, selected: n.params.op === x }, x))); op.onchange = () => { n.params.op = op.value; dirty = true; drawCanvas(); };
      ed = [field("Left value", bind(h("input", { class: "input", value: n.params.left }), "left")), field("Operator", op), field("Right value", bind(h("input", { class: "input", value: n.params.right }), "right")), h("small", { class: "muted" }, "Connect a “true” and a “false” line from this step.")];
    } else if (n.type === "delay") ed = [field("Seconds (max 300)", bind(h("input", { class: "input", type: "number", min: 1, max: 300, value: n.params.seconds }), "seconds", true))];
    else ed = [field("Notification text", bind(h("textarea", { class: "input", rows: 3 }, n.params.message), "message"))];
    const rk = risks.find((r) => r.node === n.id);
    set(side, h("div", { class: "col" }, h("div", { class: "row", style: { gap: "6px" } }, h("b", {}, `${ICON[n.type]} ${n.id} · ${n.type}`), rk ? pill(rk.risk, RISK[rk.risk]) : null), field("Name", lab), ...ed,
      rk && rk.risk !== "safe" ? h("small", { class: "muted" }, `${rk.reason} – dangerous steps pause the run until you approve them.`) : null,
      btn("Delete step", () => { cur.graph.nodes = cur.graph.nodes.filter((x) => x.id !== n.id); cur.graph.edges = cur.graph.edges.filter((e) => e.from !== n.id && e.to !== n.id); selected = null; dirty = true; drawAll(); }, "danger")));
  }
  function drawTrigger() {
    if (!cur) return set(trigBox);
    const t = cur.trigger, type = h("select", { class: "input" }, ["manual", "daily", "interval", "metric", "file"].map((x) => h("option", { value: x, selected: t.type === x }, x)));
    type.onchange = () => { cur.trigger = { manual: { type: "manual" }, daily: { type: "daily", at: "08:00", days: [0, 1, 2, 3, 4, 5, 6] }, interval: { type: "interval", minutes: 60 }, metric: { type: "metric", metric: "cpu", above: 90, cooldown_minutes: 30 }, file: { type: "file", folder: "~/Downloads", pattern: "*" } }[type.value]; dirty = true; drawTrigger(); };
    const inp = (k, label, ty = "text", extra = {}) => field(label, Object.assign(h("input", { class: "input", type: ty, value: t[k] ?? "", ...extra }), { oninput: (e) => { t[k] = ty === "number" ? +e.target.value : e.target.value; dirty = true; } }));
    const fields = { daily: () => [inp("at", "At (HH:MM)"), h("div", { class: "row wrap", style: { gap: "4px" } }, DAYS.map((d, i) => h("label", { class: "row", style: { gap: "3px" } }, h("input", { type: "checkbox", checked: t.days.includes(i), onchange: (e) => { t.days = e.target.checked ? [...new Set([...t.days, i])].sort() : t.days.filter((x) => x !== i); dirty = true; } }), d)))],
      interval: () => [inp("minutes", "Every … minutes (min 5)", "number", { min: 5 })], metric: () => [field("Metric", Object.assign(h("select", { class: "input" }, ["cpu", "mem", "disk"].map((x) => h("option", { value: x, selected: t.metric === x }, x))), { onchange: (e) => { t.metric = e.target.value; dirty = true; } })), inp("above", "Above %", "number", { min: 1, max: 100 })],
      file: () => [inp("folder", "Folder (inside your home)"), inp("pattern", "Pattern, e.g. *.pdf")], manual: () => [h("small", { class: "muted" }, "Runs only when you press Run.")] }[t.type]();
    set(trigBox, field("Trigger – when should it run?", type), ...fields);
  }

  // ---------------------------------------------------------------- save / run
  async function save() {
    if (!cur) return;
    cur.name = name.value; cur.description = desc.value;
    try {
      const body = { name: cur.name, description: cur.description, graph: cur.graph, trigger: cur.trigger };
      const r = cur.id ? await put(`/api/workflows/${cur.id}`, body) : await post("/api/workflows", body);
      cur.id = r.id; risks = r.risks || []; dirty = false; toast({ title: "Workflow saved", body: `${risks.filter((x) => x.risk !== "safe").length} step(s) will ask for approval or need care.` }); await loadList(); drawAll();
    } catch (e) { toast({ title: "Not saved", body: e.message, level: "error" }, 9000); }
  }
  async function runNow() {
    if (!cur?.id) return toast({ title: "Save the workflow first", level: "warning" });
    if (dirty) await save();
    try { const r = await post(`/api/workflows/${cur.id}/run`); if (r.status === "skipped") return toast({ title: "Already running", level: "warning" }); runId = r.run; pollRun(); } catch (e) { toast({ title: "Could not start", body: e.message, level: "error" }, 8000); }
  }
  async function pollRun() { if (!runId) return; try { runData = await get(`/api/workflows/runs/${runId}`); } catch { return; } drawCanvas(); drawRun(); if (runData.finished_at) { loadList(); loadRuns(); } }
  function drawRun() {
    if (!runData) return set(runBox, h("small", { class: "muted" }, "No run being tracked. Press Run to start one."));
    const live = !runData.finished_at, waiting = runData.status.startsWith("waiting");
    set(runBox, h("div", { class: "row wrap", style: { gap: "6px" } }, pill(`run #${runData.id}: ${runData.status}`, runData.status === "ok" ? "ok" : live ? (waiting || runData.status === "paused" ? "warn" : "info") : "err"),
      live && !waiting && runData.status !== "paused" ? btn("Pause", () => ctl("pause")) : null, live && runData.status === "paused" ? btn("Resume", () => ctl("resume")) : null, live ? btn("Stop", () => ctl("stop"), "danger") : null,
      waiting ? h("a", { class: "btn sm primary", href: "#/approvals" }, "Approve on Approvals page") : null),
      runData.error ? h("div", { class: "banner err" }, runData.error) : null,
      h("div", { class: "list" }, runData.trace.map((t) => h("div", { class: "item" }, h("span", { class: `dot ${t.ok ? "ok" : "err"}` }), h("div", { class: "grow" }, h("div", { class: "title" }, `${t.node} · ${t.label}`), h("small", { class: "muted" }, t.detail || "")), h("small", { class: "muted" }, `${t.ms} ms`)))));
  }
  async function ctl(action) { try { await post(`/api/workflows/runs/${runId}/control`, { action }); } catch (e) { toast({ title: "Not done", body: e.message, level: "error" }); } pollRun(); }
  async function loadRuns() { if (!cur?.id) return; const rs = await get(`/api/workflows/runs?workflow_id=${cur.id}&limit=15`).catch(() => []); set(histBox, rs.length ? rs.map((r) => h("div", { class: "item wf-li", onclick: () => { runId = r.id; pollRun(); } }, h("div", { class: "grow" }, h("div", { class: "title" }, `#${r.id} · ${r.reason || ""}`), h("small", { class: "muted" }, `${ago(r.started_at)}${r.error ? " · " + r.error : ""}`)), pill(r.status, r.status === "ok" ? "ok" : r.finished_at ? "err" : "info"))) : empty("No runs yet")); }

  const palette = h("div", { class: "row wrap", style: { gap: "6px" } }, ["action", "condition", "delay", "notify"].map((t) => btn(`+ ${t}`, () => addNode(t))), h("span", { class: "muted" }, "connection:"), connLabel,
    btn("Check risks", async () => { if (!cur) return; try { risks = await post("/api/workflows/risks", { name: "x", graph: cur.graph }); toast({ title: risks.length ? "Risk check" : "No action steps", body: risks.map((r) => `${r.node}: ${r.risk}`).join(", ") }); drawSide(); } catch (e) { toast({ title: "Not valid yet", body: e.message, level: "error" }, 8000); } }));
  const bar = h("div", { class: "row wrap", style: { gap: "6px" } }, name, desc, btn("Save", save, "primary"), btn("Run", runNow, "ok"),
    btn("Enable/disable", async () => { if (!cur?.id) return; const w = list.find((x) => x.id === cur.id); await post(`/api/workflows/${cur.id}/enable?on=${!w.enabled}`); loadList(); }),
    btn("Delete", async () => { if (!cur?.id) return; if (await modal("Delete workflow?", h("div", {}, cur.name), [{ label: "Delete", class: "danger" }])) { try { await del(`/api/workflows/${cur.id}`); cur = null; drawAll(); loadList(); canvas.querySelectorAll(".wf-node").forEach((x) => x.remove()); svg.replaceChildren(); } catch (e) { toast({ title: "Not deleted", body: e.message, level: "error" }); } } }, "danger"));
  root.append(h("div", { class: "grid wf-grid" }, h("div", { class: "col" }, card("Workflows", h("div", { class: "col" }, listBox, h("div", { class: "row", style: { gap: "6px" } }, btn("+ New", () => blank(false), "primary"), btn("Example", () => blank(true))))), card("Trigger", trigBox)),
    h("div", { class: "col" }, card("Canvas", h("div", { class: "col" }, bar, palette, h("div", { class: "wf-scroll" }, canvas))), h("div", { class: "grid g2" }, card("Live run", runBox), card("Run history", histBox))), card("Step editor", side)));
  tools = await get("/api/automations/tools").catch(() => []);
  await loadList(); drawAll(); set(histBox, empty("Pick a workflow"));
  const poll = poller(() => { if (runId && (!runData || !runData.finished_at)) pollRun(); }, 1000); poll.start();
  const poll2 = poller(loadList, 8000); poll2.start();
  return lifecycle(() => { poll.stop(); poll2.stop(); }, { onShow: () => { poll.start(); poll2.start(); }, onHide: () => { poll.stop(); poll2.stop(); } });
}
