// JARVIS HUD bootstrap: authentication, boot sequence, layout, routing.
import { auth, connect, get, on, post, disconnect } from "./api.js";
import { store } from "./store.js";
import { h, clear, icon, $ } from "./util.js";
import { Reactor } from "./hud/reactor.js";
import { runBoot, runShutdown } from "./hud/boot.js";
import { openNotifications, toast, confirmDialog } from "./ui/overlays.js";

const VIEWS = [
  { id: "command", label: "Command", icon: "command", load: () => import("./views/command.js"), mobile: true },
  { id: "system", label: "System", icon: "system", load: () => import("./views/system.js"), mobile: true },
  { id: "bots", label: "Bots", icon: "bots", load: () => import("./views/bots.js"), mobile: true },
  { id: "projects", label: "Projects", icon: "projects", load: () => import("./views/projects.js"), owner: true },
  { id: "files", label: "Files", icon: "files", load: () => import("./views/files.js"), owner: true },
  { id: "terminal", label: "Command centre", icon: "terminal", load: () => import("./views/terminal.js"), owner: true },
  { id: "tasks", label: "Tasks", icon: "tasks", load: () => import("./views/tasks.js"), mobile: true },
  { id: "memory", label: "Memory", icon: "memory", load: () => import("./views/memory.js"), owner: true },
  { id: "plugins", label: "Integrations", icon: "plugins", load: () => import("./views/plugins.js"), owner: true },
  { id: "security", label: "Security", icon: "security", load: () => import("./views/security.js"), owner: true },
  { id: "updates", label: "Updates", icon: "updates", load: () => import("./views/updates.js"), owner: true },
  { id: "settings", label: "Settings", icon: "settings", load: () => import("./views/settings.js"), owner: true },
];

let mainEl, railEl, mobileEl, cleanup = null, currentView = null;

export function applyAppearance(a) {
  if (!a) return;
  const root = document.documentElement;
  root.dataset.theme = a.theme || "stark";
  root.dataset.motion = a.reduce_motion || !a.animations ? "reduce" : "full";
  document.body.classList.toggle("compact", !!a.compact);
  const defaults = { stark: "#19e6ff", "mark-vii": "#ff4a4a", arctic: "#c4ecff", stealth: "#7dffb4" };
  if (a.accent && /^#[0-9a-f]{6}$/i.test(a.accent) && a.accent.toLowerCase() !== (defaults[a.theme] || "#19e6ff")) {
    const n = parseInt(a.accent.slice(1), 16);
    root.style.setProperty("--accent", a.accent);
    root.style.setProperty("--accent-rgb", `${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}`);
  } else { root.style.removeProperty("--accent"); root.style.removeProperty("--accent-rgb"); }
  try { localStorage.setItem("jarvis.appearance", JSON.stringify(a)); } catch { /* ignore */ }
}

function pill(id, text) { return h("span", { class: "pill", id }, h("span", { class: "dot" }), text); }
function setPill(id, cls, text, title = "") {
  const el = document.getElementById(id);
  if (!el) return;
  el.className = `pill ${cls}`;
  el.lastChild.textContent = text;
  el.title = title;
}

function buildShell() {
  const brandCanvas = h("canvas");
  const clock = h("div", { class: "clock" });
  const bell = h("button", { class: "icon-btn", title: "Notifications", onclick: () => { openNotifications(); } }, icon("bell"), h("span", { class: "badge hidden" }, "0"));
  const autoSwitch = h("input", { type: "checkbox", checked: true });
  const estop = h("button", { class: "estop", title: "Emergency stop: halt all automation" }, icon("stop"), h("span", { class: "lbl" }, "Stop"));
  const power = h("button", { class: "icon-btn power-btn", title: "Shut down JARVIS" }, icon("power"));
  railEl = h("nav", { class: "rail", "aria-label": "Main" });
  mobileEl = h("nav", { class: "mobile-tabs", "aria-label": "Main" });
  mainEl = h("main", { class: "main", id: "main" });
  const app = h("div", { id: "app" },
    h("header", { class: "topbar" },
      h("div", { class: "brand", onclick: () => (location.hash = "#command") }, brandCanvas, h("div", {}, h("div", { class: "brand-name" }, "JARVIS"), h("div", { class: "brand-sub" }, "Personal AI OS"))),
      h("div", { class: "pills" }, pill("pill-link", "Link"), pill("pill-ai", "AI"), pill("pill-voice", "Voice"), pill("pill-desktop", "Desktop"), pill("pill-agents", "Agents")),
      clock,
      h("div", { class: "top-actions" },
        store.isOwner() ? h("label", { class: "switch", title: "Global automation switch (off = read-only)" }, autoSwitch, h("span", { class: "track" }), h("span", { class: "lbl" }, "Auto")) : null,
        bell, store.isOwner() ? power : null, estop)),
    h("div", { class: "body" }, railEl, mainEl, mobileEl));
  document.body.prepend(app);
  new Reactor(brandCanvas, { mini: true });

  const tick = () => {
    const d = new Date();
    clock.innerHTML = `${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}<small>${d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" }).toUpperCase()}</small>`;
  };
  tick(); setInterval(tick, 10000);

  const views = VIEWS.filter((v) => !v.owner || store.isOwner());
  for (const v of views) {
    railEl.append(h("button", { class: "nav-btn", dataset: { view: v.id }, onclick: () => (location.hash = `#${v.id}`), "aria-label": v.label }, icon(v.icon), h("span", { class: "tip" }, v.label)));
  }
  railEl.append(h("div", { class: "spacer" }));
  const mobileViews = views.filter((v) => v.mobile).slice(0, 4);
  for (const v of mobileViews) mobileEl.append(h("button", { class: "nav-btn", dataset: { view: v.id }, onclick: () => (location.hash = `#${v.id}`), "aria-label": v.label }, icon(v.icon), h("span", { class: "tip" }, v.label)));
  mobileEl.append(h("button", { class: "nav-btn", "aria-label": "More", onclick: () => moreMenu(views.filter((v) => !mobileViews.includes(v))) }, icon("more")));

  estop.addEventListener("click", async () => {
    if (store.emergency) {
      if (!store.isOwner()) { toast("Emergency stop active", "Resume from the laptop.", "warning"); return; }
      if (await confirmDialog({ title: "Resume operations", body: "Lift the emergency stop and allow automation again?", confirmText: "Resume" })) await post("/api/security/resume");
      return;
    }
    await post("/api/security/emergency-stop").catch((e) => toast("Failed", e.message, "error"));
  });
  autoSwitch.addEventListener("change", async () => {
    try { await post("/api/security/automation", { enabled: autoSwitch.checked }); toast(autoSwitch.checked ? "Automation enabled" : "Automation disabled", autoSwitch.checked ? "" : "JARVIS is now read-only.", autoSwitch.checked ? "success" : "warning"); }
    catch (e) { autoSwitch.checked = !autoSwitch.checked; toast("Failed", e.message, "error"); }
  });
  power.addEventListener("click", async () => {
    if (!(await confirmDialog({ title: "Shut down JARVIS", body: "Stop the JARVIS backend? Managed bots will be stopped. Start it again from the desktop shortcut.", confirmText: "Shut down", danger: true }))) return;
    try { await post("/api/system/shutdown"); } catch { /* connection may drop */ }
    disconnect();
    await runShutdown();
  });

  const updatePills = () => {
    setPill("pill-link", store.connected ? "ok" : "err", store.connected ? (store.isOwner() ? "Link · local" : "Link · remote") : "Link lost");
    const ai = store.health?.subsystems?.ai;
    setPill("pill-ai", store.ai?.configured ? (ai?.status === "ok" ? "ok" : "warn") : "err", store.ai?.configured ? `AI · ${store.ai.model}` : "AI · offline", ai?.detail || "");
    const vs = store.voice?.state || "off";
    setPill("pill-voice", vs === "listening" || vs === "speaking" ? "busy" : vs === "error" ? "err" : vs === "off" ? "" : "ok", `Voice · ${vs.replace("_", " ")}`, store.voice?.detail || "");
    const ds = store.health?.subsystems?.desktop;
    setPill("pill-desktop", ds?.status === "ok" ? "ok" : ds?.status === "degraded" ? "warn" : "err", "Desktop", ds?.detail || "");
    const active = [...store.agents.values()].filter((a) => ["thinking", "acting", "waiting_approval"].includes(a.state)).length;
    setPill("pill-agents", active ? "busy" : "ok", `Agents · ${active ? active + " active" : store.agents.size}`);
    estop.classList.toggle("active", store.emergency);
    estop.querySelector(".lbl").textContent = store.emergency ? "Stopped" : "Stop";
    autoSwitch.checked = store.health?.automation_enabled ?? true;
    const unread = store.notifications.filter((n) => !n.read).length;
    const badge = bell.querySelector(".badge");
    badge.textContent = unread > 99 ? "99+" : String(unread);
    badge.classList.toggle("hidden", !unread);
  };
  for (const ev of ["store.reset", "store.connection", "store.voice", "store.agents", "store.emergency", "store.notifications"]) on(ev, updatePills);
  on("system.automation", (d) => { if (store.health) store.health.automation_enabled = d.enabled; updatePills(); });
  document.addEventListener("jarvis:notif", updatePills);
  on("system.shutdown", async () => { disconnect(); await runShutdown("JARVIS OFFLINE"); });
  updatePills();
}

function moreMenu(views) {
  const ov = h("div", { class: "overlay", onclick: (e) => { if (e.target === ov) ov.remove(); } }, h("section", { class: "panel modal" },
    h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, "More")),
    h("div", { class: "panel-body" }, h("div", { class: "app-grid" }, views.map((v) => h("div", { class: "app-tile", onclick: () => { location.hash = `#${v.id}`; ov.remove(); } },
      h("div", { class: "ini" }, icon(v.icon)), v.label))))));
  document.body.append(ov);
}

async function route() {
  const id = (location.hash.replace("#", "").split("/")[0]) || "command";
  const view = VIEWS.find((v) => v.id === id && (!v.owner || store.isOwner())) || VIEWS[0];
  if (currentView === view.id && id !== "settings") return;
  currentView = view.id;
  document.querySelectorAll(".nav-btn[data-view]").forEach((b) => b.classList.toggle("active", b.dataset.view === view.id));
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  const container = view.id === "command" ? h("div", { style: { height: "100%" } }) : h("div", { class: "view" });
  clear(mainEl, container);
  try {
    const mod = await view.load();
    cleanup = mod.render(container) || null;
  } catch (e) {
    console.error(e);
    clear(container, h("div", { class: "callout err" }, `Failed to load ${view.label}: ${e.message}`));
  }
}

function lockScreen(reason = "") {
  const code = h("input", { type: "text", placeholder: "ABCD-EFGH", autocomplete: "one-time-code", style: { fontFamily: "var(--font-mono)", letterSpacing: ".2em", textTransform: "uppercase" } });
  const name = h("input", { type: "text", value: /iPhone/.test(navigator.userAgent) ? "iPhone" : (/iPad/.test(navigator.userAgent) ? "iPad" : "Device") });
  const msg = h("div");
  const local = ["127.0.0.1", "localhost", "[::1]"].includes(location.hostname);
  const el = h("div", { class: "lock" }, h("section", { class: "panel" },
    h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, "JARVIS · secure link")),
    h("div", { class: "panel-body", style: { display: "grid", gap: "12px" } },
      reason ? h("div", { class: "callout warn" }, reason) : null,
      local ? h("div", { class: "callout" }, "On the laptop, open JARVIS with the desktop shortcut or run ", h("code", {}, "jarvis ui"), " — it signs you in automatically.") : null,
      h("div", { class: "dim" }, "To link this device, open Security → Remote devices → “Pair new device” on the laptop and enter the code shown."),
      h("label", { class: "field" }, h("span", {}, "Pairing code"), code),
      h("label", { class: "field" }, h("span", {}, "Device name"), name), msg,
      h("button", { class: "btn primary", onclick: async () => {
        try {
          const r = await fetch("/api/auth/pair/complete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code: code.value, device_name: name.value }) });
          const d = await r.json();
          if (!r.ok) throw new Error(d.detail || "pairing failed");
          auth.set(d.token);
          location.reload();
        } catch (e) { clear(msg, h("div", { class: "callout err" }, e.message)); }
      } }, "Pair this device"))));
  document.body.append(el);
  // a token link opened while the lock screen is showing is a same-document navigation: re-initialise
  window.addEventListener("hashchange", () => { if (/token=/.test(location.hash)) location.reload(); });
}

async function start() {
  try {
    const a = JSON.parse(localStorage.getItem("jarvis.appearance") || "null");
    if (a) applyAppearance(a);
  } catch { /* ignore */ }
  if (!auth.init()) { lockScreen(); return; }
  const statusPromise = get("/api/status");
  let status;
  const animate = (() => { try { const a = JSON.parse(localStorage.getItem("jarvis.appearance") || "null"); return a ? a.boot_animation !== false : true; } catch { return true; } })();
  try {
    status = await runBoot(statusPromise, { animate: animate && !sessionStorage.getItem("jarvis.booted") });
  } catch (e) {
    if (e.status === 401) { auth.clear(); lockScreen("This device's access token is invalid or was revoked."); return; }
    document.body.append(h("div", { class: "lock" }, h("section", { class: "panel" }, h("div", { class: "panel-body" }, h("div", { class: "callout err" }, `Cannot reach JARVIS: ${e.message}`),
      h("button", { class: "btn", style: { marginTop: "10px" }, onclick: () => location.reload() }, "Retry")))));
    return;
  }
  try { sessionStorage.setItem("jarvis.booted", "1"); } catch { /* ignore */ }
  store.principal = status.principal;
  store.health = status;
  store.ai = status.ai;
  buildShell();
  on("hello", (d) => { if (d.appearance) applyAppearance(d.appearance); });
  on("auth.required", () => { auth.clear(); disconnect(); if (!$(".lock")) lockScreen("Session expired or access revoked."); });
  connect();
  window.addEventListener("hashchange", route);
  route();
  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
      e.preventDefault();
      if (currentView !== "command") location.hash = "#command";
      setTimeout(() => import("./views/command.js").then((m) => m.focusChat()), 60);
    }
  });
}

start();
