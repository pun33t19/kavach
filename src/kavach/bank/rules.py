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


@dataclass(frozen=True)
class TransferFacts:
    """Everything the rules need, gathered by the caller. Keeps the rules pure and testable."""

    kind: str  # fd_closure | bank_transfer | upi
    amount: int
    customer_age: int
    customer_usual_max_transfer: int
    payee_added_at: datetime | None
    now: datetime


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


RULES = {
    "fd_closure_large": fd_closure_large,
    "new_payee_large": new_payee_large,
    "senior_unusual_amount": senior_unusual_amount,
}

RULE_DESCRIPTIONS = {
    "fd_closure_large": "Premature FD closure of ₹2,00,000 or more",
    "new_payee_large": "₹50,000 or more to a payee added in the last 24 hours",
    "senior_unusual_amount": "Customer aged 60+ moving at least 3x their usual largest transfer",
}


def evaluate(facts: TransferFacts, thresholds: Thresholds | None = None) -> list[str]:
    t = thresholds or Thresholds()
    return [rule_id for rule_id, rule in RULES.items() if rule(facts, t)]
