// Service worker: caches the static HUD shell so the PWA opens instantly. API calls are never cached.
const CACHE = "jarvis-shell-v3";
const SHELL = ["/", "/index.html", "/css/jarvis.css", "/js/app.js", "/js/api.js", "/js/util.js", "/js/store.js",
  "/js/hud/reactor.js", "/js/hud/boot.js", "/js/ui/chat.js", "/js/ui/panels.js", "/js/ui/overlays.js", "/js/voice-client.js",
  "/js/views/command.js", "/js/views/common.js", "/manifest.webmanifest", "/assets/icons/icon.svg",
  "/assets/fonts/rajdhani-500.woff2", "/assets/fonts/rajdhani-600.woff2", "/assets/fonts/rajdhani-700.woff2"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/") || url.pathname === "/ws") return;
  // network-first so updates arrive immediately; cache as offline fallback
  e.respondWith(fetch(e.request).then((res) => {
    if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); }
    return res;
  }).catch(() => caches.match(e.request).then((r) => r || caches.match("/index.html"))));
});
