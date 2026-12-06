"""Ticket 12: the back-office agent's read-only API and the agent's tools.

The agent reads cases, one case, the daily digest and the scam-trend brief. It can never act:
its credential works only on GET routes under /api/agent, nothing there writes to the bank, and
the agent has no tool that holds, releases or moves money (invariant 1).
"""

import importlib.util
import json
import sqlite3
import time
from pathlib import Path

import httpx
import pytest
from conftest import TEST_SIGNING_KEY, api_routes
from fastapi.testclient import TestClient
from test_protect import FAMILY, REAL, FakeWhatsApp, case_of, flagged, hold, join_body

from kavach.bank import assistant, back_office, security
from kavach.bank.agent_api import BACK_OFFICE
from kavach.bank.staff_api import SESSION_COOKIE

KEYS = security.Keys.from_signing_key(TEST_SIGNING_KEY)
AGENT_DIR = Path(__file__).resolve().parents[1] / "agents" / "kavach_back_office"


def credential(**overrides) -> str:
    payload = {"typ": "agent", "role": BACK_OFFICE, "exp": int(time.time()) + 600} | overrides
    return security.sign(payload, KEYS.agent)


def bearer(token: str | None = None) -> dict:
    return {"Authorization": f"Bearer {token or credential()}"}


def db(app, sql, *args):
    conn = sqlite3.connect(app.state.settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


@pytest.fixture
def senders(app):
    app.state.senders = [FakeWhatsApp()]


# --- who may call it ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["cases", "cases/K-x", "digest", "trends"])
def test_every_route_needs_the_agent_credential(client, path):
    assert client.get(f"/api/agent/{path}").status_code == 401
    assert (
        client.get(f"/api/agent/{path}", headers={"Authorization": "Bearer nope"}).status_code
        == 401
    )


def test_other_tokens_are_refused(client, staff_client):
    expired = credential(exp=int(time.time()) - 1)
    voice = credential(role="voice_agent")
    staff_role = credential(role="fraud_ops")
    wrong_key = security.sign(
        {"typ": "agent", "role": BACK_OFFICE, "exp": int(time.time()) + 600}, KEYS.session
    )
    for token in (expired, voice, staff_role, wrong_key):
        assert client.get("/api/agent/cases", headers=bearer(token)).status_code == 401
    # A signed-in fraud-ops officer's session cookie is not an agent credential either.
    officer = staff_client("fraudops")
    assert officer.get("/api/agent/cases").status_code == 401
    session = officer.cookies.get(SESSION_COOKIE)
    assert client.get("/api/agent/cases", headers=bearer(session)).status_code == 401


def test_the_agent_credential_cannot_reach_staff_routes_or_mint_tokens(app, client):
    case_id = case_of(app, flagged(client)["id"])
    agent = TestClient(app, headers=bearer())
    assert agent.get("/api/staff/cases").status_code == 401
    for action in ("hold", "release", "ack_clear"):
        response = agent.post(f"/api/staff/cases/{case_id}/tokens", json={"action": action})
        assert response.status_code == 401
    assert (
        agent.post(f"/api/staff/cases/{case_id}/hold", json={"token": credential()}).status_code
        == 401
    )
    assert db(app, "SELECT state FROM cases WHERE id=?", case_id)[0]["state"] == "open"


def test_agent_routes_are_read_only(app):
    routes = [r for r in api_routes(app) if r.path.startswith("/api/agent")]
    assert {r.path for r in routes} == {
        "/api/agent/cases",
        "/api/agent/cases/{case_id}",
        "/api/agent/digest",
        "/api/agent/trends",
    }
    assert all(r.methods == {"GET"} for r in routes)


def test_agent_roles_can_never_confirm_an_action():
    for role in security.AGENT_ROLES:
        assert all(role not in roles for roles in security.ACTION_ROLES.values())
    with pytest.raises(ValueError):
        security.agent_credential(KEYS, "fraud_ops", days=1)


def test_reads_are_audited_with_the_agent_role(app, client):
    client.get("/api/agent/digest", headers=bearer())
    row = db(app, "SELECT actor_type, actor_role, action, detail FROM audit_log ORDER BY id DESC")[
        0
    ]
    assert (row["actor_type"], row["actor_role"], row["action"]) == (
        "agent",
        BACK_OFFICE,
        "agent_read",
    )
    assert json.loads(row["detail"])["view"] == "digest"


# --- what it sees ------------------------------------------------------------------------------


def test_todays_holds(app, client, staff_client):
    held = case_of(app, flagged(client)["id"])
    still_open = case_of(app, flagged(client, customer="C002", fd="FD002-1")["id"])
    hold(staff_client("teller"), held)
    response = client.get("/api/agent/cases", params={"state": "held"}, headers=bearer())
    assert response.status_code == 200
    body = response.json()
    assert [c["case_id"] for c in body["cases"]] == [held]
    case = body["cases"][0]
    assert case["state_label"] == "Held by staff"
    assert case["kind"] == "FD closure" and case["amount_rupees"] > 0
    assert case["rules"]  # the rule descriptions that paused it
    everything = client.get("/api/agent/cases", headers=bearer()).json()
    assert {c["case_id"] for c in everything["cases"]} == {held, still_open}
    assert client.get("/api/agent/cases?day=yesterday", headers=bearer()).json()["count"] == 0


def test_bad_filters_are_refused(client):
    assert client.get("/api/agent/cases?state=deleted", headers=bearer()).status_code == 422
    assert client.get("/api/agent/cases?day=someday", headers=bearer()).status_code == 422
    assert client.get("/api/agent/trends?days=0", headers=bearer()).status_code == 422
    assert client.get("/api/agent/cases/K-missing", headers=bearer()).status_code == 404


def test_participants_are_masked_and_no_contact_details_leave(app, client, senders):
    cid = client.post("/api/participants", json=join_body()).json()["customer_id"]
    case_id = case_of(app, flagged(client, customer=cid, fd=f"FD-{cid[2:]}-1")["id"])
    listed = client.get("/api/agent/cases", headers=bearer()).json()["cases"]
    one = client.get(f"/api/agent/cases/{case_id}", headers=bearer()).json()
    digest = client.get("/api/agent/digest", headers=bearer()).json()
    for body in (listed[0], one):
        assert body["customer"] == back_office.PARTICIPANT
        assert body["customer_age"] is None
    text = json.dumps([listed, one, digest])
    for secret in ("Asha", "Ravi", REAL[-10:], FAMILY[-10:], "@"):
        assert secret not in text


def test_case_detail_cites_advisories_and_has_no_quotes(app, client):
    case_id = case_of(app, (transfer := flagged(client))["id"])
    advisory = next(iter(back_office.corpus().values()))
    assessment = {
        "status": "ok",
        "level": "high",
        "signals": [
            {
                "type": advisory["covers"][0],
                "evidence": "he said do not tell anyone",
                "advisory_ids": [advisory["id"]],
            }
        ],
    }
    db(
        app,
        "INSERT INTO checks (id, transfer_id, channel, state, consent, reason, assessment,"
        " created_at, updated_at) VALUES ('CHK-t', ?, 'voice', 'escalated', 'yes', 'risk_high', ?,"
        " datetime('now'), datetime('now'))",
        transfer["id"],
        json.dumps(assessment),
    )
    case = client.get(f"/api/agent/cases/{case_id}", headers=bearer()).json()
    signal = case["checks"][0]["signals"][0]
    assert case["checks"][0]["risk_level"] == "high"
    assert signal["advisories"][0]["url"] == advisory["url"]
    assert "do not tell anyone" not in json.dumps(case)
    trends = client.get("/api/agent/trends", headers=bearer()).json()
    assert trends["signals"][0]["type"] == advisory["covers"][0]
    assert trends["signals"][0]["advisories"][0]["id"] == advisory["id"]
    assert trends["risk_levels"] == {"high": 1}


def test_daily_digest_counts(app, client, staff_client):
    held = case_of(app, flagged(client)["id"])
    case_of(app, flagged(client, customer="C002", fd="FD002-1")["id"])
    hold(staff_client("teller"), held)
    digest = client.get("/api/agent/digest", headers=bearer()).json()
    assert digest["cases_opened"] == 2
    assert digest["held_count"] == 1 and digest["open_count"] == 1
    assert digest["held_rupees"] == digest["held_cases"][0]["amount_rupees"]
    assert digest["by_entry_point"] == {"Mobile app": 2}


# --- the agent ---------------------------------------------------------------------------------


@pytest.fixture
def agent_module(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-project")
    spec = importlib.util.spec_from_file_location(
        "kavach_back_office_agent", AGENT_DIR / "agent.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_agent_has_only_read_tools(agent_module):
    names = {tool.__name__ for tool in agent_module.root_agent.tools}
    assert names == {"list_cases", "get_case", "daily_digest", "scam_trend_brief"}
    for forbidden in ("hold", "release", "transfer", "block", "approve", "send", "pay"):
        assert not any(forbidden in name for name in names)


def test_agent_tools_call_the_read_only_api(app, client, staff_client, agent_module, monkeypatch):
    held = case_of(app, flagged(client)["id"])
    hold(staff_client("teller"), held)
    agent_http = TestClient(app, headers=bearer())

    def fake_get(path, **params):
        response = agent_http.get(f"/api/agent/{path}", params=params)
        return response.json() if response.status_code == 200 else {"error": response.status_code}

    monkeypatch.setattr(agent_module, "_get", fake_get)
    assert agent_module.list_cases(state="held")["cases"][0]["case_id"] == held
    assert agent_module.get_case(held)["state"] == "hold_confirmed"
    assert agent_module.daily_digest()["held_count"] == 1
    assert agent_module.scam_trend_brief(days=7)["held_count"] == 1


def test_agent_reports_api_errors_instead_of_raising(agent_module, monkeypatch):
    monkeypatch.setenv("KAVACH_AGENT_TOKEN", "x")
    monkeypatch.setenv("KAVACH_API_URL", "http://127.0.0.1:9")  # nothing listens here
    assert "error" in agent_module.list_cases()


# --- Ask Kavach in the staff console -----------------------------------------------------------

RUNTIME = "projects/p/locations/us-central1/reasoningEngines/123"


def test_ask_kavach_needs_a_staff_session(client):
    assert client.post("/api/staff/assistant", json={"message": "hi"}).status_code == 401
    response = client.post("/api/staff/assistant", json={"message": "hi"}, headers=bearer())
    assert response.status_code == 401  # the agent's own credential is not a staff session


def test_ask_kavach_is_off_until_configured(staff_client):
    response = staff_client("teller").post("/api/staff/assistant", json={"message": "hi"})
    assert response.status_code == 503


def test_ask_kavach_asks_as_the_signed_in_staff_member(app, staff_client, monkeypatch):
    app.state.settings.back_office_agent = RUNTIME
    seen = {}

    async def fake_ask(runtime, *, user_id, message, session_id, timeout):
        seen.update(runtime=runtime, user_id=user_id, message=message, session_id=session_id)
        return {"session_id": "42", "reply": "1 hold today: K-1", "tools": ["list_cases"]}

    monkeypatch.setattr(assistant, "ask", fake_ask)
    officer = staff_client("fraudops")
    response = officer.post("/api/staff/assistant", json={"message": "show today's holds"})
    assert response.status_code == 200
    assert response.json() == {
        "session_id": "42",
        "reply": "1 hold today: K-1",
        "tools": ["list_cases"],
    }
    me = officer.get("/api/staff/me").json()
    assert seen == {
        "runtime": RUNTIME,
        "user_id": me["id"],
        "message": "show today's holds",
        "session_id": None,
    }
    row = db(app, "SELECT actor_id, action FROM audit_log ORDER BY id DESC")[0]
    assert (row["actor_id"], row["action"]) == (me["id"], "assistant_asked")


def test_ask_kavach_refuses_bad_input_and_reports_outages(app, staff_client, monkeypatch):
    app.state.settings.back_office_agent = RUNTIME
    teller = staff_client("teller")
    assert teller.post("/api/staff/assistant", json={"message": ""}).status_code == 422
    assert teller.post("/api/staff/assistant", json={"message": "x" * 501}).status_code == 422
    bad_session = {"message": "hi", "session_id": "../other"}
    assert teller.post("/api/staff/assistant", json=bad_session).status_code == 422

    async def down(*args, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(assistant, "ask", down)
    response = teller.post("/api/staff/assistant", json={"message": "hi"})
    assert response.status_code == 502


def test_agent_runtime_stream_is_parsed_to_the_final_answer():
    events = [
        {"content": {"parts": [{"function_call": {"name": "list_cases", "args": {}}}]}},
        {"content": {"parts": [{"function_response": {"name": "list_cases", "response": {}}}]}},
        {"content": {"parts": [{"text": "Thinking aloud", "thought": True}, {"text": "2 holds."}]}},
    ]
    body = "\n".join(f"data: {json.dumps(e)}" if i else json.dumps(e) for i, e in enumerate(events))
    assert assistant.parse_events(body) == {"reply": "2 holds.", "tools": ["list_cases"]}
    with pytest.raises(assistant.AssistantError):
        assistant.parse_events('{"error": {"code": 500}}')
    with pytest.raises(assistant.AssistantError):
        assistant.parse_events("")
