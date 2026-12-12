# 19. Once a transfer is with staff, only staff can move its money

## What changed

A paused transfer can now be in one of two modes:

- **Kavach may still decide.** A check (voice, tap or counter) can clear it with a verified low
  assessment, or escalate it.
- **With staff.** No Kavach check can clear it any more. Only a signed-in staff member can release
  it, with a token and a written reason (invariants 1 and 2).

A transfer is with staff once any of these is true:

| Trigger | Where it is recorded |
|---|---|
| The customer tapped **YES** on the pause screen ("Is someone claiming to be police or CBI…?") | `transfers.pause_answer = 'yes'` |
| Any check on the transfer **escalated** | a `checks` row in state `escalated` |
| The customer **declined consent** on any check | a `checks` row in state `declined_consent` |
| The bank call went **unanswered** after every retry | `cases.no_answer = 1` |

The rule lives in one function, `checks.staff_only_reason(conn, transfer_id)`. It returns the
reason (for example `"customer_answered_yes"`) or `None`.

## Why

The end-to-end test on 12 December found that each check only looked at itself. The "concern
ratchet" (medium, medium, low still escalates) lived inside one `CheckController`, so a *second*
check on the same transfer started fresh. Three ways in:

1. The customer taps YES, then answers the bank call by tapping "safe" answers. The tap check
   cleared and the FD money moved, with no staff member involved.
2. The customer declines consent. The demo panel's "Call customer now" (or a retry) rings again,
   and a tap check on the new call clears.
3. A live call escalates a scam story. While Kavach speaks its closing line, a tap check on the
   same call (still `answered`) clears, and the "CBI" UPI ID is marked verified.

A scammer coaching a victim would find path 1 in minutes ("just tap No and the three safe
answers"). "Anything uncertain goes to a person" has to hold for the transfer, not just for one
check.

## How it works

**1. Refusing to start.** `checks.start_check` raises `BankError(..., 409)` when the transfer is
with staff, or when another check on it is still in `consent` or `in_progress`. One check at a
time per transfer.

**2. The database backs the one-at-a-time rule.** Two requests at the same instant can both pass
the code's `SELECT` before either inserts (SQLite's default transactions don't take the write lock
until the first write). A partial unique index makes the second insert fail:

```sql
CREATE UNIQUE INDEX IF NOT EXISTS one_running_check ON checks(transfer_id)
    WHERE state IN ('consent', 'in_progress') AND channel != 'pause_answer';
```

`_insert_check` turns the `IntegrityError` into the same 409. The pause-screen YES record is
exempt: escalating must always be possible, even while a voice check runs.

**3. Refusing to clear.** `checks.clear` checks `staff_only_reason` again. This covers a YES tapped
*during* a running voice call: the call keeps going, but when Gemini calls `clear_check`, the
controller's `decide()` catches the refusal and escalates with reason `with_staff`.

**4. Answer once.** The pause question can be answered once (409 after). Before, a "No" sent after
a "Yes" overwrote it, which would have switched the rule off again. A double tap in the app now
keeps the first answer and moves on.

**5. No pointless calls.** `devices.latest_paused_transfer` skips transfers that are with staff, so
"Call customer now" doesn't ring about them. Retries already skipped transfers with a final check.

**6. The phone side.** `voice.js` now closes the socket on hang-up even while it is still
connecting, re-checks "Can't talk?" after loading the microphone module, and closes the socket if
"Can't talk?" was tapped while it connected. Tapping "Can't talk?" during a call also hangs up the
voice call, so a voice check and a tap check never run side by side.

**7. Validation before state.** A tap check with consent but fewer than three answers is now
refused (422) *before* a check is created. Otherwise the half-made check would stay `in_progress`
and, with the new index, block every later check on that transfer.

## Trade-off

Strict on purpose. A genuine customer who misses all four calls, or taps "Can't talk?" in the
second between the voice call connecting and starting, is now handled by a staff member instead
of Kavach. That costs a short review, never money. The first check on a transfer still clears a
genuine customer as before.

## How to verify

```bash
uv run pytest tests/test_staff_only.py -v
```

The ten tests cover each trigger, the YES during a voice call, two checks at once (code and
index), the answer-once rule, the half-made tap check, and that a genuine first check still clears.

By hand, on a local copy (`docker compose up --build`):

1. Register a customer in `/customer/`, tap **Close FD early**, and answer **Yes** on the pause
   screen.
2. Answer the bank call. The voice call is refused and the app shows "Transfer stays paused". The
   case is in the staff queue as priority, and the balance has not changed.
3. On `/demo/`, "Call customer now" for that customer answers that there is no paused transfer to
   call about.
