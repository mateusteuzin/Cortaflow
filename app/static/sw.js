const CACHE_NAME = 'cortaflow-shell-checkout-1';
const APP_SHELL = [
  '/painel',
  '/',
  '/styles.css?v=20261208-lancar-corte',
  '/product-system.css?v=20261201-agenda-acoes',
  '/panel-workspace.css?v=insights-1',
  '/operations.css?v=operacao-2',
  '/fluxo.css?v=trial-1',
  '/clip.css?v=brief-1',
  '/access-guard.css?v=1',
  '/panel-details.css?v=1',
  '/pwa.css?v=mobile-2',
  '/checkout.css?v=1',
  '/booking-themes.js?v=1',
  '/clip.js?v=4',
  '/pwa.js?v=mobile-1',
  '/access-guard.js?v=1',
  '/app.js?v=checkout-1',
  '/acesso.css?v=fluxo-2',
  '/fluxo-home.css?v=voz1',
  '/landing.js?v=mobile-1',
  '/assets/dmsans.woff2',
  '/assets/spacegrotesk.woff2',
  '/assets/fluxo-logo.svg',
  '/assets/fluxo-icon.svg',
  '/assets/fluxo-blue.svg',
  '/manifest.webmanifest',
  '/icons/favicon-32.png',
  '/icons/apple-touch-icon.png',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/icon-maskable-192.png',
  '/icons/icon-maskable-512.png',
  '/icons/notification-badge.png',
  '/assets/cortaflow-logo-transparent.png',
  '/assets/cortaflow-icon-default.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL)));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(key => key.startsWith('cortaflow-shell-') && key !== CACHE_NAME)
      .map(key => caches.delete(key)));
    await self.clients.claim();
  })());
});

function publicResource(request, url) {
  if (request.headers.has('authorization') || request.cache === 'no-store') return false;
  if (url.pathname === '/' || url.pathname === '/painel') return !url.search;
  if (url.search && !/^\?v=[a-z0-9._-]{1,64}$/i.test(url.search)) return false;
  return /^\/[\w.-]+\.(?:css|js|webmanifest)$/.test(url.pathname)
    || /^\/(?:assets|icons)\/[\w./-]+\.(?:webp|png|jpg|jpeg|svg|ico|woff2?)$/i.test(url.pathname);
}

async function storePublic(request, response) {
  if (response.status === 200 && !response.redirected &&
      !/\b(?:no-store|private|no-cache)\b/i.test(response.headers.get('cache-control') || '')) {
    const copy = response.clone();
    try {
      const cache = await caches.open(CACHE_NAME);
      await cache.put(request, copy);
    } catch {
      // Storage may be full or disabled. Keep the successful network response.
    }
  }
}

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  // Leave video seeking and partial responses to the browser.
  if (event.request.destination === 'video' || event.request.headers.has('range')) return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return;
  if (!publicResource(event.request, url)) return;
  const network = fetch(event.request);
  event.waitUntil(network.then(response => storePublic(event.request, response), () => {}));
  event.respondWith(network.catch(async error => {
    const cached = await caches.match(event.request, {cacheName: CACHE_NAME});
    if (cached) return cached;
    throw error;
  }));
});

self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { body: event.data ? event.data.text() : 'Sua agenda foi atualizada.' };
  }
  event.waitUntil(self.registration.showNotification(data.title || 'CortaFlow', {
    body: data.body || 'Sua agenda foi atualizada.',
    icon: '/icons/icon-192.png',
    badge: '/icons/notification-badge.png',
    tag: data.tag || 'cortaflow-agenda',
    data: { url: '/painel#agenda' },
    vibrate: [120, 60, 120]
  }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const target = new URL('/painel#agenda', self.location.origin).href;
  event.waitUntil(clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windows) => {
    const existing = windows.find(client => new URL(client.url).pathname === '/painel' && !new URL(client.url).search);
    if (existing) {
      return existing.navigate(target).then(client => (client || existing).focus());
    }
    return clients.openWindow(target);
  }));
});
