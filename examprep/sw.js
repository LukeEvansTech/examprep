// Takes the place of the old app's service worker: it clears the caches the old worker filled,
// removes itself, and reloads the open pages so they come from the network.
self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys()) await caches.delete(key);
      await self.registration.unregister();
      for (const client of await self.clients.matchAll({ type: "window" })) {
        await client.navigate(client.url).catch(() => undefined);
      }
    })(),
  );
});
