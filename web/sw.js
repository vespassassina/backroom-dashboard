// Takes pushes while Backroom is closed. A push is empty: what it is about is asked from Backroom.
self.addEventListener('push', e => e.waitUntil((async () => {
  let n = {title: 'Backroom', body: 'Something is waiting for you.', url: '/'};
  try {
    const r = await fetch('/api/push/news', {headers: {'X-Backroom': '1'}});
    if (r.ok) n = {...n, ...await r.json()};
  } catch (x) { /* signed out or away from the network: say the general thing */ }
  await self.registration.showNotification(n.title, {body: n.body, data: n.url, tag: 'backroom', renotify: true,
    icon: '/static/icon-192.png', badge: '/static/icon-192.png'});
})()));

self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = new URL(e.notification.data || '/', self.location.origin);
  if (url.origin != self.location.origin) return;
  e.waitUntil((async () => {
    const [open] = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    if (!open) return self.clients.openWindow(url.href);
    open.postMessage({open: url.pathname + url.search});
    return open.focus();
  })());
});
