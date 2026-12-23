// Keeps the app's own files, so that it opens without a network. It never sees tasks or conversations: those don't
// come over HTTP. scripts/build_phone_app.py fills in the two lines below.
const VERSION = 'dev';
const FILES = {};   // name → sha256, so that a half-published version is never installed

const HOME = new URL('./', self.location).href;
async function keep(cache, name) {
  const r = await fetch(new Request(HOME + name, {cache:'reload', integrity:FILES[name]}));
  if (!r.ok) throw new Error(name + ': ' + r.status);
  await cache.put(HOME + name, r.clone()); return r;
}
// The logos are large, and a device shows only one or two of them: each is kept when it is first shown.
self.addEventListener('install', e => e.waitUntil((async () => {
  const cache = await caches.open('goober-app-' + VERSION);
  await Promise.all(Object.keys(FILES).filter(name => !name.startsWith('logo-')).map(name => keep(cache, name)));
  await self.skipWaiting();
})()));
self.addEventListener('activate', e => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k.startsWith('goober-app-') && k !== 'goober-app-' + VERSION) await caches.delete(k);
  await self.clients.claim();
})()));
// The first visit shows its logo before this worker is in charge, so the page names it afterwards.
self.addEventListener('message', e => {
  if (typeof e.data === 'string' && e.data.startsWith('logo-') && e.data in FILES)
    e.waitUntil(caches.open('goober-app-' + VERSION).then(async c => { if (!await c.match(HOME + e.data)) await keep(c, e.data); }).catch(() => {}));
});
self.addEventListener('fetch', e => {
  const url = e.request.url.split(/[?#]/)[0];
  if (e.request.method !== 'GET' || !url.startsWith(HOME)) return;
  const name = url === HOME ? 'index.html' : url.slice(HOME.length);
  if (name in FILES) e.respondWith(caches.open('goober-app-' + VERSION).then(async c => await c.match(HOME + name) || keep(c, name)).catch(() => fetch(e.request)));
});
