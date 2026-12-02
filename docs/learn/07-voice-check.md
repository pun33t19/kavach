# 07 · The app voice check: Gemini Live, consent, rolling risk and a guarded clear

Ticket: #6 · Phase 2

## What we built

When a paused transfer's bank call is answered, the customer talks to **Kavach**, a Gemini Live voice
agent, in their own language. Kavach asks for consent, asks up to three calm questions, and the
call ends in one of four outcomes decided by code:

| Outcome | When | Money |
|---|---|---|
| `cleared` | Verified low risk, amount up to ₹5,00,000 | The customer's own instruction resumes (the transfer executes) |
| `clear_pending_ack` | Verified low risk, amount above ₹5,00,000 | Waits for one staff member to acknowledge (token-gated, like a hold) |
| `escalated` | Anything else: verified high, unverified, slow, call ended early | Stays paused; the case goes to staff |
| `declined_consent` | The customer says no to the check | Stays paused; the case goes to staff |

Three ways to respond, because the scammer is often still on a call:

| Path | How | When the Risk Specialist is asked |
|---|---|---|
| **Voice** | In-app call through the voice gateway | After every customer reply, in the background (rolling) |
| **Tap** | "Can't talk right now? Answer by tapping": consent + 3 questions with full-sentence answers | Once, after the last tap |
| **Pause-screen "Yes"** | One tap on the pause screen | Never: code opens a priority case with fixed citations |

If the microphone is busy (often the scammer's own call holds it) or permission is denied, the app
marks the call `busy` for a retry (ticket #9) and switches to the tap check.

## The design (your decisions)

| Decision | In code |
|---|---|
| **Safe closing on high risk**: a standard safety line framed as advice to every customer, the truthful money line, an *offer* to end the other call, an *offer* of an officer callback, the official number | `voice/scripts.py` `safe_close` in 5 languages; the instructions forbid "scam/fraud", claiming a hold, or saying what triggered concern |
| **Rolling assessments with code deciding** | `voice/check.py` `CheckController`: single-flight background assessments on the latest transcript; a verified high escalates at once and tells the agent to deliver the safe closing; `decide()` waits at most 15 s and clears only on a verified low |
| **Pause "Yes" → priority case** | `checks.priority_from_pause_yes`: two flags with fixed I4C citations, no model involved |
| **Tap check** | `gateway.tap_check`: the tapped full sentences become the customer's turns, so the citation guard can quote them |
| **Busy line** | `POST /api/calls/{id}/busy` marks the call; the app shows the busy line and the tap check |

## Concepts

### Gemini Live and `run_live`

The Live API is a two-way stream: we send microphone audio as it is spoken and Gemini answers with
speech while it listens. ADK's `Runner.run_live()` runs our `LlmAgent` on that stream:

- `LiveRequestQueue.send_realtime(Blob)` sends audio chunks (16 kHz, 16-bit PCM, 100 ms each);
  `send_content()` sends text (we use it to start the call and for control messages).
- Events come back with audio parts (24 kHz PCM), `input_transcription` (what the customer said),
  `output_transcription` (what Kavach said), `interrupted` and `turn_complete`.
- `RunConfig`: audio out, transcription on both sides, the customer's `language_code`
  (hi-IN, ta-IN, te-IN, mr-IN), and `save_live_blob=False` so no audio is ever stored.

The Live model `gemini-3.8-live` exists only in regional endpoints. We use **asia-south1
(Mumbai)** via `Gemini(model=..., client_kwargs={"location": "asia-south1"})`, while the Risk
Specialist's Flash model stays on `global`.

### Voice activity detection and barge-in

Gemini detects when the customer starts and stops speaking. If the customer talks over Kavach,
Gemini stops and sends `interrupted`; the gateway forwards it and the phone drops all queued audio
at once, so Kavach falls silent mid-word.

### The gateway

`/api/voice/{call_id}` is a WebSocket on our app. Only the registered phone that owns the call can
connect (the signed device cookie from ticket 05b). Binary frames carry audio both ways; JSON
carries transcripts, assessments, the outcome and the per-turn latency. The browser never holds
Google credentials.

### Tools bound to one call

The agent has exactly four tools, all closures over that call's controller, so their reach is fixed
by code: `get_transfer_context`, `record_consent`, `clear_check`, `escalate_case`. None can place
or release a hold. `clear_check` only *resumes the customer's own instruction*, and only through the
controller's decision. The no-back-door test still checks that no code outside the staff executor
writes a hold or release state.

### The latency HUD

Measured on the phone: from the end of the customer's speech (local silence detection, 700 ms) to
the first audio from Kavach. Shown per turn and averaged, and stored on the check.

## What we learned building it (real model, real speech)

An automated test (`scripts/voice_e2e.py`) speaks to the real Live model with macOS voices
(Hindi "Lekha", Tamil "Vani"), through the real WebSocket gateway. It found four real problems:

1. **The model asked for name and date of birth** on its own. That is exactly what scammers ask.
   The instructions now forbid personal and banking details.
2. **Kavach's own transcript arrived in fragments** (the "finished" chunk held only the last
   words). The gateway now stitches chunks into whole turns.
3. **Redundant re-assessment.** At the decision point the controller asked for a new assessment
   even though one covering the latest turn was already running; it overran the 15 s deadline and a
   genuine customer was escalated. The controller now tracks which turns are covered.
4. **Gemini Flash latency had a long tail.** With "thinking" on (the default), even a trivial
   prompt sometimes took over 60 s. We turned thinking off for the Risk Specialist (1 s instead of
   60+ s; the text eval stayed at pass^5 100%), and the app now **hedges**: if no answer arrives in
   6 s, it sends a second identical request and takes the first verified answer.

5. **Ending the call.** First the call didn't end when Kavach's closing and the end of its turn
   arrived together; then it ended too early when the customer talked over the closing (an
   interrupted fragment counted as "spoken"). The call now ends only after Kavach completes a turn
   *without interruption* after the outcome, with a 60 s safety net (the closing itself is ~25 s).
   The test script also waits for Kavach's audio to finish playing before answering, the way a
   real customer would; otherwise every answer was a barge-in.

### Smooth endings (fixed after your phone test)

On a phone, Kavach's sentences ended abruptly. Gemini generates speech faster than real time, so the
phone queues the end of each sentence; two things clipped it:

- **False barge-in**: Kavach's own voice leaking from the loudspeaker into the microphone made
  Gemini think the customer had started talking, so it sent `interrupted` and the queued ending was
  dropped. Now an **echo gate** sends silence while Kavach is speaking unless the customer is
  clearly louder (a real barge-in still works).
- **Hard stops**: every turn now **fades out over its last 60 ms**, and a real interruption fades over
  40 ms instead of cutting mid-sound.

## Tests (`tests/test_voice.py`, 40 tests, fake model and fake Risk Specialist)

| Area | What is proven |
|---|---|
| Agent | Exactly four tools, none that moves money; instruction carries the scripts and the "never" rules; no stray template braces; spoken lines never alarm; no audio saved |
| Controller | Nothing analysed before consent; declining keeps money paused; single-flight rolling on the latest transcript; verified high escalates and sends the control message; verified low clears and the money moves; above ₹5L waits for a token-gated staff acknowledgement; anything else escalates; slow assessment escalates at the deadline; no redundant re-run; no consent and hang-up both escalate |
| Pause "Yes" | Priority case first in the queue; every flag's citation covers its type |
| Tap check | Questions in the customer's language; full sentences without numbers in all 5 languages; the tapped sentences reach the Risk Specialist as the customer's words; same decision; declined consent |
| Busy | Call marked busy, busy line returned; another customer's phone is refused |
| Gateway | WebSocket refuses a phone without registration (4401) and another customer's phone (4404); a full scripted call with audio, transcripts, assessment, outcome, latency stored, transfer still paused, call ended |
| Storage | No table can hold audio |
| Hedging | A slow Risk Specialist reply is hedged with a second request |

## Known gaps

- **Echo**: full-duplex audio relies on the phone's echo cancellation. With a loudspeaker, Kavach
  may hear itself; a headset or earpiece avoids it. To be checked on your phone.
- Flash's latency tail can still push a genuine customer past the 15 s deadline into escalation
  (fail safe, but a nuisance). Ticket #10 measures it under load.
- The scripted lines need native-speaker review.

## How to verify

```bash
uv run kavach-risk &                    # Risk Specialist on :8081
uv run kavach                           # app
uv run python scripts/voice_e2e.py --scenario hinglish-scam    # expect escalated
uv run python scripts/voice_e2e.py --scenario tamil-genuine    # expect clear_pending_ack
```

On your phone (the installed Demo Bank app): close an FD, answer the bank call, allow the
microphone, and talk. Try saying a police officer asked you to move money (it should end with the
safe closing), and a genuine reason (it should clear, or ask a staff member to acknowledge above
₹5,00,000).
