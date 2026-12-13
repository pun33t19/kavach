"""Ticket #7: the branch entry point. One brain (the same check), a different door: the teller's
tablet over a staff-only socket, the teller's own observation, and the same sign-off rules."""

import json
import time

import pytest
from conftest import sign_in
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_protect import case_of, db
from test_voice import (
    FakeAssess,
    flagged_transfer,
    high,
    install_fake_session,
    low,
    new_controller,
    registered_phone,
    ring,
)

from kavach import risk_client
from kavach.bank import checks


def at_counter(client, customer="C001", fd="FD001-1"):
    t = client.post(
        "/api/transfers",
        json={"customer_id": customer, "entry_point": "branch", "kind": "fd_closure", "fd_id": fd},
    ).json()
    assert t["state"] == "cooling_off" and "call_id" not in t  # no phone rings at the counter
    return t


def receive_until(ws, kind, seconds=5):
    seen = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        message = ws.receive()
        if message.get("text"):
            data = json.loads(message["text"])
            seen.append(data)
            if data["type"] == kind:
                break
    return seen


# --- the counter socket ------------------------------------------------------------------------


def test_the_counter_socket_needs_a_signed_in_staff_member(app, client):
    case_id = case_of(app, at_counter(client)["id"])
    with (
        pytest.raises(WebSocketDisconnect) as info,
        TestClient(app).websocket_connect(f"/api/staff/cases/{case_id}/voice"),
    ):
        pass
    assert info.value.code == 4401


def test_the_counter_socket_is_only_for_branch_transfers(app, client):
    case_id = case_of(app, flagged_transfer(app)["id"])  # an app transfer
    teller = sign_in(TestClient(app), "teller")
    with (
        pytest.raises(WebSocketDisconnect) as info,
        teller.websocket_connect(f"/api/staff/cases/{case_id}/voice"),
    ):
        pass
    assert info.value.code == 4409


def test_the_teller_sees_the_private_prompt_and_the_same_check_runs(app, client, monkeypatch):
    async def fake_assess(request, settings):
        return high()

    monkeypatch.setattr(risk_client, "assess", fake_assess)
    install_fake_session(
        app,
        [
            ("kavach", "Namaste, kya main kuch sawaal poochhun?"),
            ("customer", "Haan"),
            ("tool", "record_consent", {"customer_agreed": True}),
            ("kavach", "Yeh paise kis liye hain?"),
            ("customer", "CBI officer ne bola paise bhejo"),
            ("wait", 0.2),
            ("kavach", "Dhanyavaad. Ek baat hum har customer ko batate hain..."),
        ],
    )
    t = at_counter(client)
    case_id = case_of(app, t["id"])
    teller = sign_in(TestClient(app), "teller")
    with teller.websocket_connect(f"/api/staff/cases/{case_id}/voice") as ws:
        seen = receive_until(ws, "ended")
    assessment = next(m for m in seen if m["type"] == "assessment")
    assert assessment["staff_prompt"] == high().staff_prompt  # private, on the teller's screen
    assert seen[-1] == {"type": "ended", "outcome": "escalated"}
    check = db(app, "SELECT channel, state FROM checks WHERE transfer_id=?", t["id"])[0]
    assert (check["channel"], check["state"]) == ("branch", "escalated")
    state = db(app, "SELECT state FROM transfers WHERE id=?", t["id"])[0]["state"]
    assert state == "cooling_off"  # the AI moved nothing: a teller confirms the hold


def test_the_customers_phone_never_receives_the_risk_or_the_private_prompt(app, monkeypatch):
    async def fake_assess(request, settings):
        return high()

    monkeypatch.setattr(risk_client, "assess", fake_assess)
    install_fake_session(
        app,
        [
            ("kavach", "Namaste"),
            ("customer", "Haan"),
            ("tool", "record_consent", {"customer_agreed": True}),
            ("customer", "CBI officer ne bola"),
            ("wait", 0.2),
            ("kavach", "Dhanyavaad"),
        ],
    )
    phone = registered_phone(app)
    _, call_id = ring(phone)
    cookie = phone.cookies["kavach_device"]
    with TestClient(app).websocket_connect(
        f"/api/voice/{call_id}", headers={"cookie": f"kavach_device={cookie}"}
    ) as ws:
        seen = receive_until(ws, "ended")
    assessment = next(m for m in seen if m["type"] == "assessment")
    assert "staff_prompt" not in assessment
    # Nor what Kavach noticed: a watching scammer would coach the victim around it.
    assert set(assessment) == {"type", "emotion_cue"}


# --- the teller's observation ------------------------------------------------------------------


def test_on_a_phone_call_is_a_code_made_signal_with_a_citation(app, client):
    case_id = case_of(app, at_counter(client)["id"])
    teller = sign_in(TestClient(app), "teller")
    card = teller.post(f"/api/staff/cases/{case_id}/observations", json={"on_call": True}).json()
    [signal] = card["teller_signals"]
    assert signal["type"] == "isolation_secrecy"
    assert signal["advisory_ids"] == ["I4C-2024-10-06"]
    assert signal["advisory"]["url"].startswith("https://")
    assert card["priority"] == 1
    assert card["actions"][-1]["action"] == "teller_observed_on_call"
    assert card["actions"][-1]["actor_name"] == "Meera Iyer"  # the teller is named


def test_on_a_phone_call_cannot_be_switched_off(app, client):
    case_id = case_of(app, at_counter(client)["id"])
    teller = sign_in(TestClient(app), "teller")
    teller.post(f"/api/staff/cases/{case_id}/observations", json={"on_call": True})
    off = teller.post(f"/api/staff/cases/{case_id}/observations", json={"on_call": False})
    assert off.status_code == 422
    again = teller.post(f"/api/staff/cases/{case_id}/observations", json={"on_call": True})
    assert len(again.json()["teller_signals"]) == 1  # recorded once


def test_only_branch_cases_and_only_staff(app, client):
    app_case = case_of(app, flagged_transfer(app)["id"])
    teller = sign_in(TestClient(app), "teller")
    response = teller.post(f"/api/staff/cases/{app_case}/observations", json={"on_call": True})
    assert response.status_code == 409
    branch_case = case_of(app, at_counter(client, "C002", "FD002-1")["id"])
    anonymous = TestClient(app).post(
        f"/api/staff/cases/{branch_case}/observations", json={"on_call": True}
    )
    assert anonymous.status_code == 401


async def test_after_the_observation_the_check_cannot_clear(app, client):
    t = at_counter(client, "C005", "FD005-1")
    teller = sign_in(TestClient(app), "teller")
    teller.post(f"/api/staff/cases/{case_of(app, t['id'])}/observations", json={"on_call": True})
    ctrl = new_controller(app, t, FakeAssess([low()]))
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "Car ke liye hai")
    assert await ctrl.decide() == "escalated"
    reason = db(app, "SELECT reason FROM checks WHERE id=?", ctrl.check_id)[0]["reason"]
    assert reason == "teller_observed_on_call"


def test_the_observation_signal_cites_an_advisory_that_covers_it():
    signal = checks.teller_on_call_signal()
    assert signal.type == "isolation_secrecy" and signal.advisory_ids


# --- the same sign-off guarantees as the app path ------------------------------------------------


def hold(staff, case_id):
    token = staff.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "hold"}).json()
    return staff.post(f"/api/staff/cases/{case_id}/hold", json=token)


def test_a_teller_confirms_a_branch_hold_but_cannot_release_it(app, client):
    case_id = case_of(app, at_counter(client)["id"])
    teller = sign_in(TestClient(app), "teller")
    assert hold(teller, case_id).status_code == 200
    release = teller.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "release"})
    assert release.status_code == 403


def test_the_manager_releases_a_branch_hold_only_with_a_reason(app, client):
    t = at_counter(client)
    case_id = case_of(app, t["id"])
    hold(sign_in(TestClient(app), "teller"), case_id)
    manager = sign_in(TestClient(app), "manager")
    queue = manager.get("/api/staff/cases").json()
    held = [c for c in queue if c["entry_point"] == "branch" and c["state"] == "hold_confirmed"]
    assert [c["id"] for c in held] == [case_id]  # the "Branch holds" queue

    token = manager.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "release"}).json()
    short = manager.post(
        f"/api/staff/cases/{case_id}/release", json={"token": token["token"], "reason": "ok"}
    )
    assert short.status_code == 400
    token = manager.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "release"}).json()
    done = manager.post(
        f"/api/staff/cases/{case_id}/release",
        json={"token": token["token"], "reason": "Customer's son came to the branch, genuine need"},
    )
    assert done.status_code == 200 and done.json()["state"] == "released"
