"""Cases, confirmation tokens and the hold executor.

`place_hold` and `release_hold` are the only code paths that change a hold. Each requires a
confirmation token that a signed-in staff member minted for this exact case and action, at most
`ttl` seconds ago, and that has never been used. Agents get no tool that reaches this module, and
no agent role is allowed to mint a token (see security.ACTION_ROLES).
"""

import sqlite3
import time
import unicodedata

from kavach.bank import checks, security
from kavach.bank.service import (
    BankError,
    _move_money,
    audit,
    get_customer,
    get_transfer,
    set_upi_state,
    upi_state,
)
from kavach.bank.store import iso, now, row_dict
from kavach.risk.assessment import corpus

MIN_REASON_LENGTH = 10  # letters or digits, so a reason can't be padding or punctuation
ALLOWED_CONTROL = {"\n", "\r", "\t"}


# --- Staff -------------------------------------------------------------------------------------


def get_staff(conn: sqlite3.Connection, staff_id: str) -> dict | None:
    return row_dict(conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone())


def find_staff_by_username(conn: sqlite3.Connection, username: str) -> dict | None:
    return row_dict(conn.execute("SELECT * FROM staff WHERE username=?", (username,)).fetchone())


def public_staff(staff: dict) -> dict:
    return {k: staff[k] for k in ("id", "username", "name", "role", "branch")} | {
        "can": sorted(a for a, roles in security.ACTION_ROLES.items() if staff["role"] in roles)
    }


# --- Cases -------------------------------------------------------------------------------------


def _case_row(conn: sqlite3.Connection, case_id: str) -> dict:
    case = row_dict(conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone())
    if case is None:
        raise BankError("Case not found", 404)
    return case


def list_cases(conn: sqlite3.Connection) -> list[dict]:
    """The queue: open cases first, newest first within each group."""
    rows = conn.execute(
        """
        SELECT c.id, c.state, c.priority, c.created_at, t.id AS transfer_id, t.kind,
               t.entry_point, t.amount,
               t.state AS transfer_state, cu.name AS customer_name, cu.age AS customer_age,
               p.name AS payee_name
        FROM cases c
        JOIN transfers t ON t.id = c.transfer_id
        JOIN customers cu ON cu.id = t.customer_id
        LEFT JOIN payees p ON p.id = t.payee_id
        ORDER BY c.state NOT IN ('open', 'clear_pending_ack'), c.priority DESC,
                 c.created_at DESC, c.id
        """
    )
    return [dict(r) for r in rows]


def get_case(conn: sqlite3.Connection, case_id: str) -> dict:
    """The case card: case, transfer, customer summary, payee and the case's action log."""
    case = _case_row(conn, case_id)
    transfer = get_transfer(conn, case["transfer_id"])
    customer = get_customer(conn, transfer["customer_id"])
    case["transfer"] = transfer
    case["customer"] = {
        k: customer[k]
        for k in (
            "id",
            "name",
            "age",
            "language",
            "trusted_contact_name",
            "trusted_contact_relation",
        )
    }
    case["payee"] = next((p for p in customer["payees"] if p["id"] == transfer["payee_id"]), None)
    if case["payee"] and case["payee"]["kind"] == "upi":  # review | verified | blocked
        case["payee"]["upi_state"] = upi_state(conn, customer["id"], case["payee"]["identifier"])
    case["checks"] = checks.checks_for_transfer(conn, transfer["id"])
    case["actions"] = [
        row_dict(r)
        for r in conn.execute(
            "SELECT at, actor_type, actor_id, actor_name, actor_role, action, detail"
            " FROM audit_log WHERE case_id=? ORDER BY id",
            (case_id,),
        )
    ]
    # The teller's own observation at the counter: a code-made signal with its citation.
    case["teller_signals"] = []
    if case.get("teller_on_call"):
        signal = checks.teller_on_call_signal()
        advisory = corpus()[signal.advisory_ids[0]]
        case["teller_signals"] = [
            signal.model_dump()
            | {"advisory": {k: advisory[k] for k in ("id", "issuer", "date", "url", "title")}}
        ]
    # Repeat attempts are linked to the earlier cases they matched (stored when the case opened).
    case["related_cases"] = next(
        (
            a["detail"].get("related_cases", [])
            for a in case["actions"]
            if a["action"] == "case_opened"
        ),
        [],
    )
    return case


# --- Confirmation tokens -----------------------------------------------------------------------


def _require_allowed(role: str, action: str) -> None:
    if action not in security.ACTION_ROLES:
        raise BankError("Unknown action")
    if role not in security.ACTION_ROLES[action]:
        allowed = ", ".join(sorted(security.ACTION_ROLES[action]))
        raise BankError(f"Only {allowed} may {action} a case", 403)


def mint_token(
    conn: sqlite3.Connection,
    *,
    staff: dict,
    case_id: str,
    action: str,
    key: bytes,
    ttl_seconds: int,
) -> str:
    """Issue a single-use token for one staff decision on one case. Staff endpoints only."""
    _require_allowed(staff["role"], action)
    _case_row(conn, case_id)
    payload = {
        "typ": "confirm",
        "jti": security.new_token_id(),
        "staff_id": staff["id"],
        "role": staff["role"],
        "case_id": case_id,
        "action": action,
        "exp": int(time.time()) + ttl_seconds,
    }
    return security.sign(payload, key)


def _redeem(
    conn: sqlite3.Connection, *, token: str, key: bytes, staff: dict, case_id: str, action: str
) -> None:
    """Check every binding on the token, then mark it used. Raises BankError on any mismatch."""
    payload = security.unsign(token, key)
    if payload is None or payload.get("typ") != "confirm":
        raise BankError("Confirmation token is missing, invalid or expired", 403)
    if payload.get("case_id") != case_id or payload.get("action") != action:
        raise BankError("Confirmation token was issued for a different case or action", 403)
    if payload.get("staff_id") != staff["id"]:
        raise BankError("Confirmation token belongs to another staff member", 403)
    _require_allowed(payload.get("role", ""), action)  # role when minted
    _require_allowed(staff["role"], action)  # role now
    try:
        conn.execute(
            "INSERT INTO used_tokens (token_id, used_at) VALUES (?,?)",
            (payload["jti"], iso(now())),
        )
    except sqlite3.IntegrityError as exc:
        raise BankError("Confirmation token has already been used", 403) from exc


# --- Hold executor -----------------------------------------------------------------------------


def place_hold(
    conn: sqlite3.Connection, *, staff: dict, case_id: str, token: str, key: bytes
) -> dict:
    _redeem(conn, token=token, key=key, staff=staff, case_id=case_id, action="hold")
    case = _case_row(conn, case_id)
    transfer = get_transfer(conn, case["transfer_id"])
    if case["state"] != "open" or transfer["state"] not in (
        "cooling_off",
        "declined_pending_verify",
    ):
        raise BankError("Only an open case with a paused transfer can be held", 409)
    at = iso(now())
    conn.execute("UPDATE cases SET state='hold_confirmed', updated_at=? WHERE id=?", (at, case_id))
    conn.execute("UPDATE transfers SET state='held', updated_at=? WHERE id=?", (at, transfer["id"]))
    if transfer["kind"] == "upi":  # a staff decision: payments to this UPI ID stay stopped
        set_upi_state(
            conn, transfer["customer_id"], checks.upi_id_of(conn, transfer), "blocked", case_id
        )
    audit(
        conn,
        actor=staff | {"type": "staff"},
        action="hold_confirmed",
        case_id=case_id,
        detail={"transfer_id": transfer["id"], "amount": transfer["amount"]},
    )
    return get_case(conn, case_id)


def check_reason(reason: str) -> str:
    """A release reason a person wrote and can read back: no invisible characters, and at least
    MIN_REASON_LENGTH letters or digits. Returns it stripped."""
    reason = reason.strip()
    # Cf: zero-width spaces and joiners, direction marks; Cc: control characters. Either can make
    # a reason look written in the audit log while saying nothing.
    if any(
        unicodedata.category(ch) == "Cf"
        or (unicodedata.category(ch) == "Cc" and ch not in ALLOWED_CONTROL)
        for ch in reason
    ):
        raise BankError("The reason has invisible characters. Type it again in plain words")
    if sum(ch.isalnum() for ch in reason) < MIN_REASON_LENGTH:
        raise BankError(
            f"A written reason with at least {MIN_REASON_LENGTH} letters or digits is required"
        )
    return reason


def release_hold(
    conn: sqlite3.Connection, *, staff: dict, case_id: str, token: str, reason: str, key: bytes
) -> dict:
    """Release = staff decided the transfer is genuine, so it executes and the money moves."""
    reason = check_reason(reason)
    _redeem(conn, token=token, key=key, staff=staff, case_id=case_id, action="release")
    case = _case_row(conn, case_id)
    transfer = get_transfer(conn, case["transfer_id"])
    if case["state"] != "hold_confirmed" or transfer["state"] != "held":
        raise BankError("Only a confirmed hold can be released", 409)
    if transfer["kind"] == "upi":
        return _release_upi(conn, staff=staff, case_id=case_id, transfer=transfer, reason=reason)
    if transfer["kind"] != "fd_closure":
        balance = get_customer(conn, transfer["customer_id"])["accounts"][0]["balance"]
        if transfer["amount"] > balance:
            raise BankError("Insufficient balance to complete the released transfer", 409)
    at = iso(now())
    conn.execute(
        "UPDATE cases SET state='released', release_reason=?, updated_at=? WHERE id=?",
        (reason, at, case_id),
    )
    conn.execute(
        "UPDATE transfers SET state='executed', updated_at=? WHERE id=?", (at, transfer["id"])
    )
    _move_money(conn, transfer["id"])
    audit(
        conn,
        actor=staff | {"type": "staff"},
        action="hold_released",
        case_id=case_id,
        detail={"transfer_id": transfer["id"], "amount": transfer["amount"], "reason": reason},
    )
    return get_case(conn, case_id)


def _release_upi(
    conn: sqlite3.Connection, *, staff: dict, case_id: str, transfer: dict, reason: str
) -> dict:
    """The declined UPI payment never executes: staff vouch for the UPI ID instead, and the
    customer pays again from their UPI app. No money moves here."""
    at = iso(now())
    conn.execute(
        "UPDATE cases SET state='released', release_reason=?, updated_at=? WHERE id=?",
        (reason, at, case_id),
    )
    conn.execute(
        "UPDATE transfers SET state='declined_verified', updated_at=? WHERE id=?",
        (at, transfer["id"]),
    )
    upi_id = checks.upi_id_of(conn, transfer)
    set_upi_state(conn, transfer["customer_id"], upi_id, "verified", case_id)
    audit(
        conn,
        actor=staff | {"type": "staff"},
        action="hold_released",
        case_id=case_id,
        detail={"transfer_id": transfer["id"], "upi_id_verified": upi_id, "reason": reason},
    )
    return get_case(conn, case_id)


def acknowledge_clear(
    conn: sqlite3.Connection, *, staff: dict, case_id: str, token: str, key: bytes
) -> dict:
    """A staff member confirms a large transfer that Kavach verified as low risk. Token-gated."""
    _redeem(conn, token=token, key=key, staff=staff, case_id=case_id, action="ack_clear")
    case = _case_row(conn, case_id)
    transfer = get_transfer(conn, case["transfer_id"])
    if case["state"] != "clear_pending_ack" or transfer["state"] not in checks.PAUSED:
        raise BankError("Only a verified clear waiting for acknowledgement can be confirmed", 409)
    if transfer["kind"] != "fd_closure":
        balance = get_customer(conn, transfer["customer_id"])["accounts"][0]["balance"]
        if transfer["amount"] > balance:
            raise BankError("Insufficient balance to complete the transfer", 409)
    at = iso(now())
    conn.execute("UPDATE cases SET state='cleared', updated_at=? WHERE id=?", (at, case_id))
    conn.execute(
        "UPDATE transfers SET state='executed', updated_at=? WHERE id=?", (at, transfer["id"])
    )
    conn.execute(
        "UPDATE checks SET state='cleared', reason='staff_acknowledged', updated_at=?"
        " WHERE transfer_id=? AND state='clear_pending_ack'",
        (at, transfer["id"]),
    )
    _move_money(conn, transfer["id"])
    audit(
        conn,
        actor=staff | {"type": "staff"},
        action="clear_acknowledged",
        case_id=case_id,
        detail={"transfer_id": transfer["id"], "amount": transfer["amount"]},
    )
    return get_case(conn, case_id)
