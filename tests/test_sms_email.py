"""SMS (Twilio) and email (SMTP) alongside WhatsApp: senders and multi-channel delivery."""

import logging
import smtplib
from types import SimpleNamespace

import pytest
from conftest import make_settings
from test_protect import FAMILY, REAL, FakeWhatsApp, case_of, db, flagged, hold, join_body

from kavach import alerts

ME = "asha.rao@example.com"
FAMILY_EMAIL = "ravi.rao@example.com"


# --- SMS sender --------------------------------------------------------------------------------


class FakeTwilioMessages:
    def __init__(self, error=None):
        self.created, self.error = [], error

    def create(self, **kwargs):
        if self.error:
            from twilio.base.exceptions import TwilioRestException

            raise TwilioRestException(400, "uri", msg="x", code=self.error)
        self.created.append(kwargs)
        return SimpleNamespace(sid="SM1", status="queued")


def sms(error=None):
    sender = alerts.TwilioSMS("AC" + "0" * 32, "token", "+1 555 010 0000")
    fake = FakeTwilioMessages(error)
    sender._client = SimpleNamespace(messages=SimpleNamespace(create=fake.create))
    return sender, fake


def test_sms_goes_as_plain_text_between_e164_numbers():
    sender, fake = sms()
    assert sender.send(REAL, "Your code is 123456.") == ("SM1", "queued", None)
    assert fake.created == [{"from_": "+15550100000", "to": REAL, "body": "Your code is 123456."}]


def test_sms_errors_get_sms_hints_not_whatsapp_ones(caplog):
    sender, _ = sms(error=21608)
    with caplog.at_level(logging.DEBUG):
        _, status, error = sender.send(REAL, "hello")
    assert status == "failed" and "Verified Caller IDs" in error
    assert error != alerts.TRIAL_HINT and "9812345678" not in caplog.text
    assert "Geo permissions" in sms(error=21408)[0].send(REAL, "hello")[2]


# --- Email sender ------------------------------------------------------------------------------


class FakeSMTP:
    sent: list = []
    logins: list = []
    fail: Exception | None = None

    def __init__(self, host, port, timeout):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        if FakeSMTP.fail:
            raise FakeSMTP.fail
        FakeSMTP.logins.append((self.host, self.port, user))

    def send_message(self, message):
        FakeSMTP.sent.append(message)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], None
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    return FakeSMTP


def email_sender():
    return alerts.Email("smtp.gmail.com", 465, "kavach.demo@gmail.com", "app-pass", "Demo Bank")


def test_email_is_sent_over_tls_with_a_subject_and_a_demo_footer(smtp):
    assert email_sender().send(ME, "Your code is 123456.", kind="registration_code") == (
        None,
        "sent",
        None,
    )
    assert smtp.logins == [("smtp.gmail.com", 465, "kavach.demo@gmail.com")]
    [message] = smtp.sent
    assert message["To"] == ME and message["From"] == "Demo Bank <kavach.demo@gmail.com>"
    assert message["Subject"] == "Demo Bank verification code"
    assert "123456" in message.get_content() and "not a real bank" in message.get_content()


def test_email_failures_are_explained_and_nothing_private_is_logged(smtp, caplog):
    assert email_sender().send("not an email\r\nBcc: x@y.z", "hi")[1:] == (
        "failed",
        "This email address is not valid.",
    )
    assert smtp.sent == []
    smtp.fail = smtplib.SMTPAuthenticationError(535, b"bad")
    with caplog.at_level(logging.DEBUG):
        _, status, error = email_sender().send(ME, "hi")
    assert status == "failed" and "APP_PASSWORD" in error
    assert ME not in caplog.text and "app-pass" not in caplog.text


def test_an_app_password_pasted_with_spaces_still_works(tmp_path):
    settings = make_settings(tmp_path, email_app_password="abcd efgh ijkl mnop")
    assert settings.email_app_password == "abcdefghijklmnop"


def test_masking_and_validation_of_email_addresses():
    assert alerts.mask("priya@gmail.com") == "p•••@gmail.com"
    assert alerts.valid_email("a.b+c@mail.example.co.in")
    assert not alerts.valid_email("a@b") and not alerts.valid_email("x@y.z\nBcc: q@r.st")


def test_every_configured_channel_is_used(tmp_path):
    twilio = {"twilio_account_sid": "AC" + "0" * 32, "twilio_auth_token": "t"}
    email = {"email_user": "kavach.demo@gmail.com", "email_app_password": "p"}

    def names(**kw):
        return [s.name for s in alerts.senders_from_settings(make_settings(tmp_path, **kw))]

    assert names(**twilio, twilio_sms_from="+15550100000", **email) == ["twilio_sms", "email"]
    assert names(
        **twilio, twilio_whatsapp_from="whatsapp:+14155238886", twilio_sms_from="+1555"
    ) == [
        "twilio",
        "twilio_sms",
    ]
    meta = {"meta_access_token": "m", "meta_phone_number_id": "1"}
    assert names(**meta, **twilio, twilio_whatsapp_from="whatsapp:+1", twilio_sms_from="+1") == [
        "meta",
        "twilio_sms",
    ]


# --- Delivery on every channel -----------------------------------------------------------------


@pytest.fixture
def channels(app):
    sms_ = FakeWhatsApp(name="twilio_sms", channel="sms")
    mail = FakeWhatsApp(name="email", channel="email")
    app.state.senders = [sms_, mail]
    return sms_, mail


def test_joining_sends_the_code_by_sms_and_email(app, client, channels):
    sms_, mail = channels
    joined = client.post("/api/participants", json=join_body(email=ME, contact_email=FAMILY_EMAIL))
    assert joined.status_code == 201
    assert joined.json()["sent"] == [
        {"via": "twilio_sms", "to": "•••••78"},
        {"via": "email", "to": "a•••@example.com"},
    ]
    assert sms_.sent[0][0] == REAL and mail.sent[0][0] == ME
    assert sms_.calls[0]["kind"] == mail.calls[0]["kind"] == "registration_code"
    rows = db(app, "SELECT provider, to_masked FROM alerts WHERE kind='registration_code'")
    assert {(r["provider"], r["to_masked"]) for r in rows} == {
        ("twilio_sms", "•••••78"),
        ("email", "a•••@example.com"),
    }
    profile = client.get(f"/api/customers/{joined.json()['customer_id']}").json()
    assert profile["email"] == "a•••@example.com"
    assert profile["trusted_contact_email"] == "r•••@example.com"


def test_without_an_email_only_the_phone_channels_are_used(app, client, channels):
    sms_, mail = channels
    assert client.post("/api/participants", json=join_body(email="  ")).status_code == 201
    assert len(sms_.sent) == 1 and mail.sent == []


def test_email_only_says_where_the_code_went(app, client):
    """With email as the only live channel, the code screen names the masked address; without an
    address the code is only in the demo inbox and nothing real is sent."""
    mail = FakeWhatsApp(name="email", channel="email")
    app.state.senders = [mail]
    joined = client.post("/api/participants", json=join_body(email=ME)).json()
    assert joined["sent"] == [{"via": "email", "to": "a•••@example.com"}]
    resent = client.post("/api/devices/start", json={"customer_id": joined["customer_id"]}).json()
    assert resent["sent"] == [{"via": "email", "to": "a•••@example.com"}]
    assert len(mail.sent) == 2

    other = client.post("/api/participants", json=join_body(phone="+919800000011")).json()
    assert other["sent"] == [] and len(mail.sent) == 2
    inbox = db(app, f"SELECT 1 FROM sms_outbox WHERE customer_id='{other['customer_id']}'")
    assert inbox


def test_a_failed_send_is_not_reported_as_sent(app, client):
    failing = SimpleNamespace(
        name="email", channel="email", send=lambda *a, **k: (None, "failed", "sign-in failed")
    )
    app.state.senders = [failing]
    assert client.post("/api/participants", json=join_body(email=ME)).json()["sent"] == []


def test_a_bad_email_is_refused_with_a_clear_message(client, channels):
    response = client.post("/api/participants", json=join_body(email="asha@"))
    assert response.status_code == 422 and "name@example.com" in response.text


def test_family_alert_goes_to_every_channel_of_the_contact(app, client, channels, staff_client):
    sms_, mail = channels
    cid = client.post(
        "/api/participants", json=join_body(email=ME, contact_email=FAMILY_EMAIL)
    ).json()["customer_id"]
    teller = staff_client("teller")
    case_id = case_of(app, flagged(client, customer=cid, fd=f"FD-{cid[2:]}-1")["id"])
    hold(teller, case_id)
    sent = teller.post(f"/api/staff/cases/{case_id}/alert-contact").json()["alerts"]
    assert [a["provider"] for a in sent] == ["twilio_sms", "email"]
    assert sms_.sent[-1][0] == FAMILY and mail.sent[-1][0] == FAMILY_EMAIL
    assert sms_.calls[-1]["kind"] == "trusted_contact"
    action = teller.get(f"/api/staff/cases/{case_id}").json()["actions"][-1]
    assert action["action"] == "trusted_contact_sent"
    packet = teller.get(f"/api/staff/cases/{case_id}/packet").json()
    assert "contact_email" not in packet and "customer_email" not in packet
    summary = teller.post(f"/api/staff/cases/{case_id}/packet/send", json={"to": "customer"})
    assert [a["to_masked"] for a in summary.json()["alerts"]] == ["•••••78", "a•••@example.com"]


def test_synthetic_customers_still_get_nothing_real(app, client, channels, staff_client):
    sms_, mail = channels
    teller = staff_client("teller")
    case_id = case_of(app, flagged(client)["id"])
    hold(teller, case_id)
    [alert] = teller.post(f"/api/staff/cases/{case_id}/alert-contact").json()["alerts"]
    assert alert["provider"] == "outbox" and sms_.sent == [] and mail.sent == []


def test_sms_delivery_status_is_polled_with_the_sms_sender(app, client, channels, staff_client):
    sms_, _ = channels
    sms_.next_status = "delivered"
    cid = client.post("/api/participants", json=join_body()).json()["customer_id"]
    teller = staff_client("teller")
    case_id = case_of(app, flagged(client, customer=cid, fd=f"FD-{cid[2:]}-1")["id"])
    hold(teller, case_id)
    teller.post(f"/api/staff/cases/{case_id}/alert-contact")
    statuses = [a["status"] for a in teller.get(f"/api/staff/cases/{case_id}").json()["alerts"]]
    assert statuses == ["delivered"]
