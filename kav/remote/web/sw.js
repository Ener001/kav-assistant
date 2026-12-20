// Keeps the Kav app on the phone, so it still opens when the PC (which serves it) is off.
// Network first (an update on the PC shows up at once), the saved copy when the PC doesn't answer.
const CACHE = "kav-v9";
let downUntil = 0;                                // the PC just didn't answer: use the saved copy at once
const SHELL = ["/", "/static/app.js", "/static/offline.js", "/static/screen.js", "/static/vcall.js", "/static/worklet.js", "/static/icon.svg", "/manifest.webmanifest"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname === "/ws") return;
  const key = url.pathname;                       // app.js?v=13 and app.js are the same file here
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const saved = SHELL.includes(key) ? await cache.match(key) : null;
    if (saved && Date.now() < downUntil) return saved;
    try {
      // an unreachable PC over Tailscale can hang for a long time: give up after 3 s
      const stop = new AbortController(), t = saved && setTimeout(() => stop.abort(), 3000);
      const res = await fetch(e.request, { signal: stop.signal });
      clearTimeout(t);
      // the PC is on but Kav isn't running: Tailscale answers with its own 502 page
      if (saved && res.status >= 500) throw new Error("Kav isn't running");
      if (res.ok && SHELL.includes(key)) e.waitUntil(cache.put(key, res.clone()));
      return res;
    } catch (err) {
      if (!saved) throw err;
      downUntil = Date.now() + 10000;             // the rest of the page doesn't wait another 3 s each
      return saved;
    }
  })());
});
