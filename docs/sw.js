/* Preview and GitHub Pages shell. Orange Pi bundles emit a retirement worker instead. */
const CACHE = 'product-radar-shell-v4';
const OWN = 'product-radar-shell-';
const SCOPE = self.registration.scope;
const SHELL = ['./index.html','./icon.svg','./icon-192.png','./icon-512.png','./manifest.webmanifest','./assets/radar-research.css',
  './assets/radar-research.js','./assets/radar-calculator.js','./assets/radar-calculator.css','./assets/radar-profit-view.js','./assets/radar-data.json'];
self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k=>k.startsWith(OWN)&&k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim()));
});
self.addEventListener('fetch', event => {
  if(event.request.method!=='GET'||!event.request.url.startsWith(SCOPE)||event.request.url.includes('/radar-admin/'))return;
  const local=new URL(event.request.url);
  const allowlisted=SHELL.some(name=>new URL(name,SCOPE).pathname===local.pathname);
  if(event.request.mode!=='navigate'&&!allowlisted)return;
  event.respondWith((async()=>{
    try {
      const fresh=await fetch(event.request,{cache:'no-cache'});
      if(fresh.ok && !fresh.redirected && (allowlisted||local.pathname===new URL('./',SCOPE).pathname)){
        const cache=await caches.open(CACHE);
        await cache.put(event.request,fresh.clone());
      }
      return fresh;
    } catch (error) {
      const old=await caches.match(event.request);
      if(old)return old;
      if(event.request.mode==='navigate'&&local.pathname===new URL('./',SCOPE).pathname)return (await caches.match(new URL('./index.html',SCOPE)))??Response.error();
      return Response.error();
    }
  })());
});
