// CityBus Tracker service worker.
// Network-first for app code (HTML/JS/CSS) so deployments reach users
// immediately; the cache only serves as an offline fallback.
const CACHE_NAME = 'citybus-v6';
const PRECACHE = [
  '/',
  '/styles.css',
  '/script.js',
  '/eta.js',
  '/assist.js',
  '/vendor/leaflet/leaflet.js',
  '/vendor/leaflet/leaflet.css',
  '/maps.js',
  '/maps.css',
  '/roads.js',
  '/planner.js',
  '/home.css',
  '/home.js',
  '/components.css',
  '/icons.css',
  '/theme.js',
  '/mark.svg',
  '/map-paper.svg',
  '/chatbot.js',
  '/cityscape.svg'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((key) => key.startsWith('citybus-') && key !== CACHE_NAME).map((key) => caches.delete(key))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);

  // Never intercept API calls, WebSocket upgrades or cross-origin requests.
  if (event.request.method !== 'GET'
      || url.origin !== self.location.origin
      || url.pathname.startsWith('/admin')
      || url.pathname.startsWith('/driver')
      || url.pathname === '/staff.js'
      || url.pathname.startsWith('/api/')
      || url.pathname.startsWith('/websocket')
      || url.pathname.startsWith('/actuator')) {
    return;
  }

  event.respondWith(
    fetch(event.request)
      .then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
        }
        return response;
      })
      .catch(() => caches.match(event.request))
  );
});
