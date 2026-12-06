"""The protect pack: alert records, the 1930 packet, no-answer routing and demo participants.

Nothing here sends anything by itself: staff routes decide to send, and the app's alert sender
does the sending. Kavach never files the 1930 / cybercrime.gov.in complaint; it prepares the facts
for a person to file.
"""

import sqlite3
import uuid
from datetime import datetime, timedelta

from kavach.alerts import mask, rounded_amount, rupees
from kavach.bank import checks as checks_module
from kavach.bank.service import BankError, audit, get_customer, get_transfer
from kavach.bank.store import iso, now, row_dict, seed_statement_history

FINAL_CHECK_STATES = ("cleared", "clear_pending_ack", "escalated", "declined_consent")
UNANSWERED_CALL_STATES = ("ringing", "declined", "busy", "missed")
KAVACH = {"type": "system", "id": "bank_call", "name": "Kavach", "role": None}


# --- Alerts ------------------------------------------------------------------------------------


def record_alert(
    conn: sqlite3.Connection,
    *,
    case_id: str | None,
    customer_id: str,
    kind: str,
    to: str,
    provider: str,
    provider_id: str | None,
    status: str,
    error: str | None,
    body: str,
    sent_by: str,
) -> dict:
    alert_id = f"AL-{uuid.uuid4().hex[:8]}"
    at = iso(now())
    conn.execute(
        "INSERT INTO alerts (id, case_id, customer_id, kind, to_masked, provider, provider_id,"
        " status, error, body, sent_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            alert_id,
            case_id,
            customer_id,
            kind,
            mask(to),
            provider,
            provider_id,
            status,
            error,
            body,
            sent_by,
            at,
            at,
        ),
    )
    return get_alert(conn, alert_id)


def get_alert(conn: sqlite3.Connection, alert_id: str) -> dict:
    return dict(conn.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone())


def alerts_for_case(conn: sqlite3.Connection, case_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM alerts WHERE case_id=? ORDER BY created_at, rowid", (case_id,)
    )
    return [dict(r) for r in rows]


def recent_alerts(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM alerts ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
    )
    return [dict(r) for r in rows]


def set_alert_status(conn: sqlite3.Connection, alert_id: str, status: str, error: str | None):
    conn.execute(
        "UPDATE alerts SET status=?, error=COALESCE(?, error), updated_at=? WHERE id=?",
        (status, error, iso(now()), alert_id),
    )


# Webhooks can arrive late, twice or out of order: a status only ever moves forward.
STATUS_RANK = {"queued": 0, "sent": 1, "delivered": 2, "read": 3}


def apply_delivery_status(
    conn: sqlite3.Connection, provider: str, provider_id: str, status: str, error: str | None
) -> bool:
    """Record a delivery status pushed by the provider. Returns whether anything changed."""
    row = conn.execute(
        "SELECT id, status FROM alerts WHERE provider=? AND provider_id=?", (provider, provider_id)
    ).fetchone()
    if row is None or row["status"] == "failed":
        return False
    if status == "failed" or STATUS_RANK.get(status, -1) > STATUS_RANK.get(row["status"], 0):
        set_alert_status(conn, row["id"], status, error)
        return True
    return False


# --- Case facts for alerts and the 1930 packet -------------------------------------------------


def _case(conn: sqlite3.Connection, case_id: str) -> dict:
    case = row_dict(conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone())
    if case is None:
        raise BankError("Case not found", 404)
    return case


def contact_alert_facts(conn: sqlite3.Connection, case_id: str) -> dict:
    """Who to alert and the fields for the message. Allowed after a confirmed hold or no answer."""
    case = _case(conn, case_id)
    if case["state"] != "hold_confirmed" and not case["no_answer"]:
        raise BankError(
            "Alert the trusted contact after confirming a hold (or after no answer)", 409
        )
    transfer = get_transfer(conn, case["transfer_id"])
    customer = get_customer(conn, transfer["customer_id"])
    if not customer["trusted_contact_phone"]:
        raise BankError("This customer has no trusted contact on file", 409)
    return {
        "to": customer["trusted_contact_phone"],
        "email": customer.get("trusted_contact_email"),
        "language": customer["trusted_contact_language"] or customer["language"],
        "customer": customer["name"],
        "relation": customer.get("relation_to_contact"),
        "customer_id": customer["id"],
        "participant": bool(customer["participant"]),
        "amount": rounded_amount(transfer["amount"]),
        "case": case_id,
    }


def packet(conn: sqlite3.Connection, case_id: str) -> dict:
    """The facts a person needs to file a financial-fraud complaint (1930 / cybercrime.gov.in).

    Field groups follow the National Cyber Crime Reporting Portal's financial-fraud complaint:
    complainant, incident, transaction, suspect and evidence. Never submitted by Kavach.
    """
    case = _case(conn, case_id)
    transfer = get_transfer(conn, case["transfer_id"])
    customer = get_customer(conn, transfer["customer_id"])
    payee = next((p for p in customer["payees"] if p["id"] == transfer["payee_id"]), None)
    checks = checks_module.checks_for_transfer(conn, transfer["id"])
    assessment = next((c["assessment"] for c in reversed(checks) if c["assessment"]), None)
    timeline = [
        {"at": r["at"], "action": r["action"], "by": r["actor_name"]}
        for r in conn.execute(
            "SELECT at, action, actor_name FROM audit_log WHERE case_id=? ORDER BY id", (case_id,)
        )
    ]
    return {
        "case_id": case_id,
        "category": "Online financial fraud: impersonation of police or government officials "
        "('digital arrest')",
        "complainant": {
            "name": customer["name"],
            "age": customer["age"],
            "mobile": mask(customer["phone"]),
            "language": customer["language"],
        },
        "incident": {
            "reported_by_bank_at": transfer["created_at"],
            "entry_point": transfer["entry_point"],
            "description": "The bank's risk rules paused a large transfer and Kavach's safety "
            "check found signs that the customer was being pressured by people posing as "
            "officials.",
        },
        "transaction": {
            "reference": transfer["id"],
            "kind": transfer["kind"],
            "amount": rupees(transfer["amount"]),
            "status": transfer["state"],
            "flagged_because": transfer["flag_reasons"],
        },
        "suspect": {
            "payee_name": payee["name"] if payee else None,
            "payee_account_or_upi": payee["identifier"] if payee else None,
            "payee_added_at": payee["added_at"] if payee else None,
        },
        "evidence": {
            "signals": (assessment or {}).get("signals", []),
            "advisories": (assessment or {}).get("advisories", []),
        },
        "timeline": timeline,
        "how_to_file": "Call 1930 (National Cyber Crime Helpline) or file at cybercrime.gov.in "
        "under financial fraud. A person must file it; Kavach does not.",
        "packet_summary": {
            "customer": customer["name"],
            "amount": rupees(transfer["amount"]),
            "payee": (payee["name"] + " (" + payee["identifier"] + ")") if payee else "self",
            "date": transfer["created_at"][:10],
            "case": case_id,
        },
        "customer_id": customer["id"],
        "participant": bool(customer["participant"]),
        "contact_phone": customer["trusted_contact_phone"],
        "customer_phone": customer["phone"],
        "contact_email": customer.get("trusted_contact_email"),
        "customer_email": customer.get("email"),
        "relation_to_contact": customer.get("relation_to_contact"),
    }


# --- No-answer routing -------------------------------------------------------------------------


def calls_due(conn: sqlite3.Connection, *, at: datetime, interval_s: int, retries: int):
    """Decide, for every paused transfer whose bank call went unanswered, what happens next.

    Returns (to_ring, to_mark): transfers to call again, and cases that ran out of retries.
    """
    to_ring, to_mark = [], []
    rows = conn.execute(
        "SELECT t.id AS transfer_id, t.customer_id, c.id AS case_id FROM transfers t"
        " JOIN cases c ON c.transfer_id = t.id"
        " WHERE t.state IN ('cooling_off', 'declined_pending_verify')"
        " AND t.entry_point IN ('app', 'upi') AND c.state = 'open' AND c.no_answer = 0"
    ).fetchall()
    for row in rows:
        final = conn.execute(
            "SELECT 1 FROM checks WHERE transfer_id=? AND state IN (?,?,?,?)",
            (row["transfer_id"], *FINAL_CHECK_STATES),
        ).fetchone()
        if final:
            continue
        calls = conn.execute(
            "SELECT state, created_at FROM calls WHERE transfer_id=? ORDER BY created_at, rowid",
            (row["transfer_id"],),
        ).fetchall()
        if not calls or calls[-1]["state"] not in UNANSWERED_CALL_STATES:
            continue
        if at - datetime.fromisoformat(calls[-1]["created_at"]) < timedelta(seconds=interval_s):
            continue
        if len(calls) < 1 + retries:
            to_ring.append((row["customer_id"], row["transfer_id"]))
        else:
            to_mark.append(row["case_id"])
    return to_ring, to_mark


def mark_no_answer(conn: sqlite3.Connection, case_id: str, attempts: int) -> None:
    conn.execute(
        "UPDATE cases SET no_answer=1, priority=1, updated_at=? WHERE id=?", (iso(now()), case_id)
    )
    audit(
        conn,
        actor=KAVACH,
        action="no_answer",
        case_id=case_id,
        detail={"attempts": attempts, "recommended": "alert_trusted_contact"},
    )


# --- Demo participants (invariant 6: consent, masked, deleted after 24 h) -----------------------


def create_participant(
    conn: sqlite3.Connection,
    *,
    name: str,
    phone: str,
    language: str,
    age: int,
    contact_name: str,
    contact_phone: str,
    hours: int,
    email: str | None = None,
    contact_email: str | None = None,
    relation_to_contact: str | None = None,
) -> str:
    # 64 random bits: public customer routes take this id without a sign-in, so it must be secret.
    customer_id = f"J-{uuid.uuid4().hex[:16]}"
    at = now()
    conn.execute(
        "INSERT INTO customers (id, name, age, language, phone, usual_max_transfer,"
        " trusted_contact_name, trusted_contact_relation, trusted_contact_phone,"
        " trusted_contact_language, email, trusted_contact_email, relation_to_contact,"
        " participant, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
        (
            customer_id,
            name,
            age,
            language,
            phone,
            50_000,
            contact_name,
            "trusted contact",
            contact_phone,
            language,
            email,
            contact_email,
            relation_to_contact,
            iso(at + timedelta(hours=hours)),
        ),
    )
    short = customer_id[2:]
    conn.execute("INSERT INTO accounts VALUES (?,?,?)", (f"A-{short}", customer_id, 1_50_000))
    conn.execute(
        "INSERT INTO fds (id, customer_id, principal) VALUES (?,?,?)",
        (f"FD-{short}-1", customer_id, 6_00_000),
    )
    long_ago = iso(at - timedelta(days=400))
    conn.execute(
        "INSERT INTO payees VALUES (?,?,?,?,?,?)",
        (
            f"P-{short}-1",
            customer_id,
            "Electricity board",
            "bank",
            "XXXX0001 / SBIN0000001",
            long_ago,
        ),
    )
    conn.execute(
        "INSERT INTO payees VALUES (?,?,?,?,?,?)",
        (f"P-{short}-2", customer_id, "Local grocery", "upi", f"grocer{short}@okdemo", long_ago),
    )
    # Synthetic history only: no real name (not even the trusted contact's) goes in the statement.
    seed_statement_history(conn, customer_id, shop="Local grocery", family="Family", age=age)
    return customer_id


def purge_participants(conn: sqlite3.Connection, *, at: datetime | None = None) -> int:
    """Delete every participant whose 24 hours are up, with everything that refers to them."""
    at = at or now()
    ids = [
        r[0]
        for r in conn.execute(
            "SELECT id FROM customers WHERE participant=1 AND expires_at <= ?", (iso(at),)
        )
    ]
    for cid in ids:
        transfers = [
            r[0] for r in conn.execute("SELECT id FROM transfers WHERE customer_id=?", (cid,))
        ]
        cases = [
            r[0]
            for t in transfers
            for r in conn.execute("SELECT id FROM cases WHERE transfer_id=?", (t,))
        ]
        for case_id in cases:
            conn.execute("DELETE FROM alerts WHERE case_id=?", (case_id,))
            conn.execute("DELETE FROM audit_log WHERE case_id=?", (case_id,))
        conn.execute("DELETE FROM audit_log WHERE actor_id=?", (cid,))
        conn.execute("DELETE FROM alerts WHERE customer_id=?", (cid,))
        for t in transfers:
            conn.execute("DELETE FROM checks WHERE transfer_id=?", (t,))
        conn.execute("DELETE FROM calls WHERE customer_id=?", (cid,))
        for t in transfers:
            conn.execute("DELETE FROM cases WHERE transfer_id=?", (t,))
        for table in (
            "transfers",
            "payees",
            "fds",
            "accounts",
            "devices",
            "device_codes",
            "sms_outbox",
            "upi_ids",
            "statement_history",
        ):
            conn.execute(f"DELETE FROM {table} WHERE customer_id=?", (cid,))  # noqa: S608 - fixed names
        conn.execute("DELETE FROM customers WHERE id=?", (cid,))
    return len(ids)
