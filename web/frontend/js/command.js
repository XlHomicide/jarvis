// Command Centre – the main JARVIS screen: the JARVIS logo at the centre of animated HUD rings,
// live system readouts around it, and the conversation + voice controls underneath.
//
// Every readout comes from the JARVIS core: /api/status, the 5-second "metrics" stream, chat.thinking /
// chat.tool events (activity + active agent), the voice engine (state + real microphone level) and the
// module health cache (/api/modules/status, which never triggers a health check). Nothing is simulated.
// The logo is the project's own icons/jarvis.svg, shown unmodified.
import { bus, get, isDesktop, post } from "./api.js";
import { approveWithFaceId } from "./faceid.js";
import { bytes, duration, fmtClock, h, toast } from "./ui.js";
import { voice } from "./voice.js";
import { label as modelLabel, modelSwitcher } from "./aimodels.js";

const SVG = "http://www.w3.org/2000/svg";
const s = (tag, attrs = {}, ...kids) => {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  kids.forEach((k) => el.append(k));
  return el;
};
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const STATE_LABEL = { idle: "STANDING BY", wake: "AWAITING WAKE WORD", listening: "LISTENING", thinking: "PROCESSING", speaking: "SPEAKING" };
// ring speed multiplier per state (eased, so changes are smooth)
const STATE_SPEED = { idle: 1, wake: 1.3, listening: 1.6, thinking: 4.5, speaking: 2.2 };
const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// ------------------------------------------------------------------ central visual
function buildStage() {
  const C = 300;
  const arcs = (r, n, len, w, cls) => s("circle", { cx: C, cy: C, r, class: cls, "stroke-width": w,
    "stroke-dasharray": `${(2 * Math.PI * r / n) * len} ${(2 * Math.PI * r / n) * (1 - len)}` });
  const markers = (r, n, size, cls) => s("g", {}, ...Array.from({ length: n }, (_, i) => {
    const a = (i / n) * 2 * Math.PI - Math.PI / 2;
    return s("circle", { cx: C + r * Math.cos(a), cy: C + r * Math.sin(a), r: size, class: cls });
  }));
  const ticks = (r, n, len, cls) => s("g", {}, ...Array.from({ length: n }, (_, i) => {
    const a = (i / n) * 2 * Math.PI, major = i % (n / 12) === 0;
    const r2 = r + (major ? len * 2 : len);
    return s("line", { x1: C + r * Math.cos(a), y1: C + r * Math.sin(a), x2: C + r2 * Math.cos(a), y2: C + r2 * Math.sin(a),
      class: major ? `${cls} major` : cls });
  }));
  // groups that rotate: [element, base degrees/second]
  const g = {
    ticks: s("g", { class: "spin" }, ticks(254, 72, 5, "hud-tick")),
    outer: s("g", { class: "spin" }, arcs(236, 3, 0.22, 2, "hud-arc"), markers(236, 3, 3.2, "hud-marker")),
    mid: s("g", { class: "spin" }, arcs(212, 8, 0.6, 1.2, "hud-arc dim"), markers(212, 8, 2.2, "hud-marker small")),
    inner: s("g", { class: "spin" }, arcs(188, 2, 0.34, 5, "hud-arc strong")),
    dots: s("g", { class: "spin" }, arcs(170, 90, 0.18, 4, "hud-arc dots")),
  };
  const level = s("circle", { cx: C, cy: C, r: 160, class: "hud-level" });   // follows the microphone level
  const svg = s("svg", { viewBox: "0 0 600 600", class: "cc-rings", "aria-hidden": "true" },
    s("circle", { cx: C, cy: C, r: 280, class: "hud-ring hair" }),
    s("circle", { cx: C, cy: C, r: 246, class: "hud-ring faint" }),
    s("circle", { cx: C, cy: C, r: 200, class: "hud-ring faint" }),
    s("circle", { cx: C, cy: C, r: 160, class: "hud-ring" }),
    level, g.ticks, g.outer, g.mid, g.inner, g.dots,
    // fixed crosshair marks at the four compass points
    ...[0, 90, 180, 270].map((d) => s("g", { transform: `rotate(${d} ${C} ${C})` },
      s("path", { d: `M ${C} 12 l -7 -10 h 14 z`, class: "hud-marker" }),
      s("line", { x1: C, y1: 30, x2: C, y2: 44, class: "hud-tick major" }))));
  const logo = h("img", { class: "cc-logo", src: "/static/icons/jarvis.svg", alt: "JARVIS", draggable: "false" });
  const stage = h("div", { class: "cc-stage", "data-state": "idle" },
    h("div", { class: "cc-glow" }), h("div", { class: "cc-glow pulse" }), svg, logo);
  return { stage, groups: g, level };
}

function animate(view) {
  const rates = { ticks: 2, outer: 7, mid: -4, inner: 11, dots: -2.5 };   // degrees per second at speed 1
  const angle = { ticks: 0, outer: 0, mid: 0, inner: 0, dots: 0 };
  let speed = 1, last = performance.now(), raf = 0, lvl = 0;
  // Without a GPU every frame is drawn by the CPU – the same CPU Kokoro needs to generate the next sentence. While a
  // reply is being spoken (or its audio generated) the rings are drawn at ~12 fps instead of 60: same look, and the
  // next sentence is ready before the current one ends instead of leaving a pause.
  const frame = (now) => {
    if (voice.busy() && now - last < 80) { raf = requestAnimationFrame(frame); return; }
    const dt = Math.min(0.1, (now - last) / 1000); last = now;
    const target = reducedMotion ? 0 : STATE_SPEED[view.state] ?? 1;
    speed += (target - speed) * Math.min(1, dt * 2.5);            // ease toward the state's speed
    for (const k in rates) {
      angle[k] = (angle[k] + rates[k] * speed * dt) % 360;
      view.groups[k].style.transform = `rotate(${angle[k].toFixed(2)}deg)`;
    }
    // level ring: real mic level while listening; a gentle cadence while speaking (playback state)
    let want = 0;
    if (view.state === "listening" || view.state === "wake") want = Math.min(1, view.micLevel * 14);
    else if (view.state === "speaking" && !reducedMotion) want = 0.35 + 0.25 * Math.sin(now / 140) * Math.sin(now / 410);
    lvl += (want - lvl) * Math.min(1, dt * 12);
    view.level.style.transform = `scale(${(1 + lvl * 0.42).toFixed(3)})`;
    view.level.style.opacity = (0.15 + lvl * 0.85).toFixed(3);
    raf = requestAnimationFrame(frame);
  };
  raf = requestAnimationFrame(frame);
  return () => cancelAnimationFrame(raf);
}

// ------------------------------------------------------------------ HUD helpers
const panel = (code, title, ...body) => h("section", { class: "hud" },
  h("header", {}, h("span", { class: "code" }, code), h("span", {}, title)), ...body);
const readout = (label) => {
  const val = h("b", {}, "–"), fill = h("i"), sub = h("small", {}, "");
  const el = h("div", { class: "ro" }, h("div", { class: "ro-head" }, h("span", {}, label), val), h("div", { class: "ro-bar" }, fill), sub);
  return { el, update: (pct, text, subText = "") => {
    val.textContent = text; fill.style.width = `${Math.max(0, Math.min(100, pct))}%`; sub.textContent = subText;
    el.classList.toggle("warn", pct >= 75 && pct < 90); el.classList.toggle("err", pct >= 90);
  } };
};
const kv = (label, init = "–") => { const v = h("b", {}, init); return { el: h("div", { class: "kv" }, h("span", {}, label), v), v }; };
const dot = (cls) => h("span", { class: `dot ${cls}` });

// ------------------------------------------------------------------ view
export async function command(root) {
  const status = await get("/api/status");
  const view = { state: voice.state || "idle", micLevel: 0, ...buildStage() };
  let cid = Number(sessionStorage.getItem("jarvis_cid")) || null;
  const convs = await get("/api/conversations").catch(() => []);
  if (!cid || !convs.find((c) => c.id === cid)) cid = convs[0]?.id || null;

  // ---- left: system
  const cpu = readout("CPU"), mem = readout("MEMORY"), disk = readout("STORAGE");
  const loadAvg = kv("LOAD"), host = kv("HOST", status.snapshot.hostname), up = kv("UPTIME"), procs = kv("PROCESSES");
  const extra = h("div", { class: "kvs" });
  const paintMetrics = (m) => {
    cpu.update(m.cpu, `${m.cpu.toFixed(0)}%`, `${(m.cpu_per_core || []).length || "?"} threads`);
    mem.update(m.mem.percent, `${m.mem.percent.toFixed(0)}%`, `${bytes(m.mem.available)} free` +
      (m.swap ? ` · swap ${m.swap.total ? `${m.swap.percent.toFixed(0)}%` : "none"}` : ""));
    disk.update(m.disk.percent, `${m.disk.percent.toFixed(0)}%`, `${bytes(m.disk.free)} free`);
    loadAvg.v.textContent = (m.load || []).map((x) => Number(x).toFixed(2)).join("  ");
    up.v.textContent = m.uptime ? duration(m.uptime) : "–";
    procs.v.textContent = m.processes ?? "–";
    const rows = [];
    const t = m.temps && Object.values(m.temps); if (t?.length) rows.push(kv("TEMP", `${Math.max(...t).toFixed(0)}°C`).el);
    if (m.battery) rows.push(kv("BATTERY", `${m.battery.percent}%${m.battery.plugged ? " ⚡" : ""}`).el);
    set(extra, rows);
  };
  paintMetrics(status.snapshot);

  // ---- left: voice
  const vState = h("b", { class: "vstate" }, "");
  const vLevel = h("i");
  const speakToggle = h("input", { type: "checkbox", checked: localStorage.getItem("jarvis_speak") !== "0" });
  const wakeToggle = h("input", { type: "checkbox", checked: voice.mode === "wake" });
  const engineName = h("span", {}, "…");
  const loadEngine = () => get("/api/voice/status").then((v) => {
    engineName.textContent = v.tts ? `Kokoro · ${v.voice}` : "Kokoro unavailable";
  }).catch(() => { engineName.textContent = "unknown"; });
  loadEngine();
  speakToggle.addEventListener("change", () => localStorage.setItem("jarvis_speak", speakToggle.checked ? "1" : "0"));
  wakeToggle.addEventListener("change", async () => {
    try { if (wakeToggle.checked) { voice.close(); await voice.start("wake"); } else voice.close(); }
    catch (e) { wakeToggle.checked = false; toast({ title: "Microphone", body: e.message, level: "error" }); }
  });

  // ---- right: time, AI core, integrations, alerts
  const clock = h("div", { class: "clock" }), date = h("div", { class: "date" });
  const tick = () => { const d = new Date();
    clock.textContent = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    date.textContent = d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long", year: "numeric" }).toUpperCase(); };
  tick();
  const provider = kv("PROVIDER", (status.provider || "openai").toUpperCase()), model = kv("MODEL", (status.model || "").split(":").slice(1).join(":"));
  let chosen = "", lastUsed = "";                                // AI CORE shows this conversation's model
  const showModel = () => {
    if (chosen === "auto") {                                      // Auto: the model that answered last, if any
      const i = lastUsed.indexOf(":");
      provider.v.textContent = lastUsed && i > 0 ? `AUTO → ${lastUsed.slice(0, i).toUpperCase()}` : "AUTO";
      model.v.textContent = lastUsed && i > 0 ? lastUsed.slice(i + 1) : "best per task";
    } else if (chosen) {
      const i = chosen.indexOf(":"); provider.v.textContent = chosen.slice(0, i).toUpperCase(); model.v.textContent = chosen.slice(i + 1);
    }
  };
  const switcher = modelSwitcher(() => cid, (spec) => { chosen = spec; showModel(); });
  const agent = kv("ACTIVE AGENT", "JARVIS core"), activity = kv("ACTIVITY", "Standing by");
  const coreUp = kv("CORE UPTIME", duration(status.uptime));
  const integ = h("div", { class: "integ" }), mods = h("div", { class: "integ" });
  const INTEG_NAMES = { openai: "OpenAI", fish_audio: "Fish Audio (recognition)", telephony: "Telephony", email: "Email" };
  set(integ, Object.entries(status.integrations).map(([k, on]) =>
    h("div", { class: "irow" }, dot(on ? "ok" : ""), INTEG_NAMES[k] || k, h("span", {}, on ? "CONFIGURED" : "NOT SET"))));
  const paintModules = (list) => {
    const on = list.filter((m) => m.enabled);
    set(mods, on.length ? on.map((m) => h("div", { class: "irow" }, dot(m.operational ? "ok" : m.status === "unchecked" ? "" : "warn"), m.name,
      h("span", {}, m.status.replace("_", " ").toUpperCase()))) : null,
      h("div", { class: "irow muted" }, `${list.length - on.length} of ${list.length} modules disabled`, h("a", { href: "#/modules" }, "MANAGE")));
  };
  const loadModules = () => get("/api/modules/status").then(paintModules).catch(() => set(mods, h("div", { class: "irow muted" }, "Module status unavailable")));
  loadModules();
  const approvals = kv("APPROVALS", String(status.pending_approvals)), notes = kv("UNREAD", String(status.unread_notifications));
  const tasks = kv("OPEN TASKS", String(status.open_tasks));

  // ---- centre: status strip + conversation
  const stLabel = h("b", {}, ""), stDetail = h("span", { class: "detail" }, ""), stLevel = h("i");
  const conn = h("span", { class: "dot ok" });
  const statusStrip = h("div", { class: "cc-status" },
    h("span", { class: "bracket" }), conn, stLabel, h("div", { class: "lvl" }, stLevel), stDetail, h("span", { class: "bracket r" }));
  const msgs = h("div", { class: "cc-messages", role: "log", "aria-live": "polite" });
  // waiting approvals: approve with these buttons, by typing APPROVE / DENY, or by saying "JARVIS, approve"
  const approvalBar = h("div", { class: "cc-approvals", hidden: true });
  const paintApprovals = async () => {
    const list = await get("/api/approvals").catch(() => []);
    approvalBar.hidden = !list.length;
    const decide = (a, ok) => async (e) => {
      e.target.disabled = true;
      try {
        const r = ok && a.privileged && !isDesktop ? await approveWithFaceId(a.id) : await post(`/api/approvals/${a.id}`, { approve: ok });
        toast({ title: `#${a.id} ${ok ? "approved" : "denied"}`, body: ok ? (r.result?.ok ? "Done." : `Failed: ${r.result?.error || "?"}`) : "Not done." , level: ok && !r.result?.ok ? "error" : "info" });
      } catch (ex) { toast({ title: `#${a.id}`, body: ex.message, level: "error" }); }
      paintApprovals();
    };
    if (!list.length) { approvalBar.replaceChildren(); return; }
    const one = list.length === 1;
    set(approvalBar, list.slice(0, 3).map((a) => h("div", { class: "row" },
      h("span", { class: `pill ${a.risk === "dangerous" ? "err" : "warn"}` }, a.risk), h("b", {}, `#${a.id}`),
      h("span", { class: "what" }, `${a.agent}: ${a.action.replaceAll("_", " ")} ${Object.entries(a.params || {}).map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join(", ").slice(0, 90)}`),
      h("button", { class: "btn sm primary", onclick: decide(a, true) }, a.privileged && !isDesktop ? "Approve with Face ID" : "Approve"),
      h("button", { class: "btn sm danger", onclick: decide(a, false) }, "Deny"))),
      h("div", { class: "hint" }, one ? "…or type APPROVE / DENY, or say “JARVIS, approve”." : `${list.length} waiting – type or say “approve ${list[0].id}” / “deny ${list[0].id}” with the number.`));
  };
  const thinking = h("div", { class: "cc-msg tool", hidden: true }, "Processing…");
  const input = h("textarea", { class: "input", rows: 1, placeholder: window.matchMedia("(max-width: 820px)").matches ? "Message JARVIS…" : "Message JARVIS…   (Enter to send · Shift+Enter for a new line)" });
  const mic = h("button", { class: "cc-mic", title: "Push to talk", "aria-label": "Push to talk" }, h("span", {}, "🎙"));
  const sendBtn = h("button", { class: "btn primary", type: "button" }, "Send");

  const setState = (st) => {
    view.state = st || "idle";
    view.stage.dataset.state = view.state;
    stLabel.textContent = STATE_LABEL[view.state] || view.state.toUpperCase();
    vState.textContent = STATE_LABEL[view.state] || view.state;
    mic.classList.toggle("on", view.state === "listening");
    mic.classList.toggle("wake", view.state === "wake");
    wakeToggle.checked = voice.mode === "wake";
  };
  let online = true;
  const setActivity = (text) => { activity.v.textContent = text;
    stDetail.textContent = text === "Standing by" ? (online ? "CORE ONLINE" : "CORE OFFLINE") : text; };
  setState(view.state); setActivity("Standing by");

  const addMsg = (m) => {
    if (m.role !== "user" && m.role !== "assistant") return;
    if (m.role === "assistant" && m.model && m.model.includes(":") && !m.model.startsWith("jarvis:")) { lastUsed = m.model; showModel(); }
    const el = h("div", { class: `cc-msg ${m.role}` }, h("div", { class: "who" }, m.role === "user" ? (m.source && m.source !== "web" && m.source !== "desktop" ? m.source.toUpperCase() : "YOU") : "JARVIS",
      h("span", {}, fmtClock(m.created_at)), m.role === "assistant" && m.model ? h("span", { class: "model", title: m.route || "" }, modelLabel(m.model), m.route ? h("span", { class: "route" }, ` · ${m.route.replace(/^Auto: /, "auto: ").replace(/ → strongest available/, "")}`) : null) : null), h("div", { class: "body" }, m.content));
    if (m.role === "assistant") el.append(h("button", { class: "say", title: "Speak this reply", onclick: () => voice.say(m.content) }, "🔊"));
    if (m.role === "assistant" && live) { live.remove(); live = null; }   // the streamed bubble becomes the final message
    msgs.insertBefore(el, thinking);
    msgs.scrollTop = msgs.scrollHeight;
  };
  // the reply as it streams in (chat.delta), replaced by the stored message when it completes
  let live = null;
  const onDelta = (d) => {
    if (d.conversation_id !== cid) return;
    if (d.reset) { live?.remove(); live = null; return; }
    thinking.hidden = true;
    if (!live) {
      live = h("div", { class: "cc-msg assistant live" }, h("div", { class: "who" }, "JARVIS", h("span", {}, fmtClock(Date.now() / 1000))), h("div", { class: "body" }));
      msgs.insertBefore(live, thinking);
    }
    live.querySelector(".body").textContent += d.text;
    msgs.scrollTop = msgs.scrollHeight;
  };
  async function load() {
    set(msgs, thinking); lastUsed = "";
    switcher.refresh();
    if (!cid) { msgs.prepend(h("div", { class: "cc-empty" }, `Good ${new Date().getHours() < 12 ? "morning" : new Date().getHours() < 18 ? "afternoon" : "evening"}. How can I help?`)); return; }
    (await get(`/api/conversations/${cid}/messages`)).forEach(addMsg);
  }
  async function send(text, viaVoice = false) {
    text = text.trim(); if (!text) return;
    input.value = ""; input.style.height = "auto";
    if (!cid) { cid = (await post("/api/conversations")).id; sessionStorage.setItem("jarvis_cid", cid); msgs.querySelector(".cc-empty")?.remove(); }
    thinking.hidden = false; msgs.scrollTop = msgs.scrollHeight;
    try {
      const speak = viaVoice || speakToggle.checked;
      const speechId = speak ? voice.beginSpeech() : null;          // speech starts with the first streamed sentence
      const r = await post("/api/chat", { message: text, conversation_id: cid, voice: viaVoice, speak, speech_id: speechId });
      if (r.speech?.error) voice.speechFailed(speechId, r.speech.error);
    } catch (e) { toast({ title: "Chat error", body: e.message, level: "error" }); }
    finally { thinking.hidden = true; }
  }
  const newConversation = async () => {
    cid = (await post("/api/conversations")).id; sessionStorage.setItem("jarvis_cid", cid); await load(); input.focus();
  };
  voice.onTranscript = (text) => send(text, true);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input.value); } });
  input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(140, input.scrollHeight) + "px"; });
  sendBtn.addEventListener("click", () => send(input.value));
  const toggleMic = async () => {
    try { if (voice.mode === "push") { voice.close(); return; } await voice.start("push"); }
    catch (e) { toast({ title: "Microphone", body: e.message, level: "error" }); }
  };
  mic.addEventListener("click", toggleMic);

  // ---- realtime wiring
  let agentTimer;
  const offs = [
    bus.on("metrics", paintMetrics),
    bus.on("voice.state", setState),
    bus.on("voice.level", (l) => { view.micLevel = l; const w = `${Math.min(100, l * 800)}%`; vLevel.style.width = w; stLevel.style.width = w; }),
    bus.on("voice.transcript", (t) => t.text && setActivity(`Heard: “${t.text.slice(0, 70)}”`)),
    bus.on("voice.toggle", toggleMic),
    bus.on("chat.message", (m) => { if (m.conversation_id === cid) addMsg(m); }),
    bus.on("approval.requested", paintApprovals), bus.on("approval.decided", paintApprovals),
    bus.on("ai.model", (d) => { if (!d.conversation_id || d.conversation_id === cid) switcher.refresh(); }),
    bus.on("chat.delta", onDelta),
    bus.on("chat.thinking", (d) => {
      if (d.conversation_id === cid) thinking.hidden = d.state !== "start";
      if (d.state === "start") { if (view.state === "idle" || view.state === "wake") setState("thinking"); setActivity("Processing request"); }
      else {
        if (view.state === "thinking" && voice.state !== "thinking") setState(voice.state);
        setActivity("Standing by");
        clearTimeout(agentTimer); agentTimer = setTimeout(() => { agent.v.textContent = "JARVIS core"; }, 15000);
      }
    }),
    bus.on("chat.tool", (d) => {
      const what = d.tool.replaceAll("_", " ");
      if (d.conversation_id === cid) thinking.textContent = `JARVIS → ${what}…`;
      agent.v.textContent = d.agent_name || d.agent || "JARVIS core";
      setActivity(`Running ${what}`);
    }),
    bus.on("approval.requested", () => { approvals.v.textContent = String(Number(approvals.v.textContent) + 1); }),
    bus.on("approval.decided", () => get("/api/status").then((s) => { approvals.v.textContent = String(s.pending_approvals); })),
    bus.on("module.status", loadModules),
    bus.on("connection", (on) => { online = on; conn.className = `dot ${on ? "ok" : "err"}`; setActivity(on ? "Standing by" : "Core connection lost – reconnecting"); }),
  ];
  const timers = [setInterval(tick, 1000), setInterval(() => get("/api/status").then((s) => {
    coreUp.v.textContent = duration(s.uptime); notes.v.textContent = String(s.unread_notifications);
    tasks.v.textContent = String(s.open_tasks); approvals.v.textContent = String(s.pending_approvals);
    switcher.refresh();
  }).catch(() => {}), 30000), setInterval(loadModules, 60000), setInterval(loadEngine, 60000)];
  let stopAnim = animate(view);

  // ---- layout
  const left = h("aside", { class: "cc-side left" },
    panel("SYS·01", "SYSTEM", cpu.el, mem.el, disk.el, h("div", { class: "kvs" }, loadAvg.el, procs.el, up.el, host.el), extra),
    panel("VOX·02", "VOICE",
      h("div", { class: "kv" }, h("span", {}, "STATE"), vState),
      h("div", { class: "ro-bar mic" }, vLevel),
      h("label", { class: "switch" }, wakeToggle, "Wake word “Jarvis”"),
      h("label", { class: "switch" }, speakToggle, "Speak replies (", engineName, ")"),
      h("button", { class: "btn sm", onclick: () => voice.interrupt() }, "■ Stop speaking")));
  const right = h("aside", { class: "cc-side right" },
    panel("CLK·03", "TIME", clock, date),
    panel("AIC·04", "AI CORE", provider.el, model.el, agent.el, activity.el, coreUp.el),
    panel("NET·05", "INTEGRATIONS", integ, mods),
    panel("ALR·06", "ALERTS", h("a", { href: "#/approvals", class: "kvlink" }, approvals.el), h("a", { href: "#/notifications", class: "kvlink" }, notes.el),
      h("a", { href: "#/tasks", class: "kvlink" }, tasks.el)));
  // compact readouts for phones (the side panels are hidden there)
  const mini = h("div", { class: "cc-mini" });
  const paintMini = () => set(mini,
    h("span", {}, "CPU ", h("b", {}, cpu.el.querySelector("b").textContent)),
    h("span", {}, "MEM ", h("b", {}, mem.el.querySelector("b").textContent)),
    h("span", {}, h("b", {}, clock.textContent.slice(0, 5))),
    h("span", {}, dot(status.integrations.openai ? "ok" : "err"), " AI"));
  paintMini(); timers.push(setInterval(paintMini, 5000));

  const centre = h("div", { class: "cc-centre" },
    mini, view.stage, statusStrip,
    h("div", { class: "cc-chat" },
      h("div", { class: "cc-chat-head" }, h("span", { class: "code" }, "COM·07"), h("span", {}, "CONVERSATION"),
        switcher.el,
        h("button", { class: "btn sm", onclick: newConversation }, "+ New"),
        h("a", { class: "btn sm", href: "#/chat", title: "All conversations" }, "History")),
      msgs, approvalBar,
      h("div", { class: "cc-composer" }, mic, input, sendBtn)));
  root.classList.add("cc-view");
  root.append(h("div", { class: "cc" }, left, centre, right));
  await load();
  paintApprovals();
  if (window.matchMedia("(min-width: 821px)").matches) input.focus();

  const cleanup = () => {
    offs.forEach((f) => f()); timers.forEach(clearInterval); clearTimeout(agentTimer); stopAnim();
    voice.onTranscript = null; if (voice.mode === "push") voice.close();
  };
  // the router keeps visited tabs mounted: do not keep drawing the HUD rings while this tab is hidden
  if (root.hidden) { stopAnim(); stopAnim = () => {}; }       // preloaded in the background: stay still until shown
  cleanup.onHide = () => { stopAnim(); stopAnim = () => {}; };
  cleanup.onShow = () => { stopAnim(); stopAnim = animate(view); };
  return cleanup;
}
