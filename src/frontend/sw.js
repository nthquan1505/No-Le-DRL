/* Lightweight App-Shell & Media Cache Service Worker for No-Le-DRL (#7) */
const CACHE_NAME = 'nole-drl-static-v10';
const PET_ASSET_VER = 'orange2';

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
        .addAll([
          `/assets/pet/states.json?v=${PET_ASSET_VER}`,
          `/assets/pet/frames_bundle.json?v=${PET_ASSET_VER}`,
          `/assets/pet/frame_r0_c0.png?v=${PET_ASSET_VER}`,
          `/assets/pet/loading_raccoon.png?v=${PET_ASSET_VER}`,
        ])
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

  // Cache-first only for hashed media proxy; stale-while-revalidate for JS/CSS & pet assets
  const isImmutable = url.pathname.startsWith('/api/media/proxy');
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
