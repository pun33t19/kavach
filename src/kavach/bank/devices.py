"""Customer devices (simulated device binding), simulated SMS and bank calls.

A phone becomes a customer's registered device only after entering a one-time code sent by "SMS"
to the customer's phone number. Here the SMS lands in `sms_outbox`, which only signed-in staff can
read on the demo panel. In a real bank this is the app's registration with SIM binding and a
DLT-registered SMS sender. Push subscriptions belong to a registered device, so the bank's call
reaches only phones the customer verified.
"""

import hashlib
import hmac
import json
import secrets
import sqlite3
import uuid
from datetime import timedelta

from kavach.bank.checks import staff_only_reason
from kavach.bank.service import BankError, audit, get_customer, get_transfer
from kavach.bank.store import iso, now, row_dict

CODE_TTL = timedelta(minutes=5)
MAX_CODE_ATTEMPTS = 5
MAX_CODES_PER_WINDOW = 5
CODE_WINDOW = timedelta(minutes=10)
MAX_DEVICES_PER_CUSTOMER = 3
RINGING_FOR = timedelta(minutes=15)


def _code_hash(key: bytes, customer_id: str, code: str) -> str:
    return hmac.new(key, f"{customer_id}:{code}".encode(), hashlib.sha256).hexdigest()


def masked_phone(phone: str) -> str:
    digits = [c for c in phone if c.isdigit()]
    return "•••••" + "".join(digits[-2:])


# --- Registration ------------------------------------------------------------------------------


def start_registration(conn: sqlite3.Connection, customer_id: str, key: bytes) -> dict:
    """Send a one-time code to the customer's phone (simulated SMS). One live code at a time."""
    customer = get_customer(conn, customer_id)
    since = iso(now() - CODE_WINDOW)
    recent = conn.execute(
        "SELECT COUNT(*) FROM device_codes WHERE customer_id=? AND created_at>=?",
        (customer_id, since),
    ).fetchone()[0]
    if recent >= MAX_CODES_PER_WINDOW:
        raise BankError("Too many codes requested. Try again in a few minutes.", 429)
    conn.execute("UPDATE device_codes SET used=1 WHERE customer_id=? AND used=0", (customer_id,))
    code = f"{secrets.randbelow(10**6):06d}"
    at = now()
    conn.execute(
        "INSERT INTO device_codes (id, customer_id, code_hash, expires_at, created_at)"
        " VALUES (?,?,?,?,?)",
        (
            uuid.uuid4().hex,
            customer_id,
            _code_hash(key, customer_id, code),
            iso(at + CODE_TTL),
            iso(at),
        ),
    )
    conn.execute(
        "INSERT INTO sms_outbox (customer_id, to_phone, body, sent_at) VALUES (?,?,?,?)",
        (
            customer_id,
            customer["phone"],
            f"Your bank verification code is {code}. Bank staff will never ask for this code.",
            iso(at),
        ),
    )
    return {
        "status": "code_sent",
        "to": masked_phone(customer["phone"]),
        # Internal: the route also sends this by WhatsApp to people who joined with a real number.
        "_body": f"Your Demo Bank verification code is {code}. Bank staff will never ask for this "
        "code.",
        "_code": code,  # for a WhatsApp Content Template ({{2}})
        "_phone": customer["phone"],
        "_email": customer.get("email"),
        "_participant": bool(customer.get("participant")),
    }


def verify_registration(
    conn: sqlite3.Connection, customer_id: str, code: str, label: str, key: bytes
) -> tuple[dict | None, str, int]:
    """Check the code and register the device.

    Returns (device, "", 200) on success or (None, message, status) on refusal. It returns instead
    of raising so that a failed attempt is still counted when the transaction commits.
    """
    row = conn.execute(
        "SELECT * FROM device_codes WHERE customer_id=? AND used=0"
        " ORDER BY created_at DESC LIMIT 1",
        (customer_id,),
    ).fetchone()
    if row is None or row["expires_at"] < iso(now()):
        return None, "This code has expired. Ask for a new one.", 400
    if row["attempts"] >= MAX_CODE_ATTEMPTS:
        conn.execute("UPDATE device_codes SET used=1 WHERE id=?", (row["id"],))
        return None, "Too many wrong attempts. Ask for a new code.", 429
    if not hmac.compare_digest(_code_hash(key, customer_id, code), row["code_hash"]):
        conn.execute("UPDATE device_codes SET attempts=attempts+1 WHERE id=?", (row["id"],))
        return None, "That code is not right. Check the SMS and try again.", 400

    conn.execute("UPDATE device_codes SET used=1 WHERE id=?", (row["id"],))
    customer = get_customer(conn, customer_id)
    device_id = f"D-{uuid.uuid4().hex[:10]}"
    conn.execute(
        "INSERT INTO devices (id, customer_id, label, registered_at) VALUES (?,?,?,?)",
        (device_id, customer_id, label, iso(now())),
    )
    # Keep only the newest devices per customer.
    conn.execute(
        "DELETE FROM devices WHERE customer_id=? AND id NOT IN (SELECT id FROM devices"
        " WHERE customer_id=? ORDER BY registered_at DESC, rowid DESC LIMIT ?)",
        (customer_id, customer_id, MAX_DEVICES_PER_CUSTOMER),
    )
    audit(
        conn,
        actor={"type": "customer", "id": customer_id, "name": customer["name"], "role": None},
        action="device_registered",
        detail={"device_id": device_id, "label": label},
    )
    return get_device(conn, device_id), "", 200


def get_device(conn: sqlite3.Connection, device_id: str) -> dict | None:
    device = row_dict(conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone())
    if device is not None:
        device["alerts"] = device.pop("push_subscription") is not None
    return device


def remove_device(conn: sqlite3.Connection, device_id: str) -> None:
    conn.execute("DELETE FROM devices WHERE id=?", (device_id,))


def save_subscription(conn: sqlite3.Connection, device_id: str, subscription: dict | None) -> None:
    conn.execute(
        "UPDATE devices SET push_subscription=? WHERE id=?",
        (json.dumps(subscription) if subscription else None, device_id),
    )


def clear_devices(conn: sqlite3.Connection) -> int:
    return conn.execute("DELETE FROM devices").rowcount


def list_sms(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute(
        "SELECT s.id, s.customer_id, c.name AS customer_name, s.to_phone, s.body, s.sent_at"
        " FROM sms_outbox s JOIN customers c ON c.id = s.customer_id ORDER BY s.id DESC LIMIT ?",
        (limit,),
    )
    return [dict(r) | {"to_phone": masked_phone(r["to_phone"])} for r in rows]


# --- Bank calls --------------------------------------------------------------------------------


def ring(
    conn: sqlite3.Connection, *, customer_id: str, transfer_id: str
) -> tuple[dict, list[tuple[str, dict]], str]:
    """Start a bank call about a paused transfer.

    Returns the call, the push targets [(device_id, subscription)] and the customer's language.
    Sending the pushes happens outside the database transaction (see device_api.ring_customer).
    """
    customer = get_customer(conn, customer_id)
    transfer = get_transfer(conn, transfer_id)
    if transfer["customer_id"] != customer_id:
        raise BankError("Transfer not found for this customer", 404)
    at = iso(now())
    # One call rings at a time: a new call replaces any earlier unanswered one.
    conn.execute(
        "UPDATE calls SET state='missed', updated_at=? WHERE customer_id=? AND state='ringing'",
        (at, customer_id),
    )
    call_id = f"CALL-{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO calls (id, customer_id, transfer_id, state, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?)",
        (call_id, customer_id, transfer_id, "ringing", at, at),
    )
    case = conn.execute("SELECT id FROM cases WHERE transfer_id=?", (transfer_id,)).fetchone()
    targets = [
        (r["id"], json.loads(r["push_subscription"]))
        for r in conn.execute(
            "SELECT id, push_subscription FROM devices"
            " WHERE customer_id=? AND push_subscription IS NOT NULL",
            (customer_id,),
        )
    ]
    audit(
        conn,
        actor={"type": "system", "id": "bank_call", "name": "Kavach", "role": None},
        action="bank_call_placed",
        case_id=case["id"] if case else None,
        detail={"call_id": call_id, "devices_with_alerts": len(targets)},
    )
    return get_call(conn, call_id), targets, customer["language"]


def get_call(conn: sqlite3.Connection, call_id: str) -> dict:
    call = row_dict(conn.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone())
    if call is None:
        raise BankError("Call not found", 404)
    return call


def latest_paused_transfer(conn: sqlite3.Connection, customer_id: str) -> str:
    """The newest paused transfer Kavach may still check. One already with staff is skipped:
    ringing about it again could only lead to a check that is refused."""
    rows = conn.execute(
        "SELECT id FROM transfers WHERE customer_id=? AND state IN"
        " ('cooling_off', 'declined_pending_verify') ORDER BY created_at DESC, rowid DESC",
        (customer_id,),
    ).fetchall()
    for row in rows:
        if staff_only_reason(conn, row["id"]) is None:
            return row["id"]
    raise BankError("This customer has no paused transfer to call about", 409)


def ringing_calls(conn: sqlite3.Connection, customer_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, transfer_id, created_at FROM calls WHERE customer_id=? AND state='ringing'"
        " AND created_at>=? ORDER BY created_at DESC",
        (customer_id, iso(now() - RINGING_FOR)),
    )
    return [dict(r) for r in rows]


def answer_call(conn: sqlite3.Connection, *, call_id: str, device: dict, answer: str) -> dict:
    call = get_call(conn, call_id)
    if call["customer_id"] != device["customer_id"]:
        raise BankError("Call not found", 404)  # same answer as a missing call: no probing
    if call["state"] != "ringing":
        raise BankError("This call has already ended", 409)
    state = "answered" if answer == "answer" else "declined"
    conn.execute("UPDATE calls SET state=?, updated_at=? WHERE id=?", (state, iso(now()), call_id))
    case = conn.execute(
        "SELECT id FROM cases WHERE transfer_id=?", (call["transfer_id"],)
    ).fetchone()
    customer = get_customer(conn, device["customer_id"])
    audit(
        conn,
        actor={"type": "customer", "id": customer["id"], "name": customer["name"], "role": None},
        action=f"bank_call_{state}",
        case_id=case["id"] if case else None,
        detail={"call_id": call_id, "device_id": device["id"]},
    )
    return get_call(conn, call_id)
