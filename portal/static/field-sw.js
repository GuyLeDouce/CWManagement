const CACHE='cw-field-v1';
const files=['/static/field-kit.html','/static/portal.css','/static/journal.js'];
self.addEventListener('install',e=>e.waitUntil(caches.open(CACHE).then(c=>c.addAll(files)).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('fetch',e=>{
 const url=new URL(e.request.url);
 if(e.request.method!=='GET'||url.origin!==location.origin||!files.includes(url.pathname))return;
 e.respondWith(fetch(e.request).catch(()=>caches.match(url.pathname)));
});
