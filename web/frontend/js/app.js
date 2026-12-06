// JARVIS shell: auth, navigation, live status, routing.
import { api, bus, connect, disconnect, get, hasToken, isDesktop, post, setToken, clearToken } from "./api.js";
import { h, toast } from "./ui.js";
import { views } from "./views.js";
import { voice } from "./voice.js";

const NAV = [
  ["command", "◎", "Command Centre"], ["dashboard", "◉", "Dashboard"], ["chat", "✦", "Chat"], ["approvals", "⚑", "Approvals"],
  ["tasks", "☑", "Tasks & Notes"], ["calendar", "▦", "Calendar"], ["briefing", "☀", "Briefing"],
  ["files", "▤", "Files"], ["system", "⌁", "System"], ["diagnostics", "✚", "Diagnostics"],
  ["agents", "⬡", "Agents"], ["evolution", "⧉", "Evolution"], ["modules", "▣", "Modules"], ["sideapps", "▤", "Side Applications"], ["memory", "◈", "Memory"], ["market", "↗", "Markets & News"],
  ["calls", "☏", "Calls"], ["notifications", "◔", "Notifications"], ["updates", "⟳", "Updates"],
  ["settings", "⚙", "Settings"],
];

const state = { me: null, counts: { approvals: 0, notifications: 0 }, connected: false, current: null, cleanup: null, apps: null };
const MY_KIND = isDesktop ? "desktop" : "remote";
const NAME = Object.fromEntries(NAV.map(([k, , l]) => [k, l]));

// ------------------------------------------------------------------ on-demand navigation (no permanent sidebar)
function navEl() { return document.getElementById("nav"); }
function setNav(open) {
  const nav = navEl(); if (!nav) return;
  nav.classList.toggle("open", open); nav.setAttribute("aria-hidden", open ? "false" : "true");
  document.getElementById("navScrim")?.classList.toggle("show", open);
  if (open) nav.querySelector("a.active, a[data-view]")?.focus({ preventScroll: true });
}
function toggleNav() { setNav(!navEl()?.classList.contains("open")); }
function goApp(route) { setNav(false); if (location.hash !== `#/${route}`) location.hash = `#/${route}`; else route && window.dispatchEvent(new HashChangeEvent("hashchange")); }
const app = document.getElementById("app");

function bootDone() {
  const b = document.getElementById("boot");
  b.classList.add("out"); setTimeout(() => b.remove(), 700);
  app.hidden = false;
}

// ------------------------------------------------------------------ auth screens
async function authScreen() {
  disconnect();
  const st = await get("/api/auth/state").catch(() => ({ setup_required: false }));
  const setup = st.setup_required;
  const user = h("input", { class: "input", placeholder: "Username", autocomplete: "username", value: setup ? "owner" : "" });
  const pass = h("input", { class: "input", type: "password", placeholder: setup ? "Choose a password (10+ chars)" : "Password",
                            autocomplete: setup ? "new-password" : "current-password" });
  const err = h("div", { class: "muted", style: { minHeight: "20px", color: "var(--err)" } });
  const go = async (e) => {
    e?.preventDefault(); err.textContent = "";
    try {
      const r = await api(setup ? "/api/auth/setup" : "/api/auth/login", { method: "POST", body: { username: user.value.trim(), password: pass.value } });
      setToken(r.token); start();
    } catch (ex) { err.textContent = ex.message; }
  };
  app.replaceChildren(h("div", { class: "login" }, h("form", { class: "card col", onsubmit: go },
    h("div", { class: "reactor" }, h("div", { class: "ring r1" }), h("div", { class: "ring r2" }), h("div", { class: "ring r3" }), h("div", { class: "core" })),
    h("h1", {}, "JARVIS"), h("div", { class: "muted" }, setup ? "Create the owner account" : "Secure remote access"),
    user, pass, err, h("button", { class: "btn primary", type: "submit" }, setup ? "Create account" : "Unlock"),
    setup && !st.local ? h("div", { class: "muted" }, "First-time setup must be completed on the JARVIS computer.") : null)));
  app.style.display = "block";
  bootDone();
}

// ------------------------------------------------------------------ shell
function shell() {
  app.style.display = "";
  const nav = h("nav", { class: "nav", id: "nav" },
    h("div", { class: "brand" }, h("div", { class: "reactor small", id: "navReactor" }, h("div", { class: "ring r1" }), h("div", { class: "ring r2" }), h("div", { class: "ring r3" }), h("div", { class: "core" })),
      h("div", {}, h("b", {}, "JARVIS"), h("small", {}, isDesktop ? "Desktop · Kali" : "Remote access"))),
    h("div", { id: "navList", class: "nav-list" }, NAV.map(([key, ico, label]) => h("a", { href: `#/${key}`, "data-view": key },
      h("span", { class: "ico" }, ico), label, h("span", { class: "badge", id: `badge-${key}`, hidden: true })))),
    h("div", { class: "spacer" }),
    h("div", { class: "conn" }, h("span", { class: "dot", id: "connDot" }), h("span", { id: "connText" }, "Connecting…")),
    !isDesktop ? h("a", { href: "#", onclick: async (e) => { e.preventDefault(); await post("/api/auth/logout").catch(() => {}); clearToken(); authScreen(); } },
      h("span", { class: "ico" }, "⏻"), "Sign out") : null);
  nav.setAttribute("aria-hidden", "true");
  const bar = h("div", { class: "mobile-bar topbar" },
    h("button", { class: "btn icon", id: "navToggle", title: "Navigation (or say \u201copen the sidebar\u201d)", "aria-label": "Show navigation", onclick: toggleNav }, "☰"),
    h("b", {}, "JARVIS"), h("span", { class: "app-title", id: "appTitle" }),
    h("div", { class: "right" },
      h("button", { class: "btn sm serious-pill", id: "seriousPill", title: "Serious Mode – click for settings (or say \u201cSerious Mode\u201d / \u201cNormal Mode\u201d)",
        onclick: () => { goApp("settings"); setTimeout(() => document.getElementById("seriousCard")?.scrollIntoView({ behavior: "smooth" }), 600); } }, "Normal mode"),
      h("button", { class: "btn sm", id: "backToAssistant", hidden: true, title: "Return to the main assistant", onclick: () => goApp("command") }, "◎ Assistant"),
      h("a", { href: "#/approvals", class: "btn sm", id: "mApprovals", hidden: true }, "⚑ ", h("span", {})),
      h("span", { class: "dot", id: "mConn" })));
  const scrim = h("div", { class: "nav-scrim", id: "navScrim", onclick: () => setNav(false) });
  const main = h("main", { id: "main" });
  app.replaceChildren(nav, scrim, h("div", { class: "stage" }, bar, main));
  nav.addEventListener("click", (e) => { if (e.target.closest("a[data-view]")) setNav(false); });
  loadApps();
  refreshSerious();
}

// Serious Mode indicator: always visible in the top bar, on the desktop and the phone
async function refreshSerious(st) {
  try { st = st || await get("/api/ai/serious/state"); } catch { return; }
  const b = document.getElementById("seriousPill"); if (!b) return;
  b.classList.toggle("on", !!st.on);
  document.body.classList.toggle("serious", !!st.on);
  b.textContent = st.on ? "◆ SERIOUS MODE" : (st.mission ? "Normal · build running" : "Normal mode");
  if (st.mission) b.title = `Build mission #${st.mission.id} (${st.mission.title}) is ${st.mission.status} – it runs in the Serious configuration`;
}

// The navigation lists the applications from the shared registry (GET /api/ui/apps), grouped; the built-in list is the fallback.
async function loadApps() {
  try {
    const apps = await get("/api/ui/apps"); state.apps = apps;
    const list = document.getElementById("navList"); if (!list) return;
    const groups = {};
    apps.forEach((a) => (groups[a.group] ||= []).push(a));
    const seen = new Set();
    list.replaceChildren(...Object.entries(groups).flatMap(([g, items]) => [h("div", { class: "nav-group" }, g),
      ...items.filter((a) => { const k = a.route + a.name; if (seen.has(k)) return false; seen.add(k); return true; }).map((a) =>
        h("a", { href: `#/${a.route}`, "data-view": a.route, title: a.description },
          h("span", { class: "ico" }, a.icon), a.name, h("span", { class: "badge", id: a.id === "ai-models" ? undefined : `badge-${a.route}`, hidden: true })))]));
    refreshCounts();
    const key = state.current; document.querySelectorAll(".nav a[data-view]").forEach((x) => x.classList.toggle("active", x.dataset.view === key));
    const t = document.getElementById("appTitle"); const nm = apps.find((a) => a.route === key && a.id !== "ai-models")?.name;
    if (t && key !== "command" && nm) t.textContent = nm;
  } catch {}
}

function setBadge(key, n, cls = "") {
  const b = document.getElementById(`badge-${key}`); if (!b) return;
  b.hidden = !n; b.textContent = n; b.className = `badge ${cls}`;
  if (key === "approvals") { const m = document.getElementById("mApprovals"); if (m) { m.hidden = !n; m.lastChild.textContent = n; } }
}

async function refreshCounts() {
  try {
    const s = await get("/api/status");
    state.counts.approvals = s.pending_approvals; state.counts.notifications = s.unread_notifications;
    setBadge("approvals", s.pending_approvals, "warn"); setBadge("notifications", s.unread_notifications);
  } catch {}
}

function route() {
  const key = (location.hash.replace(/^#\//, "") || "command").split("?")[0];
  const view = views[key] || views.command;
  document.querySelectorAll(".nav a[data-view]").forEach((a) => a.classList.toggle("active", a.dataset.view === key));
  const appName = (state.apps || []).find((a) => a.route === key && a.id !== "ai-models")?.name || NAME[key] || "";
  const t = document.getElementById("appTitle"); if (t) t.textContent = key === "command" ? "" : appName;
  const back = document.getElementById("backToAssistant"); if (back) back.hidden = key === "command";
  if (hasToken() || isDesktop) post("/api/ui/state", { route: key }).catch(() => {});
  if (state.cleanup) { try { state.cleanup(); } catch {} state.cleanup = null; }
  const main = document.getElementById("main");
  const root = h("div", { class: "view" });
  main.replaceChildren(root); main.scrollTop = 0;
  state.current = key;
  Promise.resolve(view(root, { me: state.me })).then((cleanup) => { if (typeof cleanup === "function") state.cleanup = cleanup; })
    .catch((e) => root.append(h("div", { class: "card" }, h("h3", {}, "Error"), e.message)));
}

async function start() {
  if (!hasToken() && !isDesktop) return authScreen();
  try { state.me = await get("/api/me"); }
  catch (e) { if (e.status === 401) return authScreen(); toast({ title: "JARVIS core unreachable", body: e.message, level: "error" }, 15000); setTimeout(start, 3000); return; }
  shell(); connect(); route(); refreshCounts(); bootDone();
}

// ------------------------------------------------------------------ global realtime handlers
bus.on("connection", (on) => {
  state.connected = on;
  const d = document.getElementById("connDot"), t = document.getElementById("connText"), m = document.getElementById("mConn");
  if (d) { d.className = `dot ${on ? "ok" : "err"}`; t.textContent = on ? "Core online" : "Reconnecting…"; }
  if (m) m.className = `dot ${on ? "ok" : "err"}`;
  if (on) refreshCounts();
});
bus.on("auth.required", () => { if (!isDesktop) authScreen(); });
bus.on("notification", (n) => {
  if (n.category !== "approval") toast(n);
  state.counts.notifications++; setBadge("notifications", state.counts.notifications);
  if (isDesktop && window.jarvisDesktop?.notify && document.hidden) window.jarvisDesktop.notify(n.title, n.body);
});
bus.on("approval.requested", (a) => {
  refreshCounts();
  toast({ title: `Approval needed #${a.id}`, body: `${a.agent}: ${a.action}`, level: "warning" }, 8000);
});
bus.on("approval.decided", refreshCounts);
bus.on("serious.mode", (d) => { refreshSerious(); toast({ title: d.on ? "Serious Mode ON" : "Normal Mode", body: d.on ? "Strongest models, maximum reasoning, independent reviews." : "Efficient everyday configuration restored." }); });
bus.on("connection", (on) => { if (on) refreshSerious(); });
bus.on("notifications.read", refreshCounts);
bus.on("toast", (t) => toast(t));
bus.on("voice.state", (s) => {
  const r = document.getElementById("navReactor"); if (!r) return;
  r.classList.toggle("listening", s === "listening"); r.classList.toggle("speaking", s === "speaking"); r.classList.toggle("thinking", s === "thinking");
});
window.addEventListener("hashchange", () => hasToken() || isDesktop ? route() : null);
// Voice / text navigation ("open File Commander", "hide sidebar", "close this application") – only on the device that asked.
bus.on("ui.command", (c) => {
  if (!c || c.client !== MY_KIND) return;
  if (c.action === "sidebar") setNav(!!c.visible);
  else if (c.action === "open" && c.route) goApp(c.route);
});
window.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && navEl()?.classList.contains("open")) { setNav(false); e.stopPropagation(); }
  else if ((e.ctrlKey || e.metaKey) && e.key === "\\") { e.preventDefault(); toggleNav(); }
});
window.jarvisDesktop?.onCommand?.((cmd) => {               // tray / global shortcut from Electron
  if (cmd === "voice") { location.hash = "#/chat"; setTimeout(() => bus.emit("voice.toggle"), 200); }
  else location.hash = `#/${cmd}`;
});
if ("serviceWorker" in navigator && !isDesktop && location.protocol === "https:") navigator.serviceWorker.register("/sw.js").catch(() => {});

start();
export { state, voice };
