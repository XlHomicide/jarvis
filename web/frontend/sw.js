// JARVIS service worker: caches the app shell for fast start / offline shell.
// API calls and the WebSocket are never cached – live data always comes from the core.
const CACHE = "jarvis-shell-v20";
const SHELL = ["/", "/static/css/app.css", "/static/js/app.js", "/static/js/api.js", "/static/js/ui.js", "/static/js/views.js",
  "/static/js/voice.js", "/static/js/evolution.js", "/static/js/modules.js", "/static/js/command.js", "/static/js/aimodels.js", "/static/js/sideapps.js", "/static/js/faceid.js", "/static/js/google.js", "/static/js/sysctl.js", "/static/js/network.js", "/static/js/commander.js", "/static/js/editor.js", "/static/js/devstudio.js", "/static/js/security.js", "/static/js/dbmanager.js", "/static/js/automation.js", "/static/js/media.js",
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
