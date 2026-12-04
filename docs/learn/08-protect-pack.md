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

## How it works

### Two senders, one interface (`alerts.py`)

- `TwilioWhatsApp` sends through the **Twilio WhatsApp sandbox** and polls delivery status
  (`queued → sent → delivered/read`, or `failed/undelivered`) when the case card refreshes, so no
  public webhook is needed.
- `Outbox` sends nothing; messages appear on the demo panel. Used when Twilio isn't configured.

**Only people who joined the demo get real messages.** The five synthetic customers have made-up
numbers that could belong to a stranger, so their alerts always go to the outbox, even when Twilio is
configured.

### The sandbox's 24-hour rule

The sandbox only delivers free-form messages to a phone that messaged it in the last 24 hours (the
join phrase counts). Otherwise Twilio fails the message with error 63016 (or 63015 if the phone never
joined), and the case card says: *ask them to send the join phrase again*. Before a demo, send the join
phrase again from every phone.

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

## Live test with two phones

1. Because only one tester is active at a time: make **phone B (your "family")** the active tester
   on Twilio's Try WhatsApp page and send the join code from phone B. Phone A gets its code from the
   demo panel's SMS inbox (or make phone A the tester first to see the code arrive on WhatsApp, then
   switch to phone B before step 4).
2. On phone A, open Demo Bank → **Or join the demo as yourself**: your name and number, age 60+,
   phone B as the trusted contact, tick consent → the code arrives **on WhatsApp**.
3. Verify, close the FD, answer the bank call (or tap "Yes" on the pause screen).
4. On the laptop, open the case → **Confirm hold** → **Alert trusted contact on WhatsApp**.
   Phone B gets the alert; the card shows queued → sent → delivered.
5. **Open 1930 packet**, then **Send packet summary to contact**.
6. No-answer: start a new transfer and ignore the bank call for ~4 minutes; the case turns
   **No answer** with the recommendation.

## Known gaps

- The sandbox shows Twilio's number and needs the join step; a bank would use its own verified
  WhatsApp Business sender (green tick) with approved templates.
- Translations need native-speaker review.
- The packet summary on WhatsApp is English only.
