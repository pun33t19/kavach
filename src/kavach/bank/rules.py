"""Deterministic risk rules. These decide *whether* a Kavach check runs. They are not AI.

Each rule returns its id when it fires. A transfer is flagged if any rule fires.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Thresholds:
    fd_closure_min: int = 2_00_000
    new_payee_window_hours: int = 24
    new_payee_amount_min: int = 50_000
    senior_age: int = 60
    senior_multiple_of_usual: int = 3
    # UPI patterns (ticket #8). UPI's limit is Rs 1,00,000 a payment; "maximum-size" means near it.
    upi_max_size_min: int = 90_000
    upi_max_size_window_hours: int = 48
    upi_max_size_count: int = 3  # this payment is the third
    upi_new_ids_window_hours: int = 24
    upi_new_ids_count: int = 2
    fd_to_upi_window_hours: int = 72
    fd_to_upi_amount_min: int = 20_000
    upi_burst_window_minutes: int = 10
    upi_burst_count: int = 3  # this payment is the third to the same new UPI ID
    upi_burst_total_min: int = 10_000
    # Repeat attempts (ticket #11).
    repeat_window_days: int = 7
    repeat_amount_min: int = 10_000  # below this, only a new payee counts as a repeat attempt
    repeat_new_payee_hours: int = 24
    payee_case_window_days: int = 30


@dataclass(frozen=True)
class TransferFacts:
    """Everything the rules need, gathered by the caller. Keeps the rules pure and testable."""

    kind: str  # fd_closure | bank_transfer | upi
    amount: int
    customer_age: int
    customer_usual_max_transfer: int
    payee_added_at: datetime | None
    now: datetime
    # UPI history, gathered by core banking (declined attempts count too). Zero for other kinds.
    upi_id_verified: bool = False  # a cleared check or a staff release vouched for this UPI ID
    upi_large_earlier: int = 0  # earlier UPI payments of maximum size in the window
    upi_new_ids: int = 0  # distinct UPI IDs first seen in the window, this one included
    upi_same_id_earlier: int = 0  # earlier payments to this same new UPI ID in the burst window
    upi_same_id_earlier_total: int = 0  # their total amount
    fd_closed_hours_ago: float | None = None  # last FD closure paid into savings
    # Repeat attempts, any channel, looked up by core banking.
    earlier_case_open: bool = False  # this customer's earlier case is still open or held
    payee_in_other_case: bool = False  # this payee is in another customer's escalated/held case


def fd_closure_large(f: TransferFacts, t: Thresholds) -> bool:
    return f.kind == "fd_closure" and f.amount >= t.fd_closure_min


def new_payee_large(f: TransferFacts, t: Thresholds) -> bool:
    if f.payee_added_at is None:
        return False
    is_new = f.now - f.payee_added_at < timedelta(hours=t.new_payee_window_hours)
    return is_new and f.amount >= t.new_payee_amount_min


def senior_unusual_amount(f: TransferFacts, t: Thresholds) -> bool:
    return (
        f.customer_age >= t.senior_age
        and f.amount >= t.senior_multiple_of_usual * f.customer_usual_max_transfer
    )


def upi_max_size_repeat(f: TransferFacts, t: Thresholds) -> bool:
    """A senior's third maximum-size UPI payment within 48 hours."""
    return (
        f.kind == "upi"
        and f.customer_age >= t.senior_age
        and f.amount >= t.upi_max_size_min
        and f.upi_large_earlier + 1 >= t.upi_max_size_count
    )


def upi_new_ids(f: TransferFacts, t: Thresholds) -> bool:
    """Payments to two or more never-paid UPI IDs within 24 hours (this one is new)."""
    return f.kind == "upi" and _upi_id_is_new(f, t) and f.upi_new_ids >= t.upi_new_ids_count


def fd_then_upi(f: TransferFacts, t: Thresholds) -> bool:
    """An FD broken into savings, then UPI payments out."""
    return (
        f.kind == "upi"
        and f.fd_closed_hours_ago is not None
        and f.fd_closed_hours_ago <= t.fd_to_upi_window_hours
        and f.amount >= t.fd_to_upi_amount_min
    )


def upi_rapid_repeat(f: TransferFacts, t: Thresholds) -> bool:
    """Small payments again and again to one new UPI ID within minutes (learner's rule)."""
    return (
        f.kind == "upi"
        and _upi_id_is_new(f, t)
        and f.upi_same_id_earlier + 1 >= t.upi_burst_count
        and f.upi_same_id_earlier_total + f.amount >= t.upi_burst_total_min
    )


def _upi_id_is_new(f: TransferFacts, t: Thresholds) -> bool:
    if f.payee_added_at is None:
        return False
    return f.now - f.payee_added_at < timedelta(hours=t.upi_new_ids_window_hours)


def repeat_attempt(f: TransferFacts, t: Thresholds) -> bool:
    """The same customer tries again (any channel) while an earlier case is open or held: to a new
    payee, or for Rs 10,000 or more. Everyday small payments to long-known payees go through
    (learner's decision): the scammer's move is "send it by UPI instead, to this new ID"."""
    if not f.earlier_case_open:
        return False
    new_payee = f.payee_added_at is not None and f.now - f.payee_added_at < timedelta(
        hours=t.repeat_new_payee_hours
    )
    return new_payee or f.amount >= t.repeat_amount_min


def payee_in_other_case(f: TransferFacts, t: Thresholds) -> bool:
    """This payee or UPI ID is already in another customer's escalated or held case: a likely
    mule account. Fires at any amount."""
    return f.payee_in_other_case


REPEAT_RULES = {
    "repeat_attempt": repeat_attempt,
    "payee_in_other_case": payee_in_other_case,
}

RULES = {
    "fd_closure_large": fd_closure_large,
    "new_payee_large": new_payee_large,
    "senior_unusual_amount": senior_unusual_amount,
    "upi_max_size_repeat": upi_max_size_repeat,
    "upi_new_ids": upi_new_ids,
    "fd_then_upi": fd_then_upi,
    "upi_rapid_repeat": upi_rapid_repeat,
    **REPEAT_RULES,
}

RULE_DESCRIPTIONS = {
    "fd_closure_large": "Premature FD closure of ₹2,00,000 or more",
    "new_payee_large": "₹50,000 or more to a payee added in the last 24 hours",
    "senior_unusual_amount": "Customer aged 60+ moving at least 3x their usual largest transfer",
    "upi_max_size_repeat": "Third UPI payment of ₹90,000 or more within 48 hours by a customer "
    "aged 60+",
    "upi_new_ids": "UPI payments to two or more never-paid UPI IDs within 24 hours",
    "fd_then_upi": "FD broken into savings in the last 72 hours, then a UPI payment of ₹20,000 or "
    "more",
    "upi_rapid_repeat": "Third quick payment within 10 minutes to the same new UPI ID, ₹10,000 or "
    "more in total",
    "repeat_attempt": "Repeat attempt: this customer's earlier case is still open or held",
    "payee_in_other_case": "Payee already in another customer's escalated or held case",
}


def evaluate(facts: TransferFacts, thresholds: Thresholds | None = None) -> list[str]:
    t = thresholds or Thresholds()
    if facts.kind == "upi" and facts.upi_id_verified:
        # A check cleared it or staff released it, so the retry goes through, unless the ID has
        # since turned up in another victim's case (or this customer has a case still open).
        return [rule_id for rule_id, rule in REPEAT_RULES.items() if rule(facts, t)]
    return [rule_id for rule_id, rule in RULES.items() if rule(facts, t)]
