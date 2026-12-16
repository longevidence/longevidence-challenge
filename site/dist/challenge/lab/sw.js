// Cache only public interface files. Research, account and quota requests bypass the worker.
const scope = self.registration.scope;
const prefix = 'longevidence-lab:' + scope + ':';
const version = prefix + '5';
const shell = ['index.html','manifest.webmanifest','lab-180.png','lab-192.png','lab-512.png',
  'lab-maskable.png','lab.js','lab.css','rooms.js','sketch.js','models.js','flask.svg',
  'nunito.woff2'];
const optional = ['quota.js','quota.css'];
self.addEventListener('install', event => event.waitUntil((async () => {
  const cache = await caches.open(version);
  await cache.addAll(shell);
  await Promise.allSettled(optional.map(name => cache.add(name)));
  await self.skipWaiting();
})()));
self.addEventListener('activate', event => event.waitUntil((async () => {
  for (const key of await caches.keys()) {
    if (key.startsWith(prefix) && key !== version) await caches.delete(key);
  }
  await self.clients.claim();
})()));
self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET' || !request.url.startsWith(scope)) return;
  const name = request.url.slice(scope.length).split('?')[0];
  const page = request.mode === 'navigate' && (name === '' || name === 'index.html');
  if (!page && !shell.includes(name) && !optional.includes(name)) return;
  event.respondWith(fetch(request).catch(async () => {
    const cache = await caches.open(version);
    return (await cache.match(page ? 'index.html' : name)) || Response.error();
  }));
});
