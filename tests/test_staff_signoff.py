"""Ticket 03: staff sign-in, case queue and token-gated hold and release.

Every refusal in the ticket's acceptance criteria has a test here, through the HTTP API.
"""

import re
import time
from pathlib import Path

import pytest
from conftest import STAFF_PASSWORD, TEST_SIGNING_KEY, api_routes, sign_in
from fastapi.testclient import TestClient

from kavach.bank import security
from kavach.bank.staff_api import SESSION_COOKIE

KEYS = security.Keys.from_signing_key(TEST_SIGNING_KEY)
SRC = Path(__file__).resolve().parents[1] / "src" / "kavach"


# --- helpers -----------------------------------------------------------------------------------


def flagged_case(client) -> str:
    """Mr. Sharma (71) closes his ₹8,00,000 FD: flagged, so a case opens. Returns the case id."""
    transfer = client.post(
        "/api/transfers",
        json={
            "customer_id": "C001",
            "entry_point": "app",
            "kind": "fd_closure",
            "fd_id": "FD001-1",
        },
    ).json()
    assert transfer["state"] == "cooling_off"
    cases = [c for c in client_cases(client) if c["transfer_id"] == transfer["id"]]
    assert len(cases) == 1
    return cases[0]["id"]


def client_cases(client):
    """The queue is staff-only; read it through a fresh manager session on the same app."""
    return sign_in(TestClient(client.app), "manager").get("/api/staff/cases").json()


def mint(staff, case_id, action, cookie: str | None = None):
    headers = {"Cookie": f"{SESSION_COOKIE}={cookie}"} if cookie is not None else None
    return staff.post(
        f"/api/staff/cases/{case_id}/tokens", json={"action": action}, headers=headers
    )


def token(staff, case_id, action) -> str:
    response = mint(staff, case_id, action)
    assert response.status_code == 201, response.text
    return response.json()["token"]


def hold(staff, case_id, tok):
    return staff.post(f"/api/staff/cases/{case_id}/hold", json={"token": tok})


def release(staff, case_id, tok, reason="Customer verified in branch with son present"):
    return staff.post(f"/api/staff/cases/{case_id}/release", json={"token": tok, "reason": reason})


def forged_token(**overrides) -> str:
    """A token signed with the real key: tests what the executor checks beyond the signature."""
    payload = {
        "typ": "confirm",
        "jti": security.new_token_id(),
        "staff_id": "S001",
        "role": "teller",
        "case_id": "K-none",
        "action": "hold",
        "exp": int(time.time()) + 60,
    } | overrides
    return security.sign(payload, KEYS.confirm)


def case_state(staff, case_id):
    case = staff.get(f"/api/staff/cases/{case_id}").json()
    return case["state"], case["transfer"]["state"]


# --- cases -------------------------------------------------------------------------------------


def test_flagged_transfer_opens_a_case_and_logs_it(client, staff_client):
    case_id = flagged_case(client)
    case = staff_client("fraudops").get(f"/api/staff/cases/{case_id}").json()
    assert case["state"] == "open"
    assert case["transfer"]["amount"] == 8_00_000
    assert case["customer"]["name"] == "Mr. S. Sharma"
    assert case["actions"][0]["action"] == "case_opened"
    assert case["actions"][0]["actor_type"] == "system"


def test_ordinary_transfer_opens_no_case(client, staff_client):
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
    assert staff_client("manager").get("/api/staff/cases").json() == []


# --- sign-in -----------------------------------------------------------------------------------


def test_sign_in_returns_role_and_allowed_actions(client):
    response = client.post(
        "/api/staff/login", json={"username": "teller", "password": STAFF_PASSWORD}
    )
    assert response.status_code == 200
    assert response.json()["role"] == "teller"
    assert response.json()["can"] == ["ack_clear", "hold"]
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_session_probe_reports_who_is_signed_in(client, staff_client):
    assert client.get("/api/staff/session").json() == {"staff": None}
    staff = staff_client("fraudops").get("/api/staff/session").json()["staff"]
    assert (staff["id"], staff["can"]) == ("S003", ["ack_clear", "hold", "release"])
    assert "password_hash" not in staff


def test_wrong_password_is_refused(client):
    response = client.post("/api/staff/login", json={"username": "teller", "password": "guess"})
    assert response.status_code == 401


def test_repeated_failures_are_rate_limited(client):
    for _ in range(5):
        client.post("/api/staff/login", json={"username": "manager", "password": "guess"})
    response = client.post(
        "/api/staff/login", json={"username": "manager", "password": STAFF_PASSWORD}
    )
    assert response.status_code == 429


def test_a_strangers_wrong_passwords_never_lock_out_staff(client):
    """The demo usernames are public: failures count per username and address together."""
    stranger, manager = {"X-Forwarded-For": "203.0.113.9"}, {"X-Forwarded-For": "198.51.100.1"}
    for _ in range(5):
        client.post(
            "/api/staff/login", json={"username": "manager", "password": "x"}, headers=stranger
        )
    right = {"username": "manager", "password": STAFF_PASSWORD}
    assert client.post("/api/staff/login", json=right, headers=stranger).status_code == 429
    assert client.post("/api/staff/login", json=right, headers=manager).status_code == 200


def test_sign_in_disabled_without_configured_password(client_factory):
    client = client_factory(demo_staff_password="")
    response = client.post("/api/staff/login", json={"username": "teller", "password": "x"})
    assert response.status_code == 401


def test_every_staff_route_needs_a_session(app, client):
    checked = 0
    for route in api_routes(app):
        if not route.path.startswith("/api/staff"):
            continue
        if route.path in ("/api/staff/login", "/api/staff/logout", "/api/staff/session"):
            continue
        path = route.path.replace("{case_id}", "K-any")
        for method in route.methods:
            response = client.request(method, path, json={})
            assert response.status_code == 401, (method, path, response.status_code)
            checked += 1
    assert checked >= 10  # the loop really saw the staff routes


def test_tampered_session_cookie_is_refused(client, staff_client):
    case_id = flagged_case(client)
    real = staff_client("teller").cookies[SESSION_COOKIE]
    assert mint(client, case_id, "hold", cookie=real).status_code == 201  # control: header works
    body, mac = real.split(".")
    wrong_key = security.sign(
        {"typ": "session", "sub": "S003", "role": "fraud_ops", "exp": time.time() + 60},
        b"not-the-key",
    )
    for value in (f"{body}x.{mac}", wrong_key):
        assert mint(client, case_id, "hold", cookie=value).status_code == 401


@pytest.mark.parametrize(
    ("sub", "role", "expected"),
    [
        ("S003", "fraud_ops", 201),  # control: a genuine fraud-ops session can mint
        ("voice-agent", "voice_agent", 401),  # the AI's own role, even when validly signed
        ("back-office-agent", "back_office_agent", 401),
        ("S003", "voice_agent", 401),  # an agent role attached to a real staff id
        ("S001", "fraud_ops", 401),  # a real teller claiming a higher role
    ],
)
def test_agent_roles_and_claimed_roles_cannot_mint(client, sub, role, expected):
    case_id = flagged_case(client)
    cookie = security.sign(
        {"typ": "session", "sub": sub, "role": role, "exp": time.time() + 60}, KEYS.session
    )
    assert mint(client, case_id, "hold", cookie=cookie).status_code == expected


# --- hold --------------------------------------------------------------------------------------


def test_teller_confirms_a_hold_and_the_audit_log_names_them(client, staff_client):
    case_id = flagged_case(client)
    teller = staff_client("teller")
    response = hold(teller, case_id, token(teller, case_id, "hold"))
    assert response.status_code == 200, response.text
    case = response.json()
    assert (case["state"], case["transfer"]["state"]) == ("hold_confirmed", "held")
    last = case["actions"][-1]
    assert last["action"] == "hold_confirmed"
    assert (last["actor_id"], last["actor_name"], last["actor_role"]) == (
        "S001",
        "Meera Iyer",
        "teller",
    )


def test_hold_without_a_token_is_refused(client, staff_client):
    case_id = flagged_case(client)
    teller = staff_client("teller")
    assert teller.post(f"/api/staff/cases/{case_id}/hold", json={}).status_code == 422
    assert hold(teller, case_id, "").status_code == 403
    assert hold(teller, case_id, "not-a-token").status_code == 403
    assert case_state(teller, case_id) == ("open", "cooling_off")


def test_expired_token_is_refused(client, staff_client):
    case_id = flagged_case(client)
    teller = staff_client("teller")
    expired = forged_token(case_id=case_id, exp=int(time.time()) - 1)
    assert hold(teller, case_id, expired).status_code == 403
    assert case_state(teller, case_id) == ("open", "cooling_off")


def test_replayed_token_is_refused(client, staff_client):
    case_id = flagged_case(client)
    manager = staff_client("manager")
    hold_token = token(manager, case_id, "hold")
    assert hold(manager, case_id, hold_token).status_code == 200
    replay = hold(manager, case_id, hold_token)
    assert replay.status_code == 403
    assert "already been used" in replay.json()["detail"]


def test_token_for_another_case_is_refused(client, staff_client):
    first = flagged_case(client)
    client.post(
        "/api/transfers",
        json={
            "customer_id": "C002",
            "entry_point": "app",
            "kind": "fd_closure",
            "fd_id": "FD002-1",
        },
    )
    second = next(c["id"] for c in client_cases(client) if c["id"] != first)
    teller = staff_client("teller")
    response = hold(teller, second, token(teller, first, "hold"))
    assert response.status_code == 403
    assert case_state(teller, second) == ("open", "cooling_off")


def test_token_of_another_staff_member_is_refused(client, staff_client):
    case_id = flagged_case(client)
    manager_token = token(staff_client("manager"), case_id, "hold")
    response = hold(staff_client("fraudops"), case_id, manager_token)
    assert response.status_code == 403
    assert "another staff member" in response.json()["detail"]


def test_session_cookie_is_not_a_confirmation_token(client, staff_client):
    case_id = flagged_case(client)
    teller = staff_client("teller")
    assert hold(teller, case_id, teller.cookies[SESSION_COOKIE]).status_code == 403


# --- release -----------------------------------------------------------------------------------


def held_case(client, staff_client) -> str:
    case_id = flagged_case(client)
    teller = staff_client("teller")
    assert hold(teller, case_id, token(teller, case_id, "hold")).status_code == 200
    return case_id


def test_teller_cannot_release(client, staff_client):
    case_id = held_case(client, staff_client)
    teller = staff_client("teller")
    assert mint(teller, case_id, "release").status_code == 403
    # Even a validly signed release token minted for the teller role is refused by the executor.
    forged = forged_token(case_id=case_id, action="release", staff_id="S001", role="teller")
    assert release(teller, case_id, forged).status_code == 403
    assert case_state(teller, case_id) == ("hold_confirmed", "held")


def test_hold_token_cannot_be_used_to_release(client, staff_client):
    case_id = held_case(client, staff_client)
    manager = staff_client("manager")
    response = release(manager, case_id, token(manager, case_id, "hold"))
    assert response.status_code == 403
    assert "different case or action" in response.json()["detail"]


@pytest.mark.parametrize(
    "reason",
    [
        "",
        "   ",
        "ok fine",
        "\u200b" * 20,  # zero-width spaces: looks blank in the audit log
        "Verified the customer\u200b in person",  # real words with an invisible character
        "Verified\u202e in branch today",  # a right-to-left override
        "- - - - - - - - - - - - ...",  # punctuation only
        "ok ok. fine.",  # 8 letters
    ],
)
def test_release_needs_a_written_reason(client, staff_client, reason):
    case_id = held_case(client, staff_client)
    manager = staff_client("manager")
    response = release(manager, case_id, token(manager, case_id, "release"), reason=reason)
    assert response.status_code == 400
    assert case_state(manager, case_id) == ("hold_confirmed", "held")


def test_a_reason_in_hindi_over_two_lines_is_accepted(client, staff_client):
    case_id = held_case(client, staff_client)
    manager = staff_client("manager")
    reason = "ग्राहक शाखा में आए\nबेटे के साथ पुष्टि की"
    response = release(manager, case_id, token(manager, case_id, "release"), reason=reason)
    assert response.status_code == 200, response.text
    assert response.json()["release_reason"] == reason


def test_manager_release_executes_transfer_and_logs_reason(client, staff_client):
    case_id = held_case(client, staff_client)
    savings_before = client.get("/api/customers/C001").json()["accounts"][0]["balance"]
    fraudops = staff_client("fraudops")
    response = release(fraudops, case_id, token(fraudops, case_id, "release"))
    assert response.status_code == 200, response.text
    case = response.json()
    assert (case["state"], case["transfer"]["state"]) == ("released", "executed")
    assert case["release_reason"] == "Customer verified in branch with son present"
    last = case["actions"][-1]
    assert (last["action"], last["actor_id"], last["actor_role"]) == (
        "hold_released",
        "S003",
        "fraud_ops",
    )
    assert last["detail"]["reason"] == "Customer verified in branch with son present"
    customer = client.get("/api/customers/C001").json()
    assert customer["fds"][0]["status"] == "closed"
    assert customer["accounts"][0]["balance"] == savings_before + 8_00_000  # proceeds to savings


def test_cannot_hold_twice_or_release_an_open_case(client, staff_client):
    case_id = flagged_case(client)
    manager = staff_client("manager")
    assert release(manager, case_id, token(manager, case_id, "release")).status_code == 409
    assert hold(manager, case_id, token(manager, case_id, "hold")).status_code == 200
    assert hold(manager, case_id, token(manager, case_id, "hold")).status_code == 409


# --- no back doors -----------------------------------------------------------------------------


def test_only_the_staff_api_reaches_the_hold_executor():
    """Fails if any module other than holds.py / staff_api.py calls the executor, or if any module
    other than holds.py writes a hold or release state.

    Kavach checks (checks.py) may mark a case cleared or escalated, but never held or released. The
    voice agent and back-office agent reach core banking only through tools that are not here.
    """
    allowed_callers = {"holds.py", "staff_api.py"}
    patterns = [
        r"\bplace_hold\b",
        r"\brelease_hold\b",
        r"\backnowledge_clear\b",
        r"\bmint_token\b",
        r"\b_redeem\b",
    ]
    hold_writes = re.compile(r"state\s*=\s*'(hold_confirmed|released|held)'", re.I)
    offenders = []
    for path in SRC.rglob("*.py"):
        text = path.read_text()
        if path.name not in allowed_callers and any(re.search(p, text) for p in patterns):
            offenders.append(f"{path.name}: calls the hold executor")
        if path.name != "holds.py" and hold_writes.search(text):
            offenders.append(f"{path.name}: writes a hold or release state")
    assert offenders == []
