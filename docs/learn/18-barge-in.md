# 18. Barge-in: the customer can interrupt Kavach

## What changed

The customer can now cut Kavach off mid-sentence. Before this change the Live session ran with
`ActivityHandling.NO_INTERRUPTION`: Gemini always finished its sentence and only then answered what
the customer had said. The PS03 brief asks the demo to show "at least one interruption", and the
judges know barge-in is a core Live API feature, so it is back on, tuned for noise.

```python
realtime_input_config = types.RealtimeInputConfig(
    activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
    automatic_activity_detection=types.AutomaticActivityDetection(
        start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
        prefix_padding_ms=300,
    ),
)
```

## Why it was off, and why this is safe now

In the first noisy eval, a TV or a busy branch kept triggering Gemini's voice activity detection
(VAD). Every trigger interrupted Kavach, so many calls never reached a decision. Turning
interruptions off fixed that, but also stopped real customers from interrupting.

Three filters now stand between background noise and an interruption:

1. **Low start sensitivity.** Gemini's VAD needs clearer speech before it decides the customer has
   started talking.
2. **300 ms prefix padding.** The speech must last 300 ms before the start is committed, so a
   door slam or a short burst of TV laughter does not count. "Haan ji, poochhiye" lasts about a
   second.
3. **The app's echo gate** (`customer/voice.js`). While Kavach speaks, the phone sends silence
   unless the microphone is clearly louder than Kavach's own voice leaking back
   (`BARGE_IN_RMS = 0.08`). The eval streams audio straight into `/api/voice`, so it tests without
   this gate: the real app is stricter than the eval.

## How an interruption flows

1. The customer speaks over Kavach. The echo gate lets the loud, close voice through.
2. Gemini's VAD commits the start of speech and stops generating. ADK yields an event with
   `interrupted=True`.
3. The gateway sends `{"type": "interrupted"}` over the WebSocket.
4. `voice.js` fades the queued audio out over 40 ms and drops it, so Kavach stops at once instead
   of finishing the buffered sentence.
5. Gemini answers what the customer said.

## How to verify

- `uv run pytest tests/test_eval_fixes.py -k interrupt` checks the config.
- `uv run kavach-eval-voice --languages hinglish --runs 5` re-runs the noisy eval for one language
  (30 calls, about 10 minutes). Compare pass^5, accuracy and false alarms with
  `eval/results/voice_2026-12-06.md`.
- On a phone: start a check and say "Haan ji, poochhiye" loudly while Kavach reads the consent line.
  Kavach stops and carries on from your answer.

## A related fix: a late assessment still shows

Interruptions make calls shorter, so the agent sometimes escalates (`escalate_case`) while the Risk
Specialist is still scoring the customer's last answer. The controller used to drop an assessment
that came back after the outcome was set. In the recorded demo call, the call screen therefore said
"low (verified)" right after the customer described a CBI officer, and the case kept the earlier low
assessment. Now a late assessment is still saved and shown, but nothing acts on it: the outcome is
already final. `test_an_assessment_that_lands_after_the_agent_escalated_is_kept_as_evidence`
covers it.
