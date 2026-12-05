"""Ticket #8: UPI decline-and-verify, the four UPI pattern rules, verified and blocked UPI IDs.

Everything goes through the HTTP API, as a UPI app's payment request would reach the bank.
"""

import sqlite3
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from conftest import sign_in
from fastapi.testclient import TestClient
from test_protect import case_of, db
from test_voice import high, low, registered_phone

from kavach import risk_client
from kavach.bank import rules

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def pay(client, upi_id, amount, customer="C001"):
    response = client.post(
        "/api/upi/payments", json={"customer_id": customer, "upi_id": upi_id, "amount": amount}
    )
    assert response.status_code == 201, response.text
    return response.json()


def history(app, customer, upi_id, amount, minutes_ago, added_minutes_ago=None):
    """An earlier UPI payment straight into the bank's records (the time-based rules need it)."""
    with sqlite3.connect(app.state.settings.db_path) as conn:
        row = conn.execute(
            "SELECT id FROM payees WHERE customer_id=? AND identifier=?", (customer, upi_id)
        ).fetchone()
        if row:
            payee_id = row[0]
        else:
            payee_id = f"P-{uuid.uuid4().hex[:8]}"
            added = datetime.now(UTC) - timedelta(minutes=added_minutes_ago or minutes_ago)
            conn.execute(
                "INSERT INTO payees VALUES (?,?,?,?,?,?)",
                (payee_id, customer, upi_id, "upi", upi_id, added.isoformat(timespec="seconds")),
            )
        at = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
        conn.execute(
            "INSERT INTO transfers (id, customer_id, entry_point, kind, amount, payee_id, state,"
            " flagged_rules, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                f"T-{uuid.uuid4().hex[:8]}",
                customer,
                "upi",
                "upi",
                amount,
                payee_id,
                "executed",
                "[]",
                at,
                at,
            ),
        )


# --- the rules, as pure functions --------------------------------------------------------------


def facts(**overrides):
    base = {
        "kind": "upi",
        "amount": 95_000,
        "customer_age": 71,
        "customer_usual_max_transfer": 5_00_000,  # keep the senior-amount rule quiet
        "payee_added_at": NOW - timedelta(days=300),
        "now": NOW,
    }
    return rules.TransferFacts(**(base | overrides))


@pytest.mark.parametrize(
    ("overrides", "fires"),
    [
        ({"upi_large_earlier": 2}, True),  # the third maximum-size payment in 48 h
        ({"upi_large_earlier": 1}, False),  # only the second
        ({"upi_large_earlier": 2, "customer_age": 45}, False),  # not a senior
        ({"upi_large_earlier": 2, "amount": 89_000}, False),  # below maximum size
    ],
)
def test_max_size_repeat_rule(overrides, fires):
    assert ("upi_max_size_repeat" in rules.evaluate(facts(**overrides))) is fires


@pytest.mark.parametrize(
    ("overrides", "fires"),
    [
        ({"payee_added_at": NOW - timedelta(hours=1), "upi_new_ids": 2, "amount": 5_000}, True),
        ({"payee_added_at": NOW - timedelta(hours=1), "upi_new_ids": 1, "amount": 5_000}, False),
        ({"upi_new_ids": 3, "amount": 5_000}, False),  # this ID is long known
    ],
)
def test_new_ids_rule(overrides, fires):
    assert ("upi_new_ids" in rules.evaluate(facts(**overrides))) is fires


@pytest.mark.parametrize(
    ("hours", "amount", "fires"), [(10, 20_000, True), (80, 20_000, False), (10, 19_000, False)]
)
def test_fd_then_upi_rule(hours, amount, fires):
    f = facts(fd_closed_hours_ago=hours, amount=amount)
    assert ("fd_then_upi" in rules.evaluate(f)) is fires


@pytest.mark.parametrize(
    ("earlier", "total", "amount", "fires"),
    [(2, 10_000, 5_000, True), (1, 5_000, 5_000, False), (2, 200, 100, False)],
)
def test_rapid_repeat_rule(earlier, total, amount, fires):
    f = facts(
        payee_added_at=NOW - timedelta(minutes=8),
        upi_new_ids=1,
        upi_same_id_earlier=earlier,
        upi_same_id_earlier_total=total,
        amount=amount,
        customer_age=30,
    )
    assert ("upi_rapid_repeat" in rules.evaluate(f)) is fires


def test_a_verified_upi_id_skips_every_rule():
    assert rules.evaluate(facts(upi_large_earlier=5, upi_id_verified=True)) == []


# --- through the HTTP API: each rule from real history -----------------------------------------


def test_a_known_upi_id_goes_through(client):
    t = pay(client, "raju.milk@okdemo", 2_000)
    assert t["state"] == "executed" and t["flagged_rules"] == []


def test_third_max_size_payment_by_a_senior_is_declined(app, client):
    history(app, "C001", "rohit.sharma@okdemo", 95_000, minutes_ago=26 * 60)
    history(app, "C001", "rohit.sharma@okdemo", 95_000, minutes_ago=20 * 60)
    t = pay(client, "rohit.sharma@okdemo", 95_000)
    assert t["state"] == "declined_pending_verify"
    assert "upi_max_size_repeat" in t["flagged_rules"]


def test_two_never_paid_upi_ids_in_a_day_are_declined(client):
    assert pay(client, "shop.one@okdemo", 3_000)["state"] == "executed"
    t = pay(client, "shop.two@okdemo", 3_000)
    assert t["state"] == "declined_pending_verify" and t["flagged_rules"] == ["upi_new_ids"]


def test_upi_after_an_fd_was_broken_into_savings_is_declined(app, client):
    with sqlite3.connect(app.state.settings.db_path) as conn:  # FD closed into savings 10 h ago
        at = (datetime.now(UTC) - timedelta(hours=10)).isoformat(timespec="seconds")
        conn.execute(
            "INSERT INTO transfers (id, customer_id, entry_point, kind, amount, fd_id, state,"
            " flagged_rules, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("T-fd", "C005", "app", "fd_closure", 2_00_000, "FD005-1", "executed", "[]", at, at),
        )
    upi = pay(client, "neha.verma@okdemo", 25_000, customer="C005")
    assert upi["flagged_rules"] == ["fd_then_upi"]
    # A small payment to a long-known payee still goes through while that case is open (#11).
    assert pay(client, "city.grocery@okdemo", 2_000, customer="C005")["state"] == "executed"


def test_rapid_small_payments_to_one_new_upi_id_are_declined_on_the_third(client):
    first = pay(client, "refund.helpdesk@okdemo", 5_000, customer="C005")
    second = pay(client, "refund.helpdesk@okdemo", 5_000, customer="C005")
    third = pay(client, "refund.helpdesk@okdemo", 5_000, customer="C005")
    assert [first["state"], second["state"]] == ["executed", "executed"]
    assert third["state"] == "declined_pending_verify"
    assert third["flagged_rules"] == ["upi_rapid_repeat"]


def test_declined_attempts_count_too(app, client):
    history(app, "C001", "rohit.sharma@okdemo", 95_000, minutes_ago=60)
    with sqlite3.connect(app.state.settings.db_path) as conn:  # that earlier attempt was declined
        conn.execute("UPDATE transfers SET state='declined_pending_verify'")
    history(app, "C001", "rohit.sharma@okdemo", 95_000, minutes_ago=30)
    assert pay(client, "rohit.sharma@okdemo", 95_000)["state"] == "declined_pending_verify"


# --- decline, notice, call ---------------------------------------------------------------------


def test_a_decline_sends_the_bank_sms_and_rings_the_phone(app):
    phone = registered_phone(app)
    t = pay(phone, "cbi.verify@okdemo", 95_000)
    assert t["state"] == "declined_pending_verify" and "call_id" in t
    assert "case_id" not in t  # staff-side detail stays on the staff side
    sms = db(app, "SELECT body FROM sms_outbox WHERE customer_id='C001' ORDER BY rowid DESC")[0]
    assert "stopped for a safety check" in sms["body"] and "cbi.verify@okdemo" in sms["body"]
    assert "Never share your UPI PIN" in sms["body"]


def test_upi_ids_and_amounts_are_validated(client):
    bad_id = client.post(
        "/api/upi/payments", json={"customer_id": "C001", "upi_id": "not-an-id", "amount": 10}
    )
    assert bad_id.status_code == 400 and "name@bank" in bad_id.text
    too_big = client.post(
        "/api/upi/payments",
        json={"customer_id": "C001", "upi_id": "a.b@okdemo", "amount": 1_00_001},
    )
    assert too_big.status_code == 422


# --- after the check ---------------------------------------------------------------------------


def declined(app):
    phone = registered_phone(app)
    for upi_id in ("shop.one@okdemo", "cbi.verify@okdemo"):
        t = pay(phone, upi_id, 9_000)
    assert t["state"] == "declined_pending_verify"
    return phone, t


def tap(phone, call_id, monkeypatch, result):
    async def fake_assess(request, settings):
        return result

    monkeypatch.setattr(risk_client, "assess", fake_assess)
    response = phone.post(
        f"/api/calls/{call_id}/tap-check", json={"consent": True, "answers": [1, 1, 1]}
    )
    return response.json()


def test_a_cleared_check_verifies_the_upi_id_and_the_retry_goes_through(app, monkeypatch):
    phone, t = declined(app)
    assert phone.get(f"/api/calls/{t['call_id']}/tap-check").json()["kind"] == "upi"
    result = tap(phone, t["call_id"], monkeypatch, low())
    assert result["outcome"] == "cleared" and "UPI" in result["message"]
    after = db(app, "SELECT state FROM transfers WHERE id=?", t["id"])[0]["state"]
    assert after == "declined_verified"  # the declined payment itself never executes
    balance = phone.get("/api/customers/C001").json()["accounts"][0]["balance"]
    retry = pay(phone, "cbi.verify@okdemo", 9_000)
    assert retry["state"] == "executed" and retry["flagged_rules"] == []
    assert phone.get("/api/customers/C001").json()["accounts"][0]["balance"] == balance - 9_000


def test_an_escalated_check_keeps_the_upi_id_stopped_until_staff_act(app, monkeypatch):
    phone, t = declined(app)
    assert tap(phone, t["call_id"], monkeypatch, high())["outcome"] == "escalated"
    retry = pay(phone, "cbi.verify@okdemo", 9_000)
    assert retry["state"] == "declined_under_review" and "call_id" not in retry
    assert db(app, "SELECT COUNT(*) AS n FROM cases")[0]["n"] == 1  # no second case, no second call

    case_id = case_of(app, t["id"])
    manager = sign_in(TestClient(app), "manager")
    card = manager.get(f"/api/staff/cases/{case_id}").json()
    assert card["payee"]["upi_state"] == "review"

    token = manager.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "hold"}).json()
    manager.post(f"/api/staff/cases/{case_id}/hold", json=token)
    assert manager.get(f"/api/staff/cases/{case_id}").json()["payee"]["upi_state"] == "blocked"
    assert pay(phone, "cbi.verify@okdemo", 9_000)["state"] == "declined_under_review"

    token = manager.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "release"}).json()
    released = manager.post(
        f"/api/staff/cases/{case_id}/release",
        json={"token": token["token"], "reason": "Customer confirmed in branch: shop is genuine"},
    )
    assert released.status_code == 200, released.text
    assert released.json()["payee"]["upi_state"] == "verified"
    assert db(app, "SELECT state FROM transfers WHERE id=?", t["id"])[0]["state"] == (
        "declined_verified"
    )  # releasing a UPI case moves no money: the customer pays again
    assert pay(phone, "cbi.verify@okdemo", 9_000)["state"] == "executed"


def test_a_teller_cannot_release_a_upi_case(app, monkeypatch):
    phone, t = declined(app)
    case_id = case_of(app, t["id"])
    teller = sign_in(TestClient(app), "teller")
    response = teller.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "release"})
    assert response.status_code == 403


def test_the_ai_never_sets_a_block(app, monkeypatch):
    """Only the rules (review) and staff (blocked) change a UPI ID's standing; an escalation by the
    AI leaves it exactly as the rules set it."""
    phone, t = declined(app)
    tap(phone, t["call_id"], monkeypatch, high())
    states = db(app, "SELECT state FROM upi_ids WHERE upi_id='cbi.verify@okdemo'")
    assert [s["state"] for s in states] == ["review"]


def test_the_voice_agent_says_pay_again_for_upi():
    from kavach.voice.agent import build_instruction
    from kavach.voice.scripts import lines

    for language in ("hinglish", "hi", "ta", "te", "mr"):
        text = build_instruction(language, "1600-XXX-XXXX", upi=True)
        assert lines(language)["cleared_upi"] in text
        assert lines(language)["cleared"] not in text


# --- demo seeding ------------------------------------------------------------------------------


def test_seeded_history_trips_the_rules_on_stage(app, client):
    staff = sign_in(TestClient(app), "manager")
    seeded = staff.post(
        "/api/demo/upi-history", json={"customer_id": "C001", "pattern": "max_size"}
    ).json()
    assert seeded["payments"] == 2
    assert "upi_max_size_repeat" in pay(client, seeded["upi_id"], 95_000)["flagged_rules"]

    staff.post("/api/demo/upi-history", json={"customer_id": "C005", "pattern": "rapid_repeat"})
    t = pay(client, "refund.helpdesk@okdemo", 5_000, customer="C005")
    assert t["flagged_rules"] == ["upi_rapid_repeat"]


def test_seeding_needs_staff(client):
    response = client.post(
        "/api/demo/upi-history", json={"customer_id": "C001", "pattern": "max_size"}
    )
    assert response.status_code == 401
