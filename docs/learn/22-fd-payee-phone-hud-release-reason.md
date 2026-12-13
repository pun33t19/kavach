# 22. FD proceeds go where the customer says, the phone shows no risk, and a reason must be words

Three small fixes from the end-to-end test of 12 December, each closing a gap between what the
screen suggests and what the code does.

## 1. "Close FD early" pays into savings unless the customer picks a payee

**Before.** `closeFd` read the payee from the **Send money** tab's drop-down. That drop-down always
has a bank payee selected (the first one, "Electricity board" for most seeded customers), so every
early FD closure was sent to that payee, though the customer never chose it. The paused screen
said "to Electricity board", and the related-cases rule linked unrelated customers through that
shared payee.

**Now.** The Fixed deposits card has its own **Proceeds to** drop-down, set to "My savings
account" by default and listing the customer's bank payees. `closeFd` sends `payee_id: null` unless
the customer picked one there. Sending FD money to a payee is still possible (it is the scam
pattern Kavach watches for), but only as a choice the customer made on the card they tapped.

## 2. The customer's phone no longer shows the risk level or signals

**Before.** The voice socket sent the phone the whole assessment (level and signal types) except
the private staff prompt, and the phone's demo HUD printed it, for example
`medium (verified); authority_impersonation, secrecy_demand`.

**Why that's wrong.** In a digital-arrest scam, the scammer is usually on a video call with the
victim, often watching the screen. The HUD would tell them what Kavach noticed and when the victim
"passed" (`low (verified)`), so they could coach the victim around it ("don't say police"). The
gateway already stripped `staff_prompt` for this reason; the level and signals are more useful
to a scammer than that prompt.

**Now.** `gateway.py` sends the phone only `{"type": "assessment", "emotion_cue": ...}`. Staff
sockets (the counter check) still get the full assessment, and the staff console shows it. The
phone's HUD keeps the emotion cue and per-turn latency; the "Risk" row is gone. Filtering on the
server, not just hiding the row, means DevTools on the phone can't show it either.

## 3. A release reason must be real words

**Before.** `release_hold` required 10 characters after `strip()`. Ten zero-width spaces passed
and showed as an empty reason in the audit log; so did a line of dots.

**Now.** `holds.check_reason` refuses:

- any **invisible character**: Unicode category `Cf` (zero-width spaces and joiners, direction
  overrides such as U+202E) or a control character other than newline, carriage return and tab;
- a reason with fewer than **10 letters or digits** (`str.isalnum`, so Hindi or Tamil text counts).

Invariant 2 needs a written reason a person can read back. The staff console's own check uses the
same "10 letters or digits" rule, so the message appears before anything is sent; the server
enforces it either way, before the release token is used.

## Trade-offs

- A few Indic spellings can use a zero-width joiner (U+200D) to pick a glyph form. Phone and
  desktop keyboards rarely type one; if a reason has it, the console asks to type it again.
- The judges' "watch Kavach think" view moves off the phone. The staff console still shows each
  assessment, with its level, signals and citations.

## How to verify

```bash
uv run pytest tests/test_staff_signoff.py tests/test_branch.py -v
```

The release-reason test now covers zero-width spaces, a right-to-left override, punctuation only
and too few letters, plus a two-line Hindi reason that is accepted. The phone test checks the
assessment the phone receives has only `type` and `emotion_cue`.

By hand, on a local copy:

1. Register C001 in `/customer/`. The Fixed deposits card shows **Proceeds to: My savings
   account**. Tap **Close FD early**: the paused screen says "FD closure", not a payee.
2. Register C002, pick **Electricity board** under Proceeds to, and close the FD: the paused
   screen says "to Electricity board".
3. In `/staff/` as `manager`, hold a case and try to release with ". . . . . . . . . ." or a
   reason with a zero-width space pasted in: both are refused. A real reason releases.
