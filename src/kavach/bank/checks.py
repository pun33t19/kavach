"""Kavach checks: the record of one safety check on a paused transfer, and its outcomes.

Outcomes are decided by code:
- clear: only with a verified low-risk assessment. It resumes the customer's own instruction (the
  transfer executes). Above the acknowledgement threshold it waits for a staff member instead.
- escalate: always allowed. The transfer stays paused and the case goes to staff.

Nothing here can place or release a hold; that stays in the staff-only hold executor (holds.py).
Checks store the assessment (signals and short quotes), never audio and never the full transcript.
"""

import json
import sqlite3
import uuid
from datetime import datetime, timedelta

from kavach.alerts import rupees
from kavach.bank.service import (
    BankError,
    _move_money,
    audit,
    get_customer,
    get_transfer,
    set_upi_state,
)
from kavach.bank.service import record_pause_answer as service_record_pause_answer
from kavach.bank.store import iso, now, row_dict
from kavach.risk.assessment import RiskAssessment, Signal, corpus

PAUSED = ("cooling_off", "declined_pending_verify")
KAVACH = {"type": "system", "id": "kavach_check", "name": "Kavach", "role": None}


def _case_id(conn: sqlite3.Connection, transfer_id: str) -> str | None:
    row = conn.execute("SELECT id FROM cases WHERE transfer_id=?", (transfer_id,)).fetchone()
    return row["id"] if row else None


def get_check(conn: sqlite3.Connection, check_id: str) -> dict:
    check = row_dict(conn.execute("SELECT * FROM checks WHERE id=?", (check_id,)).fetchone())
    if check is None:
        raise BankError("Check not found", 404)
    check["assessment"] = json.loads(check["assessment"]) if check["assessment"] else None
    check["latency_ms"] = json.loads(check["latency_ms"])
    check["safety_flags"] = json.loads(check.get("safety_flags") or "[]")
    return check


def add_safety_flag(conn: sqlite3.Connection, check_id: str, flag: dict) -> None:
    """A flag made by code, shown on the case card apart from the risk signals (it cites no
    advisory, so it is never one of them: invariant 7)."""
    flags = get_check(conn, check_id)["safety_flags"] + [flag]
    conn.execute(
        "UPDATE checks SET safety_flags=?, updated_at=? WHERE id=?",
        (json.dumps(flags, ensure_ascii=False), iso(now()), check_id),
    )


def checks_for_transfer(conn: sqlite3.Connection, transfer_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id FROM checks WHERE transfer_id=? ORDER BY created_at, rowid", (transfer_id,)
    )
    return [get_check(conn, r["id"]) for r in rows]


STAFF_ONLY_CHECK_STATES = ("escalated", "declined_consent")
ACTIVE_CHECK_STATES = ("consent", "in_progress")
WITH_STAFF = "Bank staff are now handling this transfer. The money stays paused."


def staff_only_reason(conn: sqlite3.Connection, transfer_id: str) -> str | None:
    """Why only a staff member may now decide this transfer, or None if Kavach still may.

    Once the customer tapped YES on the pause screen, any check escalated or was declined, or the
    bank call went unanswered after every retry, no later check can clear it: a person decides.
    """
    transfer = get_transfer(conn, transfer_id)
    if transfer["pause_answer"] == "yes":
        return "customer_answered_yes"
    row = conn.execute(
        "SELECT state FROM checks WHERE transfer_id=? AND state IN (?,?) LIMIT 1",
        (transfer_id, *STAFF_ONLY_CHECK_STATES),
    ).fetchone()
    if row:
        return f"earlier_check_{row['state']}"
    case = conn.execute(
        "SELECT no_answer FROM cases WHERE transfer_id=?", (transfer_id,)
    ).fetchone()
    if case and case["no_answer"]:
        return "no_answer"
    return None


def _insert_check(
    conn: sqlite3.Connection, transfer_id: str, channel: str, call_id: str | None, state: str
) -> str:
    check_id = f"CHK-{uuid.uuid4().hex[:8]}"
    at = iso(now())
    try:
        conn.execute(
            "INSERT INTO checks (id, transfer_id, call_id, channel, state, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (check_id, transfer_id, call_id, channel, state, at, at),
        )
    except sqlite3.IntegrityError as exc:  # one_running_check: another check started just now
        raise BankError("A safety check is already running for this transfer", 409) from exc
    return check_id


def start_check(
    conn: sqlite3.Connection, *, transfer_id: str, channel: str, call_id: str | None = None
) -> dict:
    """One check at a time per transfer, and none once the transfer is with staff."""
    transfer = get_transfer(conn, transfer_id)
    if transfer["state"] not in PAUSED:
        raise BankError("This transfer is not waiting for a safety check", 409)
    if staff_only_reason(conn, transfer_id):
        raise BankError(WITH_STAFF, 409)
    running = conn.execute(
        "SELECT 1 FROM checks WHERE transfer_id=? AND state IN (?,?)",
        (transfer_id, *ACTIVE_CHECK_STATES),
    ).fetchone()
    if running:
        raise BankError("A safety check is already running for this transfer", 409)
    return get_check(conn, _insert_check(conn, transfer_id, channel, call_id, "consent"))


def _set(conn: sqlite3.Connection, check_id: str, **fields) -> None:
    fields["updated_at"] = iso(now())
    columns = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE checks SET {columns} WHERE id=?", (*fields.values(), check_id))  # noqa: S608 - keys are code-defined


def record_consent(conn: sqlite3.Connection, check_id: str, agreed: bool) -> dict:
    check = get_check(conn, check_id)
    if check["state"] != "consent":
        raise BankError("Consent was already recorded", 409)
    if agreed:
        _set(conn, check_id, consent="yes", state="in_progress")
        return get_check(conn, check_id)
    _set(conn, check_id, consent="no")
    return escalate(conn, check_id, reason="declined_consent", state="declined_consent")


def save_assessment(conn: sqlite3.Connection, check_id: str, assessment: RiskAssessment) -> None:
    _set(conn, check_id, assessment=assessment.model_dump_json())


def add_latency(conn: sqlite3.Connection, check_id: str, ms: int) -> None:
    check = get_check(conn, check_id)
    values = (check["latency_ms"] + [int(ms)])[-50:]
    _set(conn, check_id, latency_ms=json.dumps(values))


def _summary(assessment: RiskAssessment | None) -> dict:
    if assessment is None:
        return {}
    return {
        "status": assessment.status,
        "level": assessment.level,
        "signals": [s.type for s in assessment.signals],
        "advisories": [a.id for a in assessment.advisories],
    }


def escalate(
    conn: sqlite3.Connection,
    check_id: str,
    *,
    reason: str,
    assessment: RiskAssessment | None = None,
    priority: bool = False,
    state: str = "escalated",
) -> dict:
    """The money stays paused and the case goes to staff. Always allowed, idempotent."""
    check = get_check(conn, check_id)
    if check["state"] in ("escalated", "declined_consent", "cleared", "clear_pending_ack"):
        return check
    fields = {"state": state, "reason": reason}
    if assessment is not None:
        fields["assessment"] = assessment.model_dump_json()
    _set(conn, check_id, **fields)
    case_id = _case_id(conn, check["transfer_id"])
    if case_id and priority:
        conn.execute("UPDATE cases SET priority=1, updated_at=? WHERE id=?", (iso(now()), case_id))
    audit(
        conn,
        actor=KAVACH,
        action="check_declined_consent" if state == "declined_consent" else "check_escalated",
        case_id=case_id,
        detail={"check_id": check_id, "channel": check["channel"], "reason": reason}
        | _summary(assessment),
    )
    return get_check(conn, check_id)


def clear(
    conn: sqlite3.Connection, check_id: str, assessment: RiskAssessment, *, ack_threshold: int
) -> dict:
    """Resume the customer's own instruction. Refuses anything but a verified low assessment."""
    if not assessment.can_clear:
        raise BankError("Only a verified low-risk assessment can clear a check", 409)
    check = get_check(conn, check_id)
    if check["state"] != "in_progress" or check["consent"] != "yes":
        raise BankError("This check cannot be cleared", 409)
    transfer = get_transfer(conn, check["transfer_id"])
    if transfer["state"] not in PAUSED:
        raise BankError("This transfer is not waiting for a safety check", 409)
    if staff_only_reason(conn, transfer["id"]):  # e.g. the customer tapped YES mid-call
        raise BankError(WITH_STAFF, 409)
    case_id = _case_id(conn, transfer["id"])
    at = iso(now())
    if transfer["kind"] == "upi":
        return _clear_upi(conn, check_id, transfer, case_id, assessment, at)
    if transfer["amount"] > ack_threshold:
        _set(
            conn,
            check_id,
            state="clear_pending_ack",
            reason="above_ack_threshold",
            assessment=assessment.model_dump_json(),
        )
        if case_id:
            conn.execute(
                "UPDATE cases SET state='clear_pending_ack', updated_at=? WHERE id=?", (at, case_id)
            )
        audit(
            conn,
            actor=KAVACH,
            action="check_clear_pending_ack",
            case_id=case_id,
            detail={"check_id": check_id, "amount": transfer["amount"]} | _summary(assessment),
        )
        return get_check(conn, check_id)

    if transfer["kind"] != "fd_closure":
        balance = get_customer(conn, transfer["customer_id"])["accounts"][0]["balance"]
        if transfer["amount"] > balance:  # e.g. another transfer went out while this one waited
            return escalate(conn, check_id, reason="insufficient_balance", assessment=assessment)
    _set(
        conn,
        check_id,
        state="cleared",
        reason="verified_low",
        assessment=assessment.model_dump_json(),
    )
    conn.execute(
        "UPDATE transfers SET state='executed', updated_at=? WHERE id=?", (at, transfer["id"])
    )
    _move_money(conn, transfer["id"])
    if case_id:
        conn.execute("UPDATE cases SET state='cleared', updated_at=? WHERE id=?", (at, case_id))
    audit(
        conn,
        actor=KAVACH,
        action="check_cleared",
        case_id=case_id,
        detail={"check_id": check_id} | _summary(assessment),
    )
    return get_check(conn, check_id)


def _clear_upi(
    conn: sqlite3.Connection,
    check_id: str,
    transfer: dict,
    case_id: str | None,
    assessment: RiskAssessment,
    at: str,
) -> dict:
    """A UPI payment was declined, so there is nothing to resume: the UPI ID becomes verified for
    this customer and they pay again from their UPI app (with their PIN). No money moves here, so
    no staff acknowledgement is needed whatever the amount."""
    _set(
        conn,
        check_id,
        state="cleared",
        reason="verified_low",
        assessment=assessment.model_dump_json(),
    )
    conn.execute(
        "UPDATE transfers SET state='declined_verified', updated_at=? WHERE id=?",
        (at, transfer["id"]),
    )
    upi_id = upi_id_of(conn, transfer)
    set_upi_state(conn, transfer["customer_id"], upi_id, "verified", case_id)
    if case_id:
        conn.execute("UPDATE cases SET state='cleared', updated_at=? WHERE id=?", (at, case_id))
    audit(
        conn,
        actor=KAVACH,
        action="check_cleared",
        case_id=case_id,
        detail={"check_id": check_id, "upi_id_verified": upi_id} | _summary(assessment),
    )
    return get_check(conn, check_id)


def upi_id_of(conn: sqlite3.Connection, transfer: dict) -> str:
    return conn.execute(
        "SELECT identifier FROM payees WHERE id=?", (transfer["payee_id"],)
    ).fetchone()[0]


PRIOR_OUTCOMES = {
    "open": "went to bank staff and is still open",
    "hold_confirmed": "was held by bank staff",
    "protected": "was held by bank staff",
    "released": "was released by bank staff after review",
    "cleared": "cleared",
    "clear_pending_ack": "cleared, waiting for a staff confirmation",
}


def prior_check_note(conn: sqlite3.Connection, customer_id: str, transfer_id: str) -> str | None:
    """One line about this customer's most recent other case in the last 30 days, for the voice
    agent's context. Facts from core banking only: no transcript, no evidence."""
    row = conn.execute(
        "SELECT c.state, c.created_at, tr.kind, tr.amount FROM cases c"
        " JOIN transfers tr ON tr.id = c.transfer_id"
        " WHERE tr.customer_id=? AND tr.id<>? AND c.created_at>=?"
        " ORDER BY c.created_at DESC LIMIT 1",
        (customer_id, transfer_id, iso(now() - timedelta(days=30))),
    ).fetchone()
    if row is None:
        return None
    state, created, kind, amount = row
    days = (now() - datetime.fromisoformat(created)).days
    when = "earlier today" if days == 0 else f"{days} day{'s' if days > 1 else ''} ago"
    what = {"fd_closure": "FD closure", "bank_transfer": "bank transfer", "upi": "UPI payment"}
    outcome = PRIOR_OUTCOMES.get(state, state)
    return (
        f"This customer had a safety check {when} on a {what.get(kind, kind)} of "
        f"{rupees(amount).replace('₹', 'Rs ')}; it {outcome}."
    )


# --- Teller's observation at the counter (ticket #7) ---------------------------------------------

TELLER_ON_CALL_EVIDENCE = "Teller observed: the customer is on a phone call during the transaction."
TELLER_ON_CALL_ADVISORY = "I4C-2024-10-06"  # victims kept on continuous calls, told to keep quiet


def teller_on_call_signal() -> Signal:
    """What the teller saw is a fact, not something for the model to weigh: a code-made signal
    with a fixed citation (invariant 7), like the pause screen's "Yes"."""
    signal = Signal(
        type="isolation_secrecy",
        evidence=TELLER_ON_CALL_EVIDENCE,
        advisory_ids=[TELLER_ON_CALL_ADVISORY],
    )
    assert signal.type in corpus()[TELLER_ON_CALL_ADVISORY]["covers"]  # noqa: S101 - fixed data
    return signal


def observe_on_call(conn: sqlite3.Connection, *, staff: dict, case_id: str) -> None:
    """The teller saw the customer on a phone call. Priority, and the check can no longer clear.
    There is no way to switch it off: a coached customer cannot talk the teller out of it."""
    row = conn.execute(
        "SELECT c.id, c.teller_on_call, t.entry_point FROM cases c"
        " JOIN transfers t ON t.id = c.transfer_id WHERE c.id=?",
        (case_id,),
    ).fetchone()
    if row is None:
        raise BankError("Case not found", 404)
    if row[2] != "branch":
        raise BankError("Only a teller at the counter can record this", 409)
    if row[1]:
        return
    conn.execute(
        "UPDATE cases SET teller_on_call=1, priority=1, updated_at=? WHERE id=?",
        (iso(now()), case_id),
    )
    audit(
        conn,
        actor=staff | {"type": "staff"},
        action="teller_observed_on_call",
        case_id=case_id,
        detail={"signal": "isolation_secrecy", "advisory": TELLER_ON_CALL_ADVISORY},
    )


def teller_saw_call(conn: sqlite3.Connection, transfer_id: str) -> bool:
    row = conn.execute(
        "SELECT teller_on_call FROM cases WHERE transfer_id=?", (transfer_id,)
    ).fetchone()
    return bool(row and row[0])


# --- Pause screen "Yes": a priority case without any model -------------------------------------

PAUSE_YES_EVIDENCE = (
    "Answered YES on the pause screen to: Is someone claiming to be police or CBI asking you to "
    "send money?"
)


def pause_yes_assessment() -> RiskAssessment:
    """Code-built flags with fixed citations (every flag still cites an advisory: invariant 7)."""
    signals = [
        Signal(
            type="authority_impersonation",
            evidence=PAUSE_YES_EVIDENCE,
            advisory_ids=["I4C-2024-10-06"],
        ),
        Signal(
            type="money_for_verification",
            evidence=PAUSE_YES_EVIDENCE,
            advisory_ids=["I4C-2024-10-06"],
        ),
    ]
    advisory = corpus()["I4C-2024-10-06"]
    for s in signals:
        assert s.type in advisory["covers"]  # noqa: S101 - fixed data, checked by tests too
    return RiskAssessment(
        status="ok",
        level="high",
        score=None,
        signals=signals,
        advisories=[{k: advisory[k] for k in ("id", "issuer", "title", "date", "url")}],
        staff_prompt="The customer tapped YES: someone claiming to be police or CBI asked them to "
        "send money. Treat as urgent; call the customer back on the official number.",
        emotion_cue=None,
    )


def priority_from_pause_yes(conn: sqlite3.Connection, transfer_id: str) -> dict:
    # Escalating is always allowed, even while another check runs (that one can then no longer
    # clear), so this record skips start_check's one-at-a-time rule.
    check_id = _insert_check(conn, transfer_id, "pause_answer", None, "consent")
    return escalate(
        conn,
        check_id,
        reason="customer_answered_yes",
        assessment=pause_yes_assessment(),
        priority=True,
    )


def record_pause_answer(conn: sqlite3.Connection, transfer_id: str, answer: str) -> dict:
    """Store the pause-screen answer. A "yes" opens a priority case for fraud ops at once."""
    transfer = service_record_pause_answer(conn, transfer_id, answer)
    if answer == "yes":
        priority_from_pause_yes(conn, transfer_id)
    return transfer


def customer_language(conn: sqlite3.Connection, transfer_id: str) -> str:
    return get_customer(conn, get_transfer(conn, transfer_id)["customer_id"])["language"]
