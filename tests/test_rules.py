"""Ticket 02: rule boundaries that need a controlled clock."""

from datetime import UTC, datetime, timedelta

from kavach.bank import rules

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def facts(**overrides):
    base = dict(
        kind="bank_transfer",
        amount=60_000,
        customer_age=40,
        customer_usual_max_transfer=1_00_000,
        payee_added_at=None,
        now=NOW,
    )
    return rules.TransferFacts(**(base | overrides))


def test_payee_added_23h_ago_is_new():
    f = facts(payee_added_at=NOW - timedelta(hours=23, minutes=59))
    assert rules.evaluate(f) == ["new_payee_large"]


def test_payee_added_24h_ago_is_not_new():
    f = facts(payee_added_at=NOW - timedelta(hours=24))
    assert rules.evaluate(f) == []


def test_multiple_rules_can_fire_together():
    f = facts(
        kind="fd_closure",
        amount=8_00_000,
        customer_age=71,
        customer_usual_max_transfer=40_000,
        payee_added_at=NOW - timedelta(hours=1),
    )
    assert set(rules.evaluate(f)) == {
        "fd_closure_large",
        "new_payee_large",
        "senior_unusual_amount",
    }
