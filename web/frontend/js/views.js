// All JARVIS views. Each view receives a root element and may return a cleanup fn.
import { api, bus, del, get, isDesktop, patch, post, put } from "./api.js";
import { approveWithFaceId, faceIdCard } from "./faceid.js";
import { googleCard } from "./google.js";
import { $, ago, bar, bytes, card, duration, empty, fmtClock, fmtTime, form, h, modal, pill, sparkline, toast } from "./ui.js";
import * as perf from "./perf.js";
import * as sysctl from "./sysctl.js";
import { network } from "./network.js";
import { commander } from "./commander.js";
import { devstudio } from "./devstudio.js";
import { security } from "./security.js";
import { database } from "./dbmanager.js";
import { automation } from "./automation.js";
import { media } from "./media.js";
import { mobile } from "./mobile.js";
import { voice } from "./voice.js";
import { micControl } from "./mic.js";
import { providersCard } from "./providers.js";
import { evolution } from "./evolution.js";
import { modules } from "./modules.js";
import { command } from "./command.js";
import { aiCard, aiUsageCard, modelSwitcher, seriousCard } from "./aimodels.js";
import { sideapps } from "./sideapps.js";
import { cyber } from "./cyber.js";
import { osint } from "./osint.js";
import { github } from "./github.js";
import { devices } from "./devices.js";
import { registry } from "./registry.js";
import { forensics } from "./forensics.js";
import { threat } from "./threat.js";
import { aidev } from "./aidev.js";
import { research } from "./research.js";
import { perfmon } from "./perfmon.js";
import { downloads } from "./downloads.js";
import { hub } from "./hub.js";
import { city as headquarters } from "./city.js";
import { jarvisCity as city } from "./jarvis3d.js";
import { tor } from "./tor.js";
import { operations } from "./operations.js";
import { agentnet } from "./agentnet.js";
import { intel } from "./intel.js";
import { remote } from "./remote.js";
import { vpn } from "./vpn.js";
import { trading } from "./trading.js";
import { discord } from "./discord.js";
import { terminal } from "./terminal.js";
import { componentsTab } from "./monitor.js";
import { voicePage as speech } from "./voicepage.js";

const head = (title, sub, ...actions) => h("div", { class: "view-head" }, h("div", {}, h("h1", {}, title), sub ? h("div", { class: "sub" }, sub) : null),
  h("div", { class: "actions" }, ...actions));
// replaceChildren() renders null/false as text – filter them out first
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
async function run(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast({ title: okMsg }); return r; }
  catch (e) { toast({ title: "Error", body: e.message, level: "error" }); throw e; }
}
async function tool(name, args = {}) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (r.pending_approval) toast({ title: "Approval requested", body: r.message, level: "warning" });
  else if (!r.ok) toast({ title: "Failed", body: r.error, level: "error" });
  return r;
}

// =================================================================== DASHBOARD
async function dashboard(root) {
  const s = await get("/api/status");
  const snap = s.snapshot;
  const cpuC = h("canvas", { class: "spark" }), memC = h("canvas", { class: "spark" });
  const vals = { cpu: h("div", { class: "stat" }), mem: h("div", { class: "stat" }), disk: h("div", { class: "stat" }), net: h("div", { class: "stat" }) };
  const bars = { cpu: h("div"), mem: h("div"), disk: h("div") };
  const hist = await get("/api/system/history?hours=1");
  const series = { cpu: hist.map((r) => r.cpu), mem: hist.map((r) => r.mem) };
  let lastNet = null;
  const paint = (m) => {
    set(vals.cpu, `${m.cpu.toFixed(0)}`, h("small", {}, `% · load ${m.load[0]}`));
    set(vals.mem, `${m.mem.percent.toFixed(0)}`, h("small", {}, `% · ${bytes(m.mem.available)} free`));
    set(vals.disk, `${m.disk.percent.toFixed(0)}`, h("small", {}, `% · ${bytes(m.disk.free)} free`));
    if (lastNet) { const dt = Math.max(1, m.ts - lastNet.ts);
      set(vals.net, bytes((m.net.recv - lastNet.recv) / dt), h("small", {}, `/s ↓  ${bytes((m.net.sent - lastNet.sent) / dt)}/s ↑`)); }
    lastNet = { ...m.net, ts: m.ts };
    set(bars.cpu, bar(m.cpu)); set(bars.mem, bar(m.mem.percent)); set(bars.disk, bar(m.disk.percent));
    series.cpu.push(m.cpu); series.mem.push(m.mem.percent);
    series.cpu = series.cpu.slice(-240); series.mem = series.mem.slice(-240);
    sparkline(cpuC, series.cpu); sparkline(memC, series.mem, 100, "#2fe39b");
  };
  const integ = Object.entries(s.integrations).map(([k, v]) => h("div", { class: "row" }, h("span", { class: `dot ${v ? "ok" : ""}` }), k.replace("_", " "),
    h("span", { class: "muted", style: { marginLeft: "auto" } }, v ? "configured" : "not configured")));
  const [tasks, events, approvals, notes] = await Promise.all([get("/api/tasks"), get("/api/events?days=2"), get("/api/approvals"), get("/api/notifications")]);
  const quick = h("div", { class: "row wrap" },
    btn("☀ Briefing", async () => { await run(() => post("/api/briefing/run?speak=true"), "Briefing delivered"); location.hash = "#/briefing"; }),
    btn("✚ Diagnostics", () => location.hash = "#/diagnostics"),
    btn("🎙 Talk", () => { location.hash = "#/chat"; setTimeout(() => bus.emit("voice.toggle"), 300); }),
    btn("▤ Organise Downloads", async () => { const r = await tool("organise_folder", { path: "~/Downloads" }); if (r.ok) toast({ title: "Downloads organised", body: `${r.result.moved} files moved (undoable)` }); }),
    btn("⌁ Screenshot", async () => { const r = await tool("take_screenshot"); if (r.ok) toast({ title: "Screenshot saved", body: r.result.path }); }));
  root.append(
    head("Dashboard", `${snap.hostname} · up ${duration(snap.uptime)} · JARVIS v${s.version} · ${s.model}`),
    h("div", { class: "grid g4" },
      card("CPU", h("div", { class: "col" }, vals.cpu, bars.cpu, cpuC)),
      card("Memory", h("div", { class: "col" }, vals.mem, bars.mem, memC)),
      card("Storage", h("div", { class: "col" }, vals.disk, bars.disk)),
      card("Network", h("div", { class: "col" }, vals.net, h("div", { class: "muted" }, `${snap.processes} processes`)))),
    h("div", { class: "grid g3", style: { marginTop: "16px" } },
      card("Quick actions", quick),
      card("Approvals", approvals.length ? h("div", { class: "list" }, approvals.slice(0, 4).map((a) => h("div", { class: "item" },
        pill(a.risk, a.risk), h("div", { class: "grow title" }, `${a.action}`), h("a", { href: "#/approvals", class: "btn sm" }, "Review")))) : empty("Nothing waiting"),
        approvals.length ? h("span", { class: "badge warn" }, approvals.length) : null),
      card("Integrations", h("div", { class: "col" }, integ))),
    h("div", { class: "grid g3", style: { marginTop: "16px" } },
      card("Open tasks", tasks.length ? h("div", { class: "list" }, tasks.slice(0, 6).map((t) => h("div", { class: "item" }, h("div", { class: "grow title" }, t.title),
        t.due_at ? h("span", { class: "muted" }, fmtTime(t.due_at)) : null))) : empty("No open tasks"), h("a", { href: "#/tasks" }, "All")),
      card("Today & tomorrow", events.length ? h("div", { class: "list" }, events.map((e) => h("div", { class: "item" }, h("span", { class: "mono" }, fmtClock(e.start_at)),
        h("div", { class: "grow title" }, e.title)))) : empty("No events")),
      card("Recent notifications", notes.length ? h("div", { class: "list" }, notes.slice(0, 6).map((n) => h("div", { class: "item" }, h("span", { class: `dot ${n.level === "info" ? "" : "warn"}` }),
        h("div", { class: "grow title" }, n.title), h("span", { class: "muted" }, ago(n.created_at))))) : empty("All quiet"))));
  paint(snap);
  return bus.on("metrics", paint);
}

// =================================================================== CHAT (+ voice)
async function chat(root) {
  let cid = Number(sessionStorage.getItem("jarvis_cid")) || null;
  const convs = await get("/api/conversations");
  if (!cid || !convs.find((c) => c.id === cid)) cid = convs[0]?.id || null;
  const list = h("div", { class: "list" });
  const msgs = h("div", { class: "messages" });
  const input = h("textarea", { class: "input", placeholder: "Message JARVIS…  (Enter to send, Shift+Enter for newline)", rows: 1 });
  const thinking = h("div", { class: "msg tool", hidden: true }, "JARVIS is thinking…");
  const level = h("i"); const status = h("span", {}, "Voice idle");
  const speakToggle = h("input", { type: "checkbox", checked: localStorage.getItem("jarvis_speak") !== "0" });
  const wakeToggle = h("input", { type: "checkbox" });
  const mic = h("button", { class: "mic", title: "Push to talk" }, "🎙");

  const renderList = (items) => set(list, ...items.map((c) => h("div", { class: `item ${c.id === cid ? "active" : ""}`, onclick: () => { cid = c.id; sessionStorage.setItem("jarvis_cid", cid); load(); renderList(items); } },
    h("div", { class: "grow" }, h("div", { class: "title" }, c.title || "Conversation"), h("div", { class: "muted", style: { fontSize: "11px" } }, `${c.source || ""} · ${ago(c.updated_at)}`)),
    h("button", { class: "btn sm icon", title: "Delete", onclick: async (e) => { e.stopPropagation(); if (await modal("Delete conversation?", h("div", {}, c.title), [{ label: "Delete", class: "danger" }])) { await del(`/api/conversations/${c.id}`); if (cid === c.id) cid = null; const fresh = await get("/api/conversations"); renderList(fresh); load(); } } }, "✕"))));
  const addMsg = (m) => {
    const el = h("div", { class: `msg ${m.role}` }, m.content, h("span", { class: "meta" }, `${m.role === "user" ? (m.source || "you") : "JARVIS"} · ${fmtClock(m.created_at)}`));
    if (m.role === "assistant") el.append(h("button", { class: "say", title: "Speak", onclick: () => voice.say(m.content) }, "🔊"));
    if (m.role === "assistant" && live) { live.remove(); live = null; }
    msgs.insertBefore(el, thinking); msgs.scrollTop = msgs.scrollHeight;
  };
  let live = null;
  const onDelta = (d) => {
    if (d.conversation_id !== cid) return;
    if (d.reset) { live?.remove(); live = null; return; }
    if (!live) perf.markEnd("chat_ttft", cid);   // first text of this reply: round trip is done, client-side
    thinking.hidden = true;
    if (!live) { live = h("div", { class: "msg assistant live" }); msgs.insertBefore(live, thinking); }
    live.textContent += d.text; msgs.scrollTop = msgs.scrollHeight;
  };
  const switcher = modelSwitcher(() => cid);
  async function load() {
    set(msgs, thinking);
    switcher.refresh();
    if (!cid) { msgs.prepend(h("div", { class: "empty" }, "Good day. How can I help?")); return; }
    (await get(`/api/conversations/${cid}/messages`)).forEach(addMsg);
  }
  async function send(text, viaVoice = false) {
    text = text.trim(); if (!text) return;
    input.value = "";
    if (!cid) { cid = (await post("/api/conversations")).id; sessionStorage.setItem("jarvis_cid", cid); }
    thinking.hidden = false; msgs.scrollTop = msgs.scrollHeight;
    perf.markStart("chat_ttft", cid);
    try {
      const speak = viaVoice || speakToggle.checked;
      const speechId = speak ? voice.beginSpeech() : null;
      const r = await post("/api/chat", { message: text, conversation_id: cid, voice: viaVoice, speak, speech_id: speechId });
      if (r.speech?.error) voice.speechFailed(speechId, r.speech.error);
      renderList(await get("/api/conversations"));
    } catch (e) { toast({ title: "Chat error", body: e.message, level: "error" }); }
    finally { thinking.hidden = true; }
  }
  voice.onTranscript = (text) => send(text, true);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input.value); } });
  input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(160, input.scrollHeight) + "px"; });
  speakToggle.addEventListener("change", () => localStorage.setItem("jarvis_speak", speakToggle.checked ? "1" : "0"));
  const toggleMic = async () => {
    try {
      if (voice.mode === "push") { voice.close(); return; }
      wakeToggle.checked = false; await voice.start("push");
    } catch (e) { toast({ title: "Microphone", body: e.message, level: "error" }); }
  };
  mic.addEventListener("click", toggleMic);
  wakeToggle.addEventListener("change", async () => {
    try { if (wakeToggle.checked) { voice.close(); await voice.start("wake"); } else voice.close(); }
    catch (e) { wakeToggle.checked = false; toast({ title: "Microphone", body: e.message, level: "error" }); }
  });
  const offs = [
    bus.on("chat.message", (m) => { if (m.conversation_id === cid) addMsg(m); else get("/api/conversations").then(renderList); }),
    bus.on("chat.thinking", (d) => { if (d.conversation_id === cid) thinking.hidden = d.state !== "start"; }),
    bus.on("chat.delta", onDelta),
    bus.on("chat.tool", (d) => { if (d.conversation_id === cid) thinking.textContent = `JARVIS → ${d.tool.replaceAll("_", " ")}…`; }),
    bus.on("voice.level", (l) => level.style.width = `${Math.min(100, l * 800)}%`),
    bus.on("voice.state", (st) => { status.textContent = { idle: "Voice idle", listening: "Listening…", wake: `Say "Jarvis…"`, thinking: "Processing…", speaking: "Speaking (talk to interrupt)" }[st];
      mic.className = `mic ${st === "listening" ? "on" : st === "wake" ? "wake" : ""}`; }),
    bus.on("voice.transcript", (t) => t.text && (status.textContent = `Heard: “${t.text.slice(0, 60)}”`)),
    bus.on("voice.toggle", toggleMic),
  ];
  root.append(h("div", { class: "chat-wrap" },
    h("div", { class: "card conv-list" }, h("h3", {}, "Conversations", h("span", { class: "right" }, btn("+ New", async () => { cid = (await post("/api/conversations")).id; sessionStorage.setItem("jarvis_cid", cid); load(); renderList(await get("/api/conversations")); }, "sm"))), list),
    h("div", { class: "card chat" },
      h("div", { class: "voice-strip" }, h("div", { class: "level" }, level), status, switcher.el,
        h("label", { class: "switch", style: { marginLeft: "auto" } }, wakeToggle, "Wake word"),
        h("label", { class: "switch" }, speakToggle, "Speak replies"),
        btn("■ Stop speaking", () => voice.interrupt(), "sm")),
      msgs, h("div", { class: "composer" }, mic, input, btn("Send", () => send(input.value), "primary")))));
  renderList(convs); await load(); input.focus();
  const cleanup = () => { offs.forEach((f) => f()); voice.onTranscript = null; if (voice.mode === "push") voice.close(); };
  // leaving this tab (not closing it – it stays mounted for an instant return): stop the mic, keep everything else
  cleanup.onHide = () => { if (voice.mode === "push") voice.close(); };
  return cleanup;
}

// =================================================================== APPROVALS
async function approvals(root) {
  const box = h("div", { class: "col" });
  const histBox = h("div");
  async function load() {
    const items = await get("/api/approvals");
    set(box, ...(items.length ? items.map((a) => card(null, h("div", { class: "col" },
      h("div", { class: "row wrap" }, h("b", {}, `#${a.id} ${a.action}`), pill(a.risk, a.risk), pill(`${a.agent} agent`), pill(`from ${a.source}`), h("span", { class: "muted", style: { marginLeft: "auto" } }, ago(a.created_at))),
      h("div", { class: "muted" }, a.reason), h("pre", { class: "out" }, JSON.stringify(a.params, null, 2)),
      h("div", { class: "row" }, btn(a.privileged && !isDesktop ? "✓ Approve with Face ID" : "✓ Approve & run", async (e) => { e.target.disabled = true;
        const r = await run(() => a.privileged && !isDesktop ? approveWithFaceId(a.id) : post(`/api/approvals/${a.id}`, { approve: true }));
        if (r) toast({ title: r.result.ok ? "Done" : "Failed", body: r.result.ok ? a.action : r.result.error, level: r.result.ok ? "info" : "error" }); load(); }, "ok"),
        a.privileged ? pill(isDesktop ? "privileged" : "privileged – Face ID", "warn") : null,
        btn("✕ Reject", async () => { await run(() => post(`/api/approvals/${a.id}`, { approve: false }), "Rejected"); load(); }, "danger"))))) : [card(null, empty("No actions are waiting for approval."))]));
    const hist = await get("/api/approvals?status=all");
    set(histBox, card("History", h("table", { class: "table" }, h("tr", {}, ["#", "Action", "Risk", "Status", "By · how", "When"].map((x) => h("th", {}, x))),
      hist.slice(0, 40).map((a) => h("tr", {}, h("td", {}, a.id), h("td", {}, a.action), h("td", {}, pill(a.risk, a.risk)), h("td", {}, pill(a.status, a.status === "completed" ? "ok" : a.status === "pending" ? "warn" : a.status === "failed" ? "err" : "")),
        h("td", { class: "muted" }, a.decided_by ? `${a.decided_by}${a.decided_via ? ` · ${a.decided_via}` : ""}` : "—"), h("td", { class: "muted" }, ago(a.created_at)))))));
  }
  root.append(head("Approvals", "Actions that need your permission before JARVIS runs them"), box, h("div", { style: { marginTop: "16px" } }, histBox));
  await load();
  const off1 = bus.on("approval.requested", load), off2 = bus.on("approval.decided", load);
  return () => { off1(); off2(); };
}

// =================================================================== TASKS / REMINDERS / NOTES
async function tasks(root) {
  let tab = "tasks";
  const body = h("div");
  const tabs = h("div", { class: "tabs" }, ["tasks", "reminders", "notes"].map((t) => h("button", { "data-t": t, onclick: () => { tab = t; render(); } }, t[0].toUpperCase() + t.slice(1))));
  async function render() {
    tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.t === tab));
    if (tab === "tasks") {
      const [open, done] = await Promise.all([get("/api/tasks?status=open"), get("/api/tasks?status=done")]);
      const row = (t) => h("div", { class: "item" },
        h("input", { type: "checkbox", checked: t.status === "done", onchange: async (e) => { await patch(`/api/tasks/${t.id}`, { status: e.target.checked ? "done" : "open" }); render(); } }),
        h("div", { class: "grow" }, h("div", { class: "title", style: t.status === "done" ? { textDecoration: "line-through", opacity: .6 } : {} }, t.title),
          t.notes ? h("div", { class: "muted" }, t.notes) : null),
        t.priority === 1 ? pill("high", "err") : null, t.due_at ? h("span", { class: "muted" }, fmtTime(t.due_at)) : null,
        h("span", { class: "muted hide-sm" }, t.source || ""),
        btn("✕", async () => { await del(`/api/tasks/${t.id}`); render(); }, "sm icon"));
      set(body, card("Open", open.length ? h("div", { class: "list" }, open.map(row)) : empty("Nothing to do. Impressive."), btn("+ Task", addTask, "sm primary")),
        h("div", { style: { height: "16px" } }), card("Completed", done.length ? h("div", { class: "list" }, done.slice(0, 30).map(row)) : empty("None yet")));
    } else if (tab === "reminders") {
      const items = await get("/api/reminders");
      set(body, card("Upcoming reminders", items.length ? h("div", { class: "list" }, items.map((r) => h("div", { class: "item" },
        h("span", { class: "mono" }, fmtTime(r.remind_at)), h("div", { class: "grow title" }, r.text), r.repeat ? pill(r.repeat) : null, pill(r.channel),
        btn("✕", async () => { await del(`/api/reminders/${r.id}`); render(); }, "sm icon")))) : empty("No reminders"), btn("+ Reminder", addReminder, "sm primary")));
    } else {
      const items = await get("/api/notes");
      set(body, card("Notes", items.length ? h("div", { class: "grid g2" }, items.map((n) => h("div", { class: "card" },
        h("h3", {}, n.title || "Note", h("span", { class: "right" }, btn("✎", () => editNote(n), "sm icon"), btn("✕", async () => { await del(`/api/notes/${n.id}`); render(); }, "sm icon"))),
        h("div", { style: { whiteSpace: "pre-wrap" } }, n.body), h("div", { class: "muted", style: { fontSize: "11px", marginTop: "8px" } }, ago(n.updated_at))))) : empty("No notes"),
        btn("+ Note", () => editNote(), "sm primary")));
    }
  }
  async function addTask() {
    const v = await form("New task", [{ name: "title", label: "Title" }, { name: "notes", label: "Notes", type: "textarea" },
      { name: "due", label: "Due", type: "datetime-local" }, { name: "priority", label: "Priority", type: "select", options: [{ value: "2", label: "Normal" }, { value: "1", label: "High" }, { value: "3", label: "Low" }] }]);
    if (v?.title) { await run(() => post("/api/tasks", { ...v, priority: +v.priority, due: v.due || null }), "Task added"); render(); }
  }
  async function addReminder() {
    const v = await form("New reminder", [{ name: "text", label: "Remind me to…" }, { name: "when", label: "When", type: "datetime-local" },
      { name: "repeat", label: "Repeat", type: "select", options: [{ value: "", label: "Once" }, "hourly", "daily", "weekly"] },
      { name: "channel", label: "How", type: "select", options: [{ value: "notify", label: "Notification" }, { value: "speak", label: "Speak aloud" }, { value: "call", label: "Phone call" }] }]);
    if (v?.text && v.when) { await run(() => post("/api/reminders", { ...v, repeat: v.repeat || null }), "Reminder set"); render(); }
  }
  async function editNote(n) {
    const v = await form(n ? "Edit note" : "New note", [{ name: "title", label: "Title", value: n?.title }, { name: "body", label: "Note", type: "textarea", value: n?.body }]);
    if (v?.body) { await run(() => n ? patch(`/api/notes/${n.id}`, v) : post("/api/notes", v)); render(); }
  }
  root.append(head("Tasks & Notes", "Shared with every device"), tabs, body);
  render();
  const offs = ["tasks.changed", "reminders.changed", "notes.changed"].map((e) => bus.on(e, render));
  return () => offs.forEach((f) => f());
}

// =================================================================== CALENDAR
async function calendar(root) {
  let cursor = new Date(); cursor.setDate(1);
  const grid = h("div", { class: "cal" }); const title = h("h1", {});
  const upcoming = h("div");
  async function render() {
    const first = new Date(cursor); const startDow = (first.getDay() + 6) % 7;
    const start = new Date(first); start.setDate(1 - startDow); start.setHours(0, 0, 0, 0);
    const evs = await get(`/api/events?days=42&start=${start.getTime() / 1000}`);
    title.textContent = cursor.toLocaleDateString([], { month: "long", year: "numeric" });
    const today = new Date().toDateString();
    set(grid, ...["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => h("div", { class: "dow" }, d)),
      ...Array.from({ length: 42 }, (_, i) => {
        const d = new Date(start); d.setDate(start.getDate() + i);
        const dayEvs = evs.filter((e) => new Date(e.start_at * 1000).toDateString() === d.toDateString());
        return h("div", { class: `day ${d.getMonth() !== cursor.getMonth() ? "other" : ""} ${d.toDateString() === today ? "today" : ""} ${dayEvs.length ? "has" : ""}`,
          onclick: () => addEvent(d) }, d.getDate(), dayEvs.map((e) => h("div", { class: "ev", title: e.title }, `${fmtClock(e.start_at)} ${e.title}`)));
      }));
    const next = await get("/api/events?days=14");
    set(upcoming, card("Next 14 days", next.length ? h("div", { class: "list" }, next.map((e) => h("div", { class: "item" },
      h("span", { class: "mono" }, fmtTime(e.start_at)), h("div", { class: "grow title" }, e.title, e.location ? h("span", { class: "muted" }, ` · ${e.location}`) : null),
      pill(e.source), e.source === "local" ? btn("✕", async () => { await del(`/api/events/${e.id}`); render(); }, "sm icon") : null))) : empty("Nothing scheduled")));
  }
  async function addEvent(day) {
    const d = day || new Date(); const iso = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    const v = await form("New event", [{ name: "title", label: "Title" }, { name: "start", label: "Start", type: "datetime-local", value: `${iso}T09:00` },
      { name: "end", label: "End", type: "datetime-local", value: `${iso}T10:00` }, { name: "location", label: "Location" }]);
    if (v?.title) { await run(() => post("/api/events", v), "Event added"); render(); }
  }
  root.append(h("div", { class: "view-head" }, title, h("div", { class: "actions" },
    btn("‹", () => { cursor.setMonth(cursor.getMonth() - 1); render(); }), btn("Today", () => { cursor = new Date(); cursor.setDate(1); render(); }),
    btn("›", () => { cursor.setMonth(cursor.getMonth() + 1); render(); }), btn("+ Event", () => addEvent(), "primary"),
    btn("⟳ Sync calendars", async () => { const r = await run(() => post("/api/events/sync")); toast({ title: `Imported ${r.imported} events`, body: r.errors.length ? `${r.errors.length} feed errors` : "" }); render(); }))),
    card(null, grid), h("div", { style: { marginTop: "16px" } }, upcoming));
  render();
  return bus.on("events.changed", render);
}

// =================================================================== BRIEFING
async function briefing(root) {
  const box = h("div", { class: "col" });
  async function load() {
    const b = await get("/api/briefing");
    if (!b) { set(box, card(null, empty("No briefing yet. Generate one now."))); return; }
    const d = b.data || {};
    set(box, card(`Briefing · ${fmtTime(b.created_at)}`, h("div", { style: { whiteSpace: "pre-wrap", fontSize: "15px", lineHeight: 1.7 } }, b.content), btn("🔊 Speak", () => voice.say(b.content), "sm")),
      h("div", { class: "grid g3" },
        d.weather ? card(`Weather · ${d.weather.location}`, h("div", { class: "col" }, h("div", { class: "stat" }, `${Math.round(d.weather.now.temp_c)}°`, h("small", {}, d.weather.now.conditions)),
          d.weather.forecast.map((f) => h("div", { class: "row" }, h("span", { class: "mono" }, f.date.slice(5)), f.conditions, h("span", { class: "muted", style: { marginLeft: "auto" } }, `${Math.round(f.min_c)}–${Math.round(f.max_c)}° · ${f.rain_chance}%`))))) : null,
        d.health ? card("Computer health", h("div", { class: "col" }, ["cpu", "mem", "disk"].map((k) => h("div", {}, h("div", { class: "row" }, k.toUpperCase(), h("span", { class: "muted", style: { marginLeft: "auto" } }, `${Math.round(d.health[k])}%`)), bar(d.health[k]))))) : null,
        d.news ? card("Headlines", h("div", { class: "list" }, d.news.map((n) => h("div", { class: "item" }, n)))) : null,
        d.tech ? card("Technology", h("div", { class: "list" }, d.tech.map((n) => h("div", { class: "item" }, n)))) : null,
        d.errors && Object.keys(d.errors).length ? card("Unavailable sources", h("div", { class: "list" }, Object.entries(d.errors).map(([k, v]) => h("div", { class: "item" }, h("b", {}, k), h("span", { class: "muted" }, v))))) : null));
  }
  root.append(head("Morning briefing", "Built only from live data sources", btn("Generate now", async (e) => { e.target.disabled = true; try { await run(() => post("/api/briefing/run")); await load(); } finally { e.target.disabled = false; } }, "primary"),
    btn("Generate & speak", async (e) => { e.target.disabled = true; try { await run(() => post("/api/briefing/run?speak=true")); await load(); } finally { e.target.disabled = false; } }),
    btn("Configure", () => location.hash = "#/settings")), box);
  await load();
  return bus.on("briefing", load);
}

// =================================================================== FILES
async function files(root) {
  let path = "~"; let tab = (location.hash.split("?tab=")[1]) || "browse";
  const body = h("div");
  const tabs = h("div", { class: "tabs" }, [["browse", "Commander"], ["storage", "Storage"], ["cleanup", "Cleanup"], ["duplicates", "Duplicates"], ["history", "History"]].map(([t, l]) =>
    h("button", { "data-t": t, onclick: () => { tab = t; render(); } }, l)));
  async function render() {
    tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.t === tab));
    set(body, card(null, empty("Loading…")));
    if (tab === "browse") {
      await commander(body, { path, onPath: (p) => { path = p; } });
    } else if (tab === "storage") {
      const [st, an] = await Promise.all([get("/api/files/storage"), get(`/api/files/analyse?path=${encodeURIComponent(path)}`)]);
      const max = an.children[0]?.size || 1;
      set(body, h("div", { class: "grid g3" }, st.disks.map((d) => card(d.mount, h("div", { class: "col" }, h("div", { class: "stat" }, `${Math.round(d.percent)}`, h("small", {}, `% of ${bytes(d.total)}`)), bar(d.percent), h("div", { class: "muted" }, `${bytes(d.free)} free · ${d.fstype}`))))),
        h("div", { style: { height: "16px" } }),
        card(`Largest items in ${an.path}`, h("div", { class: "list" }, an.children.map((c) => h("div", { class: "item" }, h("div", { class: "grow" }, h("div", { class: "title" }, c.name), h("div", { class: "bar", style: { marginTop: "4px" } }, h("i", { style: { width: `${(c.size / max) * 100}%` } }))),
          h("span", { class: "mono" }, c.human)))), an.complete ? null : pill("partial (time limit)", "warn")));
    } else if (tab === "cleanup") {
      const r = await get("/api/files/recommendations");
      set(body, card(null, h("div", { class: "muted" }, r.note)), ...r.recommendations.map((rec) => card(`${rec.title}`, h("div", { class: "col" },
        rec.items.length ? h("pre", { class: "out" }, rec.items.slice(0, 40).join("\n") + (rec.items.length > 40 ? `\n… ${rec.items.length - 40} more` : "")) : null,
        ["duplicates", "temp"].includes(rec.kind) && rec.items.length ? btn(`Move ${rec.items.length} items to recycle bin`, async () => {
          if (!await modal("Recycle these items?", h("div", {}, `${rec.items.length} items, ${rec.human}. They can be restored from History.`), [{ label: "Recycle", class: "danger" }])) return;
          let n = 0; for (const p of rec.items) { const x = await tool("recycle_file", { path: p }); if (x.ok) n++; }
          toast({ title: `${n} items recycled` }); render(); }, "danger") : null), rec.human)));
    } else if (tab === "duplicates") {
      const r = await get(`/api/files/duplicates?path=${encodeURIComponent(path === "~" ? "~/Downloads" : path)}`);
      set(body, card(`Duplicates in ${r.root}`, r.groups.length ? h("div", { class: "list" }, r.groups.map((g) => h("div", { class: "item" }, h("div", { class: "grow" },
        h("div", { class: "title" }, "Keep: ", h("span", { class: "mono" }, g.keep)), g.duplicates.map((p) => h("div", { class: "row" }, h("span", { class: "mono muted grow" }, p), btn("Recycle", async () => { await tool("recycle_file", { path: p }); render(); }, "sm")))),
        h("span", { class: "mono" }, g.human)))) : empty("No duplicates found"), `${r.recoverable_human} recoverable`));
    } else {
      const items = await get("/api/files/history");
      set(body, card("File operations", items.length ? h("table", { class: "table" }, h("tr", {}, ["Op", "Source", "Destination", "When", ""].map((x) => h("th", {}, x))),
        items.map((o) => h("tr", {}, h("td", {}, pill(o.op)), h("td", { class: "mono" }, o.src || ""), h("td", { class: "mono hide-sm" }, o.dst || o.recycle_path || ""), h("td", { class: "muted" }, ago(o.created_at)),
          h("td", {}, o.undone ? pill("undone") : ["recycle", "move", "rename", "copy", "mkdir", "edit", "create"].includes(o.op) ? btn("Undo", async () => { await tool("undo_file_operation", { op_id: o.id }); render(); }, "sm") : null)))) : empty("No operations yet")));
    }
  }
  async function preview(it) {
    const r = await tool("read_document", { path: it.path });
    if (r.ok) modal(it.name, h("pre", { class: "out", style: { maxHeight: "60vh" } }, r.result.text), []);
  }
  root.append(head("File Commander", "Two panels, previews, archives and search – every change is logged and reversible where possible"), tabs, body);
  render();
}

// =================================================================== SYSTEM (processes, apps, docker, services)
async function system(root) {
  let tab = (location.hash.split("?tab=")[1]) || "monitor"; const body = h("div");
  let gen = 0;                                          // live tabs stop refreshing when the tab or page changes
  const tabs = h("div", { class: "tabs" }, [["monitor", "Monitor"], ["processes", "Processes"], ["services", "Services"], ["alerts", "Alerts"], ["apps", "Applications"], ["docker", "Docker"], ["components", "JARVIS components"], ["jobs", "Background jobs"]].map(([t, l]) => h("button", { "data-t": t, onclick: () => { tab = t; render(); } }, l)));
  async function render() {
    tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.t === tab));
    const my = ++gen, alive = () => my === gen && document.body.contains(body);
    if (tab === "monitor") await sysctl.monitorTab(body, alive);
    else if (tab === "processes") await sysctl.processesTab(body, alive);
    else if (tab === "services") await sysctl.servicesTab(body);
    else if (tab === "alerts") await sysctl.alertsTab(body);
    else if (tab === "apps") {
      const apps = await get("/api/system/apps"); const q = h("input", { class: "input", placeholder: "Search applications…" });
      const list = h("div", { class: "grid g4" });
      const draw = () => set(list, ...apps.filter((a) => !q.value || a.name.toLowerCase().includes(q.value.toLowerCase())).slice(0, 120).map((a) =>
        h("button", { class: "btn", style: { justifyContent: "flex-start", overflow: "hidden" }, title: a.comment, onclick: async () => { const r = await tool("open_application", { name: a.id }); if (r.ok) toast({ title: `Launched ${a.name}` }); } }, a.name)));
      q.addEventListener("input", draw); draw();
      set(body, card(`Application launcher (${apps.length})`, h("div", { class: "col" }, q, list)));
    } else if (tab === "docker") {
      const d = await get("/api/system/docker");
      if (!d.available) { set(body, card("Docker", h("div", { class: "col" }, h("div", {}, d.error), h("a", { href: "#/diagnostics" }, "Run diagnostics for a fix")))); return; }
      set(body, card(`Containers${d.via_sudo ? " (via sudo)" : ""}`, h("table", { class: "table" }, h("tr", {}, ["Name", "Image", "Status", ""].map((x) => h("th", {}, x))),
        d.containers.map((c) => h("tr", {}, h("td", {}, c.Names), h("td", { class: "muted" }, c.Image), h("td", {}, pill(c.Status, c.State === "running" ? "ok" : "")),
          h("td", { style: { whiteSpace: "nowrap" } }, btn("Logs", async () => { const r = await tool("docker_logs", { container: c.Names }); if (r.ok) modal(`${c.Names} logs`, h("pre", { class: "out" }, r.result), []); }, "sm"),
            btn(c.State === "running" ? "Stop" : "Start", () => tool("docker_control", { container: c.Names, action: c.State === "running" ? "stop" : "start" }), "sm")))))),
        h("div", { style: { height: "16px" } }),
        h("div", { class: "grid g2" }, card("Images", h("div", { class: "list" }, d.images.map((i) => h("div", { class: "item" }, h("div", { class: "grow title" }, `${i.Repository}:${i.Tag}`), h("span", { class: "mono" }, i.Size))))),
          card("Volumes", h("div", { class: "list" }, d.volumes.map((v) => h("div", { class: "item" }, h("div", { class: "grow title mono" }, v.Name)))))));
    } else if (tab === "components") {
      await componentsTab(body, alive);
    } else if (tab === "jobs") {
      const list = await get("/api/jobs");
      const detail = h("pre", { class: "out", style: { maxHeight: "420px", overflow: "auto", whiteSpace: "pre-wrap" } }, "Select a job to see its output.");
      let shownJob = null;
      const show = async (id) => { shownJob = id; const j = await get(`/api/jobs/${id}?lines=300`);
        detail.textContent = `$ ${j.command}\n(cwd ${j.cwd})\n\n${j.output_tail || "(no output yet)"}\n\n[${j.status}${j.exit_code !== null ? ` · exit ${j.exit_code}` : ""}]`; detail.scrollTop = detail.scrollHeight; };
      const startBox = h("input", { class: "input mono", placeholder: "Start a long-running command in the background, e.g. npm run build   (interactive work: Kali Terminal)" });
      const startJob = async () => { const r = await tool("run_background", { command: startBox.value }); if (r.ok) { startBox.value = ""; toast({ title: `Background job #${r.result.job_id} started` }); render(); } };
      startBox.addEventListener("keydown", (e) => e.key === "Enter" && startJob());
      set(body, card("Background jobs", h("div", { class: "col" },
        h("div", { class: "row wrap" }, startBox, btn("Start", startJob, "primary")),
        list.length ? h("table", { class: "table" }, h("tr", {}, ["#", "Command", "Status", "Started", ""].map((x) => h("th", {}, x))),
          list.map((j) => h("tr", {}, h("td", {}, j.id), h("td", { class: "mono" }, j.command.slice(0, 70)),
            h("td", {}, pill(j.status === "finished" ? (j.exit_code === 0 ? "done" : `failed (${j.exit_code ?? "killed"})`) : j.status, j.status === "running" ? "warn" : j.exit_code === 0 ? "ok" : "err")),
            h("td", { class: "muted" }, ago(j.started_at)),
            h("td", {}, btn("Output", () => show(j.id), "sm"), j.status === "running" ? btn("Stop", async () => { await tool("stop_job", { job_id: j.id }); render(); }, "sm danger") : null)))) : empty("No background jobs yet. Start one from Command → Run in background, or ask JARVIS."),
        detail)));
      const t = setInterval(() => { if (tab !== "jobs" || !document.body.contains(detail)) return clearInterval(t); if (shownJob) show(shownJob); }, 3000);
    }
  }
  root.append(head("System Control Centre", "Live monitoring, processes, services, alerts, applications, Docker and commands"), tabs, body);
  render();
}

// =================================================================== DIAGNOSTICS
async function diagnostics(root) {
  const box = h("div", { class: "grid g2" }); const summary = h("div", { class: "row wrap" });
  const renderRes = (data) => {
    if (!data) { set(box, card(null, empty("No diagnostics yet. Run a full scan."))); return; }
    const results = data.results || {};
    const counts = Object.values(results).reduce((a, r) => (a[r.status] = (a[r.status] || 0) + 1, a), {});
    set(summary, ...Object.entries(counts).map(([k, v]) => pill(`${v} ${k}`, k)), h("span", { class: "muted" }, fmtTime(data.created_at || data.ts)));
    set(box, ...Object.entries(results).map(([key, r]) => card(r.title, h("div", { class: "col" }, h("div", {}, r.summary),
      r.recommendations.length ? h("ul", { style: { margin: 0, paddingLeft: "18px", color: "var(--muted)" } }, r.recommendations.map((x) => h("li", {}, x))) : null,
      r.fixes.length ? h("div", { class: "row wrap" }, r.fixes.map((f) => btn(`Fix: ${f.description}`, async () => { const x = await tool("apply_diagnostic_fix", { fix: f.name });
        if (x.ok) { toast({ title: x.result.ok ? "Fix applied" : "Fix failed", body: x.result.recheck?.summary, level: x.result.ok ? "info" : "error" }); scan(); } }, "sm ok"))) : null,
      Object.keys(r.details || {}).length ? h("details", {}, h("summary", { class: "muted" }, "Details"), h("pre", { class: "out" }, JSON.stringify(r.details, null, 2))) : null), pill(r.status, r.status))));
  };
  const scan = async () => { set(box, card(null, empty("Running full diagnostics…"))); renderRes(await run(() => post("/api/diagnostics/run"))); };
  root.append(head("System diagnostics", "Checks, explanations and approved fixes", btn("Run full diagnostic", scan, "primary")), summary, h("div", { style: { height: "12px" } }), box);
  renderRes(await get("/api/diagnostics"));
}

// =================================================================== AGENTS
async function agents(root) {
  const [list, runs, ops] = await Promise.all([get("/api/agents"), get("/api/agents/runs"), get("/api/operations?limit=60")]);
  const errRow = (o) => {
    const failed = ["error", "failed", "refused"].includes(o.status);
    const row = h("tr", { style: failed ? { cursor: "pointer" } : null, onclick: failed ? () => showError(o) : null },
      h("td", { class: "mono" }, o.action), h("td", {}, pill(o.status, o.status === "ok" ? "ok" : o.status === "refused" || o.status === "error" ? "err" : "warn")),
      h("td", { class: "muted" }, o.source), h("td", { class: "muted" }, ago(o.created_at)),
      h("td", {}, failed ? "▸ details" : ""));
    return row;
  };
  function showError(o) {
    const e = o.explanation || {};
    modal(`${o.action} – ${o.status}`, h("div", { class: "col" },
      h("div", {}, h("b", {}, "What failed: "), o.action, " (", o.agent, " agent)"),
      h("div", {}, h("b", {}, "Requested by: "), `${o.actor} via ${o.source}`, " · ", fmtTime(o.created_at)),
      e.likely_cause ? h("div", {}, h("b", {}, "Likely cause: "), e.likely_cause) : null,
      e.suggestion ? h("div", {}, h("b", {}, "What to do: "), e.suggestion) : null,
      e.retry_safe !== null && e.retry_safe !== undefined ? pill(e.retry_safe ? "Safe to retry" : "Check before retrying", e.retry_safe ? "ok" : "warn") : null,
      h("div", {}, h("b", {}, "Actual error:")), h("pre", { class: "out", style: { maxHeight: "260px", overflow: "auto" } }, e.raw || o.result || "(no further detail recorded)")), []);
  }
  root.append(head("Agents", "Specialist agents coordinated by the central orchestrator", btn("Evolution Centre →", () => location.hash = "#/evolution")),
    h("div", { class: "grid g3" }, list.map((a) => card(a.name, h("div", { class: "col" }, h("div", { class: "muted" }, a.description),
      h("div", { class: "row wrap" }, pill(`${a.tools.length} tools`), pill(`${a.stats.runs || 0} runs / 24h`, "info"), a.stats.errors ? pill(`${a.stats.errors} errors`, "err") : null,
        a.stats.last_run ? h("span", { class: "muted" }, `last ${ago(a.stats.last_run)}`) : null),
      h("details", {}, h("summary", { class: "muted" }, "Tools & permissions"), h("div", { class: "list" }, a.tools.map((t) => h("div", { class: "item" }, h("span", { class: "mono grow" }, t.name), pill(t.risk, t.risk)))))),
      h("span", { class: "dot ok" })))),
    h("div", { class: "grid g2", style: { marginTop: "16px" } },
      card("Recent agent runs", h("table", { class: "table" }, runs.slice(0, 25).map((r) => h("tr", {}, h("td", {}, r.agent), h("td", { class: "mono" }, r.tool), h("td", {}, pill(r.status, r.status === "ok" ? "ok" : "err")), h("td", { class: "muted" }, `${r.duration_ms}ms`), h("td", { class: "muted" }, ago(r.created_at)))))),
      card("Audit log", h("div", { class: "col" },
        h("div", { class: "muted", style: { fontSize: "12px" } }, "Click a failed/refused row for the full error, likely cause, suggested fix and whether a retry is safe."),
        h("table", { class: "table" }, ops.slice(0, 25).map(errRow))))));
}

// =================================================================== MEMORY
async function memory(root) {
  const q = h("input", { class: "input", placeholder: "Search memories…" }); const box = h("div", { class: "list" });
  const kind = h("select", { class: "input", style: { width: "160px" } }, ["", "fact", "preference", "instruction", "project", "person", "note"].map((k) => h("option", { value: k }, k || "All kinds")));
  async function load() {
    const items = await get(`/api/memory?q=${encodeURIComponent(q.value)}${kind.value ? `&kind=${kind.value}` : ""}`);
    set(box, ...(items.length ? items.map((m) => h("div", { class: "item" }, pill(m.kind, m.kind === "instruction" ? "warn" : "info"),
      h("div", { class: "grow" }, h("div", {}, m.content), h("div", { class: "muted", style: { fontSize: "11px" } }, `${m.source || ""} · ${ago(m.updated_at)}${m.tags ? " · " + m.tags : ""}`)),
      btn(m.pinned ? "★" : "☆", async () => { await patch(`/api/memory/${m.id}`, { pinned: !m.pinned }); load(); }, "sm icon"),
      btn("✎", async () => { const v = await form("Edit memory", [{ name: "content", label: "Memory", type: "textarea", value: m.content }, { name: "kind", label: "Kind", type: "select", value: m.kind, options: ["fact", "preference", "instruction", "project", "person", "note"] }, { name: "tags", label: "Tags", value: m.tags || "" }]); if (v) { await patch(`/api/memory/${m.id}`, v); load(); } }, "sm icon"),
      btn("✕", async () => { if (await modal("Delete memory?", h("div", {}, m.content), [{ label: "Delete", class: "danger" }])) { await del(`/api/memory/${m.id}`); load(); } }, "sm icon"))) : [empty("No memories yet. JARVIS saves preferences and facts you tell it.")]));
  }
  q.addEventListener("input", () => { clearTimeout(q._t); q._t = setTimeout(load, 250); }); kind.addEventListener("change", load);
  root.append(head("Memory", "What JARVIS remembers – shared across all devices", btn("+ Memory", async () => { const v = await form("New memory", [{ name: "content", label: "Memory", type: "textarea" }, { name: "kind", label: "Kind", type: "select", options: ["fact", "preference", "instruction", "project", "person", "note"] }]); if (v?.content) { await post("/api/memory", v); load(); } }, "primary")),
    card(null, h("div", { class: "col" }, h("div", { class: "row" }, q, kind), box)));
  load();
  return bus.on("memory.changed", load);
}

// =================================================================== MARKETS & NEWS
async function market(root) {
  const wl = h("div"); const news = h("div"); const tech = h("div"); const usage = h("div");
  async function load() {
    const items = await get("/api/market/watchlist");
    set(wl, card("Watchlist (read-only – JARVIS never trades)", items.length ? h("table", { class: "table" }, h("tr", {}, ["Symbol", "Price", "Change", "Source", ""].map((x) => h("th", {}, x))),
      items.map((p) => h("tr", {}, h("td", {}, h("b", {}, p.symbol)), h("td", { class: "mono" }, p.error ? "—" : (p.price ?? p.price_usd)?.toLocaleString()),
        h("td", {}, p.error ? pill("error", "err") : pill(`${(p.change_pct ?? p.change_24h_pct ?? 0).toFixed(2)}%`, (p.change_pct ?? p.change_24h_pct) >= 0 ? "ok" : "err")),
        h("td", { class: "muted" }, p.error || p.source), h("td", {}, btn("✕", async () => { await tool("unwatch_symbol", { symbol: p.symbol }); load(); }, "sm icon"))))) : empty("Add symbols like AAPL, TSLA, BTC"),
      btn("+ Symbol", async () => { const v = await form("Watch symbol", [{ name: "symbol", label: "Symbol" }, { name: "kind", label: "Type", type: "select", options: ["stock", "crypto"] }, { name: "above", label: "Alert above (optional)", type: "number" }, { name: "below", label: "Alert below (optional)", type: "number" }]);
        if (v?.symbol) { await tool("watch_symbol", { symbol: v.symbol, kind: v.kind, alert_above: v.above ? +v.above : null, alert_below: v.below ? +v.below : null }); load(); } }, "sm primary")));
  }
  const feed = async (el, techFeed) => { const items = await get(`/api/news?tech=${techFeed}`); set(el, card(techFeed ? "Technology" : "News", h("div", { class: "list" }, items.map((n) => h("div", { class: "item" }, h("div", { class: "grow" }, h("a", { href: n.link, target: "_blank", rel: "noopener" }, n.title), h("div", { class: "muted", style: { fontSize: "11px" } }, n.source))))))); };
  const u = await get("/api/usage");
  set(usage, card("OpenAI API usage (30 days)", u.by_model.length ? h("table", { class: "table" }, h("tr", {}, ["Model", "Purpose", "Calls", "Prompt tok", "Completion tok"].map((x) => h("th", {}, x))),
    u.by_model.map((r) => h("tr", {}, h("td", {}, r.model), h("td", {}, r.purpose), h("td", {}, r.calls), h("td", { class: "mono" }, r.prompt), h("td", { class: "mono" }, r.completion)))) : empty("No usage yet")));
  root.append(head("Markets & News", "Live public data sources"), wl, h("div", { class: "grid g2", style: { marginTop: "16px" } }, news, tech), h("div", { style: { marginTop: "16px" } }, usage));
  load(); feed(news, false); feed(tech, true);
}

// =================================================================== CALLS
async function calls(root) {
  const d = await get("/api/calls");
  root.append(head("Phone calls", d.configured ? (d.two_way ? "Twilio connected · two-way calls enabled" : "Twilio connected · one-way (set a public URL for two-way)") : "Twilio not configured",
    btn("Call me", async () => { const v = await form("Call", [{ name: "message", label: "What should JARVIS say?", type: "textarea" }, { name: "to", label: "Number (blank = your number)", placeholder: "+44…" }], "Call");
      if (v?.message) { const r = await post("/api/calls", { message: v.message, to: v.to || null }); toast(r.pending_approval ? { title: "Approval requested", body: r.message, level: "warning" } : r.ok ? { title: "Calling…" } : { title: "Call failed", body: r.error, level: "error" }); } }, "primary")),
    !d.configured ? card("Setup", h("div", { class: "col" }, h("div", {}, "Add your Twilio Account SID, Auth Token, Twilio phone number and your own number in Settings → API keys."), h("div", { class: "muted" }, "Two-way voice conversations additionally need a public HTTPS URL (Tailscale Funnel or Cloudflare Tunnel) – see docs/REMOTE_ACCESS.md."))) : null,
    card("Call history", d.history.length ? h("div", { class: "list" }, d.history.map((c) => h("div", { class: "item" }, h("div", { class: "grow" }, h("div", {}, `${c.to_number} · ${c.purpose}`),
      h("details", {}, h("summary", { class: "muted" }, "Transcript"), c.transcript.map((t) => h("div", {}, h("b", {}, `${t.role}: `), t.text)))), pill(c.status || "unknown"), h("span", { class: "muted" }, ago(c.created_at))))) : empty("No calls yet")));
}

// =================================================================== NOTIFICATIONS
async function notifications(root) {
  const box = h("div", { class: "list" });
  async function load() {
    const items = await get("/api/notifications");
    set(box, ...(items.length ? items.map((n) => h("div", { class: "item", style: { opacity: n.read ? .6 : 1 } }, pill(n.level, n.level), h("div", { class: "grow" }, h("div", { class: "title" }, n.title), n.body ? h("div", { class: "muted" }, n.body) : null),
      pill(n.category || ""), h("span", { class: "muted" }, ago(n.created_at)))) : [empty("No notifications")]));
  }
  root.append(head("Notifications", "", btn("Mark all read", async () => { await post("/api/notifications/read"); load(); })), card(null, box));
  load();
  return bus.on("notification", load);
}

// =================================================================== UPDATES
async function updates(root) {
  const box = h("div", { class: "col" });
  async function load(refresh = false) {
    const [u, backups] = await Promise.all([get(`/api/updates?refresh=${refresh}`), get("/api/backups")]);
    const s = u.status || {};
    set(box, h("div", { class: "grid g3" },
      card("Installed", h("div", { class: "col" }, h("div", { class: "stat" }, `v${s.version}`), h("div", { class: "mono muted" }, `${s.branch || ""} @ ${s.commit || "?"}${s.dirty ? " (uncommitted changes)" : ""}`))),
      card("Remote", h("div", { class: "col" }, s.error ? h("div", { class: "muted" }, s.error) : h("div", {}, s.available ? `${s.behind} update(s) available` : "Up to date"), h("div", { class: "muted mono" }, s.remote || "no remote"),
        s.changes ? h("pre", { class: "out" }, s.changes.join("\n")) : null,
        s.available ? btn("Install update (tested, with rollback)", async () => { const r = await post("/api/updates/apply"); toast(r.pending_approval ? { title: "Approval requested", body: "Approve the update from the desktop app", level: "warning" } : { title: r.ok ? "Update applied" : "Update failed", body: r.error || "" }); }, "primary") : null)),
      card("Backups", h("div", { class: "col" }, h("div", {}, `${backups.length} database backups`), backups[0] ? h("div", { class: "muted" }, `latest ${fmtTime(backups[0].created)}`) : null, btn("Back up now", async () => { await run(() => post("/api/backups"), "Backup created"); load(); }, "sm")))),
      s.pending_upgrades?.length ? card("Self-upgrade drafts", h("div", { class: "list" }, s.pending_upgrades.map((p) => h("div", { class: "item" }, h("div", { class: "grow" }, p.goal), pill(p.tests_passed ? "tests passed" : "tests failed", p.tests_passed ? "ok" : "err"),
        btn("Apply", () => post("/api/updates/apply?branch=" + encodeURIComponent(p.branch)).then((r) => toast({ title: r.pending_approval ? "Approval requested" : "Submitted" })), "sm"))))) : null,
      card("Update history", u.history.length ? h("table", { class: "table" }, u.history.map((x) => h("tr", {}, h("td", {}, x.kind), h("td", { class: "mono" }, `${x.from_version} → ${x.to_version}`), h("td", {}, pill(x.status, x.status === "applied" ? "ok" : x.status === "failed" ? "err" : "")), h("td", { class: "muted" }, ago(x.created_at)),
        h("td", {}, isDesktop && x.status === "applied" ? btn("Roll back", async () => { if (await modal("Roll back this update?", h("div", {}, "Code and database return to the previous version; JARVIS restarts."), [{ label: "Roll back", class: "danger" }])) await run(() => post(`/api/updates/${x.id}/rollback`), "Rolled back"); }, "sm danger") : null)))) : empty("No updates applied yet")),
      card("Dependencies", h("div", {}, btn("Check Python dependencies", async (e) => { e.target.disabled = true; const d = await get("/api/updates/dependencies"); e.target.replaceWith(h("div", { class: "col" }, h("div", {}, d.consistent ? "Dependency tree consistent" : "Conflicts found"), h("pre", { class: "out" }, d.outdated.map((o) => `${o.name} ${o.version} → ${o.latest_version}`).join("\n") || "All up to date"))); }, "sm"))));
  }
  root.append(head("Updates", "Validated update pipeline with backup and rollback", btn("Check for updates", () => load(true), "primary"), btn("Evolution Centre →", () => location.hash = "#/evolution")), box);
  load();
}

// =================================================================== SETTINGS
async function settings(root) {
  const s = await get("/api/settings");
  const p = s.preferences;
  const field = (key, label, type = "text") => {
    const val = Array.isArray(p[key]) ? p[key].join("\n") : p[key];
    const el = type === "checkbox" ? h("input", { type: "checkbox", checked: !!val }) : type === "list" ? h("textarea", { class: "input", rows: 3 }, val || "") : h("input", { class: "input", type, value: val ?? "" });
    el.dataset.key = key; el.dataset.type = type;
    return type === "checkbox" ? h("label", { class: "switch" }, el, label) : h("label", { class: "field" }, label, el);
  };
  const prefs = h("div", { class: "grid g2" },
    card("Personal", h("div", { class: "col" }, field("user_name", "Your name"), field("location_name", "Location (weather)"), field("project_dirs", "Project folders (one per line)", "list"))),
    card("Morning briefing", h("div", { class: "col" }, field("briefing_enabled", "Daily briefing", "checkbox"), field("briefing_time", "Time", "time"), field("briefing_speak", "Speak it aloud", "checkbox"),
      field("briefing_sections", "Sections (one per line)", "list"), field("summary_time", "Daily summary time", "time"))),
    card("Sources", h("div", { class: "col" }, field("news_feeds", "News RSS feeds", "list"), field("tech_feeds", "Tech RSS feeds", "list"), field("calendar_ics_urls", "Calendar ICS URLs (Google/iCloud/Outlook)", "list"))),
    card("Alerts & system", h("div", { class: "col" }, field("alert_cpu", "CPU alert %", "number"), field("alert_mem", "Memory alert %", "number"), field("alert_disk", "Disk alert %", "number"),
      field("call_on_critical", "Phone me for critical alerts", "checkbox"), field("auto_check_updates", "Check for updates automatically", "checkbox"), field("downloads_dir", "Downloads folder"))));
  const save = async () => {
    const out = {};
    prefs.querySelectorAll("[data-key]").forEach((el) => {
      const t = el.dataset.type; let v = t === "checkbox" ? el.checked : el.value;
      if (t === "list") v = el.value.split("\n").map((x) => x.trim()).filter(Boolean);
      if (t === "number") v = +v;
      out[el.dataset.key] = v;
    });
    await run(() => put("/api/settings", { preferences: out }), "Settings saved");
  };
  // voice devices
  const voiceCard = h("div");
  const engineCard = h("div");
  (async () => {
    const st = await get("/api/voice/status").catch(() => ({}));
    let devs = { inputs: [], outputs: [] }; try { devs = await voice.devices(); } catch {}
    const micSel = h("select", { class: "input", onchange: (e) => voice.setMic(e.target.value) }, h("option", { value: "" }, "Default microphone"), devs.inputs.map((d) => h("option", { value: d.deviceId, selected: d.deviceId === voice.deviceId }, d.label || "Microphone")));
    const spkSel = h("select", { class: "input", onchange: (e) => voice.setSpeaker(e.target.value) }, h("option", { value: "" }, "Default speaker"), devs.outputs.map((d) => h("option", { value: d.deviceId, selected: d.deviceId === voice.outputId }, d.label || "Speaker")));
    const sens = h("input", { type: "range", min: "0.005", max: "0.12", step: "0.005", value: voice.threshold, oninput: (e) => voice.setThreshold(+e.target.value) });
    const auto = h("input", { type: "checkbox", checked: localStorage.getItem("jarvis_autoplay") !== "0", onchange: (e) => localStorage.setItem("jarvis_autoplay", e.target.checked ? "1" : "0") });
    const volLabel = h("span", {}, `${Math.round((p.voice_volume ?? 1) * 100)}%`);
    const vol = h("input", { type: "range", min: "0", max: "1", step: "0.05", value: p.voice_volume ?? 1,
      oninput: (e) => { volLabel.textContent = `${Math.round(e.target.value * 100)}%`; voice.setVolume(+e.target.value); } });
    set(voiceCard, card("Voice", h("div", { class: "col" },
      h("div", { class: "row wrap" }, pill(st.tts ? `Kokoro voice ${st.voice}` : "Kokoro voice not operational", st.tts ? "ok" : "err"),
        pill(st.fish_asr ? "Fish Audio speech recognition" : "Fish Audio recognition not configured", st.fish_asr ? "ok" : "warn"),
        st.stt_fallback_openai ? pill("OpenAI transcription fallback", "info") : null),
      h("b", {}, "Microphone access"), micControl(),
      h("label", { class: "field" }, "Microphone", micSel), h("label", { class: "field" }, "Speaker", spkSel), h("label", { class: "field" }, "Voice detection sensitivity (lower = more sensitive)", sens),
      h("label", { class: "switch" }, auto, "Play spoken alerts/briefings on this device"),
      h("label", { class: "field" }, "Volume ", volLabel, vol),
      field("voice_speed", "Speech speed (0.5–2.0)", "number"),
      Object.assign(field("voice_buffer_s", "Speech buffer (seconds)", "number"), { title: "0 = start speaking at once; raise it if speech pauses between sentences." }),
      field("continuous_conversation", "Continuous conversation", "checkbox"),
      btn("Test voice", () => voice.say("Good day. All systems are operational."), "sm"))));
    prefs.append(voiceCard, engineCard);
  })();
  // speech engine: Fish Audio (cloud) or Kokoro (local) + Kokoro voice selection/preview
  const renderEngine = async () => {
    const e = await get("/api/voice/engines").catch(() => null);
    if (!e) return set(engineCard, card("Voice (Kokoro)", h("div", { class: "muted" }, "Voice status unavailable")));
    const k = e.kokoro;
    const label = (v) => `${v.name} · ${v.gender}${v.grade ? ` · grade ${v.grade}` : ""}${v.id === k.voice ? " (active)" : ""}`;
    const groups = {};
    (k.voices || []).filter((v) => v.supported).forEach((v) => (groups[v.language] ||= []).push(v));
    const order = Object.keys(groups).sort((a, b) => (a === "British English" ? -1 : b === "British English" ? 1 : a.localeCompare(b)));
    const voiceSel = h("select", { class: "input", disabled: !k.installed },
      order.map((lang) => h("optgroup", { label: lang }, groups[lang].map((v) => h("option", { value: v.id, selected: v.id === k.voice }, label(v))))));
    const preview = btn("▶ Preview", async () => {
      preview.disabled = true;
      try { const r = await post("/api/voice/preview", { voice: voiceSel.value }); voice.play(r.url); }
      catch (ex) { toast({ title: "Preview", body: ex.message, level: "error" }); }
      finally { preview.disabled = false; }
    }, "sm");
    const use = btn("Use this voice", async () => {
      try { await put("/api/voice/kokoro", { voice: voiceSel.value }); toast({ title: "Voice saved", body: voiceSel.value }); renderEngine(); }
      catch (ex) { toast({ title: "Voice", body: ex.message, level: "error" }); }
    }, "sm primary");
    preview.disabled = use.disabled = !k.operational;
    set(engineCard, card("Voice (Kokoro)", h("div", { class: "col" },
      h("div", { class: "row wrap" }, pill(k.operational ? `speaking as ${k.voice}` : `Kokoro ${k.status}`, k.operational ? "ok" : "err"),
        e.last_engine?.error ? pill(`last error: ${e.last_engine.error}`.slice(0, 90), "err") : null),
      h("label", { class: "field" }, "JARVIS's voice for every spoken reply, briefing, reminder and call (British voices first)", voiceSel),
      h("div", { class: "row wrap" }, preview, use),
      h("div", { class: "muted", style: { fontSize: "12px" } }, k.installed
        ? "Kokoro is JARVIS's only voice engine and runs on this computer. Speed: “Speech speed” in the Voice card. If Kokoro fails, JARVIS shows the error instead of switching voice."
        : h("span", {}, "Kokoro is not installed – JARVIS cannot speak. ", h("a", { href: "#/modules" }, "Install it in Modules"), ".")))));
  };
  renderEngine();
  // secrets (desktop only)
  const secretInputs = {};
  const labels = { fish_api_key: "Fish Audio API key (speech recognition)", twilio_account_sid: "Twilio Account SID", twilio_auth_token: "Twilio Auth Token", twilio_from_number: "Twilio phone number", owner_phone_number: "Your phone number", imap_host: "IMAP host", imap_user: "IMAP user", imap_password: "IMAP password" };
  const secrets = card("Other keys & integrations (speech, phone, email – AI provider keys are in AI Providers)", isDesktop ? h("div", { class: "col" },
    Object.entries(labels).map(([k, l]) => { const inp = h("input", { class: "input", type: k.includes("key") || k.includes("token") || k.includes("password") ? "password" : "text", placeholder: s.secrets[k]?.configured ? `configured (${s.secrets[k].masked})` : "not set" }); secretInputs[k] = inp; return h("label", { class: "field" }, l, inp); }),
    btn("Save keys", async () => { const out = {}; for (const [k, el] of Object.entries(secretInputs)) if (el.value) out[k] = el.value; await run(() => put("/api/settings/secrets", { secrets: out }), "Keys saved"); }, "primary"))
    : h("div", { class: "muted" }, "For security, API keys can only be changed from the desktop app on the JARVIS computer."));
  const pw = card("Account", h("div", { class: "col" }, btn("Change password", async () => { const v = await form("Change password", [{ name: "current", label: "Current password", type: "password" }, { name: "new", label: "New password (10+ chars)", type: "password" }]); if (v) await run(() => post("/api/auth/password", v), "Password changed"); }, "sm"),
    h("div", { class: "muted mono" }, `Server ${s.server.host}:${s.server.port} · data ${s.server.data_dir} · v${s.server.version}`)));
  const provs = await providersCard();
  provs.style.marginTop = "16px";
  const ai = await aiCard();
  ai.style.marginTop = "16px";
  const serious = await seriousCard();
  serious.style.marginTop = "16px";
  const usage = await aiUsageCard();
  usage.style.marginTop = "16px";
  const fid = await faceIdCard();
  fid.style.marginTop = "16px";
  const goo = await googleCard();
  goo.style.marginTop = "16px";
  const ccp = ccPrefsCard(p);
  ccp.style.marginTop = "16px";
  const auton = await autonomyCard(isDesktop);
  auton.style.marginTop = "16px";
  root.append(head("Settings", "", btn("Save preferences", save, "primary")), prefs, auton, ccp, serious, provs, ai, usage, fid, goo, h("div", { class: "grid g2", style: { marginTop: "16px" } }, secrets, pw));
}

// Execution preferences ("autonomous execution"): the owner can pre-approve specific, non-destructive command
// categories (e.g. "git push", "npm install") so JARVIS runs them without a prompt every time – local desktop
// only; forbidden patterns, sudo and shell-metacharacter commands are never affected (security/autonomy.py).
async function autonomyCard(desktop) {
  const box = h("div", { class: "col" });
  async function load() {
    const cats = await get("/api/execution-preferences").catch(() => []);
    const n = cats.filter((c) => c.auto_approved).length;
    set(box,
      h("div", { class: "row wrap" }, pill(n ? `${n} auto-approved` : "Fully manual – every change needs approval", n ? "ok" : ""),
        h("span", { class: "muted" }, "Applies on this desktop only; sudo, destructive commands and shell operators always need approval regardless.")),
      desktop ? h("div", { class: "row wrap" }, btn("Enable Development preset", async () => { if (await run(() => post("/api/execution-preferences/preset", { preset: "development", enabled: true }), "Development preset enabled")) load(); }, "sm primary"),
        btn("Disable preset", async () => { if (await run(() => post("/api/execution-preferences/preset", { preset: "development", enabled: false }), "Preset disabled")) load(); }, "sm"),
        h("span", { class: "muted" }, "Development = npm install/ci/run, pip install, git commit/pull/checkout/stash/branch/merge. Never git push, reset, clean, sudo, deletes or redirects.")) : null,
      !desktop ? h("div", { class: "muted" }, "Change these from the desktop app.") :
      h("div", { class: "grid g2" }, cats.map((c) => h("label", { class: "row", style: { gap: "8px" } },
        h("input", { type: "checkbox", checked: c.auto_approved, disabled: !desktop, onchange: async (e) => {
          const r = await run(() => put("/api/execution-preferences", { key: c.key, enabled: e.target.checked }));
          if (!r) e.target.checked = !e.target.checked; load(); } }),
        h("span", { class: "mono" }, `${c.program} ${c.subcommand}`)))));
  }
  await load();
  return card("Execution preferences", h("div", { class: "col" },
    h("div", { class: "muted" }, "Normally read-only commands always run at once, and reversible changes run at once on the desktop. "
      + "These specific command categories are the ones that still ask every time by default – tick any you want JARVIS to run "
      + "without asking, from now on."), box));
}

export const views = { hub, city, headquarters, tor, operations, agentnet, intel, remote, vpn, trading, discord, terminal, speech, dashboard, chat, approvals, tasks, calendar, briefing, files, downloads, system, network, devstudio, security, database, automation, media, mobile, diagnostics, agents, memory, market, calls, notifications, updates, settings, evolution, modules, command, sideapps, cyber, osint, github, registry, forensics, threat, aidev, research, perfmon, devices };

// Command Centre preferences: terminal, VPN, trading, Discord, RTM and appearance. Each field is saved to the real
// preference store and is read by the feature it belongs to.
function ccPrefsCard(p) {
  const inp = (key, label, type = "text", extra = {}) => { const el = h("input", { class: "input", type, value: p[key] ?? "", ...extra }); el.dataset.key = key; el.dataset.type = type; return h("label", { class: "field" }, label, el); };
  const sel = (key, label, opts) => { const el = h("select", { class: "input" }, opts.map(([v, l]) => h("option", { value: v, selected: v === p[key] }, l))); el.dataset.key = key; el.dataset.type = "text"; return h("label", { class: "field" }, label, el); };
  const body = h("div", { class: "grid g2" },
    h("div", { class: "col" }, h("b", {}, "Appearance & navigation"), sel("landing_page", "Start screen", [["city", "JARVIS City (main dashboard)"], ["hub", "Command Hub"], ["command", "Assistant (Command Centre)"]])),
    h("div", { class: "col" }, h("b", {}, "Terminal"), inp("terminal_default_cwd", "Default working directory for new terminals")),
    h("div", { class: "col" }, h("b", {}, "Downloads"), inp("downloads_dir", "Download location")),
    h("div", { class: "col" }, h("b", {}, "Trading (paper account)"), inp("paper_starting_balance", "Virtual starting balance (applied on the next reset)", "number", { min: "1", step: "any" }), inp("paper_fee_pct", "Simulated fee per paper trade (%)", "number", { min: "0", max: "10", step: "any" })),
    h("div", { class: "col" }, h("b", {}, "Discord bots"), sel("discord_default_language", "Default language", [["python", "Python (discord.py)"], ["javascript", "JavaScript (discord.js)"]]), inp("discord_default_prefix", "Default command prefix")),
    h("div", { class: "col" }, h("b", {}, "VPN & RTM"), h("div", { class: "muted" }, "VPN profiles, favourites and auto-connect are managed in the ", h("a", { href: "#/vpn" }, "VPN Manager"), "; the RTM application's own settings are inside the RTM tool (", h("a", { href: "#/sideapps" }, "PS4 Tools"), ").")));
  const save = async () => {
    const out = {};
    body.querySelectorAll("[data-key]").forEach((el) => { out[el.dataset.key] = el.dataset.type === "number" ? +el.value : el.value; });
    await run(() => put("/api/settings", { preferences: out }), "Saved");
  };
  return card("Command Centre preferences", h("div", { class: "col" }, body, btn("Save", save, "primary")));
}
