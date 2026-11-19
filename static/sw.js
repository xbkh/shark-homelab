// Caches the console shell so it opens instantly. Data and consoles are never cached.
const CACHE = "shark-shell-v3";
const SHELL = ["/", "/styles.css", "/app.js", "/console.js", "/favicon.svg", "/display.woff2", "/body.woff2"];
self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)));
  self.skipWaiting();
});
self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)))));
  self.clients.claim();
});
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.pathname.startsWith("/api/") || url.pathname.startsWith("/ws/") || url.pathname.startsWith("/vendor/")) return;
  event.respondWith(fetch(event.request).then((reply) => {
    const copy = reply.clone();
    caches.open(CACHE).then((cache) => cache.put(event.request, copy));
    return reply;
  }).catch(() => caches.match(event.request)));
});
