'use strict';
// Bump the version when changing the shell files. This worker never handles APIs.
const prefix = 'stockroom-shell-';
const cacheName = `${prefix}v114`;
const files = ['/', '/favicon.svg', '/manifest.webmanifest', '/apple-touch-icon.png', '/icon-192.png', '/icon-512.png', '/pwa.js', '/styles.css', '/offline.js', '/app.js', '/app-theme.css', '/borders.css', '/expenses.css', '/expenses.js', '/ui.css', '/ui.js', '/invoices.css', '/nav.css', '/nav.js', '/landing/landing.css', '/landing/landing.js', '/landing/landing-data.js'];
self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(cacheName);
    await cache.addAll(files.map(path => new Request(path, {cache:'reload', credentials:'omit'})));
    await self.skipWaiting();
  })());
});
self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const oldShells = (await caches.keys()).filter(key => key.startsWith(prefix) && key !== cacheName);
    for (const key of oldShells) await caches.delete(key);
    await self.clients.claim();
    // On an actual shell upgrade, reload open pages once so their JavaScript
    // and the server routes cannot remain on different versions.
    if (oldShells.length) {
      for (const client of await self.clients.matchAll({type:'window', includeUncontrolled:true})) {
        try { await client.navigate(client.url); } catch { /* A tab may close during activation. */ }
      }
    }
  })());
});
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== self.location.origin || !files.includes(url.pathname)) return;
  event.respondWith((async () => {
    const cache = await caches.open(cacheName);
    try {
      const response = await fetch(event.request);
      if (response.ok) await cache.put(url.pathname, response.clone());
      return response;
    } catch {
      const cached = await cache.match(url.pathname);
      return cached || Response.error();
    }
  })());
});
