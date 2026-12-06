/* AI.Voice PWA service worker.
 *
 * Strategy: network-first for the shell and every static asset, so a deploy is
 * visible on the next load without clearing anything; the cache is only an
 * offline fallback. API responses and audio are never cached at all.
 *
 * Cache name carries the release tag: bump it on every UI/voice change so the
 * activate step deletes the previous cache and no stale JS can survive.
 */
const CACHE = 'aivoice-v6.1.0-live-direction';
const SHELL = [
  '/',
  '/config.js',
  '/assets/styles.css',
  '/assets/app.js',
  '/assets/i18n-extra.js',
  '/assets/icons/icon-192.png',
  '/assets/icons/icon-512.png',
  '/manifest.webmanifest'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      // One missing optional file must not block the whole install.
      .then((cache) => Promise.all(SHELL.map((url) => cache.add(url).catch(() => {}))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

function isBypassed(url) {
  // Never cache API calls: a stale transcript/voice answer is always wrong.
  if (url.pathname.startsWith('/api/')) return true;
  // Voice previews must always reach Polza.ai: never replay a cached MP3.
  if (url.pathname.startsWith('/audio_previews/')) return true;
  // The worker itself is managed by the browser.
  if (url.pathname === '/sw.js') return true;
  return false;
}

/**
 * Network-first with an offline fallback. `no-store` keeps the browser HTTP
 * cache from answering with an old asset before the network is even asked, so
 * a new deploy reaches the UI on the first reload.
 */
function networkFirst(request, fallbackUrl) {
  return fetch(request, { cache: 'no-store' })
    .then((response) => {
      if (response && response.ok) {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(request, copy)).catch(() => {});
      }
      return response;
    })
    .catch(() => caches.match(request).then((cached) => cached || caches.match(fallbackUrl || '/')));
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (isBypassed(url)) return;

  // HTML navigation: fresh document first, cached shell only when offline.
  if (request.mode === 'navigate' || request.destination === 'document') {
    event.respondWith(networkFirst(request, '/'));
    return;
  }

  // JS / CSS / config / icons / manifest: always network-first.
  event.respondWith(networkFirst(request));
});
