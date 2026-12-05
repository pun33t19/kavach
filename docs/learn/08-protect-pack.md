# 08 · Protect pack: live WhatsApp alerts, the 1930 packet and no-answer routing

Ticket: #9 · Phase 3

## What we built

What happens after Kavach and staff decide a customer is being scammed, plus your two additions:

| Piece | What it does |
|---|---|
| **Trusted-contact alert** | After a confirmed hold (or a no-answer), a staff click sends a WhatsApp to the customer's nominated family contact, in the contact's language |
| **1930 packet** | A printable page with every field a person needs to report the attempted fraud on 1930 or cybercrime.gov.in; a short WhatsApp summary can go to the contact or the customer. Kavach never files it |
| **No-answer routing** | An unanswered bank call is retried (3 times, 60 s apart in demo mode, 10 min otherwise); then the case becomes **No answer**, gets priority, and recommends alerting the trusted contact |
| **Registration code on WhatsApp** | People who joined the demo get their one-time code on WhatsApp; the staff-only inbox stays as a fallback |
| **Join the demo as yourself** | A form for a real person (and their trusted contact) to try Kavach on their own phones, under invariant 6's rules |

## The design (your decisions)

**The trusted-contact message** (sent only by a staff click; never by the AI):

> Demo Bank: A large transfer (about ₹8 lakh) from Mr. S. Sharma's account has been stopped for a
> safety check. People pretending to be police or CBI may be pressuring Mr. S. Sharma. Please call or
> visit Mr. S. Sharma now; real police never ask for money on calls. We will never ask you for money,
> an OTP or to click a link. To confirm this message, call your bank on 1600-XXX-XXXX and quote case
> K-1a2b. If any money has already been sent, call 1930.

Why each part: the rounded amount gives urgency without banking details; the plain wording lets
family act (the scammer usually is not watching the son's phone); **no links**, because fake bank
WhatsApps have them; the official number plus a case reference lets the contact verify; 1930 is the
golden-hour step if money already moved. It goes in the contact's language (5 languages, to be
reviewed by native speakers).

**Joining as yourself** (invariant 6 amended): explicit consent checkbox (including permission to use
the trusted contact's number); numbers masked in every screen and never logged; everything deleted on
reset and 24 hours after joining; rate limits (3 codes per number per hour, 10 joins per IP per hour).

**A personal touch: the relation** (learner's decision, 5 Dec 2026). Joining asks an optional
"To your trusted contact, you are their…" with a fixed list (Father, Mother, Husband, Wife, Son,
Daughter, Brother, Sister, Grandfather, Grandmother, Friend (male), Friend (female)). The alert then
says "A large transfer … from **your friend Suresh's** account …", in the contact's language, and
the email subject becomes "Demo Bank: your friend's transfer was stopped for a safety check". The
packet summary sent to the contact says "Customer: Suresh (your friend)".

Why it is shaped this way:

- **Asked from the contact's side.** If Suresh said "Ravi is my son", the mail would have to flip
  "son" into "father" or "mother", which needs Suresh's gender. Asking what Suresh *is to* Ravi needs
  no flipping, and each choice carries its own gender, which Hindi, Marathi and Telugu need for
  "your" (आपके / आपकी). That is why "Friend" comes in two.
- **A fixed list, not free text.** Each choice has a ready phrase in all six languages
  (`alerts.RELATIONS`), and nothing a person types reaches a bank alert except names. The server
  accepts only list keys.
- **No relation, same wording as before.** Synthetic customers and "Prefer not to say" keep the
  name-only text.

It is stored as `customers.relation_to_contact`. The older `trusted_contact_relation` column points
the other way (what the contact is to the customer, e.g. "Rohit Sharma (son)" on the staff card) and
is unchanged. Grandparents in Hindi and Telugu use a slash ("आपके दादाजी/नानाजी") because those
languages have no word that covers both sides of the family. Native speakers must review the phrases.

## How it works

### Live channels: WhatsApp, SMS and email

Live WhatsApp was blocked on both free routes (Twilio's trial sender refuses plain text; Meta
refused to register the developer account on an "unrecognised device"). SMS and email need no
templates, so every message now goes out on **every configured channel** (ADR 0004):

| Channel | Sender | Address | Status |
|---|---|---|---|
| WhatsApp | `MetaWhatsApp` or `TwilioWhatsApp` | mobile number | webhook (Meta) or polled (Twilio) |
| SMS | `TwilioSMS` | mobile number | polled from Twilio |
| Email | `Email` (Gmail SMTP, app password) | email, if given | "sent" = accepted by Gmail |

`bank/delivery.deliver` sends one message on each channel and records one alert row per channel,
so the case card shows, for example, "trusted-contact alert to •••••10 via SMS: delivered" and
"… to r•••@gmail.com via email: sent". Synthetic customers still get only the demo outbox.

Joining the demo asks for an optional email for you and your trusted contact (masked, never logged,
deleted after 24 hours, like the numbers).

**Status (5 Dec 2026): email is the only live channel.** New Twilio trials (the "One Console")
cannot buy a number ("This feature is not available on a trial account") and reject free text from
the shared trial number with error 572006 ("Trial accounts can only use predefined SMS templates").
`KAVACH_TWILIO_SMS_FROM` stays empty, so the SMS sender is off. A free route for later: an Android
phone as the SMS gateway (httpSMS or SMS Gateway for Android), which sends from its own SIM.

The code screen names where the code really went, masked: "Code sent by email to a•••@gmail.com
(also in the demo SMS inbox)". Without an email, or if the send failed, the code is only in the demo
SMS inbox. `POST /api/participants` and `POST /api/devices/start` return this as `sent`
(`[{"via": "email", "to": "a•••@gmail.com"}]`); failed sends are left out.

**Setting up SMS (older Twilio trials only).** Console → Phone Numbers → get a trial number → put it in
`KAVACH_TWILIO_SMS_FROM`. Verify every receiving phone under **Phone Numbers → Verified Caller IDs**
(error 21608 otherwise). Turn on **India** under **Messaging → Settings → Geo permissions** (error
21408 otherwise). Trial messages start with Twilio's "Sent from your Twilio trial account" prefix.
Clear `KAVACH_TWILIO_WHATSAPP_FROM` to switch off the Twilio WhatsApp sender that refuses plain text.

**Setting up email (Gmail).** Use a separate Gmail account for the demo. Turn on 2-Step
Verification, then create an app password at myaccount.google.com/apppasswords. Put the address in
`KAVACH_EMAIL_USER` and the app password in `KAVACH_EMAIL_APP_PASSWORD`; `scripts/gcp-setup.sh` stores
the password in Secret Manager.

### The senders (`alerts.py`)

- `MetaWhatsApp` sends through **Meta's WhatsApp Cloud API** (free test number). Meta pushes the
  delivery status to our webhook (see below). Used when its token and phone number ID are set.
- `TwilioWhatsApp` sends through the **Twilio WhatsApp sandbox** and polls delivery status
  (`queued → sent → delivered/read`, or `failed/undelivered`) when the case card refreshes.
- `Outbox` sends nothing; messages appear on the demo panel. Used when neither is configured.

Why Meta (ADR 0003): the Twilio trial's test sender refuses plain text (see "Templates only" below),
while Meta's free test number sends our own wording to up to 5 phones.

### The delivery-status webhook (`bank/webhook_api.py`)

A **webhook** is a URL on our server that another service calls when something happens, here when
a WhatsApp message is sent, delivered, read or fails. Because anyone on the internet can call a
public URL, the webhook must prove each call really comes from Meta:

1. **Setup (GET).** When you save the URL in Meta's dashboard, Meta calls it with
   `hub.mode=subscribe`, your **verify token** and a random `hub.challenge`. We echo the challenge only
   if the token matches.
2. **Every update (POST).** Meta signs the exact body with your **app secret** (HMAC-SHA256) and sends
   it as `X-Hub-Signature-256: sha256=…`. We compute the same signature and compare in constant time
   (`hmac.compare_digest`); a missing or wrong signature gets 403 before the body is parsed as JSON.
3. **Forward only.** Meta may resend an update or deliver them out of order, so a status only moves
   forward: `queued → sent → delivered → read`; `failed` is final (`protect.apply_delivery_status`).
4. **Privacy.** Updates also carry incoming messages (people sending "Hi"), with numbers and text. We
   ignore them: nothing is stored or logged.

A signed update we can't read is still answered with 200; otherwise Meta retries it for 7 days.

**Only people who joined the demo get real messages.** The five synthetic customers have made-up
numbers that could belong to a stranger, so their alerts always go to the outbox, even when Twilio is
configured.

### The 24-hour rule (both providers)

WhatsApp only lets a business send plain text to a phone that messaged it in the last 24 hours. With
Meta, the phone sends "Hi" to the test number; with Twilio, the join phrase. Otherwise the message
fails (Meta 131047; Twilio 63016, or 63015 if the phone never joined), and the case card says to send
it again. With Meta the phone must also be on the test number's recipient list (else 131030). Before
a demo, send "Hi" again from every phone.

### Retries without a timer (`bank/scheduler.py`)

A Cloud Run instance that scales to zero, or only gets CPU during requests, can't run background
timers reliably. The customer app and staff console poll every 5 seconds, so housekeeping runs on
those requests (at most every 10 s): it calls again where a call went unanswered, marks cases with no
answer after all retries, and deletes participants whose 24 hours are up.

### The 1930 packet (`protect.packet`, `/staff/packet.html`)

Field groups follow the National Cyber Crime Reporting Portal's financial-fraud complaint:
complainant (masked mobile), incident, transaction, suspect payee, evidence (the customer's quotes and
the cited public advisories) and a timeline from the audit log. Buttons: **Call 1930**, **Open
cybercrime.gov.in**, **Print or save as PDF**. A test fails if any code ever sends a request to
cybercrime.gov.in: filing is always a person's decision.

## Tests (`tests/test_protect.py`, 28 tests, fake WhatsApp sender)

| Area | What is proven |
|---|---|
| Message text | In all languages: no links; contains the customer, the rounded amount, the official number, the case reference and 1930 |
| Formatting | Rounded amounts (₹8 lakh, ₹6.5 lakh, ₹95,000), Indian rupee grouping, masking |
| Alert | Refused without staff sign-in and before a hold; sent after a hold to the trusted contact; recorded masked; logged with the staff name; status polled; numbers never stored in full or logged |
| Who gets real messages | Synthetic customers always go to the outbox; a participant's trusted contact gets the real message |
| 1930 packet | Complaint fields present, no phone numbers in the API; summary goes to the chosen person; no code ever submits to cybercrime.gov.in |
| No answer | Retries, then no-answer with priority and the recommendation; the contact can then be alerted without a hold; finished checks are never retried |
| Participants | Consent and valid, distinct numbers required; code sent on WhatsApp; never listed publicly; numbers masked everywhere; rate limited; everything deleted after 24 hours |
| Twilio errors | 63015/63016 explained as the 24-hour sandbox rule; 21608 as the trial tester rule; 21654 as "templates only" |
| Templates | Plain text without a template; with one, the template ID and its numbered values (the code on its own for the code template) |

### `tests/test_sms_email.py` (12 tests, fake Twilio client and fake SMTP server)

| Area | What is proven |
|---|---|
| SMS | Plain text between E.164 numbers; SMS-specific hints (21608 verified caller IDs, 21408 geo permissions); numbers not logged |
| Email | TLS login, From/To/Subject, demo footer; invalid or header-injecting addresses refused before connecting; sign-in failure explained; no address or password in logs |
| Channels | Every configured channel is used; Meta preferred over Twilio WhatsApp; SMS and email alongside |
| Delivery | Code by SMS and email on joining; no email given means phone channels only; bad email refused; family alert and packet go to every channel of the right person; synthetic customers get nothing real; SMS status polled with the SMS sender |

### `tests/test_relation.py` (14 tests)

| Area | What is proven |
|---|---|
| Phrases | Every relation has a phrase in all six languages; each language's alert names "your friend Suresh" once and is otherwise word for word the name-only text |
| Fallback | No relation (or "Prefer not to say") keeps today's body and subject; an unknown key gives nothing |
| Delivery | The Hindi alert to the contact says "आपके मित्र Asha Rao"; subject and packet line name the relation; the packet sent to the customer does not; the packet JSON does not expose the relation |
| Guard | A value off the list ("click this link") is refused with 422 and nothing is sent |

### `tests/test_whatsapp_meta.py` (14 tests, fake Meta API)

| Area | What is proven |
|---|---|
| Sender | Plain text to the right URL with the token and the number in E.164; refused sends explained (131030, 131047, 190); network errors fail cleanly; numbers never logged; Meta preferred when configured |
| Webhook setup | The challenge is echoed only for our verify token; the webhook is off without Meta settings |
| Signatures | Missing, wrong-key and fake signatures are refused and change nothing |
| Statuses | Only move forward (late or duplicate updates ignored); `failed` is explained and final |
| Ignored | Incoming messages, other phone numbers' updates and unknown message ids change nothing and are not logged; signed but malformed bodies are acknowledged |

### Twilio trial limits (from the Try WhatsApp page)

- The sandbox sender on this account is **+1 737 250 8034** and the join code is
  **join twilio-trial** (newer Twilio accounts no longer use the shared +1 415 523 8886).
- A trial can only message **verified** numbers, and **only one tester is active at a time**. To
  switch recipients, select the other number on the Try WhatsApp page and send the join code from
  that phone. Twilio error 21608 (not a verified, active tester) is explained on the case card.
- The free allowance is limited (98 messages at the time of writing).

### Templates only (Twilio error 21654)

The newer test sender **refuses plain text**: every message we sent failed with error 21654
("ContentSid required"). It only sends **Content Templates**, pre-written messages with numbered
blanks (`{{1}}`, `{{2}}`) that Twilio fills in. A trial account can't create its own templates (the
Content API answers error 20003), so it can only use the samples Twilio provides on the Try WhatsApp
page. Custom wording such as the family alert needs a paid (upgraded) account.

How Kavach handles it (`alerts.TwilioWhatsApp._content`):

| Setting | Message | Blanks filled with |
|---|---|---|
| `KAVACH_TWILIO_TEMPLATE_CODE` | registration code | `{{1}}` = "Demo Bank", `{{2}}` = the code |
| `KAVACH_TWILIO_TEMPLATE_ALERT` | trusted-contact alert | `{{1}}` = the full alert text |
| `KAVACH_TWILIO_TEMPLATE_PACKET` | 1930 packet summary | `{{1}}` = the full summary |

If a setting is empty, that message goes as plain text (which works on the old shared sandbox and on
a real business sender inside the 24-hour window). If Twilio still answers 21654, the case card says
which setting to fill. Put the `HX…` IDs in `.env`; `scripts/deploy.sh` passes them to Cloud Run.

Why this matters for a real bank: WhatsApp only lets a business start a conversation with an
approved template, so a bank would register the alert wording as a template anyway (and get it
approved in each language).

## Setting up Meta's WhatsApp Cloud API (one time, about 15 minutes)

1. Sign in at developers.facebook.com → **My Apps → Create app** (Business) and add the **WhatsApp**
   product. Meta creates a test business account and a **test number**.
2. **WhatsApp → API Setup**: copy the **Phone number ID** and the test number. Under **To**, add your
   phone and the family phone (up to 5); each gets a confirmation code on WhatsApp.
3. Make a permanent token: **Business settings → System users → Add** (admin) → assign the app and the
   WhatsApp account with full control → **Generate token** with `whatsapp_business_messaging` and
   `whatsapp_business_management`. (The token on API Setup expires within a day.)
4. **App settings → Basic**: copy the **App secret**.
5. In `.env`: `KAVACH_META_ACCESS_TOKEN`, `KAVACH_META_PHONE_NUMBER_ID`, `KAVACH_META_WHATSAPP_NUMBER`,
   `KAVACH_META_APP_SECRET`, and a random `KAVACH_META_VERIFY_TOKEN`
   (`openssl rand -hex 16`). Then `scripts/gcp-setup.sh` (stores the secrets) and `scripts/deploy.sh`.
6. **WhatsApp → Configuration → Webhook**: callback URL
   `https://<kavach-app URL>/api/whatsapp/webhook`, verify token from `.env` → **Verify and save**.
   Then subscribe to the **messages** field.
7. From each phone, send "Hi" to the test number.

## Live test (email)

1. Put the demo Gmail address and its app password in `.env` (`KAVACH_EMAIL_USER`,
   `KAVACH_EMAIL_APP_PASSWORD`), then restart the app (or redeploy).
2. Open Demo Bank → **Or join the demo as yourself**: your name, number and email, age 60+, a
   trusted contact with their email (your second inbox is fine), tick consent. The code screen says
   "Code sent by email to y•••@…"; the email arrives with subject and demo footer.
3. Verify, close the FD, answer the bank call (or tap "Yes" on the pause screen).
4. On the laptop, open the case → **Confirm hold** → **Alert trusted contact**. The contact's inbox
   gets the alert; the card shows "… via email: sent" ("sent" = Gmail accepted it).
5. **Open 1930 packet**, then **Send packet summary to contact**: a second email to the contact.
6. No-answer: start a new transfer and ignore the bank call for ~4 minutes; the case turns
   **No answer** with the recommendation.
7. Failure check: a wrong app password shows "Email sign-in failed: check
   KAVACH_EMAIL_APP_PASSWORD." on the card, and the code screen falls back to the demo SMS inbox.

## Known gaps

- The test number shows Meta's test business name, reaches only listed phones, and needs the "Hi"
  step; a bank would use its own verified WhatsApp Business sender with approved templates, and pay
  per message.
- Translations need native-speaker review.
- The packet summary on WhatsApp is English only.
