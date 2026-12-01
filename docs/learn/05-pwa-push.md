# 05 · Customer PWA and push notification for the bank call

Ticket: #16 · Phase 2

## What we built

The customer app ("Demo Bank") is now an installable PWA, and the bank's call reaches the customer's
phone as a push notification.

- **Register this phone.** A phone becomes a customer's registered device only after entering a
  6-digit code sent by SMS. The SMS is simulated: it lands in the **SMS inbox** on the demo panel,
  which needs a staff sign-in.
- **Allow alerts from my bank.** After registering, one tap asks the phone for notification
  permission and subscribes to Web Push.
- **The bank call.** When an app or UPI transfer pauses, the server pushes to the customer's
  registered phones: *"Your transfer needs one quick confirmation"*, in the customer's language.
  Tapping it opens the incoming-call screen (Answer / Decline). If alerts are off, the open app shows
  a green "Your bank is calling" banner instead.
- **Installable** on Android (Chrome) and iPhone (Safari → Share → Add to Home Screen): manifest,
  icons, service worker, full-screen layout. The phone frame now appears only on desktop screens.
- **Demo panel:** SMS inbox, **Call customer now**, **Clear registered phones**.
- **Staff console:** the case's action log now shows *Bank call placed / answered / declined*.

## The design (your decisions)

| Decision | Why |
|---|---|
| **Simulated device binding** (option C): register with the customer id plus a one-time SMS code; push goes only to registered devices | Closest to a real bank. A real PWA cannot check the SIM or send SMS (that needs a native app), and Indian bulk SMS needs DLT registration, so the SMS is simulated. Because the inbox is staff-only, a stranger with the URL cannot register as Mr. Sharma |
| **Lock-screen text: "Your transfer needs one quick confirmation"** | The scammer may be watching the victim's screen. Routine wording, no amount, no "fraud/police/scam", but clear enough that a customer who just made a transfer taps it. Details appear only inside the app |

## Concepts

### PWA (progressive web app)

A website the phone can install like an app. It needs:

1. **HTTPS** (Cloud Run gives us that).
2. A **web app manifest** (`/customer/manifest.json`): name, icons, colours, `display: standalone`
   (no browser bar), and `scope: /customer/`.
3. A **service worker** (`/customer/sw.js`).

On iPhone, push works only for an app added to the home screen, on iOS 16.4 or later.

### Service worker

A script the browser keeps alive in the background, even when the app is closed. Ours does two
things:

- `push` event: show the notification. It **always** shows one, because iOS stops delivering pushes
  to apps that receive them silently. It also tells any open app window, which then shows the banner.
- `notificationclick` event: focus the open app and open the call screen, or open the app at
  `/customer/?call=<id>` if it was closed.

### Web Push and VAPID

1. The app calls `pushManager.subscribe()` with our **VAPID public key**. The browser's push service
   (Google FCM for Chrome/Android, Apple for Safari/iOS, Mozilla for Firefox) returns a
   **subscription**: a private endpoint URL plus encryption keys.
2. We store that subscription on the registered device (`devices.push_subscription`).
3. To notify, the server (`pywebpush`) encrypts the message for that phone and POSTs it to the
   endpoint, with a header **signed by our VAPID private key**. The push service delivers only pushes
   signed by the key the subscription was made with, so only Kavach can push to our customers.

`KAVACH_VAPID_PRIVATE_KEY` (a raw P-256 key, base64url) lives in `.env` locally and in Secret Manager
(`kavach-vapid-private-key`) on Cloud Run. The public key is derived from it at startup.

### Permission needs a tap

Browsers only show the permission prompt when it is triggered directly by a user tap. That is why
`allowAlerts()` calls `Notification.requestPermission()` as the first thing in the click handler,
and the VAPID key is fetched earlier, on page load.

## How it works in code

| Piece | Where |
|---|---|
| Tables `devices`, `device_codes`, `sms_outbox`, `calls` | `bank/store.py` |
| Codes, registration, the 3-device cap, calls | `bank/devices.py` |
| Routes and the signed device cookie | `bank/device_api.py` |
| VAPID keys, lock-screen text, the sender | `push.py` |
| Ring on pause (app and UPI only; a branch customer is at the counter) | `bank/api.py` `create_transfer` |
| PWA files | `web/static/customer/manifest.json`, `sw.js`, `icons/` |

Security details worth knowing:

- **Codes are stored only as an HMAC** (keyed hash). They expire in 5 minutes and allow 5 attempts;
  a new code replaces the old one, and at most 5 codes per customer per 10 minutes. A failed attempt
  is counted even though the request is refused: `verify_registration` returns the refusal instead
  of raising, so the attempt counter commits.
- **Device cookie** `kavach_device`: signed with its own derived key (not interchangeable with the
  staff cookie), HttpOnly, SameSite=Strict, Secure on Cloud Run, 30 days. The server re-checks the
  device row on every request, so a cleared or replaced device stops working immediately.
- **SSRF guard.** Our server POSTs to whatever endpoint a subscription names, so a malicious device
  could try to make it call internal addresses (the cloud metadata server, our private risk
  service). The subscription endpoint must be HTTPS on a known push service (FCM, Apple, Mozilla,
  Windows); anything else is refused with 422.
- **Pushes never block banking.** Each push has a 4-second timeout; a failure is logged and the
  transfer still succeeds. A push service answer of 404/410 (subscription gone) removes the
  subscription.
- **One call rings at a time.** A new call marks any earlier unanswered call for that customer as
  `missed`, so answering one call never leaves an old banner behind.
- **Static files revalidate** (`Cache-Control: no-cache`), so after a redeploy phones load the new
  JavaScript and service worker instead of a cached copy. (Browsers that loaded the ticket #15
  version before this header existed may keep that copy for a few hours; a reload fixes it.)

## Tests (`tests/test_devices_push.py`, 43 tests)

| Area | What is proven |
|---|---|
| Registration | Code flow binds the phone; cookie flags; SMS text warns never to share the code; inbox is staff-only; code stored only as a hash; wrong codes counted and lock the code; expired code refused; new code replaces old; rate limit on code requests |
| Device cookie | Forged, wrong-kind (staff cookie) and garbage cookies refused; only the newest 3 devices stay registered; unregister works |
| Subscriptions | Non-HTTPS, metadata server, our private service and look-alike hosts refused; FCM, Apple, Mozilla, Windows accepted; public key endpoint |
| Bank call | A paused app transfer pushes once with the localized body, no amount, correct URL and VAPID subject; banner path works without alerts; a new call replaces an unanswered one (`missed`); ordinary and branch transfers do not ring; gone subscriptions removed; failed push never blocks the transfer; answer is logged on the case; another customer's phone cannot answer; answering needs a registered phone |
| Demo panel | Staff can ring now (409 without a paused transfer); clear devices; demo routes off outside demo mode |
| Lock-screen text | No digits, no ₹, no scam words, in all six languages |
| Sender | 404/410 → "gone", 500 → "failed"; VAPID public key is a 65-byte uncompressed P-256 point |

The real push services are replaced by a `FakeSender` in tests; nothing leaves the machine.

## Known gaps

- **Customer API calls (balances, transfers) still do not require the device cookie**; the app uses
  the registered device's customer, but the endpoints stay open as documented in ticket #4. A real
  bank would require the device credential on every customer call.
- **The SMS and SIM check are simulated.** Production: SIM binding in the native app and a
  DLT-registered SMS sender.
- **Answer shows a placeholder.** The live voice check arrives with ticket 06.
- **Translations of the notification need native-speaker review**, like the pause screen copy.

## How to verify on real phones

Verified 1 Dec 2026: iPhone on iOS 18.7, installed to the home screen; the lock-screen notification
arrived from the live Cloud Run URL. Android not yet checked.

On the laptop: open `https://kavach-app-286953050063.asia-south1.run.app/demo/` signed in as staff
(staff console first).

**Android (Chrome):**
1. Open `https://kavach-app-286953050063.asia-south1.run.app/customer/`.
2. Choose Mr. S. Sharma → **Send code** → read the code in the laptop's SMS inbox → **Verify**.
3. Tap **Allow alerts from my bank** → Allow.
4. Chrome menu → **Add to Home screen** (or Install app). Open Demo Bank from the home screen.
5. Lock the phone. On the laptop demo panel, choose Mr. S. Sharma → **Call customer now**
   (first close his FD in the app once, so there is a paused transfer).
6. The lock screen shows *Demo Bank: Aapke transfer ke liye ek chhota confirmation chahiye*. Tap it →
   incoming-call screen.

**iPhone (iOS 16.4 or later, Safari):**
1. Open the same `/customer/` URL in Safari → Share → **Add to Home Screen**.
2. Open **Demo Bank from the home screen** (push does not work in a Safari tab).
3. Register as before, then **Allow alerts from my bank** → Allow.
4. Close the FD, lock the phone, **Call customer now** from the laptop. Tap the notification.

## Concepts to remember

- **PWA = HTTPS + manifest + service worker.** iOS push needs Add to Home Screen.
- **Web Push**: the browser's push service delivers; VAPID proves the sender.
- **A push channel is a trust channel**: bind it to a verified device, keep lock-screen text neutral.
- **Never let user input choose where your server sends requests** (SSRF): allowlist the hosts.
