// JARVIS service worker: caches the app shell for fast start / offline shell.
// API calls and the WebSocket are never cached – live data always comes from the core.
const CACHE = "jarvis-shell-v38";
const SHELL = ["/", "/static/css/app.css", "/static/js/app.js", "/static/js/api.js", "/static/js/ui.js", "/static/js/views.js",
  "/static/js/voice.js", "/static/js/evolution.js", "/static/js/modules.js", "/static/js/command.js", "/static/js/aimodels.js", "/static/js/sideapps.js", "/static/js/faceid.js", "/static/js/google.js", "/static/js/sysctl.js", "/static/js/network.js", "/static/js/commander.js", "/static/js/editor.js", "/static/js/devstudio.js", "/static/js/security.js", "/static/js/dbmanager.js", "/static/js/automation.js", "/static/js/media.js", "/static/js/mobile.js",
  "/static/js/cyber.js", "/static/js/osint.js", "/static/js/github.js", "/static/js/registry.js", "/static/js/forensics.js", "/static/js/threat.js", "/static/js/aidev.js", "/static/js/research.js", "/static/js/perf.js", "/static/js/perfmon.js", "/static/js/hub.js", "/static/js/lifecycle.js", "/static/js/vpn.js", "/static/js/trading.js", "/static/js/tradinggame.js", "/static/js/jarvis3d.js", "/static/js/citylayout.js", "/static/js/citysim.js", "/static/js/citydialogue.js", "/static/js/citylife.js", "/static/js/cityenv.js", "/static/js/icons.js", "/static/js/citysettings.js", "/static/js/cityaudio.js", "/static/js/operations.js", "/static/js/agentnet.js", "/static/js/intel.js", "/static/js/remote.js", "/static/js/workflows.js", "/static/js/tor.js", "/static/css/theme.css", "/static/js/tradingcity.js", "/static/js/tradingcity_ui.js", "/static/js/charts.js", "/static/js/providers.js", "/static/vendor/three/three.module.min.js", "/static/vendor/three/three.core.min.js", "/static/vendor/three/OrbitControls.js", "/static/js/discord.js", "/static/js/terminal.js", "/static/js/monitor.js", "/static/js/city.js", "/static/js/mic.js", "/static/js/privacy.js", "/static/js/vpnnm.js", "/static/js/voicepage.js", "/static/js/discovery.js", "/static/js/downloads.js", "/static/css/hub.css",
  "/static/css/command.css", "/static/icons/jarvis.svg", "/static/icons/jarvis-192.png", "/manifest.webmanifest"];

self.addEventListener("install", (e) => { e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())); });
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/") || url.pathname === "/ws") return;
  // network first (always fresh after updates), fall back to cache when offline
  e.respondWith(fetch(e.request).then((r) => {
    if (r.ok) { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); }
    return r;
  }).catch(() => caches.match(e.request).then((m) => m || caches.match("/"))));
});

// Web Push from the Mobile Command Centre (approval requests). The payload is encrypted end to end; the push service
// only relays it. Tapping the notification opens (or focuses) JARVIS on the page it names.
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.title || "JARVIS", {
    body: d.body || "", tag: d.tag, data: { url: d.url || "/" }, icon: "/static/icons/jarvis-192.png", badge: "/static/icons/jarvis-192.png" }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL(e.notification.data?.url || "/", self.location.origin).href;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(async (cs) => {
    for (const c of cs) {
      if (new URL(c.url).origin === self.location.origin) { await c.focus(); try { await c.navigate(url); } catch { /* focused is enough */ } return; }
    }
    return self.clients.openWindow(url);
  }));
});
