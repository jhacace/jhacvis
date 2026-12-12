/* Jhacvis service worker: receives Web Push alerts and shows them. No caching, no network interception, holds no data. */
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (x) { d = { body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.registration.showNotification(String(d.title || 'Jhacvis').slice(0, 90), {
    body: String(d.body || '').slice(0, 200), icon: '/icon.png', badge: '/icon.png',
    tag: 'jhacvis-' + Date.now(), data: { url: typeof d.url === 'string' && d.url[0] === '/' ? d.url : '/' }
  }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/';
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(cs => {
    for (const c of cs) { if ('focus' in c) return c.focus(); }
    return self.clients.openWindow(url);
  }));
});
