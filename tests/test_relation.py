"""The account holder's relation to their trusted contact: "your father Suresh" in the alert."""

import pytest
from test_protect import FakeWhatsApp, case_of, flagged, hold, join_body
from test_sms_email import FakeSMTP, email_sender, smtp  # noqa: F401 (smtp is a fixture)

from kavach import alerts

LANGUAGES = ("en", "hinglish", "hi", "ta", "te", "mr")
CONTACT_EMAIL = "ravi.rao@example.com"


def test_every_relation_has_a_phrase_in_every_language():
    for relation, phrases in alerts.RELATIONS.items():
        assert set(phrases) == set(LANGUAGES), relation


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_first_mention_names_the_relation(language):
    fields = {"amount": "₹5 lakh", "number": "1800 000 000", "case": "K-1"}
    plain = alerts.trusted_contact_text(language, customer="Suresh", **fields)
    personal = alerts.trusted_contact_text(
        language, customer="Suresh", relation="friend_male", **fields
    )
    phrase = alerts.RELATIONS["friend_male"][language]
    assert f"{phrase} Suresh" in personal and personal.count(phrase) == 1
    assert personal.replace(f"{phrase} ", "", 1) == plain
    assert phrase not in plain


def test_without_a_relation_the_wording_is_unchanged():
    assert alerts.trusted_contact_subject(None) == alerts.EMAIL_SUBJECTS["trusted_contact"]
    assert alerts.packet_customer("Suresh", None) == "Suresh"
    assert alerts.relation_phrase("not-a-relation") is None


def test_subject_and_packet_line_use_the_relation():
    assert (
        alerts.trusted_contact_subject("mother")
        == "Demo Bank: your mother's transfer was stopped for a safety check"
    )
    assert alerts.packet_customer("Suresh", "father") == "Suresh (your father)"


def test_the_email_subject_can_be_set_per_message(smtp):  # noqa: F811
    email_sender().send(CONTACT_EMAIL, "Hello", kind="trusted_contact", fields={"subject": "Hi"})
    assert FakeSMTP.sent[-1]["Subject"] == "Hi"


@pytest.fixture
def mail(app):
    sender = FakeWhatsApp(name="email", channel="email")
    app.state.senders = [sender]
    return sender


def joined_case(app, client, staff_client, **overrides):
    body = join_body(language="hi", contact_email=CONTACT_EMAIL) | overrides
    cid = client.post("/api/participants", json=body).json()["customer_id"]
    teller = staff_client("teller")
    case_id = case_of(app, flagged(client, customer=cid, fd=f"FD-{cid[2:]}-1")["id"])
    hold(teller, case_id)
    return teller, case_id


def test_the_contact_alert_names_the_relation(app, client, staff_client, mail):
    teller, case_id = joined_case(app, client, staff_client, relation_to_contact="friend_male")
    teller.post(f"/api/staff/cases/{case_id}/alert-contact")
    to, body = mail.sent[-1]
    assert to == CONTACT_EMAIL and "आपके मित्र Asha Rao" in body
    subject = mail.calls[-1]["fields"]["subject"]
    assert subject == "Demo Bank: your friend's transfer was stopped for a safety check"

    packet = teller.get(f"/api/staff/cases/{case_id}/packet").json()
    assert "relation_to_contact" not in packet
    teller.post(f"/api/staff/cases/{case_id}/packet/send", json={"to": "contact"})
    assert "Customer: Asha Rao (your friend)." in mail.sent[-1][1]


def test_the_packet_to_the_customer_has_no_relation(app, client, staff_client, mail):
    teller, case_id = joined_case(
        app, client, staff_client, relation_to_contact="father", email="asha.rao@example.com"
    )
    teller.post(f"/api/staff/cases/{case_id}/packet/send", json={"to": "customer"})
    assert "Customer: Asha Rao." in mail.sent[-1][1]


def test_no_relation_keeps_todays_wording(app, client, staff_client, mail):
    teller, case_id = joined_case(app, client, staff_client, relation_to_contact="")
    teller.post(f"/api/staff/cases/{case_id}/alert-contact")
    assert mail.sent[-1][1].startswith("डेमो बैंक: Asha Rao के खाते से")
    assert mail.calls[-1]["fields"]["subject"] == alerts.EMAIL_SUBJECTS["trusted_contact"]


def test_only_relations_from_the_list_are_accepted(client, mail):
    response = client.post(
        "/api/participants", json=join_body(relation_to_contact="click this link")
    )
    assert response.status_code == 422 and mail.sent == []
