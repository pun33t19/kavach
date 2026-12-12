"""Ticket 15: once a transfer is with staff, no Kavach check can move its money.

A transfer is with staff when the customer tapped YES on the pause screen, a check on it escalated
or was declined, or the bank call went unanswered after every retry. Found in the end-to-end test
of 12 Dec: a second check (a tap check, a re-ring, a second socket) could still clear it.
"""

import sqlite3

import pytest
from conftest import sign_in
from fastapi.testclient import TestClient
from test_voice import FakeAssess, flagged_transfer, high, low, new_controller, registered_phone

from kavach import risk_client
from kavach.bank import checks, devices, store
from kavach.bank.service import BankError


@pytest.fixture
def assess_low(monkeypatch):
    async def fake(request, settings):
        return low()

    monkeypatch.setattr(risk_client, "assess", fake)


def close_fd(phone, customer="C005", fd="FD005-1"):
    """C005's FD is under the acknowledgement threshold: a clear would move the money at once."""
    transfer = phone.post(
        "/api/transfers",
        json={"customer_id": customer, "entry_point": "app", "kind": "fd_closure", "fd_id": fd},
    ).json()
    assert transfer["state"] == "cooling_off"
    return transfer


def balance(client, customer="C005"):
    return client.get(f"/api/customers/{customer}").json()["accounts"][0]["balance"]


def tap(phone, call_id, consent=True, answers=(1, 1, 1)):
    return phone.post(
        f"/api/calls/{call_id}/tap-check", json={"consent": consent, "answers": list(answers)}
    )


def assert_still_paused(phone, transfer, before):
    assert phone.get(f"/api/transfers/{transfer['id']}").json()["state"] == "cooling_off"
    assert balance(phone) == before


def test_a_genuine_first_check_still_clears(app, assess_low):
    phone = registered_phone(app, "C005")
    before = balance(phone)
    transfer = close_fd(phone)
    assert tap(phone, transfer["call_id"]).json()["outcome"] == "cleared"
    assert balance(phone) == before + 200_000


def test_after_the_customer_tapped_yes_a_tap_check_cannot_clear(app, assess_low):
    phone = registered_phone(app, "C005")
    before = balance(phone)
    transfer = close_fd(phone)
    phone.post(f"/api/transfers/{transfer['id']}/pause-answer", json={"answer": "yes"})
    response = tap(phone, transfer["call_id"])
    assert response.status_code == 409
    assert_still_paused(phone, transfer, before)


def test_after_declined_consent_a_new_call_cannot_clear(app, assess_low):
    phone = registered_phone(app, "C005")
    staff = sign_in(TestClient(app), "manager")
    before = balance(phone)
    transfer = close_fd(phone)
    assert tap(phone, transfer["call_id"], consent=False).json()["outcome"] == "declined_consent"
    # The demo panel's "Call customer now" no longer rings about it...
    assert staff.post("/api/demo/call", json={"customer_id": "C005"}).status_code == 409
    # ...and a call placed about it anyway still cannot lead to a clear.
    with store.connect(app.state.settings.db_path) as conn:
        call, _, _ = devices.ring(conn, customer_id="C005", transfer_id=transfer["id"])
    assert tap(phone, call["id"]).status_code == 409
    assert_still_paused(phone, transfer, before)


def test_after_an_escalated_check_a_second_check_cannot_clear(app, monkeypatch):
    results = iter([high(), low()])

    async def fake(request, settings):
        return next(results)

    monkeypatch.setattr(risk_client, "assess", fake)
    phone = registered_phone(app, "C005")
    before = balance(phone)
    transfer = close_fd(phone)
    assert tap(phone, transfer["call_id"]).json()["outcome"] == "escalated"
    assert tap(phone, transfer["call_id"]).status_code == 409
    assert_still_paused(phone, transfer, before)


def test_after_no_answer_no_check_can_clear(app, assess_low):
    phone = registered_phone(app, "C005")
    before = balance(phone)
    transfer = close_fd(phone)
    with store.connect(app.state.settings.db_path) as conn:
        conn.execute("UPDATE cases SET no_answer=1 WHERE transfer_id=?", (transfer["id"],))
    assert tap(phone, transfer["call_id"]).status_code == 409
    assert_still_paused(phone, transfer, before)


async def test_a_yes_tapped_during_a_voice_call_stops_that_call_clearing(app):
    phone = registered_phone(app, "C005")
    transfer = close_fd(phone)
    ctrl = new_controller(app, transfer, FakeAssess([low()]))
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "Car ke liye hai")
    phone.post(f"/api/transfers/{transfer['id']}/pause-answer", json={"answer": "yes"})
    assert await ctrl.decide(timeout=1) == "escalated"
    with store.connect(app.state.settings.db_path) as conn:
        check = checks.get_check(conn, ctrl.check_id)
    assert (check["state"], check["reason"]) == ("escalated", "with_staff")


def test_only_one_check_runs_at_a_time_per_transfer(app):
    transfer = flagged_transfer(app)
    with store.connect(app.state.settings.db_path) as conn:
        checks.start_check(conn, transfer_id=transfer["id"], channel="voice")
        with pytest.raises(BankError) as refused:
            checks.start_check(conn, transfer_id=transfer["id"], channel="tap")
    assert refused.value.status == 409


def test_the_database_refuses_a_second_running_check_even_past_the_code(app):
    """Two requests at the same moment can both pass the code's check; the index stops one."""
    transfer = flagged_transfer(app)
    with store.connect(app.state.settings.db_path) as conn:
        checks.start_check(conn, transfer_id=transfer["id"], channel="voice")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO checks (id, transfer_id, channel, state, created_at, updated_at)"
                " VALUES ('CHK-x', ?, 'tap', 'consent', '', '')",
                (transfer["id"],),
            )


def test_the_pause_answer_is_given_once_and_a_no_cannot_undo_a_yes(app):
    client = TestClient(app)
    transfer = flagged_transfer(app)
    url = f"/api/transfers/{transfer['id']}/pause-answer"
    assert client.post(url, json={"answer": "yes"}).status_code == 200
    assert client.post(url, json={"answer": "no"}).status_code == 409
    assert client.post(url, json={"answer": "yes"}).status_code == 409
    assert client.get(f"/api/transfers/{transfer['id']}").json()["pause_answer"] == "yes"


def test_an_incomplete_tap_check_leaves_no_check_behind(app, assess_low):
    phone = registered_phone(app, "C005")
    transfer = close_fd(phone)
    assert tap(phone, transfer["call_id"], answers=[1]).status_code == 422
    with store.connect(app.state.settings.db_path) as conn:
        assert checks.checks_for_transfer(conn, transfer["id"]) == []
    assert tap(phone, transfer["call_id"]).json()["outcome"] == "cleared"
