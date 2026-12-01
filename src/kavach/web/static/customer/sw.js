// Service worker for the Demo Bank app. It runs in the background, even when the app is closed,
// and turns a Web Push from the bank into a notification. Scope: /customer/.

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {};
  }
  const title = data.title || "Demo Bank";
  const options = {
    body: data.body || "Your transfer needs one quick confirmation",
    tag: "bank-call", // a new call replaces an older notification instead of stacking
    renotify: true,
    requireInteraction: true, // stays until the customer acts on it
    icon: "/customer/icons/icon-192.png",
    data: { url: data.url || "/customer/", call_id: data.call_id },
  };
  event.waitUntil(
    (async () => {
      // Always show a notification: iOS stops delivering pushes to apps that show nothing.
      await self.registration.showNotification(title, options);
      // An open app also shows its in-app banner.
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const win of windows) win.postMessage({ type: "bank-call", call_id: data.call_id });
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const { url, call_id } = event.notification.data || {};
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      const app = windows.find((win) => new URL(win.url).pathname.startsWith("/customer/"));
      if (app) {
        await app.focus();
        app.postMessage({ type: "open-call", call_id });
        return;
      }
      await self.clients.openWindow(url || "/customer/");
    })(),
  );
});
