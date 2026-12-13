# 23. Security headers, and no public API map

## What changed

Every HTTP response from the app now carries security headers, and FastAPI's automatic API pages
(`/docs`, `/redoc`, `/openapi.json`) are switched off (404).

| Header | Value | What it stops |
|---|---|---|
| `Content-Security-Policy` | scripts only from this app; styles and fonts from this app and the two font services; `frame-ancestors 'none'` | an injected `<script>` or inline handler running; the app being framed by another site |
| `X-Content-Type-Options` | `nosniff` | a browser guessing a file is a script when it isn't |
| `X-Frame-Options` | `DENY` | clickjacking in older browsers (CSP covers newer ones) |
| `Referrer-Policy` | `strict-origin-when-cross-origin` | full URLs (with case or call ids) leaking to other sites |
| `Permissions-Policy` | `microphone=(self), camera=(), geolocation=(), payment=()` | any embedded or injected code using the camera or location; only the app itself gets the mic |
| `Cross-Origin-Opener-Policy` | `same-origin` | a page opened from elsewhere keeping a handle on the app's window |
| `Strict-Transport-Security` | `max-age=31536000` | a downgrade to plain http after the first visit (ignored over http, so local runs are unaffected) |

## Why

The end-to-end test found none of these headers, and a public `/docs` page listing every route
and its parameters. For a bank-facing app the headers are the expected baseline. The API map was
a free guide to each staff and device endpoint; nobody using the app needs it.

The most valuable header is the CSP. The app builds its pages from data (customer names, payee
names, transcripts). The JavaScript already uses `textContent`, not `innerHTML`, so this is a
second line: if a future change does insert HTML by mistake, a `<script>` or `onerror=` in a name
still cannot run.

## How it works

`app.py` adds one small HTTP middleware that sets `SECURITY_HEADERS` on every response (API, pages
and errors). WebSocket upgrades don't pass through it, and don't need to.

A strict CSP (`script-src 'self'`, no `'unsafe-inline'`) meant four page changes:

- The demo panel's inline `<script>` moved to `demo/demo.js`.
- The 1930 packet page's inline `<script>` moved to `staff/packet.js`, and its `<style>` block to
  `staff/packet.css`.
- The insights charts set an SVG `style` *attribute*, which the CSP blocks. `svgEl` now sets
  `node.style.cssText` instead: changes through the style object are allowed.

`connect-src 'self'` covers both the API and the voice WebSocket on the same host. The microphone
worklet and the service worker load from the app itself, so `script-src 'self'` and
`worker-src 'self'` cover them.

A test (`test_pages_have_no_inline_scripts_styles_or_handlers`) reads every HTML file and fails
on an inline `<script>`, `<style>`, `on...=` handler or `style=` attribute. A page that used one
would otherwise break quietly in the browser, with only a console error to show for it.

## Trade-off

`/docs` is gone for developers too. To browse the API locally, start the app with the docs turned
back on in a scratch branch, or read the routers in `src/kavach/bank/*_api.py`.

## How to verify

```bash
uv run pytest tests/test_security_headers.py -v
curl -sI https://<app-url>/customer/ | grep -i -e content-security -e x-frame -e permissions
curl -s -o /dev/null -w "%{http_code}\n" https://<app-url>/docs   # 404
```

In a browser, open each page (landing, customer app through a voice call, staff console, insights,
1930 packet, demo panel) with DevTools open: the console shows no "Content Security Policy"
errors, the fonts load and the charts keep their colours.
