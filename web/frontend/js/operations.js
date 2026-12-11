// Operations Centre – everything JARVIS is doing or has done, read live from the systems that own it (see core/operations.py):
// running tool calls, background shell jobs, downloads, module installs, agent-network tasks, workflow runs, automation runs, remote commands and
// approvals. Controls (stop / pause / resume / cancel / retry) are shown only where the owning system really supports them.
import { bus, get, post } from "./api.js";
import { ago, bar, card, empty, h, modal, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn sm ${cls}`, onclick }, label);
const STATES = ["running", "pending", "paused", "completed", "failed", "cancelled"];
const PILL = { running: "info", pending: "warn", paused: "warn", completed: "ok", failed: "err", cancelled: "" };
const KINDS = { tool: "Tool call", job: "Shell job", download: "Download", module: "Module", agent: "Agent task", workflow: "Workflow", automation: "Automation", remote: "Remote command", approval: "Approval" };

export async function operations(root) {
  let snap = null, filter = "running", tab = "live", busy = false;
  const tiles = h("div", { class: "op-tiles" }), list = h("div", { class: "col" }), act = h("div", { class: "list" }), hist = h("div"), tabs = h("div", { class: "tabs" });

  async function load() {
    if (busy) return; busy = true;
    try { snap = await get("/api/ops"); draw(); } catch (e) { set(list, h("div", { class: "banner err" }, `Operations data unavailable: ${e.message}`)); } finally { busy = false; }
  }
  function draw() {
    set(tiles, STATES.map((s) => h("button", { class: `op-tile ${filter === s ? "on" : ""} s-${s}`, onclick: () => { filter = s; draw(); } }, h("b", {}, snap.counts[s]), h("small", {}, s))));
    const rows = snap.items.filter((i) => i.status === filter);
    set(list, rows.length ? rows.map(row) : empty(`Nothing ${filter} right now`));
    set(act, snap.activity.length ? snap.activity.map((a) => h("div", { class: "item" }, h("div", { class: "grow" }, h("div", { class: "title" }, `${a.agent || a.actor || "system"} · ${a.action}`), h("small", { class: "muted" }, `${a.status} · ${ago(a.created_at)}`)), pill(a.risk || "–", a.risk === "dangerous" ? "err" : a.risk === "moderate" ? "warn" : "ok"))) : empty("No activity recorded yet"));
  }
  function row(i) {
    return h("div", { class: `op-row s-${i.status}` },
      h("div", { class: "op-main" }, h("div", { class: "row wrap", style: { gap: "8px" } }, pill(i.status, PILL[i.status]), pill(KINDS[i.kind] || i.kind, ""), h("b", {}, i.title)),
        i.progress != null ? h("div", { class: "op-prog" }, bar(i.progress), h("small", { class: "muted" }, `${i.progress}%`)) : null,
        h("small", { class: "muted" }, [i.started ? `started ${ago(i.started)}` : "", i.finished ? `finished ${ago(i.finished)}` : "", i.detail || ""].filter(Boolean).join(" · "))),
      h("div", { class: "row", style: { gap: "6px" } }, i.kind !== "tool" && i.kind !== "approval" || i.kind === "approval" ? btn("Logs", () => showLogs(i)) : null,
        ...i.controls.map((c) => btn(c[0].toUpperCase() + c.slice(1), () => control(i, c), c === "stop" || c === "cancel" ? "danger" : "")),
        i.kind === "approval" ? h("a", { class: "btn sm primary", href: "#/approvals" }, "Review") : null));
  }
  async function control(i, action) {
    try { await post("/api/ops/control", { kind: i.kind, ref: String(i.ref), action }); toast({ title: `${action} sent`, body: i.title }); } catch (e) { toast({ title: `Could not ${action}`, body: e.message, level: "error" }, 8000); }
    load();
  }
  async function showLogs(i) {
    try {
      const r = await get(`/api/ops/logs/${i.kind}/${encodeURIComponent(i.ref)}`);
      await modal(`Log – ${r.title}`, h("div", { class: "col" }, pill(r.status, ""), h("pre", { class: "out op-log" }, r.text || "(empty)")), []);
    } catch (e) { toast({ title: "No log available", body: e.message, level: "warning" }); }
  }
  async function loadHist(status = "") {
    const rows = await get(`/api/ops/history?limit=150${status ? `&status=${status}` : ""}`).catch(() => []);
    set(hist, h("div", { class: "row wrap", style: { gap: "6px", marginBottom: "8px" } }, ["", "ok", "error", "failed", "rejected", "pending"].map((s) => btn(s || "all", () => loadHist(s)))),
      h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["When", "Agent", "Action", "Risk", "Status", "Result"].map((x) => h("th", {}, x))),
        rows.map((r) => h("tr", {}, h("td", {}, ago(r.created_at)), h("td", {}, r.agent || r.actor || ""), h("td", { class: "mono" }, r.action), h("td", {}, pill(r.risk || "–", r.risk === "dangerous" ? "err" : r.risk === "moderate" ? "warn" : "ok")), h("td", {}, r.status), h("td", { class: "muted", style: { maxWidth: "340px", overflow: "hidden", textOverflow: "ellipsis" } }, r.result))))));
  }
  const drawTabs = () => set(tabs, [["live", "Live operations"], ["history", "Execution history"]].map(([k, l]) => h("button", { class: `tab ${tab === k ? "active" : ""}`, onclick: () => { tab = k; drawTabs(); show(); if (k === "history") loadHist(); } }, l)));
  const body = h("div");
  function show() { set(body, tab === "live" ? h("div", { class: "grid g2" }, card("Operations", h("div", { class: "col" }, tiles, list)), card("Live system activity", act)) : hist); }
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Operations Centre"), h("div", { class: "sub" }, "Every running, pending, finished and failed operation – read live from the systems that own them. Controls appear only where the system really supports them.")),
    h("div", { class: "actions" }, btn("Refresh", load))), tabs, body);
  drawTabs(); show(); await load();
  const poll = poller(load, 3000); poll.start();
  let t = null; const kick = () => { clearTimeout(t); t = setTimeout(load, 300); };
  const evs = ["agent.task", "workflow.run", "remote.command", "module.job", "approval.requested", "approval.decided"]; const offs = evs.map((e) => bus.on(e, kick));
  return lifecycle(() => { poll.stop(); offs.forEach((f) => f()); }, { onShow: () => { poll.start(); }, onHide: () => poll.stop() });
}
