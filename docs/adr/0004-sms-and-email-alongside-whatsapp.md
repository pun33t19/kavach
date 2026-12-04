# 0004 · Live SMS and email alongside WhatsApp

Status: accepted (4 Dec 2026, ticket #9). Builds on ADR 0003.

## Context

Live WhatsApp turned out to be blocked on both free routes. The Twilio trial's WhatsApp test sender
refuses plain text and the trial cannot create templates. Meta refused to register the developer
account ("use a device you've been using for a while"), even from the learner's long-used phone. The
judges still asked to see live alert flows.

SMS and email need no templates: the message text is ours.

## Decision

Send every message (registration code, trusted-contact alert, 1930 packet summary) on **every
configured live channel**, the learner's choice of both:

- **SMS through Twilio** (`TwilioSMS`): works on the existing trial, to verified numbers only, with
  Twilio's trial prefix. Delivery status is polled like Twilio WhatsApp.
- **Email over SMTP** (`Email`, Gmail with an app password): standard library `smtplib`, TLS on port
  465. No delivery tracking: "sent" means Gmail accepted it.
- WhatsApp (Meta or Twilio) stays available for when an account allows it.

One function, `bank/delivery.deliver`, picks the address per channel (email address for email, the
phone for the rest), sends, and records one alert row per channel. Synthetic customers still get
only the demo outbox.

Joining the demo now asks for an optional email for the person and for their trusted contact.
Invariant 6 is amended: emails are masked (`p•••@gmail.com`), never logged, and deleted with the rest
after 24 hours or on reset.

## Consequences

- Live alerts work today without paying, and email reaches anyone (judges can join with their
  email even though their number isn't verified on the Twilio trial).
- More personal data (emails) is collected, under the same consent, masking and deletion rules.
- The SMS sender ID is Twilio's number, not a bank's registered "DLT" header, and international
  SMS into India can be filtered by networks. A real bank would use its registered SMS header and its
  own mail domain (with SPF/DKIM).
- Emails come from the demo's Gmail address, with a footer saying Demo Bank is not a real bank.

## Update (5 Dec 2026)

The Twilio trial turned out to allow only predefined SMS templates (error 572006) and no number of
its own, so SMS is off and **email is the only live channel** for the demo. The SMS sender stays in
the code, ready for an upgraded Twilio account or an Android-phone gateway later.
