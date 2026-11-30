# 02 · Mock core banking, risk rules and the cooling-off pause screen

Ticket: #3 · Phase 1

## What we built

- A **mock core banking system** with five synthetic customers (one per demo language), savings
  accounts, FDs and payees, stored in SQLite.
- **Three deterministic risk rules** that decide whether a transfer needs a Kavach check.
- **Cooling-off**: a flagged transfer does not execute; it waits. (UPI payments get
  `declined_pending_verify` instead; ticket 07 completes that path.)
- The **customer bank app** (a phone-shaped web page): close an FD, send money, add a payee, and the
  **pause screen** with the "is someone claiming to be police or CBI?" question in the customer's
  language, Yes/No buttons, and the official 1600-series number the bank will call from.
- A **demo panel** to reset and reseed data.

## Why the rules are not AI

The rules decide *whether* to start a check; the AI only ever talks and assesses. Keeping the trigger
deterministic means:

- the bank can explain exactly why a transfer was paused (each rule has a plain-English description);
- the trigger can't be talked out of firing by a coached customer or a prompt injection;
- thresholds are configuration (`KAVACH_RULE_*`), so a bank can tune them without touching the model.

| Rule id | Fires when | Setting |
|---|---|---|
| `fd_closure_large` | FD premature closure ≥ ₹2,00,000 | `KAVACH_RULE_FD_CLOSURE_MIN` |
| `new_payee_large` | ≥ ₹50,000 to a payee added < 24 h ago | `KAVACH_RULE_NEW_PAYEE_*` |
| `senior_unusual_amount` | customer aged 60+ moving ≥ 3× their usual largest transfer | `KAVACH_RULE_SENIOR_*` |

## How it works

```
customer app ──POST /api/transfers──▶ service.create_transfer
                                        │ validate (owner, payee type, FD active, balance)
                                        │ rules.evaluate(TransferFacts)  ← pure function
                                        ├─ no rule fired  → state "executed", money moves
                                        └─ rule(s) fired  → state "cooling_off" (UPI: "declined_pending_verify")
customer app ◀── transfer + flag_reasons + callback_number
             └─POST /api/transfers/{id}/pause-answer {yes|no}  → stored as a signal for the check
```

Code map:

- `bank/store.py`: schema, seed data, `connect()` (one transaction per request: commit on success,
  rollback on error).
- `bank/rules.py`: `TransferFacts` (everything a rule needs, gathered by the caller) and the rules as
  pure functions. Pure functions are trivially testable: no database, no clock, no network.
- `bank/service.py`: the operations; raises `BankError(message, status)` for anything the bank refuses.
- `bank/api.py`: FastAPI routes; `run()` opens a transaction and converts `BankError` to HTTP errors.

Money is whole rupees (`int`); never use floats for money. Timestamps are UTC ISO-8601 strings.

### Customer endpoints have no login, on purpose

The customer app is a demo surface. Its endpoints can create transfers and answer the pause screen
but can never touch cases or holds (ticket 03 enforces that with staff-only endpoints). A real bank
app would sit behind the bank's own login.

### Pause-screen copy

`web/static/shared/i18n.js` has the question, Yes/No and "real officers never ask for money" in
Hinglish, Hindi, Tamil, Telugu and Marathi. **Have native speakers review these before the demo.**

## How to verify

```bash
uv run pytest tests/test_bank_transfers.py tests/test_rules.py -q
docker compose up --build   # then open http://localhost:8080/customer/?customer=C001
```

In the app: add a payee, then "Close FD early". You should see the pause screen. Answer Yes; the
transfer stays paused. Switch to Mr. A. Verma and send ₹10,000 to the electricity board: it executes.

Checked in a real browser on 30 Nov: Hinglish and Tamil pause screens render correctly; no console
errors other than a missing favicon (fixed).

## Known gaps (later tickets)

- Closing an FD sends proceeds to the payee selected in "Send money"; ticket 12 adds a clear
  "where should the money go?" step.
- UPI pattern rules and the "payment stopped" screen: ticket 07.
