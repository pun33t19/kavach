"""Fixes from the noisy voice eval (ticket #10): echo filter, risk ratchet, decision nudge,
barge-in tuned for noise. Each one answers a failure seen in the 150-call run."""

from google.genai import types
from test_voice import FakeAssess, db_row, flagged_transfer, high, low, new_controller

from kavach.voice.agent import build_instruction, live_run_config
from kavach.voice.check import NUDGE_PREFIX

QUESTION = "क्या आप मुझे बता सकते हैं कि यह ट्रांसफ़र किस काम के लिए किया जा रहा है?"


def medium():
    return high().model_copy(update={"level": "medium", "score": 0.5})


def controls(ctrl):
    events = [ctrl.events.get_nowait() for _ in range(ctrl.events.qsize())]
    return [p["text"] for kind, p in events if kind == "control"]


def test_a_customer_turn_that_echoes_kavach_is_dropped(app):
    ctrl = new_controller(app, flagged_transfer(app), FakeAssess([low()]), language="hi")
    ctrl.add_turn("kavach", QUESTION)
    ctrl.add_turn("customer", QUESTION.replace("?", "।"))  # the recognizer "heard" Kavach
    ctrl.add_turn("customer", "मेरा बेटा खुद कॉलेज की रसीद लेकर आया है।")
    assert [t.speaker for t in ctrl.turns] == ["kavach", "customer"]
    assert ctrl.turns[-1].text.startswith("मेरा बेटा")


def test_short_real_answers_are_kept(app):
    ctrl = new_controller(app, flagged_transfer(app), FakeAssess([low()]))
    ctrl.add_turn("kavach", "Kya main kuch sawaal poochhun?")
    ctrl.add_turn("customer", "Haan, poochhiye")
    assert len(ctrl.turns) == 2


async def test_once_a_call_has_shown_concern_it_cannot_clear(app):
    """The missed scam in the eval: medium, medium, then low. Now a person decides."""
    transfer = flagged_transfer(app, customer="C005", fd="FD005-1")
    assess = FakeAssess([medium(), low()])
    ctrl = new_controller(app, transfer, assess)
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "Mera rozana ka investment plan hai")
    await ctrl._wait_for_assessments()
    ctrl.add_turn("customer", "Bas, itna hi")
    assert await ctrl.decide() == "escalated"
    reason = db_row(app, "SELECT reason FROM checks WHERE id=?", ctrl.check_id)["reason"]
    assert reason == "earlier_concern"


async def test_a_call_with_only_low_assessments_still_clears(app):
    transfer = flagged_transfer(app, customer="C005", fd="FD005-1")
    ctrl = new_controller(app, transfer, FakeAssess([low(), low()]))
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "Car ke liye hai")
    assert await ctrl.decide() == "cleared"


def test_a_stalled_call_is_nudged_to_record_consent_once(app):
    ctrl = new_controller(app, flagged_transfer(app), FakeAssess([low()]))
    ctrl.add_turn("kavach", "Kya main kuch sawaal poochhun?")
    ctrl.add_turn("customer", "Haan ji")
    for _ in range(4):
        ctrl.add_turn("kavach", "Ji, boliye")
    nudges = [t for t in controls(ctrl) if t.startswith(NUDGE_PREFIX)]
    assert len(nudges) == 1 and "record_consent" in nudges[0]


def test_a_stalled_call_is_nudged_to_decide_once(app):
    ctrl = new_controller(app, flagged_transfer(app), FakeAssess([low()] * 10))
    ctrl.record_consent(True)
    for i in range(7):
        ctrl.add_turn("kavach", f"Sawaal {i}")
    nudges = [t for t in controls(ctrl) if t.startswith(NUDGE_PREFIX)]
    assert len(nudges) == 1 and "clear_check" in nudges[0]


def test_the_agent_knows_what_a_nudge_is():
    text = build_instruction("hinglish", "1600-XXX-XXXX")
    assert NUDGE_PREFIX in text and "not the" in text


def test_the_customer_can_interrupt_but_only_clear_speech_counts():
    ric = live_run_config("hi").realtime_input_config
    assert ric.activity_handling == types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS
    vad = ric.automatic_activity_detection
    assert vad.start_of_speech_sensitivity == types.StartSensitivity.START_SENSITIVITY_LOW
    assert vad.prefix_padding_ms >= 300 and not vad.disabled


async def test_an_assessment_that_lands_after_the_agent_escalated_is_kept_as_evidence(app):
    """The recorded demo call: the agent escalated while the high assessment was running, so
    the call screen and the case kept the earlier low one."""
    transfer = flagged_transfer(app)
    ctrl = new_controller(app, transfer, FakeAssess([high()], delay=0.05))
    ctrl.record_consent(True)
    ctrl.add_turn("customer", "CBI officer ne bola paise bhejo")
    assert await ctrl.escalate("agent: customer distressed") == "escalated"
    await ctrl._wait_for_assessments()
    events = [ctrl.events.get_nowait() for _ in range(ctrl.events.qsize())]
    assert [p["level"] for kind, p in events if kind == "assessment"] == ["high"]
    assert not [p for kind, p in events if kind == "control"]  # nothing acted on it
    saved = db_row(app, "SELECT assessment FROM checks WHERE id=?", ctrl.check_id)["assessment"]
    assert '"high"' in saved
    assert ctrl.outcome == "escalated"
