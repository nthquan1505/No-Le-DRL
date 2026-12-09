/* Lightweight App-Shell & Media Cache Service Worker for No-Le-DRL (#7) */
const CACHE_NAME = 'nole-drl-static-v3';

function isCacheableStaticRequest(url) {
  const path = url.pathname || '';
  if (path.startsWith('/assets/pet/')) return true;
  if (path.startsWith('/api/media/proxy')) return true;
  if (path === '/client.css' || path === '/client.js' || path === '/admin.css' || path === '/admin.js') {
    return true;
  }
  return false;
}

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) =>
      cache
        .addAll(['/assets/pet/states.json', '/assets/pet/frames_bundle.json', '/assets/pet/loading_raccoon.png'])
        .catch(() => {})
    )
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (!isCacheableStaticRequest(url)) return;

  // Cache-first for immutable media & pet frames; stale-while-revalidate for JS/CSS
  const isImmutable = url.pathname.startsWith('/assets/pet/') || url.pathname.startsWith('/api/media/proxy');
  event.respondWith(
    caches.open(CACHE_NAME).then(async (cache) => {
      const cached = await cache.match(req);
      if (cached && isImmutable) {
        return cached;
      }
      const networkPromise = fetch(req)
        .then((resp) => {
          if (resp && resp.ok && resp.status === 200) {
            cache.put(req, resp.clone()).catch(() => {});
          }
          return resp;
        })
        .catch(() => cached);
      return cached || networkPromise;
    })
  );
});
