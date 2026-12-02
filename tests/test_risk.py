"""Ticket 04: Risk Specialist, citation guard, level rule, A2A round trip and the app-side client.

A fake model stands in for Gemini, so these tests make no network calls.
"""

import json
from datetime import date
from typing import Any, get_args

import httpx
import pytest
from conftest import make_settings, sign_in
from fastapi.testclient import TestClient
from google.adk.models import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

from kavach import risk_client
from kavach.risk.agent import build_agent
from kavach.risk.assessment import (
    AssessmentRequest,
    ModelAssessment,
    RiskAssessment,
    Signal,
    SignalType,
    corpus,
    decide_level,
    guard,
    normalize,
)
from kavach.risk_service import create_app as create_risk_app

SCAM = AssessmentRequest(
    language="hinglish",
    transfer={"kind": "fd_closure", "amount": 800000},
    transcript=[
        {"speaker": "kavach", "text": "Namaste Sharma ji, yeh transfer kis liye hai?"},
        {
            "speaker": "customer",
            "text": "CBI officer ne bola mera naam money laundering case mein hai.",
        },
        {"speaker": "kavach", "text": "Kya aap abhi bhi kisi call par hain?"},
        {
            "speaker": "customer",
            "text": "Haan, video call chalu hai, unhone kaha kisi ko mat batana.",
        },
    ],
)
GENUINE = AssessmentRequest(
    language="hinglish",
    transcript=[
        {"speaker": "kavach", "text": "Yeh FD kis liye tod rahe hain?"},
        {
            "speaker": "customer",
            "text": "Beti ki shaadi hai agle mahine, caterer ko advance dena hai.",
        },
    ],
)


def reply(score=0.9, signals=None, prompt="Hold the transfer and call the son.", emotion="fearful"):
    signals = (
        signals
        if signals is not None
        else [
            {
                "type": "authority_impersonation",
                "evidence": "CBI officer ne bola",
                "advisory_ids": ["I4C-2024-10-06"],
            },
            {
                "type": "isolation_secrecy",
                "evidence": "kisi ko mat batana",
                "advisory_ids": ["I4C-2024-05-14"],
            },
        ]
    )
    return json.dumps(
        {"score": score, "signals": signals, "staff_prompt": prompt, "emotion_cue": emotion}
    )


class FakeLlm(BaseLlm):
    """Returns canned replies in order (an Exception instance is raised instead)."""

    model: str = "fake-model"
    replies: list[Any] = []
    instructions: list[str] = []

    async def generate_content_async(self, llm_request, stream=False):
        self.instructions.append(str(llm_request.config.system_instruction or ""))
        item = self.replies[min(len(self.instructions) - 1, len(self.replies) - 1)]
        if isinstance(item, Exception):
            raise item
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=item)]))


async def run_agent(fake: FakeLlm, request: AssessmentRequest | str) -> RiskAssessment:
    runner = InMemoryRunner(agent=build_agent(fake), app_name="kavach-risk-test")
    session = await runner.session_service.create_session(app_name="kavach-risk-test", user_id="u")
    text = request if isinstance(request, str) else request.model_dump_json()
    message = types.Content(role="user", parts=[types.Part(text=text)])
    final = None
    async for event in runner.run_async(user_id="u", session_id=session.id, new_message=message):
        if event.content and event.content.parts and event.content.parts[0].text:
            final = event.content.parts[0].text
    return RiskAssessment.model_validate_json(final)


# --- corpus ------------------------------------------------------------------------------------


def test_corpus_is_complete_and_well_formed():
    advisories = corpus()
    assert len(advisories) >= 12
    types_ = set(get_args(SignalType))
    covered = set()
    for a in advisories.values():
        assert a["url"].startswith("https://")
        date.fromisoformat(a["date"])
        assert set(a["covers"]) <= types_ and a["covers"]
        assert a["summary"] and a["issuer"] and a["source"] in ("official", "report")
        covered |= set(a["covers"])
    assert covered == types_, "every signal type must be citable"


# --- level rule --------------------------------------------------------------------------------


def sig(type_):
    return Signal(type=type_, evidence="x", advisory_ids=["RBI-2024-08-29"])


@pytest.mark.parametrize(
    ("score", "signals", "level"),
    [
        (0.0, [], "low"),
        (0.39, [], "low"),
        (0.4, [], "medium"),
        (0.69, [], "medium"),
        (0.7, [], "high"),
        (0.0, [sig("urgency_pressure")], "medium"),
        (0.0, [sig("credential_request")], "medium"),
        (0.0, [sig("authority_impersonation")], "high"),
        (0.1, [sig("money_for_verification")], "high"),
    ],
)
def test_code_decides_the_level(score, signals, level):
    assert decide_level(score, signals) == level


# --- citation guard ----------------------------------------------------------------------------


def model(signals, score=0.9):
    return ModelAssessment(score=score, signals=signals, staff_prompt="p", emotion_cue="fearful")


def test_guard_accepts_real_citations_and_quotes():
    ok = model(
        [
            Signal(
                type="authority_impersonation",
                evidence="CBI officer ne bola",
                advisory_ids=["I4C-2024-10-06", "MHA-2024-05-14"],
            )
        ]
    )
    assert guard(ok, SCAM) == []


def test_guard_rejects_an_invented_advisory():
    bad = model(
        [
            Signal(
                type="authority_impersonation",
                evidence="CBI officer ne bola",
                advisory_ids=["RBI/2024-25/117"],
            )
        ]
    )
    assert "not in the corpus" in guard(bad, SCAM)[0]


def test_guard_rejects_a_real_advisory_that_does_not_cover_the_signal():
    # RBI's KYC caution says nothing about impersonating the CBI.
    bad = model(
        [
            Signal(
                type="authority_impersonation",
                evidence="CBI officer ne bola",
                advisory_ids=["RBI-2024-02-02"],
            )
        ]
    )
    assert "does not cover authority_impersonation" in guard(bad, SCAM)[0]


def test_guard_rejects_invented_evidence():
    bad = model(
        [
            Signal(
                type="remote_access",
                evidence="AnyDesk install karwaya",
                advisory_ids=["RBI-2024-08-29"],
            )
        ]
    )
    assert "not something the customer said" in guard(bad, SCAM)[0]


def test_guard_rejects_quoting_kavachs_own_question():
    bad = model(
        [
            Signal(
                type="isolation_secrecy",
                evidence="kisi call par hain",
                advisory_ids=["I4C-2024-10-06"],
            )
        ]
    )
    assert "not something the customer said" in guard(bad, SCAM)[0]


def test_guard_rejects_a_signal_without_citations():
    bad = model(
        [Signal(type="authority_impersonation", evidence="CBI officer ne bola", advisory_ids=[])]
    )
    assert "no advisory cited" in guard(bad, SCAM)[0]


def test_normalize_ignores_case_punctuation_and_spacing_in_any_script():
    assert normalize("  Kisi ko MAT   batana!! ") == "kisi ko mat batana"
    assert normalize("किसी को मत बताना।") == normalize("किसी  को मत बताना")


# --- the agent: retry and fail-safe ------------------------------------------------------------


async def test_verified_assessment_and_code_decided_level():
    fake = FakeLlm(replies=[reply(score=0.2)])  # model's low score cannot hide critical signals
    result = await run_agent(fake, SCAM)
    assert (result.status, result.level, result.attempts) == ("ok", "high", 1)
    assert {a.id for a in result.advisories} == {"I4C-2024-10-06", "I4C-2024-05-14"}
    assert not result.can_clear


async def test_genuine_conversation_can_clear():
    fake = FakeLlm(replies=[reply(score=0.05, signals=[], emotion="calm")])
    result = await run_agent(fake, GENUINE)
    assert (result.status, result.level) == ("ok", "low")
    assert result.can_clear


async def test_invented_citation_is_retried_with_the_reason():
    bad = reply(
        signals=[
            {
                "type": "authority_impersonation",
                "evidence": "CBI officer ne bola",
                "advisory_ids": ["RBI/2024-25/117"],
            }
        ]
    )
    fake = FakeLlm(replies=[bad, reply()])
    result = await run_agent(fake, SCAM)
    assert (result.status, result.attempts) == ("ok", 2)
    assert "RBI/2024-25/117" in fake.instructions[1] and "rejected" in fake.instructions[1]


async def test_two_failed_attempts_escalate_to_staff():
    bad = reply(
        signals=[
            {
                "type": "remote_access",
                "evidence": "screen share kiya",
                "advisory_ids": ["RBI-2024-08-29"],
            }
        ]
    )
    result = await run_agent(FakeLlm(replies=[bad, bad]), SCAM)
    assert (result.status, result.level, result.attempts) == ("escalated", None, 2)
    assert result.guard_errors and not result.can_clear


async def test_malformed_json_escalates():
    result = await run_agent(FakeLlm(replies=["not json", '{"score": 7}']), SCAM)
    assert result.status == "escalated"
    assert "schema" in result.guard_errors[0]


async def test_model_errors_escalate():
    result = await run_agent(FakeLlm(replies=[RuntimeError("quota")]), SCAM)
    assert result.status == "escalated"
    assert "model call failed" in result.guard_errors[0]


async def test_invalid_request_escalates_without_calling_the_model():
    fake = FakeLlm(replies=[reply()])
    result = await run_agent(fake, '{"transcript": []}')
    assert (result.status, result.attempts) == ("escalated", 0)
    assert fake.instructions == []


# --- A2A round trip and the app-side client ----------------------------------------------------


@pytest.fixture
async def risk_http(tmp_path):
    """The real A2A app (fake model) behind an in-process HTTP transport."""
    fake = FakeLlm(replies=[reply()])
    settings = make_settings(tmp_path, risk_agent_url="http://risk.test:8081")
    app = create_risk_app(settings, model=fake)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://risk.test:8081") as http:
            yield settings, http, fake


async def test_agent_card_and_health(risk_http):
    _, http, _ = risk_http
    card = (await http.get("/.well-known/agent-card.json")).json()
    assert card["name"] == "risk_specialist"
    assert "risk.test:8081" in json.dumps(card)
    assert (await http.get("/health")).json() == {"status": "ok", "service": "kavach-risk"}


async def test_app_client_round_trip_over_a2a(risk_http):
    settings, http, _ = risk_http
    result = await risk_client.assess(SCAM, settings, httpx_client=http)
    assert (result.status, result.level) == ("ok", "high")
    assert result.signals[0].evidence == "CBI officer ne bola"


async def test_unreachable_service_fails_safe(tmp_path):
    settings = make_settings(tmp_path, risk_agent_url="http://127.0.0.1:9")
    result = await risk_client.assess(SCAM, settings)
    assert result.status == "escalated"
    assert "risk service unavailable" in result.guard_errors[0]


def test_app_rechecks_a_tampered_reply(tmp_path):
    settings = make_settings(tmp_path)
    tampered = RiskAssessment(
        status="ok",
        level="low",
        score=0.1,
        emotion_cue="calm",
        staff_prompt="fine",
        signals=[
            Signal(
                type="remote_access",
                evidence="AnyDesk install karwaya",
                advisory_ids=["RBI-2024-08-29"],
            )
        ],
    )
    assert risk_client.recheck(tampered, SCAM, settings).status == "escalated"


def test_app_recomputes_a_level_the_service_got_wrong(tmp_path):
    settings = make_settings(tmp_path)
    claims_low = RiskAssessment(
        status="ok",
        level="low",
        score=0.1,
        emotion_cue="fearful",
        staff_prompt="p",
        signals=[
            Signal(
                type="authority_impersonation",
                evidence="CBI officer ne bola",
                advisory_ids=["I4C-2024-10-06"],
            )
        ],
    )
    assert risk_client.recheck(claims_low, SCAM, settings).level == "high"


# --- staff route -------------------------------------------------------------------------------


def test_staff_route_requires_sign_in(client):
    body = {"transcript": [{"speaker": "customer", "text": "hello"}]}
    assert client.post("/api/staff/risk/assess", json=body).status_code == 401


def test_staff_route_uses_transfer_context(app, monkeypatch):
    seen = {}

    async def fake_assess(request, settings):
        seen["request"] = request
        return RiskAssessment(status="escalated", level=None, guard_errors=["test"])

    monkeypatch.setattr(risk_client, "assess", fake_assess)
    staff = sign_in(TestClient(app), "fraudops")
    transfer = staff.post(
        "/api/transfers",
        json={
            "customer_id": "C002",
            "entry_point": "app",
            "kind": "fd_closure",
            "fd_id": "FD002-1",
        },
    ).json()
    response = staff.post(
        "/api/staff/risk/assess",
        json={"transfer_id": transfer["id"], "transcript": SCAM.model_dump()["transcript"]},
    )
    assert response.status_code == 200
    assert response.json()["can_clear"] is False
    assert seen["request"].language == "ta"  # Mrs. Lakshmi's language
    assert seen["request"].transfer["amount"] == 600000
