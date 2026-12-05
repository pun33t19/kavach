"""Account statement in the customer app: the phone's own customer only, every transfer state,
seeded UPI history, and synthetic past entries that no rule ever counts."""

import re

import pytest
from conftest import sign_in
from fastapi.testclient import TestClient


@pytest.fixture
def staff(app):
    return sign_in(TestClient(app), "manager")


def register(app, staff, customer_id="C001") -> TestClient:
    phone = TestClient(app)
    assert phone.post("/api/devices/start", json={"customer_id": customer_id}).status_code == 200
    sms = next(s for s in staff.get("/api/demo/sms").json() if s["customer_id"] == customer_id)
    code = re.search(r"\b(\d{6})\b", sms["body"]).group(1)
    verify = phone.post("/api/devices/verify", json={"customer_id": customer_id, "code": code})
    assert verify.status_code == 200, verify.text
    return phone


def fd_closure(customer_id, fd_id):
    return {"customer_id": customer_id, "entry_point": "app", "kind": "fd_closure", "fd_id": fd_id}


def test_statement_needs_a_registered_phone(client):
    assert client.get("/api/devices/me/statement").status_code == 401


def test_a_fresh_customer_sees_weeks_of_past_entries_newest_first(app, staff):
    statement = register(app, staff).get("/api/devices/me/statement").json()
    entries = statement["entries"]
    assert statement["balance"] == 1_20_000  # history is display only: the balance is as seeded
    assert len(entries) == 8
    assert [e["at"] for e in entries] == sorted((e["at"] for e in entries), reverse=True)
    titles = {e["title"]: e for e in entries}
    assert titles["Pension credit"]["amount"] == 38_000  # C001 is 71
    assert titles["To Raju milk"]["amount"] < 0 and titles["To Raju milk"]["channel"] == "UPI"
    assert all(e["done"] and e["status"] is None for e in entries)


def test_paused_and_executed_transfers_show_with_their_status(app, staff):
    phone = register(app, staff)
    paused = phone.post("/api/transfers", json=fd_closure("C001", "FD001-1")).json()
    assert paused["state"] == "cooling_off"
    sent = phone.post(
        "/api/transfers",
        json={
            "customer_id": "C001",
            "entry_point": "app",
            "kind": "bank_transfer",
            "payee_id": "P001-1",
            "amount": 1_000,
        },
    ).json()
    assert sent["state"] == "executed"
    entries = {e["id"]: e for e in phone.get("/api/devices/me/statement").json()["entries"]}
    fd = entries[paused["id"]]
    assert (fd["title"], fd["amount"], fd["done"]) == ("FD closure", 8_00_000, False)
    assert fd["status"] == "Paused for a safety check"
    bill = entries[sent["id"]]
    assert (bill["title"], bill["amount"]) == ("To Electricity board", -1_000)
    assert bill["channel"] == "Bank transfer"
    assert bill["done"] and bill["status"] is None


def test_upi_history_seeded_from_the_demo_panel_shows_on_the_statement(app, staff):
    phone = register(app, staff)
    seeded = {"customer_id": "C001", "pattern": "max_size"}
    assert staff.post("/api/demo/upi-history", json=seeded).status_code == 201
    entries = phone.get("/api/devices/me/statement").json()["entries"]
    upi = [e for e in entries if e["title"] == "To Rohit Sharma (son)" and e["amount"] == -95_000]
    assert len(upi) == 2 and all(e["done"] and e["channel"] == "UPI" for e in upi)


def test_a_phone_sees_only_its_own_customer(app, staff):
    phone = register(app, staff, "C001")
    other = TestClient(app).post("/api/transfers", json=fd_closure("C002", "FD002-1")).json()
    ids = {e["id"] for e in phone.get("/api/devices/me/statement").json()["entries"]}
    assert other["id"] not in ids
    assert not any(i.startswith("H-C002-") for i in ids)


def test_past_entries_never_count_towards_a_rule(app, staff):
    """The history has UPI entries, but the UPI rules read only real transfers: a first
    near-limit UPI payment to a long-known ID still goes through."""
    phone = register(app, staff)
    paid = phone.post(
        "/api/upi/payments",
        json={"customer_id": "C001", "upi_id": "rohit.sharma@okdemo", "amount": 95_000},
    ).json()
    assert paid["state"] == "executed"
