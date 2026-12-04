"""Ticket 05b: device registration (simulated SMS code), push subscriptions and the bank call."""

import re
import sqlite3
import time
from types import SimpleNamespace

import pytest
from conftest import TEST_SIGNING_KEY, make_settings, sign_in
from fastapi.testclient import TestClient
from py_vapid.utils import b64urldecode

from kavach import push
from kavach.app import create_app
from kavach.bank import security
from kavach.bank.device_api import DEVICE_COOKIE

KEYS = security.Keys.from_signing_key(TEST_SIGNING_KEY)
FCM = "https://fcm.googleapis.com/fcm/send/abc123"
SUBSCRIPTION = {"endpoint": FCM, "keys": {"p256dh": "BPk3", "auth": "a1b2"}}
ANDROID = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) Chrome/131 Mobile"}


class FakeSender:
    """Stands in for the browser push services. Records every push."""

    def __init__(self, result="sent"):
        self.result = result
        self.sent = []

    def send(self, subscription, payload, subject):
        self.sent.append(
            SimpleNamespace(subscription=subscription, payload=payload, subject=subject)
        )
        return self.result


@pytest.fixture
def sender(app):
    fake = FakeSender()
    app.state.push_sender = fake
    return fake


@pytest.fixture
def staff(app):
    return sign_in(TestClient(app), "manager")


def latest_code(staff, customer_id) -> str:
    sms = next(s for s in staff.get("/api/demo/sms").json() if s["customer_id"] == customer_id)
    return re.search(r"\b(\d{6})\b", sms["body"]).group(1)


def register(app, staff, customer_id="C001", headers=ANDROID) -> TestClient:
    phone = TestClient(app, headers=headers)
    assert phone.post("/api/devices/start", json={"customer_id": customer_id}).status_code == 200
    code = latest_code(staff, customer_id)
    response = phone.post("/api/devices/verify", json={"customer_id": customer_id, "code": code})
    assert response.status_code == 200, response.text
    return phone


def db(app):
    conn = sqlite3.connect(app.state.settings.db_path)
    conn.row_factory = sqlite3.Row
    return conn


def close_fd(client, customer_id="C001", fd_id="FD001-1", entry_point="app"):
    return client.post(
        "/api/transfers",
        json={
            "customer_id": customer_id,
            "entry_point": entry_point,
            "kind": "fd_closure",
            "fd_id": fd_id,
        },
    )


# --- registration ------------------------------------------------------------------------------


def test_registration_with_sms_code_binds_the_phone(app, staff):
    phone = TestClient(app, headers=ANDROID)
    assert phone.get("/api/devices/me").json() == {"device": None, "customer": None}
    started = phone.post("/api/devices/start", json={"customer_id": "C001"}).json()
    assert started == {"status": "code_sent", "to": "•••••01", "sent": []}
    code = latest_code(staff, "C001")
    response = phone.post("/api/devices/verify", json={"customer_id": "C001", "code": code})
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    me = phone.get("/api/devices/me").json()
    assert me["customer"] == {"id": "C001", "name": "Mr. S. Sharma", "language": "hinglish"}
    assert me["device"]["label"] == "Android" and me["device"]["alerts"] is False


def test_sms_text_warns_never_to_share_the_code(app, staff):
    TestClient(app).post("/api/devices/start", json={"customer_id": "C002"})
    body = staff.get("/api/demo/sms").json()[0]["body"]
    assert "never ask for this code" in body


def test_sms_inbox_is_staff_only(client):
    client.post("/api/devices/start", json={"customer_id": "C001"})
    assert client.get("/api/demo/sms").status_code == 401


def test_code_is_stored_only_as_a_hash(app, staff):
    TestClient(app).post("/api/devices/start", json={"customer_id": "C001"})
    code = latest_code(staff, "C001")
    stored = db(app).execute("SELECT code_hash FROM device_codes").fetchone()["code_hash"]
    assert code not in stored and len(stored) == 64


def test_wrong_codes_are_counted_and_lock_the_code(app, staff):
    phone = TestClient(app)
    phone.post("/api/devices/start", json={"customer_id": "C001"})
    code = latest_code(staff, "C001")
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        response = phone.post("/api/devices/verify", json={"customer_id": "C001", "code": wrong})
        assert response.status_code == 400
    # Each refused attempt was still committed, so now even the right code is locked.
    locked = phone.post("/api/devices/verify", json={"customer_id": "C001", "code": code})
    assert locked.status_code == 429


def test_expired_code_is_refused(app, staff):
    phone = TestClient(app)
    phone.post("/api/devices/start", json={"customer_id": "C001"})
    code = latest_code(staff, "C001")
    with db(app) as conn:
        conn.execute("UPDATE device_codes SET expires_at='2000-01-01T00:00:00+00:00'")
    response = phone.post("/api/devices/verify", json={"customer_id": "C001", "code": code})
    assert response.status_code == 400
    assert "expired" in response.json()["detail"]


def test_a_new_code_replaces_the_old_one(app, staff):
    phone = TestClient(app)
    phone.post("/api/devices/start", json={"customer_id": "C001"})
    first = latest_code(staff, "C001")
    phone.post("/api/devices/start", json={"customer_id": "C001"})
    second = latest_code(staff, "C001")
    if first != second:
        response = phone.post("/api/devices/verify", json={"customer_id": "C001", "code": first})
        assert response.status_code == 400


def test_code_requests_are_rate_limited(client):
    for _ in range(5):
        assert client.post("/api/devices/start", json={"customer_id": "C001"}).status_code == 200
    assert client.post("/api/devices/start", json={"customer_id": "C001"}).status_code == 429


def test_forged_or_foreign_device_cookie_is_refused(app, staff):
    register(app, staff)
    stranger = TestClient(app)
    forged = security.sign(
        {"typ": "device", "sub": "D-x", "cus": "C001", "exp": time.time() + 60}, KEYS.device
    )
    staff_cookie = staff.cookies["kavach_staff"]  # a valid token, but of the wrong kind
    for value in (forged, staff_cookie, "garbage"):
        headers = {"Cookie": f"{DEVICE_COOKIE}={value}"}
        assert (
            stranger.put("/api/devices/me/push", json=SUBSCRIPTION, headers=headers).status_code
            == 401
        )
        assert stranger.get("/api/devices/me", headers=headers).json()["device"] is None


def test_only_the_newest_three_devices_stay_registered(app, staff):
    phones = [register(app, staff) for _ in range(4)]
    assert phones[0].get("/api/devices/me").json()["device"] is None
    assert all(p.get("/api/devices/me").json()["device"] for p in phones[1:])


def test_unregister_removes_the_device(app, staff):
    phone = register(app, staff)
    assert phone.delete("/api/devices/me").status_code == 200
    assert phone.get("/api/devices/me").json()["device"] is None


# --- push subscriptions ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/fcm/send/x",  # not HTTPS
        "https://169.254.169.254/computeMetadata/v1/",  # cloud metadata server
        "https://kavach-risk-286953050063.asia-south1.run.app/health",  # our own private service
        "https://fcm.googleapis.com.evil.example/x",  # look-alike host
    ],
)
def test_subscription_must_point_at_a_real_push_service(app, staff, endpoint):
    phone = register(app, staff)
    bad = SUBSCRIPTION | {"endpoint": endpoint}
    assert phone.put("/api/devices/me/push", json=bad).status_code == 422


@pytest.mark.parametrize(
    "endpoint",
    [
        FCM,
        "https://web.push.apple.com/QGuQyavXutnMH",
        "https://updates.push.services.mozilla.com/wpush/v2/gAAA",
        "https://wns2-par02p.notify.windows.com/w/?token=x",
    ],
)
def test_real_push_services_are_accepted(app, staff, endpoint):
    phone = register(app, staff)
    sub = SUBSCRIPTION | {"endpoint": endpoint}
    assert phone.put("/api/devices/me/push", json=sub).json() == {"alerts": True}
    assert phone.get("/api/devices/me").json()["device"]["alerts"] is True


def test_public_key_endpoint(client_factory):
    assert client_factory().get("/api/push/public-key").json() == {"key": None}
    private = push.generate_private_key()
    key = client_factory(vapid_private_key=private).get("/api/push/public-key").json()["key"]
    assert key == push.public_key_from_private(private)


# --- the bank call -----------------------------------------------------------------------------


def test_paused_app_transfer_rings_the_registered_phone(app, staff, sender, client):
    phone = register(app, staff)
    phone.put("/api/devices/me/push", json=SUBSCRIPTION)
    transfer = close_fd(client).json()
    assert transfer["state"] == "cooling_off"

    assert len(sender.sent) == 1
    pushed = sender.sent[0]
    assert pushed.subscription == SUBSCRIPTION
    assert pushed.payload["title"] == "Demo Bank"
    assert pushed.payload["body"] == push.NOTIFICATION_BODY["hinglish"]  # Mr. Sharma's language
    assert pushed.payload["url"] == f"/customer/?call={transfer['call_id']}"
    assert pushed.subject == "https://testserver"

    calls = phone.get("/api/devices/me/calls").json()
    assert [c["id"] for c in calls] == [transfer["call_id"]]
    case_id = staff.get("/api/staff/cases").json()[0]["id"]
    actions = [a["action"] for a in staff.get(f"/api/staff/cases/{case_id}").json()["actions"]]
    assert actions == ["case_opened", "bank_call_placed"]


def test_banner_fallback_works_without_alerts(app, staff, sender, client):
    phone = register(app, staff)  # registered, but never allowed alerts
    transfer = close_fd(client).json()
    assert sender.sent == []
    assert phone.get("/api/devices/me/calls").json()[0]["id"] == transfer["call_id"]


def test_ordinary_and_branch_transfers_do_not_ring(app, staff, sender, client):
    phone = register(app, staff, customer_id="C005")
    phone.put("/api/devices/me/push", json=SUBSCRIPTION)
    client.post(
        "/api/transfers",
        json={
            "customer_id": "C005",
            "entry_point": "app",
            "kind": "bank_transfer",
            "amount": 10_000,
            "payee_id": "P005-1",
        },
    )
    branch = close_fd(client, customer_id="C002", fd_id="FD002-1", entry_point="branch").json()
    assert branch["state"] == "cooling_off" and "call_id" not in branch
    assert sender.sent == []


def test_expired_subscription_is_removed(app, staff, client):
    app.state.push_sender = FakeSender(result="gone")
    phone = register(app, staff)
    phone.put("/api/devices/me/push", json=SUBSCRIPTION)
    close_fd(client)
    assert phone.get("/api/devices/me").json()["device"]["alerts"] is False


def test_failed_push_never_blocks_the_transfer(app, staff, client):
    app.state.push_sender = FakeSender(result="failed")
    phone = register(app, staff)
    phone.put("/api/devices/me/push", json=SUBSCRIPTION)
    response = close_fd(client)
    assert response.status_code == 201
    assert response.json()["state"] == "cooling_off"


def test_customer_answers_and_the_case_log_shows_it(app, staff, client):
    phone = register(app, staff)
    call_id = close_fd(client).json()["call_id"]
    answered = phone.post(f"/api/calls/{call_id}/answer", json={"answer": "answer"})
    assert answered.json()["state"] == "answered"
    assert phone.post(f"/api/calls/{call_id}/answer", json={"answer": "decline"}).status_code == 409
    assert phone.get("/api/devices/me/calls").json() == []
    case_id = staff.get("/api/staff/cases").json()[0]["id"]
    last = staff.get(f"/api/staff/cases/{case_id}").json()["actions"][-1]
    assert (last["action"], last["actor_type"], last["actor_name"]) == (
        "bank_call_answered",
        "customer",
        "Mr. S. Sharma",
    )


def test_a_new_call_replaces_an_unanswered_one(app, staff, client):
    phone = register(app, staff)
    first = close_fd(client).json()["call_id"]
    second = staff.post("/api/demo/call", json={"customer_id": "C001"}).json()["call"]["id"]
    assert [c["id"] for c in phone.get("/api/devices/me/calls").json()] == [second]
    assert phone.post(f"/api/calls/{first}/answer", json={"answer": "answer"}).status_code == 409
    assert phone.post(f"/api/calls/{second}/answer", json={"answer": "decline"}).status_code == 200
    assert phone.get("/api/devices/me/calls").json() == []


def test_another_customers_phone_cannot_answer(app, staff, client):
    register(app, staff, customer_id="C001")
    other = register(app, staff, customer_id="C002")
    call_id = close_fd(client).json()["call_id"]
    assert other.post(f"/api/calls/{call_id}/answer", json={"answer": "answer"}).status_code == 404


def test_answering_needs_a_registered_phone(client):
    call_id = close_fd(client).json()["call_id"]
    assert client.post(f"/api/calls/{call_id}/answer", json={"answer": "answer"}).status_code == 401


# --- demo panel --------------------------------------------------------------------------------


def test_staff_can_call_a_customer_now(app, staff, sender, client):
    phone = register(app, staff)
    phone.put("/api/devices/me/push", json=SUBSCRIPTION)
    assert staff.post("/api/demo/call", json={"customer_id": "C001"}).status_code == 409
    close_fd(client)
    result = staff.post("/api/demo/call", json={"customer_id": "C001"}).json()
    assert (result["devices_with_alerts"], result["delivered"]) == (1, 1)
    assert len(sender.sent) == 2  # once on pause, once from the demo panel
    assert client.post("/api/demo/call", json={"customer_id": "C001"}).status_code == 401


def test_clear_devices(app, staff):
    phone = register(app, staff)
    assert staff.delete("/api/demo/devices").json() == {"removed": 1}
    assert phone.get("/api/devices/me").json()["device"] is None


def test_demo_routes_are_off_outside_demo_mode(tmp_path):
    app = create_app(make_settings(tmp_path, demo_mode=False))
    staff = sign_in(TestClient(app), "manager")
    assert staff.get("/api/demo/sms").status_code == 404
    assert staff.post("/api/demo/call", json={"customer_id": "C001"}).status_code == 404


# --- lock-screen text and the real sender ------------------------------------------------------


SCAM_WORDS = (
    "fraud",
    "scam",
    "police",
    "cbi",
    "suspicious",
    "block",
    "urgent",
    "arrest",
    "risk",
    "पुलिस",
    "धोखा",
    "फ्रॉड",
    "காவல்",
    "మోసం",
    "पोलीस",
)


@pytest.mark.parametrize("language", sorted(push.NOTIFICATION_BODY))
def test_lock_screen_text_reveals_nothing(language):
    text = (push.NOTIFICATION_TITLE + " " + push.notification_body(language)).lower()
    assert not re.search(r"\d|₹|rs\.?\s", text)
    assert not any(word in text for word in SCAM_WORDS)


def test_unknown_language_falls_back_to_english():
    assert push.notification_body("xx") == "Your transfer needs one quick confirmation"


def test_vapid_public_key_is_an_uncompressed_p256_point():
    public = b64urldecode(push.public_key_from_private(push.generate_private_key()).encode())
    assert len(public) == 65 and public[0] == 0x04


@pytest.mark.parametrize(("status", "expected"), [(410, "gone"), (404, "gone"), (500, "failed")])
def test_web_push_sender_maps_push_service_errors(monkeypatch, status, expected):
    def fake_webpush(**kwargs):
        assert kwargs["vapid_claims"] == {"sub": "https://example.test"}
        assert kwargs["timeout"] == push.PUSH_TIMEOUT_SECONDS
        raise push.WebPushException("no", response=SimpleNamespace(status_code=status))

    monkeypatch.setattr(push, "webpush", fake_webpush)
    sender = push.WebPushSender(push.generate_private_key())
    assert sender.send(SUBSCRIPTION, {"x": 1}, "https://example.test") == expected
