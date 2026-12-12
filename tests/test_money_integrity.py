"""Ticket 16: money integrity. Found in the end-to-end test of 12 Dec:

- one FD could be closed twice and its proceeds credited twice;
- transfers sent at the same moment could overdraw the account;
- a check could clear a transfer the balance no longer covered.
"""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import sign_in
from fastapi.testclient import TestClient
from test_voice import FakeAssess, flagged_transfer, low, new_controller

from kavach.bank import checks, store
from kavach.bank.service import BankError, _move_money


def balance(client, customer="C005"):
    return client.get(f"/api/customers/{customer}").json()["accounts"][0]["balance"]


def fd(client, fd_id="FD005-1", customer="C005"):
    return next(
        f for f in client.get(f"/api/customers/{customer}").json()["fds"] if f["id"] == fd_id
    )


def close_fd(client, customer="C005", fd_id="FD005-1"):
    return client.post(
        "/api/transfers",
        json={"customer_id": customer, "entry_point": "app", "kind": "fd_closure", "fd_id": fd_id},
    )


def hold_and_release(staff, transfer_id):
    case_id = next(
        c["id"] for c in staff.get("/api/staff/cases").json() if c["transfer_id"] == transfer_id
    )
    token = staff.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "hold"}).json()
    assert staff.post(f"/api/staff/cases/{case_id}/hold", json=token).status_code == 200
    token = staff.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "release"}).json()
    return staff.post(
        f"/api/staff/cases/{case_id}/release",
        json=token | {"reason": "Verified with the customer in person at the branch"},
    )


def test_an_fd_cannot_be_closed_twice_while_the_first_closure_waits(app):
    client = TestClient(app)
    staff = sign_in(TestClient(app), "manager")
    before = balance(client)
    first = close_fd(client).json()
    second = close_fd(client)
    assert second.status_code == 409
    assert second.json()["detail"] == "This FD is already being closed"
    assert hold_and_release(staff, first["id"]).status_code == 200
    assert balance(client) == before + fd(client)["principal"]
    assert fd(client)["status"] == "closed"


def test_the_database_refuses_a_second_open_closure_even_past_the_code(app):
    """Two requests at the same moment can both pass the code's check; the index stops one."""
    first = close_fd(TestClient(app)).json()
    with store.connect(app.state.settings.db_path) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO transfers (id, customer_id, entry_point, kind, amount, fd_id, state,"
            " flagged_rules, created_at, updated_at)"
            " SELECT 'T-dup', customer_id, entry_point, kind, amount, fd_id, state, '[]', '', ''"
            " FROM transfers WHERE id=?",
            (first["id"],),
        )


def test_an_fd_already_closed_is_never_paid_out_again(app):
    client = TestClient(app)
    staff = sign_in(TestClient(app), "manager")
    before = balance(client)
    transfer = close_fd(client).json()
    with store.connect(app.state.settings.db_path) as conn:
        conn.execute("UPDATE fds SET status='closed' WHERE id='FD005-1'")
    assert hold_and_release(staff, transfer["id"]).status_code == 409
    assert balance(client) == before


def test_transfers_sent_at_the_same_moment_never_overdraw(app):
    """6 x 1,99,999 from a balance of 3,00,000: exactly one can go through."""
    before = balance(TestClient(app))

    def send(_):
        return (
            TestClient(app)
            .post(
                "/api/transfers",
                json={
                    "customer_id": "C005",
                    "entry_point": "app",
                    "kind": "bank_transfer",
                    "payee_id": "P005-1",
                    "amount": 199_999,
                },
            )
            .json()
            .get("state")
        )

    with ThreadPoolExecutor(6) as pool:
        states = list(pool.map(send, range(6)))
    assert states.count("executed") == 1
    assert balance(TestClient(app)) == before - 199_999


def test_a_debit_the_balance_cannot_cover_is_refused(app):
    client = TestClient(app)
    transfer = client.post(
        "/api/transfers",
        json={
            "customer_id": "C005",
            "entry_point": "app",
            "kind": "bank_transfer",
            "payee_id": "P005-1",
            "amount": 1_000,
        },
    ).json()
    with store.connect(app.state.settings.db_path) as conn:
        conn.execute("UPDATE accounts SET balance=500 WHERE customer_id='C005'")
        with pytest.raises(BankError) as refused:
            _move_money(conn, transfer["id"])
    assert refused.value.status == 409


async def test_a_check_cannot_clear_a_transfer_the_balance_no_longer_covers(app):
    client = TestClient(app)
    payee = client.post(
        "/api/customers/C005/payees",
        json={"name": "Builder", "kind": "bank", "identifier": "5555 / ICIC0001"},
    ).json()

    def send():
        transfer = client.post(
            "/api/transfers",
            json={
                "customer_id": "C005",
                "entry_point": "app",
                "kind": "bank_transfer",
                "payee_id": payee["id"],
                "amount": 200_000,
            },
        ).json()
        assert transfer["state"] == "cooling_off"  # new payee, above 50,000
        return transfer

    first, second = send(), send()
    for transfer, expected in ((first, "cleared"), (second, "escalated")):
        ctrl = new_controller(app, transfer, FakeAssess([low()]))
        ctrl.record_consent(True)
        ctrl.add_turn("customer", "Ghar ki marammat ke liye hai")
        assert await ctrl.decide() == expected
    assert balance(client) == 100_000
    with store.connect(app.state.settings.db_path) as conn:
        check = checks.checks_for_transfer(conn, second["id"])[-1]
    assert check["reason"] == "insufficient_balance"
    assert client.get(f"/api/transfers/{second['id']}").json()["state"] == "cooling_off"


def test_a_genuine_fd_closure_still_pays_out_once(app):
    client = TestClient(app)
    staff = sign_in(TestClient(app), "manager")
    before = balance(client, "C001")
    transfer = flagged_transfer(app)  # C001's FD001-1
    assert hold_and_release(staff, transfer["id"]).status_code == 200
    assert balance(client, "C001") == before + fd(client, "FD001-1", "C001")["principal"]
