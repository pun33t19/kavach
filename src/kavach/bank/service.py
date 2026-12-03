"""Mock core banking operations. Every function takes an open connection (one transaction)."""

import json
import sqlite3
import uuid
from datetime import datetime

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
        amount = fd["principal"]
    else:
        if payee is None:
            raise BankError("A payee is required")
        if not amount or amount <= 0:
            raise BankError("Amount must be positive")
        if amount > customer["accounts"][0]["balance"]:
            raise BankError("Insufficient balance")

    facts = rules.TransferFacts(
        kind=kind,
        amount=amount,
        customer_age=customer["age"],
        customer_usual_max_transfer=customer["usual_max_transfer"],
        payee_added_at=datetime.fromisoformat(payee["added_at"]) if payee else None,
        now=at,
    )
    flagged = rules.evaluate(facts, thresholds)
    if not flagged:
        state = "executed"
    elif kind == "upi":
        state = "declined_pending_verify"
    else:
        state = "cooling_off"

    transfer_id = f"T-{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO transfers (id, customer_id, entry_point, kind, amount, payee_id, fd_id, state,"
        " flagged_rules, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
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
    if state == "executed":
        _move_money(conn, transfer_id)
    else:
        _open_case(conn, transfer_id, flagged, at)
    return get_transfer(conn, transfer_id)


def _open_case(
    conn: sqlite3.Connection, transfer_id: str, flagged: list[str], at: datetime
) -> None:
    """Every flagged transfer gets a case for staff. Only staff actions move it past 'open'."""
    case_id = f"K-{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO cases (id, transfer_id, state, created_at, updated_at) VALUES (?,?,?,?,?)",
        (case_id, transfer_id, "open", iso(at), iso(at)),
    )
    audit(
        conn,
        actor={"type": "system", "id": "risk_rules", "name": "Risk rules", "role": None},
        action="case_opened",
        case_id=case_id,
        detail={"transfer_id": transfer_id, "flagged_rules": flagged},
        at=at,
    )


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


def _move_money(conn: sqlite3.Connection, transfer_id: str) -> None:
    """Apply an executed transfer to balances. Called only for transfers in state 'executed'."""
    t = get_transfer(conn, transfer_id)
    if t["kind"] == "fd_closure":
        conn.execute("UPDATE fds SET status='closed' WHERE id=?", (t["fd_id"],))
        if t["payee_id"] is None:  # proceeds stay in savings
            conn.execute(
                "UPDATE accounts SET balance = balance + ? WHERE customer_id=?",
                (t["amount"], t["customer_id"]),
            )
    else:
        conn.execute(
            "UPDATE accounts SET balance = balance - ? WHERE customer_id=?",
            (t["amount"], t["customer_id"]),
        )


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
    conn.execute(
        "UPDATE transfers SET pause_answer=?, updated_at=? WHERE id=?",
        (answer, iso(now()), transfer_id),
    )
    return get_transfer(conn, transfer_id)
