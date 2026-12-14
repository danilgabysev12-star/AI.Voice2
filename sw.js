/* AI-Factory niche PWA service worker. Сгенерировано автоматически. */
const CACHE = 'ai-factory-niches-20261214205401';
const ASSETS = [
  "./",
  "index.html",
  "manifest.json",
  "coffee.html",
  "manifests/coffee/manifest.json",
  "icons/coffee-192.png",
  "icons/coffee-512.png",
  "beauty.html",
  "manifests/beauty/manifest.json",
  "icons/beauty-192.png",
  "icons/beauty-512.png",
  "auto.html",
  "manifests/auto/manifest.json",
  "icons/auto-192.png",
  "icons/auto-512.png",
  "medical.html",
  "manifests/medical/manifest.json",
  "icons/medical-192.png",
  "icons/medical-512.png",
  "repair.html",
  "manifests/repair/manifest.json",
  "icons/repair-192.png",
  "icons/repair-512.png",
  "barbershop.html",
  "manifests/barbershop/manifest.json",
  "icons/barbershop-192.png",
  "icons/barbershop-512.png",
  "cleaning.html",
  "manifests/cleaning/manifest.json",
  "icons/cleaning-192.png",
  "icons/cleaning-512.png",
  "confectionery.html",
  "manifests/confectionery/manifest.json",
  "icons/confectionery-192.png",
  "icons/confectionery-512.png",
  "driving.html",
  "manifests/driving/manifest.json",
  "icons/driving-192.png",
  "icons/driving-512.png",
  "tutoring.html",
  "manifests/tutoring/manifest.json",
  "icons/tutoring-192.png",
  "icons/tutoring-512.png",
  "furniture.html",
  "manifests/furniture/manifest.json",
  "icons/furniture-192.png",
  "icons/furniture-512.png",
  "vet.html",
  "manifests/vet/manifest.json",
  "icons/vet-192.png",
  "icons/vet-512.png"
];

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE).then(function (cache) { return cache.addAll(ASSETS); })
      .then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.filter(function (key) {
        return key.indexOf('ai-factory-niches-') === 0 && key !== CACHE;
      }).map(function (key) { return caches.delete(key); }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (event) {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  event.respondWith(
    caches.match(event.request).then(function (hit) {
      if (hit) return hit;
      return fetch(event.request).then(function (response) {
        if (response && response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then(function (cache) { cache.put(event.request, copy); });
        }
        return response;
      }).catch(function () {
        if (event.request.mode === 'navigate') return caches.match('index.html');
        return new Response('Офлайн', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
      });
    })
  );
});
