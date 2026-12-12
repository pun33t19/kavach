"""Mock core banking operations. Every function takes an open connection (one transaction)."""

import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta

from kavach.bank import rules
from kavach.bank.store import iso, now, row_dict


class BankError(Exception):
    """A request the bank refuses. `status` maps to the HTTP status code."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def get_customer(conn: sqlite3.Connection, customer_id: str) -> dict:
    customer = row_dict(
        conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
    )
    if customer is None:
        raise BankError("Customer not found", 404)
    customer["accounts"] = [
        dict(r) for r in conn.execute("SELECT * FROM accounts WHERE customer_id=?", (customer_id,))
    ]
    customer["fds"] = [
        dict(r) for r in conn.execute("SELECT * FROM fds WHERE customer_id=?", (customer_id,))
    ]
    customer["payees"] = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM payees WHERE customer_id=? ORDER BY added_at DESC", (customer_id,)
        )
    ]
    return customer


# What a transfer's state means on the customer's statement. Executed needs no note; every other
# state moved no money (yet), so the app shows the note and greys the amount.
STATEMENT_STATUS = {
    "cooling_off": "Paused for a safety check",
    "declined_pending_verify": "Stopped for a safety check",
    "declined_under_review": "Stopped: UPI ID under safety review",
    "held": "Held by your bank",
    "declined_verified": "Not paid: you can pay again",
}


def statement(conn: sqlite3.Connection, customer_id: str, *, limit: int = 100) -> dict:
    """The savings statement: the customer's own transfers in every state, plus the synthetic past
    entries, newest first. Amounts are + for money in and - for money out."""
    customer = get_customer(conn, customer_id)
    payees = {p["id"]: p for p in customer["payees"]}
    entries = []
    rows = conn.execute(
        "SELECT * FROM transfers WHERE customer_id=? ORDER BY created_at DESC LIMIT ?",
        (customer_id, limit),
    )
    for t in rows:
        payee = payees.get(t["payee_id"])
        if t["kind"] == "fd_closure":
            # Proceeds go to savings (money in), or straight on to a payee (money out).
            title = f"FD closure, to {payee['name']}" if payee else "FD closure"
            amount = -t["amount"] if payee else t["amount"]
            channel = "At the branch" if t["entry_point"] == "branch" else "Fixed deposit"
        else:
            title = f"To {payee['name']}" if payee else "Payment"
            amount = -t["amount"]
            channel = "UPI" if t["kind"] == "upi" else "Bank transfer"
        entries.append(
            {
                "id": t["id"],
                "at": t["created_at"],
                "title": title,
                "channel": channel,
                "amount": amount,
                "state": t["state"],
                "done": t["state"] == "executed",
                "status": STATEMENT_STATUS.get(t["state"]),
            }
        )
    rows = conn.execute(
        "SELECT * FROM statement_history WHERE customer_id=? ORDER BY at DESC LIMIT ?",
        (customer_id, limit),
    )
    for h in rows:
        entries.append(
            {
                "id": h["id"],
                "at": h["at"],
                "title": h["title"],
                "channel": h["channel"],
                "amount": h["amount"],
                "state": "executed",
                "done": True,
                "status": None,
            }
        )
    entries.sort(key=lambda e: e["at"], reverse=True)
    return {"balance": customer["accounts"][0]["balance"], "entries": entries[:limit]}


def list_customers(conn: sqlite3.Connection) -> list[dict]:
    """The synthetic demo customers. People who joined as themselves are never listed publicly."""
    rows = conn.execute("SELECT id, name, age, language FROM customers WHERE participant=0")
    return [dict(r) for r in rows]


def add_payee(
    conn: sqlite3.Connection, customer_id: str, name: str, kind: str, identifier: str
) -> dict:
    get_customer(conn, customer_id)
    if kind not in ("bank", "upi"):
        raise BankError("Payee kind must be 'bank' or 'upi'")
    payee_id = f"P-{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO payees VALUES (?,?,?,?,?,?)",
        (payee_id, customer_id, name.strip(), kind, identifier.strip(), iso(now())),
    )
    return dict(conn.execute("SELECT * FROM payees WHERE id=?", (payee_id,)).fetchone())


# --- UPI ------------------------------------------------------------------------------------------

UPI_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}@[a-z][a-z0-9]{1,31}")
UPI_LIMIT = 1_00_000  # per payment
UNDER_REVIEW = ("review", "blocked")


def upi_payee(
    conn: sqlite3.Connection, customer_id: str, upi_id: str, name: str | None, at: datetime
) -> dict:
    """The bank sees the payee's UPI ID inside the payment request (customers never "add" UPI
    payees at their bank). The first time it sees an ID for a customer is when it became known."""
    upi_id = upi_id.strip().lower()
    if not UPI_ID_PATTERN.fullmatch(upi_id):
        raise BankError("Enter a UPI ID like name@bank")
    row = conn.execute(
        "SELECT * FROM payees WHERE customer_id=? AND kind='upi' AND identifier=?",
        (customer_id, upi_id),
    ).fetchone()
    if row:
        return dict(row)
    payee_id = f"P-{uuid.uuid4().hex[:8]}"
    shown = (name or "").strip()[:80] or upi_id.split("@")[0]
    conn.execute(
        "INSERT INTO payees VALUES (?,?,?,?,?,?)",
        (payee_id, customer_id, shown, "upi", upi_id, iso(at)),
    )
    return dict(conn.execute("SELECT * FROM payees WHERE id=?", (payee_id,)).fetchone())


def upi_state(conn: sqlite3.Connection, customer_id: str, upi_id: str) -> str | None:
    row = conn.execute(
        "SELECT state FROM upi_ids WHERE customer_id=? AND upi_id=?", (customer_id, upi_id)
    ).fetchone()
    return row[0] if row else None


def set_upi_state(
    conn: sqlite3.Connection, customer_id: str, upi_id: str, state: str, case_id: str | None
) -> None:
    conn.execute(
        "INSERT INTO upi_ids (customer_id, upi_id, state, case_id, updated_at) VALUES (?,?,?,?,?)"
        " ON CONFLICT (customer_id, upi_id) DO UPDATE SET state=excluded.state,"
        " case_id=excluded.case_id, updated_at=excluded.updated_at",
        (customer_id, upi_id, state, case_id, iso(now())),
    )


def _upi_history(
    conn: sqlite3.Connection, customer_id: str, payee: dict, at: datetime, t: rules.Thresholds
) -> dict:
    """What the UPI rules need from the bank's own records. Every attempt counts, declined ones
    too: a scammer's "try again" is itself a signal."""

    def since(**delta) -> str:
        return iso(at - timedelta(**delta))

    large = conn.execute(
        "SELECT COUNT(*) FROM transfers WHERE customer_id=? AND kind='upi' AND amount>=?"
        " AND created_at>=?",
        (customer_id, t.upi_max_size_min, since(hours=t.upi_max_size_window_hours)),
    ).fetchone()[0]
    window = since(hours=t.upi_new_ids_window_hours)
    new_ids = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT t.payee_id FROM transfers t JOIN payees p ON p.id=t.payee_id"
            " WHERE t.customer_id=? AND t.kind='upi' AND p.added_at>=? AND t.created_at>=?",
            (customer_id, window, window),
        )
    }
    if payee["added_at"] >= window:
        new_ids.add(payee["id"])
    same = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM transfers WHERE customer_id=?"
        " AND payee_id=? AND created_at>=?",
        (customer_id, payee["id"], since(minutes=t.upi_burst_window_minutes)),
    ).fetchone()
    fd = conn.execute(
        "SELECT updated_at FROM transfers WHERE customer_id=? AND kind='fd_closure'"
        " AND state='executed' AND payee_id IS NULL ORDER BY updated_at DESC LIMIT 1",
        (customer_id,),
    ).fetchone()
    return {
        "upi_id_verified": upi_state(conn, customer_id, payee["identifier"]) == "verified",
        "upi_large_earlier": large,
        "upi_new_ids": len(new_ids),
        "upi_same_id_earlier": same[0],
        "upi_same_id_earlier_total": same[1],
        "fd_closed_hours_ago": (at - datetime.fromisoformat(fd[0])).total_seconds() / 3600
        if fd
        else None,
    }


def _repeat_history(
    conn: sqlite3.Connection,
    customer_id: str,
    payee: dict | None,
    at: datetime,
    t: rules.Thresholds,
) -> dict:
    """Repeat attempts across channels, from the bank's own records (no AI). Returns the facts and
    the related cases, so the new case can be linked to them."""
    earlier = conn.execute(
        "SELECT c.id FROM cases c JOIN transfers tr ON tr.id = c.transfer_id"
        " WHERE tr.customer_id=? AND c.state IN ('open', 'hold_confirmed', 'protected')"
        " AND c.created_at>=? ORDER BY c.created_at DESC",
        (customer_id, iso(at - timedelta(days=t.repeat_window_days))),
    ).fetchall()
    others = []
    if payee is not None:
        others = conn.execute(
            "SELECT DISTINCT c.id FROM cases c JOIN transfers tr ON tr.id = c.transfer_id"
            " JOIN payees p ON p.id = tr.payee_id"
            " WHERE p.identifier=? AND tr.customer_id<>? AND c.created_at>=?"
            " AND (c.state IN ('hold_confirmed', 'protected') OR (c.state='open' AND ("
            "  c.priority=1 OR c.no_answer=1 OR EXISTS (SELECT 1 FROM checks k"
            "   WHERE k.transfer_id=tr.id AND k.state='escalated'))))",
            (payee["identifier"], customer_id, iso(at - timedelta(days=t.payee_case_window_days))),
        ).fetchall()
    return {
        "facts": {"earlier_case_open": bool(earlier), "payee_in_other_case": bool(others)},
        "related": [{"case_id": r[0], "why": "same customer"} for r in earlier]
        + [{"case_id": r[0], "why": "same payee, another customer"} for r in others],
    }


def pay_upi(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    upi_id: str,
    amount: int,
    name: str | None,
    thresholds: rules.Thresholds,
    at: datetime | None = None,
) -> dict:
    """A UPI debit request, as the customer's bank receives it from any UPI app."""
    at = at or now()
    get_customer(conn, customer_id)
    if not 0 < amount <= UPI_LIMIT:
        raise BankError("A UPI payment must be between ₹1 and ₹1,00,000")
    payee = upi_payee(conn, customer_id, upi_id, name, at)
    return create_transfer(
        conn,
        customer_id=customer_id,
        entry_point="upi",
        kind="upi",
        amount=amount,
        payee_id=payee["id"],
        fd_id=None,
        thresholds=thresholds,
        at=at,
    )


def notify_upi_declined(conn: sqlite3.Connection, transfer: dict, number: str) -> None:
    """The bank's SMS (simulated: it lands in the demo SMS inbox), so the customer knows the
    bank stopped the payment and that the call which follows is real."""
    customer = get_customer(conn, transfer["customer_id"])
    upi_id = conn.execute(
        "SELECT identifier FROM payees WHERE id=?", (transfer["payee_id"],)
    ).fetchone()[0]
    body = (
        f"Demo Bank: your UPI payment of Rs {transfer['amount']:,} to {upi_id} was stopped for a "
        f"safety check. Your money is safe. We will call you from {number}. Never share your UPI "
        "PIN or OTP with anyone."
    )
    conn.execute(
        "INSERT INTO sms_outbox (customer_id, to_phone, body, sent_at) VALUES (?,?,?,?)",
        (customer["id"], customer["phone"], body, iso(now())),
    )


# The demo's "Seed UPI history" button: earlier payments for the time-based rules.
DEMO_SUSPECT_UPI = ("Refund helpdesk", "refund.helpdesk@okdemo")


def seed_upi_history(conn: sqlite3.Connection, customer_id: str, pattern: str) -> dict:
    """max_size: two Rs 95,000 UPI payments yesterday to the customer's own family UPI ID (so the
    next near-limit payment is the third in 48 h). rapid_repeat: two Rs 5,000 payments in the last
    few minutes to a new UPI ID (so a third one trips the rule). History only: no balance change."""
    customer = get_customer(conn, customer_id)
    at = now()
    if pattern == "max_size":
        payee = next(p for p in customer["payees"] if p["kind"] == "upi")
        times, amount = [at - timedelta(hours=26), at - timedelta(hours=20)], 95_000
    else:
        payee = upi_payee(
            conn, customer_id, DEMO_SUSPECT_UPI[1], DEMO_SUSPECT_UPI[0], at - timedelta(minutes=5)
        )
        times, amount = [at - timedelta(minutes=5), at - timedelta(minutes=3)], 5_000
    for when in times:
        conn.execute(
            "INSERT INTO transfers (id, customer_id, entry_point, kind, amount, payee_id, state,"
            " flagged_rules, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                f"T-{uuid.uuid4().hex[:8]}",
                customer_id,
                "upi",
                "upi",
                amount,
                payee["id"],
                "executed",
                "[]",
                iso(when),
                iso(when),
            ),
        )
    return {
        "pattern": pattern,
        "payments": len(times),
        "upi_id": payee["identifier"],
        "amount": amount,
    }


# --- Transfers ------------------------------------------------------------------------------------


def create_transfer(
    conn: sqlite3.Connection,
    *,
    customer_id: str,
    entry_point: str,
    kind: str,
    amount: int | None,
    payee_id: str | None,
    fd_id: str | None,
    thresholds: rules.Thresholds,
    at: datetime | None = None,
) -> dict:
    at = at or now()
    customer = get_customer(conn, customer_id)
    if entry_point not in ("app", "branch", "upi"):
        raise BankError("Unknown entry point")
    if kind not in ("fd_closure", "bank_transfer", "upi"):
        raise BankError("Unknown transfer kind")
    if (kind == "upi") != (entry_point == "upi"):
        raise BankError("UPI payments come only from the upi entry point")

    payee = None
    if payee_id is not None:
        payee = next((p for p in customer["payees"] if p["id"] == payee_id), None)
        if payee is None:
            raise BankError("Payee not found for this customer", 404)
        if (kind == "upi") != (payee["kind"] == "upi"):
            raise BankError("Payee type does not match the transfer")

    if kind == "fd_closure":
        fd = next(
            (f for f in customer["fds"] if f["id"] == fd_id and f["status"] == "active"), None
        )
        if fd is None:
            raise BankError("Active FD not found for this customer", 404)
        if _open_fd_closure(conn, fd_id):
            raise BankError(FD_ALREADY_CLOSING, 409)
        amount = fd["principal"]
    else:
        if payee is None:
            raise BankError("A payee is required")
        if not amount or amount <= 0:
            raise BankError("Amount must be positive")
        if amount > customer["accounts"][0]["balance"]:
            raise BankError("Insufficient balance")

    history = {}
    if kind == "upi":
        # Payments to a UPI ID under review are declined at once: one check, one case.
        if upi_state(conn, customer_id, payee["identifier"]) in UNDER_REVIEW:
            return _record_transfer(
                conn,
                customer_id,
                entry_point,
                kind,
                amount,
                payee_id,
                None,
                "declined_under_review",
                [],
                at,
            )
        history = _upi_history(conn, customer_id, payee, at, thresholds)
    repeat = _repeat_history(conn, customer_id, payee, at, thresholds)
    facts = rules.TransferFacts(
        kind=kind,
        amount=amount,
        customer_age=customer["age"],
        customer_usual_max_transfer=customer["usual_max_transfer"],
        payee_added_at=datetime.fromisoformat(payee["added_at"]) if payee else None,
        now=at,
        **history,
        **repeat["facts"],
    )
    flagged = rules.evaluate(facts, thresholds)
    if not flagged:
        state = "executed"
    elif kind == "upi":
        state = "declined_pending_verify"  # UPI cannot wait: decline now, verify after
    else:
        state = "cooling_off"
    related = repeat["related"] if set(flagged) & set(rules.REPEAT_RULES) else []
    transfer = _record_transfer(
        conn,
        customer_id,
        entry_point,
        kind,
        amount,
        payee_id,
        fd_id,
        state,
        flagged,
        at,
        related=related,
    )
    if state == "declined_pending_verify" and set(flagged) != {"repeat_attempt"}:
        # Set by the deterministic rules, not by the AI: the UPI ID stays under review until a
        # verified-low check or a staff decision. A repeat attempt alone is about the customer's
        # situation, not this payee, so the ID's standing is left as it was (learner's decision).
        set_upi_state(conn, customer_id, payee["identifier"], "review", transfer["case_id"])
    return transfer


def _record_transfer(
    conn: sqlite3.Connection,
    customer_id: str,
    entry_point: str,
    kind: str,
    amount: int,
    payee_id: str | None,
    fd_id: str | None,
    state: str,
    flagged: list[str],
    at: datetime,
    related: list[dict] | None = None,
) -> dict:

    transfer_id = f"T-{uuid.uuid4().hex[:8]}"
    try:
        conn.execute(
            "INSERT INTO transfers (id, customer_id, entry_point, kind, amount, payee_id, fd_id,"
            " state, flagged_rules, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                transfer_id,
                customer_id,
                entry_point,
                kind,
                amount,
                payee_id,
                fd_id,
                state,
                json.dumps(flagged),
                iso(at),
                iso(at),
            ),
        )
    except sqlite3.IntegrityError as exc:  # one_open_fd_closure: a closure started just now
        raise BankError(FD_ALREADY_CLOSING, 409) from exc
    case_id = None
    if state == "executed":
        _move_money(conn, transfer_id)
    elif flagged:
        case_id = _open_case(conn, transfer_id, flagged, at, related or [])
    return get_transfer(conn, transfer_id) | {"case_id": case_id}


def _open_case(
    conn: sqlite3.Connection,
    transfer_id: str,
    flagged: list[str],
    at: datetime,
    related: list[dict] | None = None,
) -> str:
    """Every flagged transfer gets a case for staff. Only staff actions move it past 'open'."""
    case_id = f"K-{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO cases (id, transfer_id, state, priority, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?)",
        # A repeat attempt goes to the front of the queue, linked to the earlier case.
        (case_id, transfer_id, "open", 1 if related else 0, iso(at), iso(at)),
    )
    audit(
        conn,
        actor={"type": "system", "id": "risk_rules", "name": "Risk rules", "role": None},
        action="case_opened",
        case_id=case_id,
        detail={"transfer_id": transfer_id, "flagged_rules": flagged}
        | ({"related_cases": related} if related else {}),
        at=at,
    )
    return case_id


def audit(
    conn: sqlite3.Connection,
    *,
    actor: dict,
    action: str,
    case_id: str | None = None,
    detail: dict | None = None,
    at: datetime | None = None,
) -> None:
    """Append one line to the audit log. `actor` is a staff row or a system component."""
    conn.execute(
        "INSERT INTO audit_log (at, actor_type, actor_id, actor_name, actor_role, action, case_id,"
        " detail) VALUES (?,?,?,?,?,?,?,?)",
        (
            iso(at or now()),
            actor.get("type", "staff"),
            actor["id"],
            actor["name"],
            actor.get("role"),
            action,
            case_id,
            json.dumps(detail or {}),
        ),
    )


OPEN_TRANSFER_STATES = ("cooling_off", "declined_pending_verify", "held")
FD_ALREADY_CLOSING = "This FD is already being closed"


def _open_fd_closure(conn: sqlite3.Connection, fd_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM transfers WHERE fd_id=? AND kind='fd_closure' AND state IN (?,?,?)",
            (fd_id, *OPEN_TRANSFER_STATES),
        ).fetchone()
        is not None
    )


def _move_money(conn: sqlite3.Connection, transfer_id: str) -> None:
    """Apply an executed transfer to balances. Called only for transfers in state 'executed'.

    Both writes are conditional, so they hold even when two requests race: an FD is paid out only
    while it is still active, and a debit happens only if the balance covers it. Each runs under
    the database's write lock, so the condition is checked against the latest balance. A refusal
    raises, and the caller's whole transaction rolls back.
    """
    t = get_transfer(conn, transfer_id)
    if t["kind"] == "fd_closure":
        closed = conn.execute(
            "UPDATE fds SET status='closed' WHERE id=? AND status='active'", (t["fd_id"],)
        )
        if closed.rowcount != 1:
            raise BankError("This FD is already closed", 409)
        if t["payee_id"] is None:  # proceeds stay in savings
            conn.execute(
                "UPDATE accounts SET balance = balance + ? WHERE customer_id=?",
                (t["amount"], t["customer_id"]),
            )
    else:
        debited = conn.execute(
            "UPDATE accounts SET balance = balance - ? WHERE customer_id=? AND balance >= ?",
            (t["amount"], t["customer_id"], t["amount"]),
        )
        if debited.rowcount != 1:
            raise BankError("Insufficient balance", 409)


def get_transfer(conn: sqlite3.Connection, transfer_id: str) -> dict:
    transfer = row_dict(
        conn.execute("SELECT * FROM transfers WHERE id=?", (transfer_id,)).fetchone()
    )
    if transfer is None:
        raise BankError("Transfer not found", 404)
    transfer["flag_reasons"] = [rules.RULE_DESCRIPTIONS[r] for r in transfer["flagged_rules"]]
    return transfer


def record_pause_answer(conn: sqlite3.Connection, transfer_id: str, answer: str) -> dict:
    transfer = get_transfer(conn, transfer_id)
    if transfer["state"] not in ("cooling_off", "declined_pending_verify"):
        raise BankError("This transfer is not waiting for a safety check", 409)
    if answer not in ("yes", "no"):
        raise BankError("Answer must be 'yes' or 'no'")
    if transfer["pause_answer"] is not None:  # a later "no" must never undo a "yes"
        raise BankError("This question was already answered", 409)
    conn.execute(
        "UPDATE transfers SET pause_answer=?, updated_at=? WHERE id=?",
        (answer, iso(now()), transfer_id),
    )
    return get_transfer(conn, transfer_id)
