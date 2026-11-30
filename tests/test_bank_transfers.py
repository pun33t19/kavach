"""Ticket 02: mock core banking, risk rules and cooling-off, tested through the HTTP API."""

from conftest import sign_in


def balance(client, customer_id):
    return client.get(f"/api/customers/{customer_id}").json()["accounts"][0]["balance"]


def add_payee(client, customer_id, kind="bank", identifier="XXXX9999 / HDFC0000999"):
    response = client.post(
        f"/api/customers/{customer_id}/payees",
        json={"name": "New payee", "kind": kind, "identifier": identifier},
    )
    assert response.status_code == 201
    return response.json()["id"]


def transfer(client, **body):
    defaults = {"entry_point": "app", "kind": "bank_transfer"}
    return client.post("/api/transfers", json=defaults | body)


def test_seeded_customers_are_synthetic(client):
    customers = client.get("/api/customers").json()
    assert {c["id"] for c in customers} == {"C001", "C002", "C003", "C004", "C005"}
    assert {c["language"] for c in customers} == {"hinglish", "ta", "te", "mr", "hi"}


def test_ordinary_transfer_to_old_payee_executes(client):
    before = balance(client, "C005")
    t = transfer(client, customer_id="C005", amount=10_000, payee_id="P005-1").json()
    assert t["state"] == "executed"
    assert t["flagged_rules"] == []
    assert balance(client, "C005") == before - 10_000


def test_large_fd_closure_goes_into_cooling_off(client):
    t = transfer(client, customer_id="C001", kind="fd_closure", fd_id="FD001-1").json()
    assert t["state"] == "cooling_off"
    assert "fd_closure_large" in t["flagged_rules"]
    assert t["amount"] == 8_00_000
    assert t["callback_number"].startswith("1600")
    fd = client.get("/api/customers/C001").json()["fds"][0]
    assert fd["status"] == "active"  # the money waits


def test_fd_closure_just_below_threshold_executes(client_factory):
    client = client_factory(rule_fd_closure_min=2_00_001)
    t = transfer(client, customer_id="C005", kind="fd_closure", fd_id="FD005-1").json()
    assert t["amount"] == 2_00_000
    assert t["state"] == "executed"


def test_transfer_to_new_payee_at_threshold_is_flagged(client):
    payee = add_payee(client, "C005")
    t = transfer(client, customer_id="C005", amount=50_000, payee_id=payee).json()
    assert t["state"] == "cooling_off"
    assert t["flagged_rules"] == ["new_payee_large"]
    assert balance(client, "C005") == 3_00_000  # not debited


def test_transfer_to_new_payee_just_below_threshold_executes(client):
    payee = add_payee(client, "C005")
    t = transfer(client, customer_id="C005", amount=49_999, payee_id=payee).json()
    assert t["state"] == "executed"


def test_senior_moving_three_times_usual_is_flagged(client):
    # C001 is 71 with a usual largest transfer of 40,000, so 1,20,000 is exactly 3x.
    t = transfer(client, customer_id="C001", amount=1_20_000, payee_id="P001-1").json()
    assert t["flagged_rules"] == ["senior_unusual_amount"]
    assert t["state"] == "cooling_off"


def test_senior_just_below_three_times_usual_executes(client):
    t = transfer(client, customer_id="C001", amount=1_19_999, payee_id="P001-1").json()
    assert t["state"] == "executed"


def test_younger_customer_large_amount_to_old_payee_executes(client):
    t = transfer(client, customer_id="C005", amount=2_50_000, payee_id="P005-1").json()
    assert t["state"] == "executed"


def test_pause_screen_answer_is_recorded(client):
    t = transfer(client, customer_id="C001", kind="fd_closure", fd_id="FD001-1").json()
    r = client.post(f"/api/transfers/{t['id']}/pause-answer", json={"answer": "yes"})
    assert r.status_code == 200
    assert r.json()["pause_answer"] == "yes"


def test_pause_answer_refused_for_executed_transfer(client):
    t = transfer(client, customer_id="C005", amount=1_000, payee_id="P005-1").json()
    r = client.post(f"/api/transfers/{t['id']}/pause-answer", json={"answer": "no"})
    assert r.status_code == 409


def test_upi_payment_must_use_upi_payee(client):
    r = transfer(
        client, customer_id="C005", entry_point="upi", kind="upi", amount=500, payee_id="P005-1"
    )
    assert r.status_code == 400


def test_insufficient_balance_refused(client):
    r = transfer(client, customer_id="C004", amount=10_00_000, payee_id="P004-1")
    assert r.status_code == 400


def test_payee_of_another_customer_refused(client):
    r = transfer(client, customer_id="C005", amount=1_000, payee_id="P001-1")
    assert r.status_code == 404


def test_demo_reset_restores_seed(client, staff_client):
    transfer(client, customer_id="C005", amount=10_000, payee_id="P005-1")
    assert staff_client("manager").post("/api/demo/reset").json() == {"status": "reset"}
    assert balance(client, "C005") == 3_00_000


def test_demo_reset_needs_staff_sign_in(client):
    assert client.post("/api/demo/reset").status_code == 401


def test_demo_reset_unavailable_outside_demo_mode(client_factory):
    client = sign_in(client_factory(demo_mode=False), "manager")
    assert client.post("/api/demo/reset").status_code == 404
