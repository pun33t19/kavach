# 20. Money moves once, and never past the balance

## What changed

Three holes in the demo bank's ledger are closed:

| Hole | Before | Now |
|---|---|---|
| **FD closed twice** | "Close FD early" twice made two closures of the same FD. Releasing both credited the principal twice. | A second closure of an FD that already has an open one is refused (409, "This FD is already being closed"). Paying out an FD that is already closed is refused too. |
| **Concurrent overdraw** | Several transfers sent at the same moment each passed the balance check and all went out, leaving a negative balance. | The debit only happens if the balance still covers it. The others are refused. |
| **Clear without balance check** | A check could clear a paused transfer even after another transfer had used the money. | `checks.clear` re-reads the balance. If it no longer covers the transfer, the check escalates with reason `insufficient_balance` and the money stays paused. |

## Why

The end-to-end test on 12 December found all three. Kavach's own promise ("the AI never moves
money") is about *who* moves it. These bugs are about *how much*: a bank demo that pays an FD out
twice or lets an account go negative loses trust as fast as one that lets a scammer through.

## How it works

**1. Check, then let the database decide.** Each fix has a friendly check in code and a hard
guarantee underneath it. The code check gives a clear message in the normal case. The database
guarantee holds when two requests arrive at the same instant, where both could pass the code
check before either writes.

Why both can pass: Python's `sqlite3` runs a `SELECT` outside any transaction, and only takes the
write lock at the first `INSERT` or `UPDATE`. Two requests can read the same balance, both see
enough money, and both go on to write.

**2. One open closure per FD.** `create_transfer` refuses when `_open_fd_closure` finds a closure
of that FD still in `cooling_off`, `declined_pending_verify` or `held`. A partial unique index
backs it:

```sql
CREATE UNIQUE INDEX IF NOT EXISTS one_open_fd_closure ON transfers(fd_id)
    WHERE kind = 'fd_closure' AND state IN ('cooling_off', 'declined_pending_verify', 'held');
```

`_record_transfer` turns the index's `IntegrityError` into the same 409. A closure that has finished
(executed, or stopped for good) no longer counts, so an FD can be closed again only after the first attempt
is finished.

**3. Conditional writes in `_move_money`.** Both balance writes now say what must still be true:

```sql
UPDATE fds SET status='closed' WHERE id=? AND status='active'
UPDATE accounts SET balance = balance - ? WHERE customer_id=? AND balance >= ?
```

An `UPDATE` runs under the write lock, so its `WHERE` sees the latest data. If no row changed
(`rowcount != 1`), the FD was already closed or the money is no longer there. `_move_money` raises
`BankError(409)` and the caller's whole transaction rolls back: no half-moved money, and the
transfer keeps its earlier state.

**4. Re-check at clear time.** A paused transfer can wait minutes for its check. `checks.clear`
now compares the amount with the current balance before clearing. FD closures are exempt: they
add money to savings instead of taking it. A shortfall escalates to staff instead of failing
silently, so a person sees why the transfer did not go.

## Trade-off

The new index is created when the app starts. A database that already holds two open closures of
one FD (made before this fix) would fail that step. Cloud Run redeploys start with a fresh
database, so this only matters for an old local `data/kavach.db`; delete it or reset the demo.

## How to verify

```bash
uv run pytest tests/test_money_integrity.py -v
```

The seven tests cover: a second closure refused and the FD paid once, the index refusing a second
open closure directly, an already-closed FD never paid again, six transfers sent at once giving
exactly one executed, the conditional debit, a check that can't clear an uncovered transfer, and a
genuine FD closure still paying once.

By hand, on a local copy (`docker compose up --build`):

1. Register a customer in `/customer/` and tap **Close FD early**. Answer **No** on the pause
   screen and go back to Home.
2. Tap **Close FD early** again. The app shows "This FD is already being closed".
3. In `/staff/`, hold and then release the first closure as a manager. The savings balance goes up
   by the FD's principal once, and the FD shows as closed.
