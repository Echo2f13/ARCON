// Runs in the phone's browser, also while ARCON's page is closed: it shows what ARCON sends (push.py),
// and a page of its own when the home server can't be reached. Nothing else is kept on the phone.
const KEPT = 'arcon-1';
const AWAY = '/offline.html';

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(KEPT).then((c) => c.add(AWAY)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  const old = (names) => Promise.all(names.filter((n) => n !== KEPT).map((n) => caches.delete(n)));
  e.waitUntil(caches.keys().then(old).then(() => self.clients.claim()));
});

self.addEventListener('fetch', (e) => {
  if (e.request.mode !== 'navigate') return;
  const away = () => caches.match(AWAY);
  e.respondWith(fetch(e.request).then((r) => (r.status >= 500 ? away() : r), away));
});

self.addEventListener('push', (e) => {
  const { text, at } = e.data.json();
  e.waitUntil(self.registration.showNotification('ARCON', {
    body: text, timestamp: at, icon: '/icon-192.png', badge: '/badge.png', vibrate: [200, 100, 200],
  }));
});

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    .then(([open]) => (open ? open.focus() : self.clients.openWindow('/'))));
});

// The browser sometimes gives out a new address, and the old one stops working.
self.addEventListener('pushsubscriptionchange', (e) => {
  e.waitUntil((async () => {
    const headers = { 'x-arcon': '1', 'Content-Type': 'application/json' };
    const { key } = await (await fetch('/api/push', { headers })).json();
    const now = await self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    await fetch('/api/push', { method: 'POST', headers, body: JSON.stringify(now) });
  })());
});
