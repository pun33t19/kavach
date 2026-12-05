"""Read-only views of Kavach cases for the back-office agent (ticket 12).

The fraud team asks the agent questions in Gemini Enterprise ("show today's Kavach holds"); the
agent calls these views through /api/agent. Nothing here writes to the bank, and each view carries
less than the staff case card:

- no phone numbers, email addresses, account numbers or UPI handles (they are never selected),
- a person who joined the demo as themselves (invariant 6) is "Demo participant", with no age and
  no trusted contact,
- no transcript and no evidence quotes: only each risk signal's type and the advisories it cites.

Days are Indian days (IST), because the fraud team reads "today" that way.
"""

import json
import sqlite3
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta

from kavach.bank.rules import RULE_DESCRIPTIONS
from kavach.bank.service import BankError
from kavach.bank.store import INDIA, iso, now
from kavach.risk.assessment import SIGNAL_DESCRIPTIONS, corpus

OPEN_STATES = ("open", "clear_pending_ack")
HELD_STATES = ("hold_confirmed", "protected")

CASE_STATES = {
    "open": "Open: waiting for staff to decide",
    "clear_pending_ack": "Verified low risk: waiting for one staff acknowledgement",
    "hold_confirmed": "Held by staff",
    "protected": "Held by staff",
    "released": "Released by a manager or fraud-ops officer",
    "cleared": "Cleared: the payment went ahead",
}
KINDS = {"fd_closure": "FD closure", "bank_transfer": "Bank transfer", "upi": "UPI payment"}
ENTRY_POINTS = {"app": "Mobile app", "branch": "Branch", "upi": "UPI"}
PARTICIPANT = "Demo participant"
MAX_TREND_DAYS = 90


def india_day(text: str | None) -> date:
    """'today', 'yesterday' or YYYY-MM-DD, as a date in India."""
    today = now().astimezone(INDIA).date()
    if text in (None, "", "today"):
        return today
    if text == "yesterday":
        return today - timedelta(days=1)
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise BankError("Day must be today, yesterday or YYYY-MM-DD", 422) from exc


def _bounds(first: date, last: date) -> tuple[str, str]:
    """UTC ISO strings from the start of `first` to the end of `last`, both Indian days."""
    start = datetime.combine(first, time.min, INDIA)
    end = datetime.combine(last + timedelta(days=1), time.min, INDIA)
    return iso(start.astimezone(UTC)), iso(end.astimezone(UTC))


def _case_rows(conn: sqlite3.Connection, where: str = "1", params: tuple = ()) -> list[dict]:
    rows = conn.execute(
        f"""
        SELECT c.id, c.state, c.priority, c.no_answer, c.teller_on_call, c.release_reason,
               c.created_at, c.updated_at, t.id AS transfer_id, t.kind, t.entry_point, t.amount,
               t.state AS transfer_state, t.flagged_rules, cu.name AS customer_name,
               cu.age AS customer_age, cu.language, cu.participant, p.name AS payee_name,
               p.kind AS payee_kind
        FROM cases c
        JOIN transfers t ON t.id = c.transfer_id
        JOIN customers cu ON cu.id = t.customer_id
        LEFT JOIN payees p ON p.id = t.payee_id
        WHERE {where}
        ORDER BY c.state NOT IN ('open', 'clear_pending_ack'), c.priority DESC,
                 c.created_at DESC, c.id
        """,  # noqa: S608 - `where` is one of the fixed clauses in this module
        params,
    )
    return [dict(r) for r in rows]


def _summary(row: dict) -> dict:
    """One case as the agent sees it."""
    rules = json.loads(row["flagged_rules"] or "[]")
    participant = bool(row["participant"])
    return {
        "case_id": row["id"],
        "state": row["state"],
        "state_label": CASE_STATES.get(row["state"], row["state"]),
        "fraud_ops_first": bool(row["priority"]),
        "opened_at": _india_time(row["created_at"]),
        "updated_at": _india_time(row["updated_at"]),
        "customer": PARTICIPANT if participant else row["customer_name"],
        "customer_age": None if participant else row["customer_age"],
        "language": row["language"],
        "kind": KINDS.get(row["kind"], row["kind"]),
        "entry_point": ENTRY_POINTS.get(row["entry_point"], row["entry_point"]),
        "amount_rupees": row["amount"],
        "payee": row["payee_name"],
        "transfer_state": row["transfer_state"],
        "rules": [RULE_DESCRIPTIONS.get(r, r) for r in rules],
        "bank_call_unanswered": bool(row["no_answer"]),
        "teller_saw_customer_on_a_call": bool(row["teller_on_call"]),
        "release_reason": row["release_reason"],
    }


def _india_time(text: str) -> str:
    return datetime.fromisoformat(text).astimezone(INDIA).strftime("%Y-%m-%d %H:%M IST")


def list_cases(conn: sqlite3.Connection, *, day: str | None = None, state: str = "all") -> dict:
    """Cases opened on one Indian day (default today), filtered by state group.

    `state`: all | open | held | released | cleared.
    """
    groups = {
        "all": None,
        "open": OPEN_STATES,
        "held": HELD_STATES,
        "released": ("released",),
        "cleared": ("cleared",),
    }
    if state not in groups:
        raise BankError("State must be all, open, held, released or cleared", 422)
    when = india_day(day)
    start, end = _bounds(when, when)
    where, params = "c.created_at >= ? AND c.created_at < ?", (start, end)
    if groups[state]:
        where += f" AND c.state IN ({','.join('?' * len(groups[state]))})"
        params += groups[state]
    cases = [_summary(r) for r in _case_rows(conn, where, params)]
    return {"day": when.isoformat(), "state": state, "count": len(cases), "cases": cases}


def get_case(conn: sqlite3.Connection, case_id: str) -> dict:
    """One case with its checks' risk levels, signals and cited advisories, and staff actions."""
    rows = _case_rows(conn, "c.id = ?", (case_id,))
    if not rows:
        raise BankError("Case not found", 404)
    case = _summary(rows[0])
    advisories = corpus()
    case["checks"] = []
    for check in conn.execute(
        "SELECT channel, state, consent, reason, assessment, created_at FROM checks"
        " WHERE transfer_id=? ORDER BY created_at, rowid",
        (rows[0]["transfer_id"],),
    ):
        assessment = json.loads(check["assessment"]) if check["assessment"] else {}
        case["checks"].append(
            {
                "channel": check["channel"],
                "outcome": check["state"],
                "consent": check["consent"],
                "reason": check["reason"],
                "risk_level": assessment.get("level"),
                "signals": [
                    {
                        "type": s["type"],
                        "meaning": SIGNAL_DESCRIPTIONS.get(s["type"], ""),
                        "advisories": [_advisory(advisories, a) for a in s["advisory_ids"]],
                    }
                    for s in assessment.get("signals", [])
                ],
                "at": _india_time(check["created_at"]),
            }
        )
    case["staff_actions"] = [
        {"at": _india_time(r["at"]), "role": r["actor_role"], "action": r["action"]}
        for r in conn.execute(
            "SELECT at, actor_role, action FROM audit_log WHERE case_id=? AND actor_type='staff'"
            " ORDER BY id",
            (case_id,),
        )
    ]
    return case


def _advisory(advisories: dict, advisory_id: str) -> dict:
    a = advisories.get(advisory_id, {})
    return {
        "id": advisory_id,
        "issuer": a.get("issuer"),
        "title": a.get("title"),
        "url": a.get("url"),
    }


def daily_digest(conn: sqlite3.Connection, *, day: str | None = None) -> dict:
    """The 6 pm digest: what Kavach paused on one Indian day and where each case stands."""
    when = india_day(day)
    start, end = _bounds(when, when)
    cases = [
        _summary(r)
        for r in _case_rows(conn, "c.created_at >= ? AND c.created_at < ?", (start, end))
    ]
    by_state = Counter(c["state"] for c in cases)
    held = [c for c in cases if c["state"] in HELD_STATES]
    still_open = [c for c in cases if c["state"] in OPEN_STATES]
    return {
        "day": when.isoformat(),
        "cases_opened": len(cases),
        "by_state": {CASE_STATES.get(k, k): v for k, v in sorted(by_state.items())},
        "held_count": len(held),
        "held_rupees": sum(c["amount_rupees"] for c in held),
        "released_count": by_state["released"],
        "cleared_count": by_state["cleared"],
        "open_count": len(still_open),
        "open_fraud_ops_first": [c["case_id"] for c in still_open if c["fraud_ops_first"]],
        "by_entry_point": dict(Counter(c["entry_point"] for c in cases)),
        "top_rules": Counter(r for c in cases for r in c["rules"]).most_common(5),
        "held_cases": held,
        "open_cases": still_open,
    }


def scam_trends(conn: sqlite3.Connection, *, days: int = 7) -> dict:
    """The weekly brief: which patterns and scam signals Kavach saw, with the advisories behind
    each signal, over the last `days` Indian days (today included)."""
    if not 1 <= days <= MAX_TREND_DAYS:
        raise BankError(f"Days must be between 1 and {MAX_TREND_DAYS}", 422)
    last = india_day("today")
    first = last - timedelta(days=days - 1)
    start, end = _bounds(first, last)
    cases = [
        _summary(r)
        for r in _case_rows(conn, "c.created_at >= ? AND c.created_at < ?", (start, end))
    ]
    signals: Counter = Counter()
    cited: dict[str, set] = {}
    levels: Counter = Counter()
    for check in conn.execute(
        "SELECT ch.assessment FROM checks ch JOIN cases c ON c.transfer_id = ch.transfer_id"
        " WHERE c.created_at >= ? AND c.created_at < ? AND ch.assessment IS NOT NULL",
        (start, end),
    ):
        assessment = json.loads(check["assessment"])
        levels[assessment.get("level") or "none"] += 1
        for s in assessment.get("signals", []):
            signals[s["type"]] += 1
            cited.setdefault(s["type"], set()).update(s["advisory_ids"])
    advisories = corpus()
    return {
        "from": first.isoformat(),
        "to": last.isoformat(),
        "cases_opened": len(cases),
        "held_count": sum(c["state"] in HELD_STATES for c in cases),
        "held_rupees": sum(c["amount_rupees"] for c in cases if c["state"] in HELD_STATES),
        "rupees_paused": sum(c["amount_rupees"] for c in cases),
        "by_kind": dict(Counter(c["kind"] for c in cases)),
        "by_entry_point": dict(Counter(c["entry_point"] for c in cases)),
        "by_language": dict(Counter(c["language"] for c in cases)),
        "rules": Counter(r for c in cases for r in c["rules"]).most_common(),
        "risk_levels": dict(levels),
        "signals": [
            {
                "type": kind,
                "meaning": SIGNAL_DESCRIPTIONS.get(kind, ""),
                "count": count,
                "advisories": [_advisory(advisories, a) for a in sorted(cited[kind])],
            }
            for kind, count in signals.most_common()
        ],
        "pressure_signalled": sum(c["fraud_ops_first"] for c in cases),
        "teller_saw_customer_on_a_call": sum(c["teller_saw_customer_on_a_call"] for c in cases),
    }
