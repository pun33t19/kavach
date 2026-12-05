# 10 · UPI: decline and verify ("stop first, talk after")

Ticket: #8 · Phase 3

## What we built

A UPI payment from the customer app (standing in for PhonePe, GPay or any UPI app) now reaches the
mock bank the way a real one does: as a debit request carrying the payee's UPI ID. Four UPI pattern
rules check it against the bank's own records. A risky payment is **declined at once**, the customer
gets a bank SMS and a "UPI payment stopped for a safety check" screen, and the bank call follows (the
same voice or tap check as for app transfers).

- **Check clears** → the UPI ID becomes **verified** for this customer. The customer presses
  **Pay again** and the retry goes through. The declined payment itself never executes.
- **Check escalates** → the UPI ID stays **under review**. Any further payment to it is declined at
  once ("stopped until a safety review is done"), with no second case or call.
- **Staff decide**:
  - **Confirm hold** marks the UPI ID **blocked**.
  - **Release** (manager or fraud-ops, written reason, token) marks it **verified**, so the customer
    can pay again. No money moves on release, because the payment was declined.
- **Demo panel → Seed UPI history**: two ₹95,000 payments yesterday, or two quick ₹5,000 payments to a
  new UPI ID, so the time-based rules can be shown live.

## Why UPI can't be paused

An FD closure or NEFT can wait an hour in "cooling-off" while Kavach calls. A UPI payment can't: the
payer's app sends it through NPCI to the payer's bank, and the bank must **approve or decline within
seconds**. The network times out after about 30 s. There is no "hold on, we'll call you" state.

So the only safe move is to **decline now and verify after**. The bank decides in milliseconds with
deterministic rules (no AI on that path), declines, and then calls. If all is well, the customer pays
again, re-confirming with their UPI PIN, as UPI requires.

**How does the bank know the UPI history?** Every UPI debit reaches the customer's own bank,
whichever app started it. The bank sees the payee's UPI ID, the amount and the time, and keeps them
in its records (the statement line `UPI/DR/…/name/upi-id`). "Never paid this UPI ID before" and "third
₹90k payment in 48 h" come from those records. Customers never "add" UPI payees at their bank, so the
bank records an ID the first time it sees it.

## The four layers

1. **Pattern rules** (code, milliseconds): the four UPI rules below, plus the general rules.
2. **Decline and verify** (code): the payment is declined, the UPI ID goes **under review**, a bank
   SMS and screen tell the customer it was the bank, and the bank call rings.
3. **The voice check** (Kavach + Risk Specialist): the same consented conversation as for app
   transfers. Only a verified-low assessment clears, and clearing a UPI check verifies the ID; it
   never moves money.
4. **Staff decision**: escalated or unanswered cases go to staff. Confirm hold blocks the ID;
   release (manager/fraud-ops + reason) verifies it.

**Invariant 1 ("the AI never blocks money") holds by design.** The **rules** put a UPI ID under
review when they decline; a verified-low check (code) or a **staff** release lifts it. An escalation
by the AI changes nothing: the ID simply stays as the rules left it, just as an escalated app
transfer stays paused. A test checks that the AI never sets a block.

## The design (your decisions)

| Decision | Why |
|---|---|
| **History gathered by core banking, rules stay pure** | The rules are plain functions over numbers (`upi_large_earlier`, `upi_new_ids`, `upi_same_id_earlier`, `fd_closed_hours_ago`), so each is tested with made-up facts. One function in `service.py` reads the bank's records |
| **Declined attempts count** | A scammer's "try again" is itself a signal |
| **"Maximum-size" = ₹90,000+** (configurable) | Victims are coached to "send the maximum" and type ₹95,000 or ₹99,000, not exactly the ₹1,00,000 limit |
| **FD → UPI: ₹20,000+ within 72 h** | Breaking an FD into savings and then paying out by UPI is the classic route |
| **Your rule: rapid repeat payments** to one new UPI ID: the 3rd within 10 minutes, ₹10,000+ in total, any age | Small amounts again and again stay under every amount rule, which is how this scam got past the checks in a real case you described. The total floor stops 3 × ₹50 at a new tea stall from ringing the bank |
| **Clear → verified, the customer pays again** | Only the payer's UPI app can start a payment (with the PIN), so the bank cannot retry it |
| **Escalation → stays under review until staff act; Release unblocks** | Reuses the existing token-gated, reason-required release (invariant 2): no new kind of power |
| **UPI ID typed directly, `@okdemo` seed history and quick-picks** | Realistic (no "add payee" for UPI); `@okdemo` is a made-up handle, so no real person's UPI ID appears |

The rules, with their thresholds (all configuration, `KAVACH_RULE_*`):

| Rule | Fires when |
|---|---|
| `upi_max_size_repeat` | Customer aged 60+, this payment ≥ ₹90,000, and it is the 3rd such UPI payment within 48 h |
| `upi_new_ids` | This UPI ID was first seen in the last 24 h, and it is the 2nd (or more) such new ID paid in 24 h |
| `fd_then_upi` | An FD was closed into savings within 72 h, and this UPI payment is ≥ ₹20,000 |
| `upi_rapid_repeat` | This UPI ID is new, this is the 3rd payment to it within 10 min, and they total ≥ ₹10,000 |

A **verified** UPI ID skips every rule for that customer: a check or a staff member vouched for it.

## How it works

```
Pay by UPI (customer app) ──POST /api/upi/payments──► service.pay_upi
    upi_payee: record the UPI ID the first time the bank sees it
    under review? ──yes──► declined_under_review (no case, no call)
    _upi_history ──► rules.evaluate (pure)
        nothing fired ──► executed (money moves)
        rule fired    ──► declined_pending_verify + case + upi_ids = review
                          ──► bank SMS (demo inbox) + bank call rings
                                   │
                  voice / tap check (same as app transfers)
                   │ verified low                      │ escalated / no answer
                   ▼                                   ▼
        declined_verified, upi_ids = verified     case for staff, upi_ids stays review
        customer presses "Pay again"              Confirm hold → blocked
                                                  Release (reason) → verified, pay again
```

- `bank/rules.py`: four new rules, thresholds, the verified-ID exemption.
- `bank/service.py`: `pay_upi`, `upi_payee`, `_upi_history`, `notify_upi_declined`,
  `seed_upi_history` (demo), and the under-review check in `create_transfer`.
- `bank/checks.py`: a cleared UPI check verifies the ID instead of executing (`_clear_upi`).
- `bank/holds.py`: Confirm hold blocks a UPI ID; Release verifies it and moves no money.
- `store.py`: `upi_ids` table (per customer: review, verified, blocked), seed UPI IDs on `@okdemo`.
  Participant records include it, so it is deleted after 24 hours (invariant 6).
- Voice: for a UPI call, Kavach's closing line on a clear is "this UPI ID is verified, you can pay
  again" (5 languages), not "your transfer will go ahead".
- Customer app: Pay by UPI card with quick-picks, the UPI decline screen, the UPI outcome wording and
  a **Pay again** button. Staff card: "UPI ID under review / blocked / verified".

## How to see it

1. Demo panel → **Seed UPI history** → Mr. S. Sharma → "Two ₹95,000 payments yesterday".
2. Customer app as Mr. Sharma → **Pay by UPI** → tap **New: cbi.verify@okdemo** → ₹95,000 → Pay.
   → "UPI payment stopped for a safety check"; the SMS is in the demo inbox; the bank call rings.
3. Pay the same ID again → "Your bank has stopped payments to this UPI ID until a safety review is
   done".
4. Staff console → the case shows "UPI ID under review" and why it was flagged. Confirm hold, then
   Release with a reason → the customer can pay again.

The genuine path: pay a family ID after seeding, take the call as a genuine customer → "UPI ID
verified" → **Pay again** → it goes through.

## Tests (`tests/test_upi.py`, 29 tests, all through the HTTP API or the pure rules)

| Area | What is proven |
|---|---|
| Rules | Each of the four rules fires and stays quiet at its edges (not a senior, below max size, only the 2nd payment, old FD, small total) |
| From real history | Known UPI IDs go through; seeded and live history trip each rule; declined attempts count |
| Decline | Bank SMS with the UPI ID and the PIN warning; the bank call rings; staff-side ids stay hidden; bad UPI IDs and amounts above ₹1,00,000 are refused |
| After the check | Clear → `declined_verified`, ID verified, retry executes and the balance drops once; escalate → retries declined with no second case; hold → blocked; release by a manager → verified, no money moved, retry executes; a teller cannot release |
| Invariant 1 | An AI escalation never changes the ID's standing from what the rules set |
| Voice | Every language's UPI instruction says "pay again", not "going ahead" |
| Demo | Seeded history trips the rules; seeding needs staff |

## Known gaps

- A verified UPI ID stays trusted for that customer. A real bank might expire it or cap the amount.
- The bank SMS is simulated (demo inbox), like the registration code.
- In a real bank, these rules would run inside the UPI debit-authorisation step, within NPCI's time
  budget. Here they run in the mock core banking.
