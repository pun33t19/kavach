"""Meta's WhatsApp Cloud API: the sender and the delivery-status webhook (no network)."""

import hashlib
import hmac
import json
import logging

import httpx
import pytest
from conftest import make_settings
from fastapi.testclient import TestClient

from kavach import alerts
from kavach.app import create_app
from kavach.bank import protect, store

PHONE_ID = "106540352242922"
SECRET = "test-app-secret-not-secret"
VERIFY = "test-verify-token-not-secret"
REAL = "+919812345678"


def meta(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return alerts.MetaWhatsApp("test-token", PHONE_ID, "v27.0", client=client)


def test_sends_plain_text_to_the_number_with_the_token():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"messages": [{"id": "wamid.ABC"}]})

    result = meta(handler).send(REAL, "Your Demo Bank verification code is 123456.")
    assert result == ("wamid.ABC", "queued", None)
    assert seen["url"] == f"https://graph.facebook.com/v27.0/{PHONE_ID}/messages"
    assert seen["auth"] == "Bearer test-token"
    assert seen["body"] == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": REAL,
        "type": "text",
        "text": {"preview_url": False, "body": "Your Demo Bank verification code is 123456."},
    }


@pytest.mark.parametrize(
    ("code", "hint"),
    [
        (131030, "recipient list"),
        (131047, "24 hours"),
        (190, "access token"),
        (100, "Meta error 100"),
    ],
)
def test_refused_sends_are_explained_and_the_number_is_not_logged(code, hint, caplog):
    def handler(request):
        return httpx.Response(400, json={"error": {"code": code, "message": "x"}})

    with caplog.at_level(logging.DEBUG):
        provider_id, status, error = meta(handler).send(REAL, "hello")
    assert (provider_id, status) == (None, "failed") and hint in error
    assert "9812345678" not in caplog.text


def test_unreachable_api_fails_cleanly():
    def handler(request):
        raise httpx.ConnectError("down")

    assert meta(handler).send(REAL, "hello")[1] == "failed"


def test_meta_is_chosen_when_configured(tmp_path):
    settings = make_settings(
        tmp_path, meta_access_token="t", meta_phone_number_id=PHONE_ID, twilio_account_sid="AC1"
    )
    assert [s.name for s in alerts.senders_from_settings(settings)] == ["meta"]
    assert alerts.senders_from_settings(make_settings(tmp_path)) == []


# --- Webhook ----------------------------------------------------------------------------------


@pytest.fixture
def app(tmp_path):
    return create_app(
        make_settings(
            tmp_path,
            meta_access_token="test-token",
            meta_phone_number_id=PHONE_ID,
            meta_whatsapp_number="+1 555 010 0000",
            meta_app_secret=SECRET,
            meta_verify_token=VERIFY,
        )
    )


@pytest.fixture
def client(app):
    return TestClient(app)


def sent_alert(app, provider_id="wamid.ABC") -> str:
    with store.connect(app.state.settings.db_path) as conn:
        alert = protect.record_alert(
            conn,
            case_id=None,
            customer_id="C001",
            kind="registration_code",
            to=REAL,
            provider="meta",
            provider_id=provider_id,
            status="queued",
            error=None,
            body="code",
            sent_by="system",
        )
    return alert["id"]


def alert_row(app, alert_id):
    with store.connect(app.state.settings.db_path) as conn:
        return protect.get_alert(conn, alert_id)


def status_payload(*statuses, phone_id=PHONE_ID, messages=None):
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "15550100000", "phone_number_id": phone_id},
        "statuses": list(statuses),
    }
    if messages:
        value["messages"] = messages
    return {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": value}]}],
    }


def post(client, payload, secret=SECRET, signature=None):
    body = json.dumps(payload).encode()
    if signature is None:
        signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(
        "/api/whatsapp/webhook",
        content=body,
        headers={"content-type": "application/json", "x-hub-signature-256": signature},
    )


def test_verification_returns_the_challenge_only_for_our_token(client):
    params = {"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "1158201444"}
    ok = client.get("/api/whatsapp/webhook", params=params)
    assert ok.status_code == 200 and ok.text == "1158201444"
    wrong = client.get("/api/whatsapp/webhook", params=params | {"hub.verify_token": "guess"})
    assert wrong.status_code == 403


def test_webhook_is_off_when_meta_is_not_configured(tmp_path):
    client = TestClient(create_app(make_settings(tmp_path)))
    assert client.get("/api/whatsapp/webhook").status_code == 404
    assert post(client, status_payload()).status_code == 404


def test_unsigned_or_wrongly_signed_updates_are_refused(app, client):
    alert_id = sent_alert(app)
    payload = status_payload({"id": "wamid.ABC", "status": "read", "recipient_id": "919812345678"})
    assert post(client, payload, signature="").status_code == 403
    assert post(client, payload, secret="someone-else").status_code == 403
    assert post(client, payload, signature="sha256=" + "0" * 64).status_code == 403
    assert alert_row(app, alert_id)["status"] == "queued"


def test_statuses_only_move_forward(app, client):
    alert_id = sent_alert(app)
    for status, expected in [
        ("delivered", "delivered"),
        ("sent", "delivered"),  # late "sent" after "delivered"
        ("read", "read"),
        ("delivered", "read"),
        ("read", "read"),  # duplicate
    ]:
        response = post(client, status_payload({"id": "wamid.ABC", "status": status}))
        assert response.status_code == 200
        assert alert_row(app, alert_id)["status"] == expected


def test_a_failed_status_is_explained_and_final(app, client):
    alert_id = sent_alert(app)
    failed = {"id": "wamid.ABC", "status": "failed", "errors": [{"code": 131047, "title": "x"}]}
    assert (
        post(client, status_payload({"id": "wamid.ABC", "status": "sent"}, failed)).json()[
            "updated"
        ]
        == 2
    )
    row = alert_row(app, alert_id)
    assert row["status"] == "failed" and "24 hours" in row["error"]
    post(client, status_payload({"id": "wamid.ABC", "status": "read"}))
    assert alert_row(app, alert_id)["status"] == "failed"


def test_other_numbers_messages_and_unknown_ids_change_nothing(app, client, caplog):
    alert_id = sent_alert(app)
    inbound = [{"from": "919812345678", "id": "wamid.IN", "type": "text", "text": {"body": "Hi"}}]
    with caplog.at_level(logging.DEBUG):
        assert post(client, status_payload(messages=inbound)).json()["updated"] == 0
        other = status_payload({"id": "wamid.ABC", "status": "read"}, phone_id="999")
        assert post(client, other).json()["updated"] == 0
        unknown = status_payload({"id": "wamid.NOPE", "status": "read"})
        assert post(client, unknown).json()["updated"] == 0
        # Signed but malformed: acknowledged so Meta does not retry it for 7 days.
        assert post(client, {"entry": "nonsense"}).status_code == 200
    assert alert_row(app, alert_id)["status"] == "queued"
    assert "9812345678" not in caplog.text and "Hi" not in caplog.text


def test_join_info_for_meta_says_to_send_hi_to_the_test_number(client):
    info = client.get("/api/participants/info").json()
    assert info == {
        "channels": ["whatsapp"],
        "whatsapp_provider": "meta",
        "join_phrase": "Hi",
        "whatsapp_number": "+1 555 010 0000",
        "hours": 24,
    }
