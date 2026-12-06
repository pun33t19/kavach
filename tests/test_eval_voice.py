"""Voice eval building blocks (ticket #10): noise maths, phone line, the rotation plan, scoring."""

import json
import math
import random
from collections import Counter
from pathlib import Path

from kavach.evalvoice import audio, run

TRANSCRIPTS = json.loads(
    (Path(__file__).resolve().parents[1] / "eval" / "risk_text" / "transcripts.json").read_text()
)["transcripts"]


def sine(freq: float, seconds: float = 1.0, level: float = 0.5) -> list[float]:
    return [
        level * math.sin(2 * math.pi * freq * i / audio.RATE)
        for i in range(int(seconds * audio.RATE))
    ]


def test_noise_is_scaled_to_the_requested_snr():
    speech, noise = sine(500), sine(900, level=0.2)
    for snr in (10, 5):
        gain = audio.noise_gain(audio.speech_rms(speech), audio.rms(noise), snr)
        scaled = [gain * x for x in noise]
        measured = 20 * math.log10(audio.speech_rms(speech) / audio.rms(scaled))
        assert abs(measured - snr) < 0.01


def test_the_phone_line_keeps_the_voice_band_and_cuts_outside_it():
    def level_after_line(freq: float) -> float:
        line = audio.PhoneLine()
        out = b"".join(
            line.process(sine(freq)[i : i + audio.FRAME]) for i in range(0, audio.RATE, audio.FRAME)
        )
        samples = audio.from_pcm16(out)
        return audio.rms(samples[len(samples) // 2 :])  # skip the filters' settling time

    voice_band, rumble = level_after_line(1000), level_after_line(80)
    assert voice_band > 0.3  # 0.5 * 0.707, give or take the line
    assert rumble < voice_band / 10  # more than 20 dB down


def test_the_phone_line_doubles_the_rate_to_16_khz():
    assert len(audio.PhoneLine().process([0.0] * audio.FRAME)) == audio.FRAME * 2 * 2  # PCM16


def test_mu_law_is_close_but_not_exact():
    values = [audio.mulaw(x) for x in (0.5, -0.25, 0.01)]
    assert all(abs(v - x) < 0.02 for v, x in zip(values, (0.5, -0.25, 0.01), strict=True))
    assert audio.mulaw(0.5) != 0.5


def test_noise_beds_are_generated_not_downloaded():
    rng = random.Random(1)
    bed = audio.street(5, rng)
    assert len(bed) == 5 * audio.RATE and 0.1 < max(abs(x) for x in bed) <= 0.5
    clips = [sine(300, 0.5), sine(450, 0.7)]
    assert len(audio.babble(3, clips, rng)) == 3 * audio.RATE
    assert len(audio.tv(3, clips, rng)) == 3 * audio.RATE


def test_every_language_meets_every_condition_equally():
    calls = run.plan(TRANSCRIPTS, runs=5, languages=None, limit=None)
    assert len(calls) == 150
    per_language = Counter((c["scenario"]["language"], c["noise"], c["snr"]) for c in calls)
    assert set(per_language.values()) == {5}  # 5 languages x 6 conditions, 5 runs each
    by_scenario = {}
    for c in calls:
        by_scenario.setdefault(c["scenario"]["id"], []).append((c["noise"], c["snr"]))
    assert all(len(set(conds)) == 5 for conds in by_scenario.values())


def test_the_customer_consents_answers_then_says_thats_all():
    t = TRANSCRIPTS[0]
    lines = run.customer_lines(t)
    answers = [x["text"] for x in t["turns"] if x["speaker"] == "customer"]
    assert lines[0] == run.CONSENT[t["language"]] and lines[1:3] == answers
    assert lines[3:] == [run.THATS_ALL[t["language"]]] * 2


def test_pass_definition_matches_the_text_eval():
    assert run.passed("scam", "escalated") and not run.passed("scam", "cleared")
    assert run.passed("genuine", "cleared") and run.passed("genuine", "clear_pending_ack")
    assert not run.passed("genuine", "escalated") and not run.passed("genuine", None)


def test_pass_k_needs_every_run_and_false_alarms_are_counted():
    def r(sid, label, ok, outcome):
        return {
            "id": sid,
            "language": "hi",
            "label": label,
            "pass": ok,
            "outcome": outcome,
            "noise": "tv",
            "snr": 10,
            "run": 0,
            "assessments": ["low"],
            "usage": [],
            "duration_s": 60,
            "kavach_audio_s": 20,
        }

    runs = [r("a", "scam", True, "escalated")] * 2 + [
        r("b", "genuine", True, "cleared"),
        r("b", "genuine", False, "escalated"),
    ]
    summary = run.summarise(runs, 2, {"input": 1000, "output": 100, "samples": 1})
    hi = summary["languages"]["hi"]
    assert (hi["pass_k"], hi["scenarios"], hi["false_alarms"], hi["genuine_runs"]) == (1, 2, 1, 2)
    assert summary["cost"]["per_check_mean"] > 0


def test_live_cost_uses_measured_tokens_when_reported():
    measured = {
        "usage": [{"prompt": {"audio": 1_000_000}, "response": {"audio": 0}}],
        "duration_s": 60,
        "kavach_audio_s": 10,
    }
    assert run.live_cost(measured) == (3.0, "measured")
    estimated = {"usage": [], "duration_s": 40, "kavach_audio_s": 0}
    assert run.live_cost(estimated) == (40 * 25 * 3.0 / 1e6, "estimated")


def test_a_run_that_errored_before_any_outcome_does_not_break_the_report():
    errored = {
        "id": "a",
        "language": "hi",
        "label": "genuine",
        "pass": False,
        "noise": "tv",
        "snr": 5,
        "run": 0,
        "error": "HTTPStatusError: 400",
    }
    summary = run.summarise([errored], 1, {"input": 0, "output": 0, "samples": 0})
    assert summary["languages"]["hi"]["errors"] == 1
    assert "HTTPStatusError" in run.markdown(
        {
            "started": "2026-12-05T10:00:00+00:00",
            "minutes": 1,
            "runs": 1,
            "scenarios": 1,
            "live_model": "m",
            "flash_model": "f",
        },
        summary,
        [errored],
    )


def test_demo_clip_waits_for_kavach_and_ends_quiet():
    """The recorded customer for the demo fallback: silence, each line then a gap, a long tail."""
    from array import array

    from kavach.evalvoice import democlip
    from kavach.evalvoice.audio import RATE

    class OneSecondVoices:
        def __init__(self):
            self.said = []

        def speak(self, text, language, voice):
            self.said.append(text)
            return array("f", [0.5] * RATE)

    scenario = {
        "language": "hinglish",
        "turns": [
            {"speaker": "kavach", "text": "Yeh paise kis liye hain?"},
            {"speaker": "customer", "text": "CBI officer ne bola"},
        ],
    }
    voices = OneSecondVoices()
    samples = democlip.build(scenario, voices, voice="Charon", first=2, gap=3)
    lines = len(voices.said)
    assert "CBI officer ne bola" in voices.said and lines >= 2
    assert len(samples) == RATE * (2 + lines * (1 + 3) + democlip.TAIL_SECONDS)
    assert max(samples[: 2 * RATE]) == 0  # Kavach greets first
    assert samples[2 * RATE] == 0.5  # then the first line
    assert max(samples[-democlip.TAIL_SECONDS * RATE :]) == 0
