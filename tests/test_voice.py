"""Ticket 05: the voice check: controller decisions, tools, gateway, tap check, busy line
and the pause-screen "Yes".

The Live model and the Risk Specialist are replaced by fakes: no network calls.
"""

import asyncio
import json
import re
import sqlite3
import time

import pytest
from conftest import sign_in
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from kavach import risk_client
from kavach.bank import checks, store
from kavach.risk.assessment import RiskAssessment, Signal, corpus
from kavach.voice import gateway, scripts
from kavach.voice.agent import TOOL_NAMES, build_instruction, live_run_config, make_tools
from kavach.voice.check import CONTROL_PREFIX, CheckController

ANDROID = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) Chrome/131 Mobile"}


def low():
    return RiskAssessment(
        status="ok",
        level="low",
        score=0.05,
        emotion_cue="calm",
        staff_prompt="Genuine.",
        attempts=1,
    )


def high():
    return RiskAssessment(
        status="ok",
        level="high",
        score=0.95,
        emotion_cue="fearful",
        staff_prompt="Hold.",
        attempts=1,
        signals=[
            Signal(
                type="authority_impersonation",
                evidence="CBI officer",
                advisory_ids=["I4C-2024-10-06"],
            )
        ],
    )


def escalated_result():
    return RiskAssessment(status="escalated", level=None, guard_errors=["guard"], attempts=2)


class FakeAssess:
    """Stands in for risk_client.assess. Records calls and the most concurrent calls seen."""

    def __init__(self, results, delay=0.0):
        self.results = list(results)
        self.delay = delay
        self.calls = []
        self.running = 0
        self.max_running = 0

    async def __call__(self, request, settings):
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        self.calls.append([t.text for t in request.transcript])
        try:
            await asyncio.sleep(self.delay)
            return self.results[min(len(self.calls) - 1, len(self.results) - 1)]
        finally:
            self.running -= 1


def flagged_transfer(app, customer="C001", fd="FD001-1"):
    client = TestClient(app)
    transfer = client.post(
        "/api/transfers",
        json={
            "customer_id": customer,
            "entry_point": "app",
            "kind": "fd_closure",
            "fd_id": fd,
        },
    ).json()
    assert transfer["state"] == "cooling_off"
    return transfer


def new_controller(app, transfer, assess, language="hinglish"):
    settings = app.state.settings
    with store.connect(settings.db_path) as conn:
        check = checks.start_check(conn, transfer_id=transfer["id"], channel="voice")
    return CheckController(
        settings=settings, check_id=check["id"], transfer=transfer, language=language, assess=assess
    )


def db_row(app, sql, *args):
    conn = sqlite3.connect(app.state.settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


# --- the agent: tools, instruction, config -----------------------------------------------------


async def test_tools_are_exactly_the_four_and_none_moves_money(app):
    ctrl = new_controller(app, flagged_transfer(app), FakeAssess([low()]))
    names = tuple(t.__name__ for t in make_tools(ctrl))
    assert names == TOOL_NAMES
    assert not any(re.search(r"hold|release|transfer_money|pay|send|move", n) for n in names)


@pytest.mark.parametrize("language", sorted(scripts.LINES))
def test_instruction_has_the_scripts_and_the_rules(language):
    text = build_instruction(language, "1600-XXX-XXXX")
    line = scripts.lines(language)
    assert line["consent"] in text and "1600-XXX-XXXX" in text
    assert "{" not in text and "}" not in text  # ADK would treat leftovers as state templates
    for rule in ("date of birth", "PIN, OTP", "scam, fraud", "held, frozen or blocked"):
        assert rule in text


@pytest.mark.parametrize("language", sorted(scripts.LINES))
def test_spoken_lines_never_alarm_or_promise(language):
    for key in ("safe_close", "declined", "consent", "filler", "busy"):
        text = scripts.lines(language)[key].lower()
        assert not re.search(r"\bscam|\bfraud|criminal|suspicious", text)


def test_no_audio_is_ever_saved():
    config = live_run_config("ta")
    assert config.save_live_blob is False
    assert [m.value for m in config.response_modalities] == ["AUDIO"]
    assert config.speech_config.language_code == "ta-IN"


# --- the controller ----------------------------------------------------------------------------


async def test_nothing_is_analysed_before_consent(app):
    fake = FakeAssess([high()])
    ctrl = new_controller(app, flagged_transfer(app), fake)
    ctrl.add_turn("customer", "CBI officer ne phone kiya")
    await asyncio.sleep(0.05)
    assert fake.calls == []


async def test_declining_consent_escalates_and_keeps_money_paused(app):
    transfer = flagged_transfer(app)
    ctrl = new_controller(app, transfer, FakeAssess([low()]))
    assert ctrl.record_consent(False) == "declined_consent"
    check = db_row(app, "SELECT state, consent FROM checks WHERE id=?", ctrl.check_id)
    assert (check["state"], check["consent"]) == ("declined_consent", "no")
    state = db_row(app, "SELECT state FROM transfers WHERE id=?", transfer["id"])["state"]
    assert state == "cooling_off"


async def test_rolling_assessment_is_single_flight_and_uses_the_latest_transcript(app):
    fake = FakeAssess([low()], delay=0.05)
    ctrl = new_controller(app, flagged_transfer(app), fake)
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "one")
    await asyncio.sleep(0.01)  # the first assessment is now running
    ctrl.add_turn("customer", "two")
    ctrl.add_turn("customer", "three")
    await ctrl._wait_for_assessments()
    assert fake.max_running == 1
    assert len(fake.calls) == 2 and fake.calls[-1][-1] == "three"


async def test_verified_high_mid_call_escalates_and_tells_the_agent(app):
    transfer = flagged_transfer(app)
    ctrl = new_controller(app, transfer, FakeAssess([high()]))
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "CBI officer ne kaha paise bhejo")
    await ctrl._wait_for_assessments()
    assert ctrl.outcome == "escalated"
    events = [ctrl.events.get_nowait() for _ in range(ctrl.events.qsize())]
    control = [p for kind, p in events if kind == "control"]
    assert control and control[0]["text"].startswith(CONTROL_PREFIX)
    state = db_row(app, "SELECT state FROM transfers WHERE id=?", transfer["id"])["state"]
    assert state == "cooling_off"


async def test_verified_low_clears_and_the_customers_instruction_resumes(app):
    transfer = flagged_transfer(app, customer="C005", fd="FD005-1")  # 2,00,000: below the ack line
    before = TestClient(app).get("/api/customers/C005").json()["accounts"][0]["balance"]
    ctrl = new_controller(app, transfer, FakeAssess([low()]))
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "Car ke liye hai")
    assert await ctrl.decide() == "cleared"
    after = TestClient(app).get("/api/customers/C005").json()["accounts"][0]["balance"]
    assert after == before + 2_00_000
    case = db_row(app, "SELECT state FROM cases WHERE transfer_id=?", transfer["id"])
    assert case["state"] == "cleared"


async def test_large_clear_waits_for_a_staff_acknowledgement(app):
    transfer = flagged_transfer(app)  # 8,00,000: above the 5,00,000 line
    ctrl = new_controller(app, transfer, FakeAssess([low()]))
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "Beti ki shaadi")
    assert await ctrl.decide() == "clear_pending_ack"
    assert db_row(app, "SELECT state FROM transfers WHERE id=?", transfer["id"])["state"] == (
        "cooling_off"
    )
    teller = sign_in(TestClient(app), "teller")
    case_id = db_row(app, "SELECT id FROM cases WHERE transfer_id=?", transfer["id"])["id"]
    assert (
        teller.post(f"/api/staff/cases/{case_id}/ack-clear", json={"token": "x"}).status_code == 403
    )
    token = teller.post(f"/api/staff/cases/{case_id}/tokens", json={"action": "ack_clear"}).json()
    acked = teller.post(f"/api/staff/cases/{case_id}/ack-clear", json={"token": token["token"]})
    assert acked.status_code == 200 and acked.json()["state"] == "cleared"
    assert acked.json()["actions"][-1]["action"] == "clear_acknowledged"


@pytest.mark.parametrize("result", [escalated_result(), high()])
async def test_anything_but_verified_low_escalates(app, result):
    ctrl = new_controller(app, flagged_transfer(app), FakeAssess([result]))
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "kuch nahi")
    assert await ctrl.decide() == "escalated"


async def test_a_slow_assessment_escalates_at_the_deadline(app):
    ctrl = new_controller(app, flagged_transfer(app), FakeAssess([low()], delay=5))
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "beti ki shaadi")
    assert await ctrl.decide(timeout=0.05) == "escalated"
    assert db_row(app, "SELECT reason FROM checks WHERE id=?", ctrl.check_id)["reason"] == (
        "assessment_timeout"
    )


async def test_deciding_does_not_rerun_an_assessment_already_in_flight(app):
    fake = FakeAssess([low()], delay=0.05)
    ctrl = new_controller(app, flagged_transfer(app, customer="C005", fd="FD005-1"), fake)
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "car ke liye")
    assert await ctrl.decide() == "cleared"
    assert len(fake.calls) == 1


async def test_no_consent_and_hanging_up_both_escalate(app):
    ctrl = new_controller(app, flagged_transfer(app), FakeAssess([low()]))
    assert await ctrl.decide() == "escalated"
    other = new_controller(
        app, flagged_transfer(app, customer="C002", fd="FD002-1"), FakeAssess([low()])
    )
    assert await other.finish() == "escalated"


# --- pause screen "Yes" ------------------------------------------------------------------------


def test_pause_yes_opens_a_priority_case_with_valid_citations(app, staff_client):
    client = TestClient(app)
    normal = flagged_transfer(app, customer="C002", fd="FD002-1")
    transfer = flagged_transfer(app)
    client.post(f"/api/transfers/{transfer['id']}/pause-answer", json={"answer": "yes"})
    fraud = staff_client("fraudops")
    queue = fraud.get("/api/staff/cases").json()
    assert queue[0]["transfer_id"] == transfer["id"] and queue[0]["priority"] == 1
    assert queue[1]["transfer_id"] == normal["id"]
    case = fraud.get(f"/api/staff/cases/{queue[0]['id']}").json()
    check = case["checks"][-1]
    assert (check["channel"], check["state"]) == ("pause_answer", "escalated")
    for signal in check["assessment"]["signals"]:
        for advisory_id in signal["advisory_ids"]:
            assert signal["type"] in corpus()[advisory_id]["covers"]


# --- device-side routes: tap check and busy ----------------------------------------------------


def registered_phone(app, customer="C001"):
    staff = sign_in(TestClient(app), "manager")
    phone = TestClient(app, headers=ANDROID)
    phone.post("/api/devices/start", json={"customer_id": customer})
    sms = next(s for s in staff.get("/api/demo/sms").json() if s["customer_id"] == customer)
    code = re.search(r"\b(\d{6})\b", sms["body"]).group(1)
    assert (
        phone.post("/api/devices/verify", json={"customer_id": customer, "code": code}).status_code
        == 200
    )
    return phone


def ring(phone, customer="C001", fd="FD001-1"):
    transfer = phone.post(
        "/api/transfers",
        json={
            "customer_id": customer,
            "entry_point": "app",
            "kind": "fd_closure",
            "fd_id": fd,
        },
    ).json()
    return transfer, transfer["call_id"]


def test_tap_questions_come_in_the_customers_language(app):
    phone = registered_phone(app, "C002")
    _, call_id = ring(phone, "C002", "FD002-1")
    body = phone.get(f"/api/calls/{call_id}/tap-check").json()
    assert body["language"] == "ta"
    assert body["questions"][0]["question"] == scripts.TAP["ta"]["questions"][0][0]
    assert len(body["questions"]) == 3


@pytest.mark.parametrize("language", sorted(scripts.TAP))
def test_tap_answers_are_full_sentences_without_numbers(language):
    t = scripts.tap(language)
    for _, yes, no in t["questions"]:
        for sentence in (yes, no):
            assert len(sentence) > 10 and not re.search(r"\d", sentence)


@pytest.mark.parametrize(
    ("answers", "result", "outcome"),
    [([1, 1, 1], low(), "clear_pending_ack"), ([0, 0, 0], high(), "escalated")],
)
def test_tap_check_uses_the_same_assessment_and_decision(
    app, monkeypatch, answers, result, outcome
):
    seen = {}

    async def fake_assess(request, settings):
        seen["transcript"] = [(t.speaker, t.text) for t in request.transcript]
        return result

    monkeypatch.setattr(risk_client, "assess", fake_assess)
    phone = registered_phone(app)
    _, call_id = ring(phone)
    response = phone.post(
        f"/api/calls/{call_id}/tap-check", json={"consent": True, "answers": answers}
    ).json()
    assert response["outcome"] == outcome
    q = scripts.TAP["hinglish"]["questions"]
    expected_customer = [q[i][1 + a] for i, a in enumerate(answers)]
    assert [text for speaker, text in seen["transcript"] if speaker == "customer"] == (
        expected_customer
    )


def test_tap_check_declined_consent(app, monkeypatch):
    monkeypatch.setattr(risk_client, "assess", None)  # must not be called
    phone = registered_phone(app)
    _, call_id = ring(phone)
    response = phone.post(f"/api/calls/{call_id}/tap-check", json={"consent": False}).json()
    assert response["outcome"] == "declined_consent"


def test_another_customers_phone_cannot_use_the_call(app):
    owner = registered_phone(app, "C001")
    other = registered_phone(app, "C002")
    _, call_id = ring(owner)
    assert other.get(f"/api/calls/{call_id}/tap-check").status_code == 404
    assert other.post(f"/api/calls/{call_id}/busy", json={"reason": "busy"}).status_code == 404


def test_busy_microphone_marks_the_call_for_a_retry(app):
    phone = registered_phone(app)
    _, call_id = ring(phone)
    response = phone.post(f"/api/calls/{call_id}/busy", json={"reason": "busy"}).json()
    assert response["state"] == "busy" and response["message"] == scripts.LINES["hinglish"]["busy"]
    assert db_row(app, "SELECT state FROM calls WHERE id=?", call_id)["state"] == "busy"


# --- the WebSocket gateway, with a fake live session -------------------------------------------


class FakeLiveSession:
    """Plays a script: Kavach lines, customer lines, and the agent's own tool calls."""

    def __init__(self, agent, run_config, script):
        self.tools = {t.__name__: t for t in agent.tools}
        self.script = script
        self.audio_in = 0
        self.texts = []
        self.closed = False

    def send_audio(self, pcm):
        self.audio_in += len(pcm)

    def send_text(self, text):
        self.texts.append(text)

    async def events(self):
        for step in self.script:
            kind = step[0]
            if kind == "kavach":
                yield {"type": "audio", "data": b"\x01\x02" * 100}
                yield {"type": "transcript", "speaker": "kavach", "text": step[1], "final": True}
                yield {"type": "turn_complete"}
            elif kind == "customer":
                yield {"type": "transcript", "speaker": "customer", "text": step[1], "final": True}
            elif kind == "tool":
                await self.tools[step[1]](**step[2])
            elif kind == "wait":
                await asyncio.sleep(step[1])
            elif kind == "usage":
                yield step[1]
        while not self.closed:
            await asyncio.sleep(0.01)

    def close(self):
        self.closed = True


def install_fake_session(app, script):
    sessions = []

    def factory(agent, run_config):
        session = FakeLiveSession(agent, run_config, script)
        sessions.append(session)
        return session

    app.state.live_session_factory = factory
    return sessions


def test_websocket_refuses_a_phone_without_a_registration(app):
    phone = registered_phone(app)
    _, call_id = ring(phone)
    stranger = TestClient(app)
    with (
        pytest.raises(WebSocketDisconnect) as info,
        stranger.websocket_connect(f"/api/voice/{call_id}"),
    ):
        pass
    assert info.value.code == 4401


def test_websocket_refuses_another_customers_phone(app):
    owner = registered_phone(app, "C001")
    other = registered_phone(app, "C002")
    _, call_id = ring(owner)
    cookie = other.cookies["kavach_device"]
    with (
        pytest.raises(WebSocketDisconnect) as info,
        TestClient(app).websocket_connect(
            f"/api/voice/{call_id}", headers={"cookie": f"kavach_device={cookie}"}
        ),
    ):
        pass
    assert info.value.code == 4404


def test_voice_call_end_to_end_with_a_fake_model(app, monkeypatch):
    async def fake_assess(request, settings):
        return high()

    monkeypatch.setattr(risk_client, "assess", fake_assess)
    sessions = install_fake_session(
        app,
        [
            ("kavach", "Namaste, kya main kuch sawaal poochhun?"),
            ("customer", "Haan, poochiye"),
            ("tool", "record_consent", {"customer_agreed": True}),
            ("kavach", "Yeh paise kis liye hain?"),
            ("customer", "CBI officer ne bola paise bhejo"),
            ("wait", 0.2),
            ("kavach", "Dhanyavaad. Ek baat hum har customer ko batate hain..."),
        ],
    )
    phone = registered_phone(app)
    transfer, call_id = ring(phone)
    cookie = phone.cookies["kavach_device"]
    received = []
    with TestClient(app).websocket_connect(
        f"/api/voice/{call_id}", headers={"cookie": f"kavach_device={cookie}"}
    ) as ws:
        ws.send_bytes(b"\x00" * 3200)
        ws.send_text(json.dumps({"type": "latency", "ms": 640}))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            message = ws.receive()
            if message.get("bytes"):
                received.append(("audio", len(message["bytes"])))
                continue
            data = json.loads(message["text"])
            received.append((data["type"], data))
            if data["type"] == "ended":
                break
    kinds = [k for k, _ in received]
    assert "audio" in kinds and "assessment" in kinds
    assert ("outcome", {"type": "outcome", "outcome": "escalated"}) in received
    assert received[-1][1]["outcome"] == "escalated"
    assert any(t.startswith(CONTROL_PREFIX) for t in sessions[0].texts)
    assert sessions[0].audio_in == 3200 and sessions[0].closed
    check = db_row(
        app,
        "SELECT state, consent, assessment, latency_ms FROM checks WHERE transfer_id=?",
        transfer["id"],
    )
    assert (check["state"], check["consent"]) == ("escalated", "yes")
    assert json.loads(check["latency_ms"]) == [640]
    assert db_row(app, "SELECT state FROM transfers WHERE id=?", transfer["id"])["state"] == (
        "cooling_off"
    )
    assert db_row(app, "SELECT state FROM calls WHERE id=?", call_id)["state"] == "ended"


def test_live_token_usage_is_counted_by_modality():
    from types import SimpleNamespace as NS

    usage = NS(
        prompt_tokens_details=[NS(modality=NS(value="AUDIO"), token_count=250)],
        candidates_tokens_details=[
            NS(modality=NS(value="AUDIO"), token_count=90),
            NS(modality=NS(value="TEXT"), token_count=10),
        ],
        total_token_count=350,
    )
    assert gateway.usage_event(usage) == {
        "type": "usage",
        "prompt": {"audio": 250},
        "response": {"audio": 90, "text": 10},
        "total": 350,
    }


def test_usage_is_forwarded_to_the_phone(app):
    usage = {"type": "usage", "prompt": {"audio": 25}, "response": {}, "total": 25}
    install_fake_session(app, [("usage", usage), ("kavach", "Namaste")])
    phone = registered_phone(app)
    _, call_id = ring(phone)
    cookie = phone.cookies["kavach_device"]
    with TestClient(app).websocket_connect(
        f"/api/voice/{call_id}", headers={"cookie": f"kavach_device={cookie}"}
    ) as ws:
        seen = []
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and "turn_complete" not in seen:
            message = ws.receive()
            if message.get("text"):
                data = json.loads(message["text"])
                seen.append(data["type"])
                if data["type"] == "usage":
                    assert data == usage
        ws.send_text(json.dumps({"type": "hangup"}))
    assert "usage" in seen


def test_no_table_can_hold_audio(app):
    conn = sqlite3.connect(app.state.settings.db_path)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            for column in conn.execute(f"PRAGMA table_info('{table}')"):
                assert column[2].upper() != "BLOB", (table, column[1])
                assert "audio" not in column[1].lower(), (table, column[1])
    finally:
        conn.close()


# --- hedged Risk Specialist calls --------------------------------------------------------------


async def test_a_slow_risk_reply_is_hedged_with_a_second_request(monkeypatch):
    calls = []

    async def once(request, settings, httpx_client=None):
        calls.append(time.monotonic())
        if len(calls) == 1:
            await asyncio.sleep(5)
            return escalated_result()
        return low()

    monkeypatch.setattr(risk_client, "_assess_once", once)
    monkeypatch.setattr(risk_client, "HEDGE_AFTER_SECONDS", 0.05)
    started = time.monotonic()
    result = await risk_client.assess(None, None)
    assert result.level == "low" and len(calls) == 2
    assert time.monotonic() - started < 1


def test_transcript_chunks_keep_the_space_between_words():
    from kavach.voice.gateway import join_chunks

    assert join_chunks("Namaste, main", "Kavach hoon") == "Namaste, main Kavach hoon"
    assert join_chunks("Namaste, main ", "Kavach") == "Namaste, main Kavach"  # already spaced
    assert join_chunks("sahmat hain", "?") == "sahmat hain?"  # no space before punctuation
    assert join_chunks("पैसे भेजें", "।") == "पैसे भेजें।"
    assert join_chunks("", "Haan") == "Haan"
