# 12 · Branch entry point: one brain, several doors

Ticket: #7 · Phase 3

## What we built

A customer at the counter asks to break their FD. The core system flags it, and the teller's
console shows **"at the counter: Kavach check recommended"**. On the case card, the teller taps
**Start Kavach check**; Kavach talks to the customer through the **tablet's** microphone and speaker.

- **The customer hears** Kavach's normal script: the consent line, three short questions, a calm
  closing.
- **Only the teller sees** the live transcript, the risk level (verified or not), and the Risk
  Specialist's **private prompt** (for example "ask who is on the call").
- **"Customer is on a phone call"**: a checkbox for what the teller sees with their own eyes. It adds
  a code-made signal with its advisory citation, makes the case priority, stops the check from
  clearing, and cannot be switched off. The teller also gets a suggested line to say: "As per bank
  procedure for large transactions, please switch off your phone while we complete this."
- **Sign-off:**
  - the teller confirms a hold with one click;
  - the branch manager finds it under **Branch holds** and releases it with a written reason, or
    keeps it.
- **Demo panel → Customer at the counter**: creates a branch FD closure for a demo customer.

## Concept: one brain, several entry points

The app call, the UPI call and the counter check all run the **same** check:

```
phone (app, UPI) ──/api/voice/{call}──────────┐
                                              ├─► run_check: CheckController + voice agent +
teller tablet ──/api/staff/cases/{id}/voice───┘   Model Armor + Risk Specialist + rules + sign-off
```

Only the door differs:
- **who may open it:** a customer's registered phone (device cookie) or a signed-in staff member
  (session cookie);
- **what the screen gets:** the phone never receives the private prompt (the socket strips it: a
  scammer may be watching the phone). The teller's socket does.

Everything that decides about money is shared, so every guarantee carries over: the AI moves
nothing, a clear needs a verified low, holds need a staff token, release needs a manager and a
reason.

## The design (your decisions)

| Decision | Why |
|---|---|
| **Same check over a staff-only socket** | One brain: nothing new to trust. Only branch transfers, only signed-in staff |
| **Customer hears the normal script; the teller sees the rest** | The scammer may be listening through the customer's phone. Kavach never reveals concern; the teller acts on what they see |
| **"On a phone call" is a code-made signal with a fixed citation** | What a teller sees is a fact, not something for the model to weigh. It cites I4C's digital-arrest advisory (victims kept on continuous calls, told to keep quiet), so invariant 7 holds, like the pause screen's "Yes" |
| **Priority, can't clear, can't be undone** | A coached customer cannot talk the teller (or the AI) out of it |
| **Story 12 as a private line for the teller** | A procedure line from a person sounds routine. From Kavach it could tip off a listening scammer |

## How it works

- `voice/gateway.py`: the phone route and the new `counter_voice` route share `run_check`. The
  counter route checks the staff session (`staff_from_cookies`) and that the case is a branch
  transfer, then starts a check with channel `branch`.
- `voice/check.py`: the assessment event carries `staff_prompt`; `decide()` refuses to clear once
  the teller recorded the observation.
- `bank/checks.py`: `observe_on_call` (priority, audit entry naming the teller), `teller_saw_call`,
  `teller_on_call_signal` (`isolation_secrecy`, cites I4C-2024-10-06; checked against the corpus).
- `bank/holds.py`: the case card carries `teller_signals` with the advisory's issuer, date and link.
- `staff/`: the counter panel (reusing the customer app's `voice.js` with the staff socket path),
  the toggle, and the **All cases / Branch holds** filter.

## How to see it

1. Demo panel → **Customer at the counter** → Mr. S. Sharma → **Close FD at the counter**.
2. Staff console (teller) → the case says "at the counter: Kavach check recommended" → **Start
   Kavach check** → allow the microphone → speak as the customer. Watch the transcript, the risk
   level and the private prompt.
3. Tick **Customer is on a phone call** → the signal appears with its citation, plus the suggested
   line.
4. **Confirm hold**. Sign in as `manager` → **Branch holds** → release with a reason.

## Tests (`tests/test_branch.py`, 11 tests)

| Area | What is proven |
|---|---|
| Counter socket | Refuses anyone not signed in (4401) and non-branch cases (4409); runs the same check end to end (channel `branch`, escalated, money still paused) |
| Private prompt | The teller's socket receives it; the customer's phone socket never does |
| Observation | A code-made `isolation_secrecy` signal citing I4C-2024-10-06, priority, an audit entry naming the teller; can't be switched off; branch only; staff only; afterwards the check cannot clear |
| Sign-off | Teller confirms a branch hold but can't release it; the manager's Branch holds queue; release needs a written reason |

Browser check: the counter panel, the toggle, the signal, the suggested line and the queue label
render and work (0 console errors). The live voice part needs a person at a microphone: try it on a
laptop or tablet.
