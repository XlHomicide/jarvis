// Terminal – real PTY sessions on this Kali machine, rendered with xterm.js. Desktop app only (the backend refuses
// remote clients). sudo prompts appear in the terminal itself; the password is typed straight into the PTY.
import { authToken, del, get, isDesktop, post } from "./api.js";
import { card, empty, form, h, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const loadScript = (src) => new Promise((res, rej) => { if (document.querySelector(`script[src="${src}"]`)) return res(); const s = document.createElement("script"); s.src = src; s.onload = res; s.onerror = () => rej(new Error(`cannot load ${src}`)); document.head.append(s); });
if (!document.querySelector("link[data-xterm]")) {
  const l = document.createElement("link");
  l.rel = "stylesheet"; l.href = "/static/vendor/xterm/xterm.css"; l.setAttribute("data-xterm", "1");
  document.head.append(l);
}

const copySel = (term) => { const t = term.getSelection(); if (t) navigator.clipboard?.writeText(t).then(() => toast({ title: "Copied" }), () => toast({ title: "Copy blocked by the browser", level: "warning" })); };
const pasteInto = (term) => navigator.clipboard?.readText().then((t) => t && term.paste(t), () => toast({ title: "Paste blocked", body: "Allow clipboard access, or use Ctrl+Shift+V.", level: "warning" }));

export async function terminal(root) {
  if (!isDesktop) {
    root.append(h("div", { class: "view-head" }, h("h1", {}, "Terminal")), card(null, h("div", { class: "banner warn" }, "The terminal is only available inside the JARVIS desktop app on the Kali computer. A shell is never exposed to remote or mobile clients.")));
    return;
  }
  await loadScript("/static/vendor/xterm/xterm.js"); await loadScript("/static/vendor/xterm/addon-fit.js");
  const tabs = h("div", { class: "tabs" }), host = h("div", { class: "term-host" }), info = h("div", { class: "muted mono" }), diag = h("div");
  const open = new Map();          // id -> { term, fit, ws }
  let active = null, sessions = [];

  function attach(id) {
    if (open.has(id)) return open.get(id);
    const term = new window.Terminal({ cursorBlink: true, fontSize: 13, fontFamily: 'ui-monospace, "JetBrains Mono", monospace', scrollback: 5000, theme: { background: "#000000", foreground: "#d7e6f7", cursor: "#38d6ff" }, convertEol: false });
    const fit = new window.FitAddon.FitAddon(); term.loadAddon(fit);
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/terminal/${id}?token=${encodeURIComponent(authToken())}`);
    ws.binaryType = "arraybuffer";
    const entry = { term, fit, ws, el: h("div", { style: { height: "100%" }, hidden: true }), opened: false };
    ws.onmessage = (e) => { if (typeof e.data === "string") { const m = JSON.parse(e.data); if (m.type === "exit") term.write(`\r\n\x1b[33m[process exited with code ${m.code}]\x1b[0m\r\n`); } else term.write(new Uint8Array(e.data)); };
    ws.onclose = (e) => { if (e.code === 4404 || e.code === 4403) term.write(`\r\n\x1b[31m[session unavailable: ${e.code === 4403 ? "desktop only" : "it was closed or JARVIS restarted"}]\x1b[0m\r\n`); };
    // copy / paste: Ctrl+Shift+C / Ctrl+Shift+V, and Ctrl+C copies when text is selected (otherwise it is a normal Ctrl+C = interrupt)
    term.attachCustomKeyEventHandler((e) => {
      if (e.type !== "keydown") return true;
      const k = e.key.toLowerCase();
      if ((e.ctrlKey && e.shiftKey && k === "c") || (e.ctrlKey && !e.shiftKey && k === "c" && term.hasSelection())) { copySel(term); return false; }
      if (e.ctrlKey && e.shiftKey && k === "v") { pasteInto(term); return false; }
      return true;
    });
    term.onData((d) => ws.readyState === 1 && ws.send(JSON.stringify({ type: "input", data: d })));
    term.onResize(({ cols, rows }) => ws.readyState === 1 && ws.send(JSON.stringify({ type: "resize", cols, rows })));
    ws.onopen = () => { try { fit.fit(); ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows })); } catch {} };
    host.append(entry.el); open.set(id, entry);
    return entry;
  }

  function show(id) {
    active = id; sessionStorage.setItem("jarvis_term", id);
    open.forEach((e, k) => { e.el.hidden = k !== id; });
    const e = attach(id); e.el.hidden = false;
    if (!e.opened) { e.term.open(e.el); e.opened = true; }
    requestAnimationFrame(() => { try { e.fit.fit(); } catch {} e.term.focus(); });
    drawTabs();
  }

  async function refresh() {
    const r = await get("/api/terminal"); sessions = r.sessions;
    if (active && !sessions.find((s) => s.id === active)) active = null;
    if (!active && sessions.length) show(Number(sessionStorage.getItem("jarvis_term")) && sessions.find((s) => s.id === Number(sessionStorage.getItem("jarvis_term"))) ? Number(sessionStorage.getItem("jarvis_term")) : sessions[0].id);
    drawTabs();
  }

  function drawTabs() {
    set(tabs, sessions.map((s) => h("button", { class: `tab ${s.id === active ? "active" : ""}`, onclick: () => show(s.id), title: s.owner === "ai" ? "JARVIS's own terminal – the AI works here, never in your tabs" : "" }, `${s.owner === "ai" ? "◆ " : ""}${s.title}${s.alive ? "" : " (ended)"}`)),
      btn("+ New terminal", newTerm, "sm primary"));
    const s = sessions.find((x) => x.id === active);
    set(info, s ? `pid ${s.pid} · cwd ${s.cwd} · ${s.alive ? `running: ${s.foreground || "?"}` : `exited ${s.exit_code}`}` : "No terminal open.");
  }

  async function newTerm() {
    const def = (await get("/api/settings").catch(() => ({ preferences: {} }))).preferences.terminal_default_cwd || "~";
    const f = await form("New terminal", [{ name: "cwd", label: "Working directory", value: def }], "Open");
    if (!f) return;
    try { const s = await post("/api/terminal", { cwd: f.cwd || null }); await refresh(); show(s.id); }
    catch (e) { toast({ title: "Cannot open terminal", body: e.message, level: "error" }, 9000); }
  }

  const act = {
    interrupt: async () => { if (active) await post(`/api/terminal/${active}/interrupt`).catch((e) => toast({ title: "Interrupt failed", body: e.message, level: "error" })); open.get(active)?.term.focus(); },
    copy: () => { const e = open.get(active); if (e) { copySel(e.term); e.term.focus(); } },
    paste: () => { const e = open.get(active); if (e) { pasteInto(e.term); e.term.focus(); } },
    clear: () => { const e = open.get(active); if (e) { e.term.clear(); e.term.focus(); } },
    close: async () => {
      if (!active) return; const id = active;
      const sess = sessions.find((x) => x.id === id);
      if (sess?.alive && sess.foreground && !["bash", "zsh", "sh", "fish"].includes(sess.foreground) && !confirm(`“${sess.foreground}” is still running in this terminal. Close it anyway?`)) return; try { await del(`/api/terminal/${id}`); } catch {} const e = open.get(id); if (e) { e.ws.close(); e.term.dispose(); e.el.remove(); open.delete(id); } active = null; await refresh(); },
    diagnose: async () => {
      if (!active) return;
      const d = await get(`/api/terminal/${active}/diagnose`).catch((e) => ({ found: false, note: e.message }));
      open.get(active)?.term.focus();
      set(diag, card("Error diagnosis of the recent output", d.found ? h("div", { class: "col" }, d.errors.map((x) => h("div", { class: "col", style: { borderTop: "1px solid var(--line)", paddingTop: "6px" } },
        h("pre", { class: "out" }, x.line), x.likely_cause ? h("div", {}, h("b", {}, "Likely cause: "), x.likely_cause) : h("div", { class: "muted" }, "No known explanation for this message – read it above."),
        x.suggestion ? h("div", {}, h("b", {}, "Fix: "), x.suggestion) : null, x.retry_safe != null ? pill(x.retry_safe ? "retry is safe" : "check before retrying", x.retry_safe ? "ok" : "warn") : null))) : empty(d.note || "No errors found.")));
    },
  };

  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Terminal"), h("div", { class: "sub" }, "Real shell sessions on this machine. Interactive programs, sudo prompts and long-running processes all work.")),
    h("div", { class: "actions" }, btn("Copy", act.copy, "sm"), btn("Paste", act.paste, "sm"), btn("Clear", act.clear, "sm"), btn("Ctrl+C", act.interrupt, "sm"), btn("Diagnose output", act.diagnose, "sm"), btn("Close terminal", act.close, "sm danger"))),
    tabs, host, info, diag, h("div", { class: "muted", style: { fontSize: "12px" } }, "Type directly in the terminal – history is your shell's own (↑ ↓, Ctrl+R). sudo asks for your password here (typed straight to the shell, never stored by JARVIS). Copy: Ctrl+Shift+C · Paste: Ctrl+Shift+V. The ◆ JARVIS (AI) tab is where the assistant works, so it never interferes with yours. The ■ STOP button sends Ctrl+C to every running program."));
  await refresh();
  const onResize = () => { const e = open.get(active); if (e) try { e.fit.fit(); } catch {} };
  window.addEventListener("resize", onResize);
  const ro = new ResizeObserver(onResize); ro.observe(host);
  const poll = poller(() => refresh().catch(() => {}), 5000); poll.start();
  return lifecycle(() => { poll.stop(); ro.disconnect(); window.removeEventListener("resize", onResize); open.forEach((e) => { e.ws.close(); e.term.dispose(); }); open.clear(); },
    { onShow: () => { poll.start(); requestAnimationFrame(() => { onResize(); open.get(active)?.term.focus(); }); }, onHide: poll.stop });
}
