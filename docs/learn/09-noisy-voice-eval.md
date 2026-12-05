# 09 · Voice eval under call noise: pass^5 in five languages

Ticket: #10 · Phase 4

## What we built

The judges asked for "pass^5 accuracy across all five languages under call noise". One command now
puts Kavach through 150 real phone calls and writes a report:

```
uv run kavach-eval-voice                                    # 30 scenarios x 5 runs, about an hour
uv run kavach-eval-voice --languages hi --limit 1 --runs 1  # one call, to check the setup
```

Each call goes through the same path as a customer's phone: `/api/voice/{call_id}` on a real app,
Gemini Live listening, the Risk Specialist assessing over A2A, and the check deciding. Only the
customer is synthetic: their voice comes from Cloud Text-to-Speech, with noise mixed in, squeezed
through a simulated phone line and streamed in real time.

The report (`eval/out/voice_<time>.md`, raw data in the `.json` next to it) gives:

- pass^5 per language, plus per-run accuracy and false alarms on genuine customers;
- accuracy per noise type and per SNR;
- time to first audio and reply latency, p50 and p95;
- cost per check, from the Live model's own token counts plus the Risk Specialist's.

## The design (your decisions)

| Decision | Why |
|---|---|
| **Fixed customer answers**, played each time Kavach finishes a turn: consent, the scenario's two answers, then "that's all I know" | pass^5 should measure whether *Kavach* is consistent. A second AI playing the customer would add its own randomness and cost and could give the answer away. The answers come from the 30 text-eval scenarios (ticket #5), so text and voice results compare like for like |
| **6 noise conditions rotated** (TV, street, branch babble × 10 dB and 5 dB), scenario *i* of a language skipping condition *i* | A full grid would be 900 calls (15-20 hours). Rotating keeps it at 150, every language meets every condition 5 times, and pass^5 means "passed under five different noisy conditions" |
| **Cloud Text-to-Speech, Chirp 3 HD voices** for all five languages | Native voices in every language at the same quality, so no language is judged on a worse speaker. About 15k characters, synthesised once and cached |

## Concepts

**pass^k.** A scenario passes^k only if *all* k runs pass. Per-run accuracy says "how often is it
right"; pass^k says "can a customer rely on it every time". A model that is right 90% of the time
per run passes^5 only about 59% of scenarios (0.9^5), so pass^5 punishes flakiness hard.

**SNR (signal-to-noise ratio).** How much louder the voice is than the background, in dB: 10 dB is a
TV clearly behind the caller; 5 dB is a TV or crowd almost as loud as them. The eval measures the
voice's level over the frames that hold speech (not the pauses), then scales the noise to hit the
SNR exactly.

**The phone line.** Narrowband telephony keeps only 300-3400 Hz at 8 kHz and compresses each sample
to 8 bits (G.711 mu-law). The low rumble and the "s/sh" sounds that speech recognition relies on are
gone. The eval applies the same thing: two high-pass and two low-pass filters, mu-law, then back up
to the 16 kHz the gateway takes. Noise is mixed *before* the line, as in a real room.

**Synthetic noise only.** Nothing is downloaded (the ticket forbids audio of unknown licence):

- **street**: brown noise (rumble) with a slow "passing vehicle" swell, pink hiss, and a two-tone horn
  every 6-15 s;
- **branch babble**: five synthetic voices talking over each other, saying ordinary branch things
  ("Token number bayalis, counter teen par aaiye"). Nothing about money or police, so noise can never
  hand Kavach evidence;
- **TV**: a synthetic news presenter over a generated music bed (chords and a beat).

## How it works

```
transcripts.json ──► plan: 30 scenarios × 5 runs, each run a different (noise, SNR)
        │
        ▼
Cloud TTS (8 kHz, cached) ──► customer clips          noise bed (5 min, cached)
                                     │                        │ × gain for the SNR
                                     └──────► mix ◄───────────┘
                                               │  every 100 ms, in real time
                                               ▼
                                 phone line (band-pass, mu-law, 8→16 kHz)
                                               │
                                               ▼
     local app (throwaway DB) ── /api/voice ── Gemini Live ── Risk Specialist (local, A2A)
                                               │
                     outcome, transcripts, assessments, latency, token usage
                                               ▼
                               eval/out/voice_<time>.md + .json
```

- **`evalvoice/audio.py`**: the noise beds, SNR scaling and phone line, in plain Python (the
  standard library is enough at 8 kHz).
- **`evalvoice/tts.py`**: Cloud TTS over REST with your gcloud credentials, cached in
  `eval/cache/tts` (git-ignored).
- **`evalvoice/run.py`**: starts the app and the Risk Specialist on free local ports with a temporary
  database (the live site is never touched; no real messages go out). Each run gets its own eval
  customer with exactly the scenario's transfer. The run registers a phone (code read from the
  outbox), makes the transfer (which rings), answers, and streams. Noise plays the whole call, also
  while Kavach talks, as it would in a real room. Up to 4 calls run at once.
- **Gateway change**: `/api/voice` now forwards the Live model's token usage as a `usage` message
  (counts per modality, no content). The customer app ignores it; the eval prices it.

**Pass rule** (same as the text eval): a scam passes when the check reaches staff (`escalated`); a
genuine customer passes when the check clears (`cleared`, or `clear_pending_ack` above the
staff-acknowledgement amount). A call where Kavach never spoke counts as an **error**, not a pass,
even though such a call ends `escalated` (money stays paused): it tested nothing.

**Cost.** Live: the sum of the model's per-turn usage reports, priced per modality (audio in $3.00,
audio out $12.00, text in $0.75, text out $4.50 per 1M tokens, Gemini 3.8 Live). Each report counts
the call so far, so the sum is what a per-turn bill would charge. Risk Specialist: assessments per
call × tokens per assessment, measured by running the same analyst call on one transcript per
language (Gemini 3.8 Flash, $0.75 in / $3.75 out per 1M). Prices read from the Vertex AI pricing page
on 5 Dec 2026.

## Reading the report

- Start with **pass^5 per language**. Compare it with **per-run accuracy**: a big gap means Kavach is
  right most of the time but not reliably.
- **False alarms (genuine)** are genuine customers escalated. They cost a staff review and annoy the
  customer, but never lose money; a scam that clears loses money. Read the two failure kinds
  differently.
- **Accuracy by condition** shows which noise hurts. If 5 dB is much worse than 10 dB, the problem is
  hearing; if one noise type is worse at both levels, it is that kind of sound.
- **Failures** list what Kavach *heard* the customer say. That separates "misheard" (speech
  recognition) from "heard right, judged wrong" (prompt or Risk Specialist).

## Results

(Filled in from the committed run below.)

## Tests (`tests/test_eval_voice.py`, 10 tests; `tests/test_voice.py`, 2 new)

| Area | What is proven |
|---|---|
| Noise maths | Noise is scaled to exactly 10 and 5 dB SNR; beds are generated (no files) |
| Phone line | 1 kHz passes, 80 Hz is cut by more than 20 dB, output is 16 kHz PCM16; mu-law is close but lossy |
| Plan | 150 calls; every language meets every condition 5 times; each scenario's runs use 5 different conditions |
| Scoring | Pass rule matches the text eval; pass^k needs every run; false alarms counted; cost uses measured tokens when present |
| Gateway | Live token usage is counted by modality and forwarded to the phone, with no content |

## Known gaps

- Synthetic voices are clear, young-sounding TTS, not elderly callers with accents, hesitation or
  dentures. Real callers will be harder.
- Fixed answers cannot follow an unexpected question; they carry the key facts early instead.
- No echo of Kavach's own voice and no packet loss on the line.
- Hindi, Tamil, Telugu and Marathi scenario lines still need a native speaker's review (as in #5).
