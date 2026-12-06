# Kavach deck: slide content

Source of truth for the submission deck. Each slide has the words that go on it, what to say, and
the sources a judge can check.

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

## Slide: The model proposes, code decides

**On the slide**

> An LLM is good at understanding language but can't be trusted with facts or decisions. So Gemini
> only proposes. Every claim is checked in code against real advisories and the customer's own
> words, the level comes from fixed rules, and a person signs off on any hold or release.

| Gemini proposes | Code decides |
|---|---|
| Understands the call in 5 languages, Hinglish included | Each cited advisory exists in the list of 14 real RBI, I4C and police advisories (link and date) |
| Names scam behaviours and quotes the customer | The advisory covers that behaviour, and the quote is the customer's own words (not Kavach's question, not invented) |
| Suggests a score and a private prompt for staff | The risk level comes from fixed, tested thresholds; the model never sets it |
| | Any failure: rejected whole, retried once, then sent to staff. An outage or a tampered reply is escalated, never cleared |
| | Only signed-in staff hold or release, with single-use confirmation tokens. The AI has no tool that touches money |

Evidence: the text eval scored pass^5 **100%** (30 transcripts in 5 languages, 5 runs each).
Tests prove each refusal: an invented advisory id, the wrong advisory, a fake quote, quoting
Kavach, a tampered reply and an outage.

**What to say**

"Judges always ask how we know the model isn't making it up. We don't trust it to. Gemini is
brilliant at understanding a frightened man mixing Hindi and English, so it reads the call and
proposes. Then plain code checks every claim. Is the advisory real? Does it cover this behaviour?
Did the customer actually say those words? Code sets the risk level, and anything uncertain goes to
a person. The worst a bad model answer can do is send a case to staff."

**Be honest about:** the text eval's transcripts are clear-cut and synthetic. The next slide is the
hard test.

## Slide: Real-world conditions, simulated

**On the slide**

> 150 calls through the real voice path, in 5 languages, with TV, street and branch noise, over a
> simulated phone line. **0 of 75 scam calls cleared.**

| | Text (clean transcripts) | Voice (noisy calls) |
|---|---|---|
| pass^5 (all 5 runs right) | 30/30 (100%) | 17/30 (57%) |
| Per-run accuracy | 100% | 80% |
| Scam calls cleared | 0 | **0 of 75** |
| Genuine calls sent to staff | 0 | 27 of 75 |
| Reply latency | | p50 1.4 s, p95 7.8 s |
| Cost per check | | about $0.04 |

Per language (voice): Tamil 5/6, Hindi, Hinglish, Marathi and Telugu 3/6 each at pass^5.

The setup:

- 30 scenarios: 3 scam and 3 genuine in each of 5 languages, 5 runs each, under different noise
  each run;
- the customer is Cloud TTS (Chirp 3 HD) mixed with TV, street or branch babble at 10 or 5 dB SNR;
- a phone line simulated at 300–3400 Hz, 8 kHz, mu-law;
- the real Gemini Live agent, Risk Specialist, citation guard and rules.

**What to say**

"Clean text is easy, so we put the whole voice path through a noisy phone line. That is 150 calls
in five languages, with TV, traffic and a crowded branch behind the customer. Not one scam call
cleared. The cost is false alarms: about a third of honest calls went to a staff member. That costs
a two-minute review, never the customer's savings, and it is what we are working on next."

**Be honest about:** the voices and the line are synthetic; the models and the code path are
real. Numbers come from the committed report `eval/results/voice_2026-12-06.md`.

**Sources**

- `eval/results/risk_text_2026-12-02.md`, `eval/results/voice_2026-12-06.md` (this repository).
