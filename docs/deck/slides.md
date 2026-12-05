# Kavach deck: slide content

Source of truth for the submission deck. Each slide has the words that go on it, what to say, and
the sources a judge can check. Slides marked "planned" are outlined here and get written with the
demo kit (ticket #14).

## Slide: Why the bank calls inside its own app

**On the slide**

> Digital-arrest scams start with a phone call from a number anyone can fake. So Kavach never calls
> the phone line: the bank calls inside its own app, the one channel a scammer can't fake.

Why the app, not the phone line:

1. **It can't be spoofed.** Caller ID can be faked; a call inside the signed-in bank app can only
   come from the bank.
2. **It proves the context.** The call names the exact paused transfer and amount, which a scammer
   doesn't know.
3. **It works when the customer can't talk.** If the scammer is on the other line or in the room,
   the customer answers by tapping.
4. **Consent, language and privacy are easy on the bank's own channel.** Consent comes first, the
   customer's language is already known, and no audio is recorded.

Banks already do this:

- Monzo: Call Status shows in the app whether Monzo is really calling.
- Revolut: in-app calls and call identification.
- Starling: call status in the app.
- India: TRAI's 1600 number series for banks and financial institutions, so customers can tell a
  real bank call from a fake one (commercial banks by 1 January 2026).

The phone line is just another door. A 1600 number can join later through a Twilio or Exotel
streaming bridge into the same voice agent, the same checks and the same staff console. Show it as
"next", not as built.

**What to say**

"The scam is a phone call. If our safety call also arrives as a phone call, the customer has no way
to tell us from the scammer. So the bank calls inside its own app: the call shows a verified badge,
names the exact transfer, and if the customer can't speak freely they can answer by tapping. Monzo,
Revolut and Starling already do this, and TRAI's 1600 series is India moving the same way."

**Stage tips**

- Show the call on a real phone, locked, so it rings with the heads-up banner and vibration. Don't
  show it in the desktop phone frame.
- Tap the banner to open the full-screen call, then answer. Point at the verified badge and the
  amount on the screen.
- If asked "why not a real phone call?": the answer is this slide. If asked "can it do one?": a
  1600 number through a streaming bridge is the next step, and nothing in the agent changes.

**Sources**

- Monzo Call Status (Android Developers blog, March 2024):
  https://android-developers.googleblog.com/2024/03/battling-impersonation-scams-monzo-innovative-approach.html
- Revolut call identification:
  https://www.revolut.com/news/revolut_amps_up_fight_against_impersonation_scams_with_new_call_identification_feature/
- Which? on bank call checkers, including Starling:
  https://www.which.co.uk/news/article/new-nationwide-call-checker-tool-how-is-your-bank-fighting-fraud-aMLGG7M1ASS7
- TRAI direction on the 1600 series (19 November 2025):
  https://www.trai.gov.in/sites/default/files/2025-11/Direction_19112025_0.pdf
- DoT advisory to social media and app-hosting platforms (18 February 2025):
  https://dot.gov.in/sites/default/files/Advisory%20to%20Social%20media%20platform%20and%20application%20hosting%20platform%20dated%2018022025.pdf

## Slide (planned): The model proposes, code decides

How Gemini's judgements are verified: the citation guard, risk levels from fixed rules, a human
signs off on every hold or release. Evidence: the text eval and the tests that prove each refusal.

## Slide (planned): Real-world conditions, simulated

The noisy voice eval (ticket #10): 150 calls through the live voice path, with street, TV and
branch noise over a simulated phone line. Numbers come from the committed report in `eval/out/`.
