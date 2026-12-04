# 0003 · Live WhatsApp through Meta's Cloud API, with a signed status webhook

Status: accepted (4 Dec 2026, ticket #9)

## Context

The judges asked to see live 1930/WhatsApp alert flows. The Twilio trial's WhatsApp test sender
refuses plain text (error 21654, "ContentSid required"), and a trial account cannot create its own
templates (error 20003). It also reaches only one verified phone at a time. Paying to upgrade
Twilio was the only way to send our own wording through it.

Free alternatives considered: Telegram bots (free, but not the channel Indian families use), wa.me
click-to-chat links (a person sends from their own phone, and the full number sits in a link), and
unofficial WhatsApp Web libraries such as Baileys or whatsapp-web.js. Those automate a personal
account against WhatsApp's rules, so the number can be banned; a trojanized Baileys fork
("lotusbail") stole WhatsApp accounts in 2025. That is the wrong story for an anti-fraud product.

## Decision

Send through **Meta's WhatsApp Cloud API** with its free test number (the learner's choice), and
receive delivery status on a **webhook** at `/api/whatsapp/webhook`:

- the sender posts plain text (no templates) to `graph.facebook.com/<version>/<phone id>/messages`;
- the webhook accepts a setup request only with our verify token, and every update only with a
  valid `X-Hub-Signature-256` (HMAC-SHA256 of the exact body with the app secret);
- it uses delivery statuses of messages we sent; statuses only move forward
  (queued → sent → delivered → read, or failed), because Meta may resend or reorder them;
- incoming messages (people sending "Hi") are ignored: not stored, not logged.

Meta is used when its token and phone number ID are set; otherwise Twilio, otherwise the demo outbox.

## Consequences

- Free for the demo; up to 5 phones at once (the participant and the family phone both work).
- Each phone must be added to the test number's recipient list in Meta's dashboard, and must message
  the number ("Hi") at least once every 24 hours before plain text reaches it.
- The app now has a public endpoint that changes data. The signature check is what protects it;
  the app secret lives in Secret Manager.
- A real bank would use its own verified WhatsApp Business number and approved templates (business-
  started messages need them), and would pay per message.
