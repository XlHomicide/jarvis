// JARVIS shell: auth, navigation, live status, routing.
import { api, bus, connect, disconnect, get, hasToken, isDesktop, post, setToken, clearToken } from "./api.js";
import { h, toast } from "./ui.js";
import { views } from "./views.js";
import { voice } from "./voice.js";
import * as perf from "./perf.js";

// Tabs kept mounted (never torn down) so revisiting one is instant – no re-fetch, no blank panel.
// Bounded: this machine has no swap, so unlimited mounted tabs is not an option; the least-recently
// visited is evicted (its cleanup actually called) once the cap is passed. See docs/… performance notes.
const MAX_MOUNTED_VIEWS = 8;
const PRELOAD_ROUTES = ["hub", "command", "dashboard"];


const state = { landing: "hub", me: null, counts: { approvals: 0, notifications: 0 }, connected: false, current: null, apps: null,
  views: new Map(), viewOrder: [] };               // route key -> { root, cleanup }; viewOrder is the LRU list
const MY_KIND = isDesktop ? "desktop" : "remote";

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

// Keyboard/viewport-aware sizing: --vvh is the *visible* viewport height (shrinks when the on-screen keyboard opens or
// the browser bar shows), so inputs and the chat composer are never hidden under the keyboard.
(function trackViewport() {
  const vv = window.visualViewport; if (!vv) return;
  let queued = false;
  const apply = () => { queued = false; document.documentElement.style.setProperty("--vvh", `${Math.round(vv.height)}px`); };
  // resize only (keyboard / browser bars). Never scroll the window from here: that fought the user's own scrolling.
  vv.addEventListener("resize", () => { if (!queued) { queued = true; requestAnimationFrame(apply); } });
  apply();
})();

function bootDone() {
  perf.markAppReady();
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
    h("div", { id: "navList", class: "nav-list" }),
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
      h("a", { href: "#/approvals", class: "btn sm", id: "mApprovals", hidden: true }, "⚑ ", h("span", {})),
      h("a", { href: "#/settings", class: "btn sm", id: "execPill", title: "Execution mode – click to change what JARVIS may run without asking" }, h("span", {}, "⚙"), h("span", { class: "lbl" }, " Manual approval")),
      h("button", { class: "btn sm danger", id: "emergencyStop", title: "Stop every background job, download and spoken reply right now",
        onclick: emergencyStop }, h("span", {}, "■"), h("span", { class: "lbl" }, " STOP")),
      h("span", { class: "dot", id: "mConn" })));
  const scrim = h("div", { class: "nav-scrim", id: "navScrim", onclick: () => setNav(false) });
  const main = h("main", { id: "main" });
  const backbar = h("div", { class: "backbar", id: "backbar", hidden: true },
    h("a", { class: "btn primary sm back-btn", href: "#/hub", id: "backToDashboard", "aria-label": "Back to dashboard" }, h("span", { class: "arrow" }, "←"), " BACK TO DASHBOARD"),
    h("span", { class: "backbar-title", id: "backbarTitle" }));
  app.replaceChildren(nav, scrim, h("div", { class: "stage" }, bar, backbar, main));
  nav.addEventListener("click", (e) => { if (e.target.closest("a[data-view]")) setNav(false); });
  loadApps();
  refreshSerious();
}

// Emergency stop: one click halts every background shell job, in-progress download and any speech JARVIS is
// generating or playing right now – always reachable, same as Serious Mode's indicator.
async function emergencyStop() {
  const btn = document.getElementById("emergencyStop");
  if (btn) btn.disabled = true;
  try {
    const r = await post("/api/emergency_stop");
    const parts = [];
    if (r.background_jobs_stopped) parts.push(`${r.background_jobs_stopped} job(s)`);
    if (r.downloads_cancelled) parts.push(`${r.downloads_cancelled} download(s)`);
    if (r.speech_stopped) parts.push("speech");
    toast({ title: "Emergency stop", body: parts.length ? `Stopped: ${parts.join(", ")}.` : "Nothing was running." });
  } catch (e) { toast({ title: "Emergency stop failed", body: e.message, level: "error" }, 9000); }
  finally { if (btn) btn.disabled = false; }
}

// Autonomous-execution indicator: shows whether any command categories are pre-approved (Settings → Execution preferences)
async function refreshExecMode() {
  const b = document.getElementById("execPill"); if (!b) return;
  try {
    const n = (await get("/api/execution-preferences")).filter((c) => c.auto_approved).length;
    b.querySelector(".lbl").textContent = n ? ` Autonomous · ${n} auto-approved` : " Manual approval";
    b.title = n ? `${n} command categories run without asking – click to review` : "Every change asks for approval – click to change";
    b.classList.toggle("on", n > 0);
  } catch {}
}
bus.on("connection", (on) => { if (on) refreshExecMode(); });
window.addEventListener("hashchange", () => setTimeout(refreshExecMode, 800));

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
  let apps = null;
  try { apps = await get("/api/ui/apps"); localStorage.setItem("jarvis_apps", JSON.stringify(apps)); }
  catch { try { apps = JSON.parse(localStorage.getItem("jarvis_apps") || "null"); } catch { apps = null; } }
  if (!apps) return;
  state.apps = apps;
  const list = document.getElementById("navList"); if (!list) return;
  const groups = {};
  apps.filter((a) => a.nav).forEach((a) => (groups[a.group] ||= []).push(a));
  list.replaceChildren(...Object.entries(groups).flatMap(([g, items]) => [h("div", { class: "nav-group" }, g),
    ...items.map((a) => h("a", { href: `#/${a.route}`, "data-view": a.route, title: a.description },
      h("span", { class: "ico" }, a.icon), a.name, h("span", { class: "badge", id: `badge-${a.route}`, hidden: true })))]));
  refreshCounts();
  const key = state.current; document.querySelectorAll(".nav a[data-view]").forEach((x) => x.classList.toggle("active", x.dataset.view === key));
  const t = document.getElementById("appTitle"); const nm = pageName(key);
  if (t && key !== "hub" && nm) t.textContent = nm;
  bus.emit("apps.loaded", apps);
}
const pageName = (route) => (state.apps || []).find((a) => a.route === route && a.nav)?.name || (state.apps || []).find((a) => a.route === route)?.name || "";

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

// Touch a route's place in the LRU order (most-recently-used at the end).
function touchLRU(key) {
  const i = state.viewOrder.indexOf(key);
  if (i >= 0) state.viewOrder.splice(i, 1);
  state.viewOrder.push(key);
}

// Evict least-recently-used mounted views past the cap – actually tears them down (cleanup + remove)
// so timers/listeners are freed, not just hidden, protecting this swapless machine's RAM.
function evictOverflow() {
  while (state.viewOrder.length > MAX_MOUNTED_VIEWS) {
    const victim = state.viewOrder.find((k) => k !== state.current);
    if (!victim) break;
    state.viewOrder.splice(state.viewOrder.indexOf(victim), 1);
    const entry = state.views.get(victim);
    if (entry) { try { entry.cleanup?.(); } catch {} entry.root.remove(); state.views.delete(victim); }
  }
}

// Mount a route in the background (used for startup preload) without making it visible.
function mountHidden(key) {
  if (state.views.has(key)) return;
  const view = views[key]; if (!view) return;
  const root = h("div", { class: "view" });
  root.hidden = true;
  document.getElementById("main")?.append(root);
  const entry = { root, cleanup: null };
  state.views.set(key, entry);
  touchLRU(key);
  Promise.resolve(view(root, { me: state.me })).then((cleanup) => { entry.cleanup = typeof cleanup === "function" ? cleanup : null; })
    .catch(() => { state.views.delete(key); root.remove(); });
}

function route() {
  const key = (location.hash.replace(/^#\//, "") || state.landing).split("?")[0];
  document.querySelectorAll(".nav a[data-view]").forEach((a) => a.classList.toggle("active", a.dataset.view === key));
  const appName = pageName(key);
  const t = document.getElementById("appTitle"); if (t) t.textContent = key === "hub" ? "" : appName;
  const back = document.getElementById("backbar"); if (back) back.hidden = key === "hub";
  document.body.classList.toggle("has-backbar", key !== "hub");
  const bt = document.getElementById("backbarTitle"); if (bt) bt.textContent = appName;
  if (hasToken() || isDesktop) post("/api/ui/state", { route: key }).catch(() => {});
  const main = document.getElementById("main");
  const prev = state.current && state.views.get(state.current);
  if (prev) { prev.root.hidden = true; try { prev.cleanup?.onHide?.(); } catch {} }   // kept mounted, not destroyed: instant to come back to
  perf.markStart("tab", key);
  const cached = state.views.get(key);
  if (cached) {                                      // already visited this session: show it instantly
    cached.root.hidden = false;
    state.current = key;
    touchLRU(key);
    try { cached.cleanup?.onShow?.(); } catch {}
    perf.markEnd("tab", key, { cached: true });
    return;
  }
  const view = views[key];
  if (!view) {                                       // a link to a page that does not exist: say so, go home – never show another page
    toast({ title: "Page not found", body: `There is no page “${key}”. Returning to the dashboard.`, level: "warning" }, 6000);
    location.replace("#/hub"); return;
  }
  const root = h("div", { class: "view" });
  main.append(root); main.scrollTop = 0;
  state.current = key;
  const entry = { root, cleanup: null };
  state.views.set(key, entry);
  touchLRU(key);
  Promise.resolve(view(root, { me: state.me }))
    .then((cleanup) => { entry.cleanup = typeof cleanup === "function" ? cleanup : null; perf.markEnd("tab", key, { cached: false }); })
    .catch((e) => { root.append(h("div", { class: "card" }, h("h3", {}, "Error"), e.message)); perf.markEnd("tab", key, { cached: false, error: true }); });
  evictOverflow();
}

// After the first screen is up, quietly mount the few most-used tabs in the background (staggered,
// never all at once – this machine has no swap) so switching to them is instant on the first real visit too.
function preloadCommonTabs() {
  let delay = 400;
  for (const key of PRELOAD_ROUTES) {
    if (key === state.current) continue;
    setTimeout(() => mountHidden(key), delay);
    delay += 600;
  }
}

async function start() {
  if (!hasToken() && !isDesktop) return authScreen();
  try { state.me = await get("/api/me"); }
  catch (e) { if (e.status === 401) return authScreen(); toast({ title: "JARVIS core unreachable", body: e.message, level: "error" }, 15000); setTimeout(start, 3000); return; }
  try { const lp = (await get("/api/settings")).preferences.landing_page; if (lp === "hub" || lp === "command") state.landing = lp; } catch { /* default start screen */ }
  shell(); connect(); route(); refreshCounts(); bootDone();
  setTimeout(preloadCommonTabs, 1500);   // after the real screen is already up and interactive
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
