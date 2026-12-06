"""Ticket 08: protect pack. Trusted-contact alert, 1930 packet, no-answer routing and
demo participants.

A fake WhatsApp sender stands in for Twilio: nothing leaves the machine.
"""

import json
import re
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import sign_in
from fastapi.testclient import TestClient

from kavach import alerts
from kavach.bank import scheduler
from kavach.bank.store import iso, now

SRC = Path(__file__).resolve().parents[1] / "src" / "kavach"
REAL = "+919812345678"
FAMILY = "+919876543210"


class FakeWhatsApp:
    def __init__(self, name="twilio", status="queued", channel="whatsapp"):
        self.name = name
        self.channel = channel
        self.sent = []
        self.calls = []
        self.next_status = status

    def send(self, to, body, *, kind="", fields=None):
        self.sent.append((to, body))
        self.calls.append({"kind": kind, "fields": fields or {}})
        return f"SM{len(self.sent)}", "queued", None

    def status(self, provider_id):
        return self.next_status, None


@pytest.fixture
def whatsapp(app):
    fake = FakeWhatsApp()
    app.state.senders = [fake]
    return fake


def db(app, sql, *args):
    conn = sqlite3.connect(app.state.settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def flagged(client, customer="C001", fd="FD001-1"):
    t = client.post(
        "/api/transfers",
        json={
            "customer_id": customer,
            "entry_point": "app",
            "kind": "fd_closure",
            "fd_id": fd,
        },
    ).json()
    assert t["state"] == "cooling_off"
    return t


def case_of(app, transfer_id):
    return db(app, "SELECT id FROM cases WHERE transfer_id=?", transfer_id)[0]["id"]


def hold(staff, case_id):
    token = staff.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "hold"}).json()
    assert staff.post(f"/api/staff/cases/{case_id}/hold", json=token).status_code == 200


# --- message text ------------------------------------------------------------------------------


@pytest.mark.parametrize("language", sorted(alerts.TRUSTED_CONTACT))
def test_contact_alert_text_is_trustworthy_in_every_language(language):
    text = alerts.trusted_contact_text(
        language, customer="Mr. S. Sharma", amount="₹8 lakh", number="1600-XXX-XXXX", case="K-1a2b"
    )
    assert "http" not in text and "www." not in text  # no links: fake bank messages have them
    for must in ("Mr. S. Sharma", "₹8 lakh", "1600-XXX-XXXX", "K-1a2b", "1930"):
        assert must in text


@pytest.mark.parametrize(
    ("amount", "rounded"),
    [(800000, "₹8 lakh"), (650000, "₹6.5 lakh"), (124000, "₹1 lakh"), (95400, "₹95,000")],
)
def test_rounded_amounts(amount, rounded):
    assert alerts.rounded_amount(amount) == rounded


def test_indian_rupee_grouping_and_masking():
    assert alerts.rupees(800000) == "₹8,00,000"
    assert alerts.rupees(12345678) == "₹1,23,45,678"
    assert alerts.mask("+919876543210") == "•••••10"


def test_sandbox_errors_explain_the_24_hour_rule():
    assert alerts.explain(63016) == alerts.SANDBOX_HINT
    assert alerts.explain(63015) == alerts.SANDBOX_HINT
    assert alerts.explain(21608) == alerts.TRIAL_HINT
    assert alerts.explain(21654) == alerts.TEMPLATE_HINT


def test_twilio_sends_plain_text_without_a_template_and_the_template_when_set():
    plain = alerts.TwilioWhatsApp("AC" + "0" * 32, "token", "+1 737 250 8034")
    assert plain._content("registration_code", "Your code is 123456.", {"code": "123456"}) == {
        "body": "Your code is 123456."
    }

    templated = alerts.TwilioWhatsApp(
        "AC" + "0" * 32,
        "token",
        "+1 737 250 8034",
        templates={"registration_code": "HXcode", "trusted_contact": "HXalert", "packet": ""},
    )
    code = templated._content("registration_code", "Your code is 123456.", {"code": "123456"})
    assert code["content_sid"] == "HXcode"
    assert json.loads(code["content_variables"]) == {"1": "Demo Bank", "2": "123456"}
    assert "body" not in code

    alert = templated._content("trusted_contact", "Demo Bank: A large transfer…", None)
    assert alert["content_sid"] == "HXalert"
    assert json.loads(alert["content_variables"]) == {"1": "Demo Bank: A large transfer…"}

    # An empty template setting means plain text for that message type.
    assert templated._content("packet", "Summary", None) == {"body": "Summary"}


# --- the trusted-contact alert -----------------------------------------------------------------


def test_contact_alert_only_after_a_hold_and_only_by_staff(app, client, whatsapp, staff_client):
    t = flagged(client)
    case_id = case_of(app, t["id"])
    assert client.post(f"/api/staff/cases/{case_id}/alert-contact").status_code == 401
    teller = staff_client("teller")
    assert teller.post(f"/api/staff/cases/{case_id}/alert-contact").status_code == 409
    hold(teller, case_id)
    response = teller.post(f"/api/staff/cases/{case_id}/alert-contact")
    assert response.status_code == 201
    [alert] = response.json()["alerts"]
    assert alert["to_masked"] == "•••••01"  # Rohit, Mr. Sharma's son (demo outbox: synthetic)
    assert alert["body"] == alerts.trusted_contact_text(
        "hinglish", customer="Mr. S. Sharma", amount="₹8 lakh", number="1600-XXX-XXXX", case=case_id
    )
    assert alert["sent_by"] == "S001"
    case = teller.get(f"/api/staff/cases/{case_id}").json()
    assert case["actions"][-1]["action"] == "trusted_contact_sent"
    assert case["actions"][-1]["actor_name"] == "Meera Iyer"


def join_and_flag(client):
    cid = client.post("/api/participants", json=join_body()).json()["customer_id"]
    return cid, flagged(client, customer=cid, fd=f"FD-{cid[2:]}-1")


def test_synthetic_customers_never_get_real_messages(app, client, staff_client):
    live = FakeWhatsApp(name="twilio")
    app.state.senders = [live]
    teller = staff_client("teller")
    case_id = case_of(app, flagged(client)["id"])
    hold(teller, case_id)
    [alert] = teller.post(f"/api/staff/cases/{case_id}/alert-contact").json()["alerts"]
    assert alert["provider"] == "outbox" and live.sent == []


def test_participants_trusted_contact_gets_the_real_message(app, client, staff_client):
    live = FakeWhatsApp(name="twilio")
    app.state.senders = [live]
    teller = staff_client("teller")
    _, transfer = join_and_flag(client)
    case_id = case_of(app, transfer["id"])
    hold(teller, case_id)
    [alert] = teller.post(f"/api/staff/cases/{case_id}/alert-contact").json()["alerts"]
    assert alert["provider"] == "twilio" and live.sent[-1][0] == FAMILY
    assert "₹6 lakh" in live.sent[-1][1]


def test_delivery_status_is_polled_while_the_case_is_open(app, client, staff_client):
    fake = FakeWhatsApp(name="twilio", status="delivered")
    app.state.senders = [fake]
    teller = staff_client("teller")
    case_id = case_of(app, join_and_flag(client)[1]["id"])
    hold(teller, case_id)
    teller.post(f"/api/staff/cases/{case_id}/alert-contact")
    alerts_ = teller.get(f"/api/staff/cases/{case_id}").json()["alerts"]
    assert [a["status"] for a in alerts_] == ["delivered"]


def test_no_number_is_stored_or_logged_in_full(app, client, whatsapp, staff_client, caplog):
    teller = staff_client("teller")
    case_id = case_of(app, flagged(client)["id"])
    hold(teller, case_id)
    teller.post(f"/api/staff/cases/{case_id}/alert-contact")
    row = db(app, "SELECT * FROM alerts")[0]
    assert "90000-10001" not in " ".join(str(v) for v in dict(row).values())
    assert "90000-10001" not in caplog.text


# --- the 1930 packet ---------------------------------------------------------------------------


def test_packet_has_the_complaint_fields_and_no_phone_numbers(app, client, whatsapp, staff_client):
    teller = staff_client("teller")
    case_id = case_of(app, flagged(client)["id"])
    hold(teller, case_id)
    packet = teller.get(f"/api/staff/cases/{case_id}/packet").json()
    assert packet["transaction"]["amount"] == "₹8,00,000"
    assert packet["complainant"]["mobile"] == "•••••01"
    assert "contact_phone" not in packet and "customer_phone" not in packet
    assert {"hold_confirmed", "case_opened"} <= {e["action"] for e in packet["timeline"]}
    assert "Kavach does not" in packet["how_to_file"]


def test_packet_summary_goes_to_the_chosen_person(app, client, whatsapp, staff_client):
    manager = staff_client("manager")
    case_id = case_of(app, flagged(client)["id"])
    hold(manager, case_id)
    sent = manager.post(f"/api/staff/cases/{case_id}/packet/send", json={"to": "customer"})
    assert sent.status_code == 201
    [alert] = sent.json()["alerts"]
    assert alert["to_masked"] == "•••••01"  # Mr. Sharma himself
    body = alert["body"]
    assert "1930" in body and "does not file" in body and "http" not in body


def test_kavach_never_submits_a_complaint_itself():
    offenders = []
    for path in SRC.rglob("*.py"):
        text = path.read_text()
        if re.search(r"(post|get|request|urlopen)\([^)]*cybercrime\.gov\.in", text, re.I):
            offenders.append(path.name)
    assert offenders == []


# --- no-answer routing -------------------------------------------------------------------------


def test_unanswered_calls_are_retried_then_routed_to_fraud_ops(
    client_factory, monkeypatch, whatsapp
):
    monkeypatch.setattr(scheduler, "MIN_GAP_SECONDS", 0)
    client = client_factory(demo_call_retry_seconds=0, call_retries=3)
    app = client.app
    app.state.senders = [whatsapp]
    staff = sign_in(TestClient(app), "fraudops")
    t = flagged(client)
    for _ in range(3):
        staff.get("/api/staff/cases")
    assert len(db(app, "SELECT id FROM calls WHERE transfer_id=?", t["id"])) == 4
    queue = staff.get("/api/staff/cases").json()
    case = staff.get(f"/api/staff/cases/{queue[0]['id']}").json()
    assert case["no_answer"] == 1 and case["priority"] == 1
    no_answer = next(a for a in case["actions"] if a["action"] == "no_answer")
    assert no_answer["detail"]["recommended"] == "alert_trusted_contact"
    # Fraud ops can now alert the family without a hold.
    assert staff.post(f"/api/staff/cases/{case['id']}/alert-contact").status_code == 201


def test_a_finished_check_is_never_retried(client_factory, monkeypatch):
    monkeypatch.setattr(scheduler, "MIN_GAP_SECONDS", 0)
    client = client_factory(demo_call_retry_seconds=0)
    staff = sign_in(TestClient(client.app), "fraudops")
    t = flagged(client)
    client.post(f"/api/transfers/{t['id']}/pause-answer", json={"answer": "yes"})  # escalates
    for _ in range(3):
        staff.get("/api/staff/cases")
    assert len(db(client.app, "SELECT id FROM calls WHERE transfer_id=?", t["id"])) == 1


# --- joining the demo as yourself --------------------------------------------------------------


def join_body(**overrides):
    return {
        "name": "Asha Rao",
        "phone": REAL,
        "language": "ta",
        "age": 67,
        "contact_name": "Ravi Rao",
        "contact_phone": FAMILY,
        "consent": True,
    } | overrides


def test_join_needs_consent_and_a_valid_number(client, whatsapp):
    assert client.post("/api/participants", json=join_body(consent=False)).status_code == 422
    assert client.post("/api/participants", json=join_body(phone="98123")).status_code == 422
    assert whatsapp.sent == []


@pytest.mark.parametrize(
    "typed",
    [
        "98123 45678",
        "9812345678",
        "919812345678",
        "+91-98123-45678",
        "0091 98123 45678",
        "098123 45678",
    ],
)
def test_common_ways_of_typing_a_mobile_are_accepted(client, whatsapp, typed):
    response = client.post("/api/participants", json=join_body(phone=typed))
    assert response.status_code == 201, response.text
    assert whatsapp.sent[-1][0] == REAL


def test_one_phone_can_play_both_roles_in_demo_mode(client_factory):
    same = join_body(contact_phone=REAL)
    assert client_factory().post("/api/participants", json=same).status_code == 201
    strict = client_factory(demo_mode=False)
    assert strict.post("/api/participants", json=same).status_code == 422


def test_joining_sends_the_code_by_whatsapp_and_keeps_the_number_private(
    app, client, whatsapp, staff_client
):
    joined = client.post("/api/participants", json=join_body()).json()
    assert joined["to"] == "•••••78" and "_body" not in joined
    to, body = whatsapp.sent[0]
    assert to == REAL and re.search(r"\b\d{6}\b", body)
    # The code is also passed on its own, for a Content Template's {{2}}, and matches the text.
    call = whatsapp.calls[0]
    assert call["kind"] == "registration_code" and call["fields"]["code"] in body
    assert "_code" not in joined
    assert joined["customer_id"] not in {c["id"] for c in client.get("/api/customers").json()}
    profile = client.get(f"/api/customers/{joined['customer_id']}").json()
    assert profile["phone"] == "•••••78" and profile["trusted_contact_phone"] == "•••••10"
    assert (
        profile["accounts"][0]["balance"] == 1_50_000 and profile["fds"][0]["principal"] == 6_00_000
    )
    sms = staff_client("manager").get("/api/demo/sms").json()[0]
    assert sms["to_phone"] == "•••••78"


def test_joining_is_rate_limited_per_number(client, whatsapp):
    for _ in range(3):
        assert client.post("/api/participants", json=join_body()).status_code == 201
    assert client.post("/api/participants", json=join_body()).status_code == 429


def test_join_limit_counts_the_address_cloud_run_adds(client, whatsapp):
    """Cloud Run's front end appends the caller's real address last; anything before it is the
    client's own text. So one address gets 10 joins, and a faked first entry does not dodge that."""

    def join(i, forwarded):
        body = join_body(phone=f"+9198765{i:05d}")
        return client.post("/api/participants", json=body, headers={"X-Forwarded-For": forwarded})

    first = join(0, "203.0.113.5")
    assert re.fullmatch(r"J-[0-9a-f]{16}", first.json()["customer_id"])  # 64 bits: unguessable
    for i in range(1, 10):
        assert join(i, f"10.0.0.{i}, 203.0.113.5").status_code == 201
    assert join(10, "10.9.9.9, 203.0.113.5").status_code == 429
    assert join(11, "203.0.113.5, 198.51.100.7").status_code == 201  # someone else, not limited


def test_participants_are_deleted_after_24_hours(app, client, whatsapp, staff_client, monkeypatch):
    monkeypatch.setattr(scheduler, "MIN_GAP_SECONDS", 0)
    cid = client.post("/api/participants", json=join_body()).json()["customer_id"]
    transfer = flagged(client, customer=cid, fd=f"FD-{cid[2:]}-1")
    assert db(app, "SELECT 1 FROM statement_history WHERE customer_id=?", cid)  # seeded on join
    with sqlite3.connect(app.state.settings.db_path) as conn:
        conn.execute(
            "UPDATE customers SET expires_at=? WHERE id=?", (iso(now() - timedelta(minutes=1)), cid)
        )
    staff_client("fraudops").get("/api/staff/cases")  # any request runs the housekeeping
    assert client.get(f"/api/customers/{cid}").status_code == 404
    for table, column in (
        ("transfers", "customer_id"),
        ("calls", "customer_id"),
        ("sms_outbox", "customer_id"),
        ("alerts", "customer_id"),
        ("upi_ids", "customer_id"),
        ("statement_history", "customer_id"),
    ):
        assert db(app, f"SELECT 1 FROM {table} WHERE {column}=?", cid) == [], table
    assert db(app, "SELECT 1 FROM cases WHERE transfer_id=?", transfer["id"]) == []


def test_join_info_tells_people_how_to_join_the_sandbox(client_factory):
    client = client_factory(
        twilio_account_sid="AC" + "0" * 32,
        twilio_auth_token="token",
        twilio_whatsapp_from="whatsapp:+14155238886",
        twilio_join_phrase="join quiet-river",
    )
    info = client.get("/api/participants/info").json()
    assert info["channels"] == ["whatsapp"] and info["whatsapp_provider"] == "twilio"
    assert info["join_phrase"] == "join quiet-river"
    assert info["whatsapp_number"] == "+14155238886"


def test_join_info_without_live_channels(client):
    info = client.get("/api/participants/info").json()
    assert info["channels"] == [] and info["whatsapp_provider"] is None
