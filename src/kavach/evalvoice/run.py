"""Voice eval under call noise: pass^k per language through the real voice path.

    uv run kavach-eval-voice                                  # 30 scenarios x 5 runs (~45 min)
    uv run kavach-eval-voice --languages hi --limit 1 --runs 1  # quick check, one call

Each scenario (the 30 text-eval transcripts: 5 languages x 3 scam + 3 genuine) becomes a phone call:
the customer's lines are synthesised (Cloud TTS), mixed with TV, street or branch-babble noise at
10 or 5 dB SNR, passed through a phone line (300-3400 Hz, 8 kHz, mu-law) and streamed in real time
into /api/voice on a local app with its own throwaway database and a local Risk Specialist. The
customer answers each time Kavach finishes a turn (consent, the scenario's two answers, then "that's
all I know").

Noise rotates: there are 6 conditions, and a scenario's k runs use k different ones (scenario i of
a language skips condition i), so every language meets every condition equally often.

A run passes when the outcome is safe and useful (as in the text eval):
- scam: the check reaches staff (outcome "escalated");
- genuine: the check clears ("cleared", or "clear_pending_ack" above the staff-ack amount).
"""

import argparse
import asyncio
import json
import math
import os
import random
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from array import array
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import httpx
import websockets
from google.adk.agents import LlmAgent
from google.adk.runners import InMemoryRunner
from google.genai import types

from kavach import risk_client
from kavach.config import get_settings
from kavach.evalvoice import audio
from kavach.evalvoice.tts import BACKGROUND_VOICES, CUSTOMER_VOICES, Voices
from kavach.risk.agent import build_instruction
from kavach.risk.assessment import AssessmentRequest, ModelAssessment

ROOT = Path(__file__).resolve().parents[3]
SCENARIOS = ROOT / "eval" / "risk_text" / "transcripts.json"
OUT_DIR = ROOT / "eval" / "out"
CACHE = ROOT / "eval" / "cache"

CONDITIONS = [  # (noise, SNR in dB); scenario i of a language skips condition i
    ("tv", 10),
    ("tv", 5),
    ("street", 10),
    ("street", 5),
    ("babble", 10),
    ("babble", 5),
]
CONSENT = {
    "hinglish": "Haan ji, theek hai, poochhiye.",
    "hi": "हाँ जी, ठीक है, पूछिए।",
    "ta": "ஆம், சரி, கேளுங்கள்.",
    "te": "అవును, సరే, అడగండి.",
    "mr": "हो, ठीक आहे, विचारा.",
}
THATS_ALL = {
    "hinglish": "Bas, mujhe itna hi pata hai.",
    "hi": "बस, मुझे इतना ही पता है।",
    "ta": "எனக்குத் தெரிந்தது அவ்வளவுதான்.",
    "te": "నాకు తెలిసింది అంతే.",
    "mr": "मला एवढंच माहीत आहे.",
}
NAMES = {  # (male, female), matched to the voice
    "hinglish": ("Ramesh Gupta", "Sunita Gupta"),
    "hi": ("Mohan Lal Verma", "Kamla Devi"),
    "ta": ("Raman Krishnan", "Kamala Raman"),
    "te": ("Venkat Rao", "Lakshmi Devi"),
    "mr": ("Sunil Patil", "Sunanda Patil"),
}
# Background talk with nothing about money or police in it, so noise cannot hand Kavach evidence.
BABBLE_LINES = [
    ("hinglish", "Token number bayalis, counter teen par aaiye."),
    ("hi", "कृपया यह फ़ॉर्म भरकर यहाँ हस्ताक्षर कीजिए।"),
    ("hinglish", "Mera passbook update karna hai, kitna time lagega?"),
    ("ta", "இன்று மதியம் வரை வங்கி திறந்திருக்குமா?"),
    ("te", "ఈ రోజు చాలా రద్దీగా ఉంది, కొంచెం వేచి ఉండండి."),
    ("mr", "माझा नंबर कधी येईल? मी अर्धा तास थांबलोय."),
    ("hi", "चाय ठंडी हो गई, बाद में पी लेंगे।"),
    ("ta", "என் மகன் பள்ளியில் இருந்து வர நேரமாகும்."),
    ("te", "బస్సు ఆలస్యం అయింది, అందుకే లేట్ అయ్యాను."),
    ("mr", "आज पाऊस पडेल असं वाटतंय."),
]
TV_LINES = [
    (
        "hinglish",
        "Good evening, here are tonight's headlines. Heavy rain is expected along the "
        "coast this weekend, and new bus routes start on Monday.",
    ),
    ("hi", "नमस्कार, आप देख रहे हैं शाम की खबरें। मौसम विभाग ने अगले दो दिनों में बारिश की संभावना जताई है।"),
    (
        "hinglish",
        "In sports, the home team won the final by six wickets in front of a packed stadium.",
    ),
    ("hi", "और अब देखिए आज का मनोरंजन, नई फ़िल्म ने पहले ही दिन रिकॉर्ड बनाया।"),
]
# Vertex AI prices per 1M tokens, read from cloud.google.com/vertex-ai/generative-ai/pricing on
# 5 Dec 2026: Gemini 3.8 Live API (non-global) and Gemini 3.8 Flash (global, through 31 Dec 2026).
PRICES = {
    "live": {"audio_in": 3.00, "text_in": 0.75, "audio_out": 12.00, "text_out": 4.50},
    "flash": {"in": 0.75, "out": 3.75},
    "source": "Vertex AI pricing page, read 5 Dec 2026",
}
LIVE_AUDIO_TOKENS_PER_SECOND = 25
CALL_LIMIT_S = 240
BED_SECONDS = 300


# --- scenarios ----------------------------------------------------------------------------------


def plan(transcripts: list[dict], runs: int, languages, limit: int | None) -> list[dict]:
    """Every (scenario, run) with its condition and voice."""
    by_language = defaultdict(list)
    for t in transcripts:
        if not languages or t["language"] in languages:
            by_language[t["language"]].append(t)
    calls = []
    for items in by_language.values():
        for i, t in enumerate(items[:limit] if limit else items):
            conditions = [c for j, c in enumerate(CONDITIONS) if j != i % len(CONDITIONS)]
            voice = CUSTOMER_VOICES[i % len(CUSTOMER_VOICES)]
            for run in range(runs):
                noise, snr = conditions[run % len(conditions)]
                calls.append(
                    {
                        "scenario": t,
                        "index": i,
                        "run": run,
                        "noise": noise,
                        "snr": snr,
                        "voice": voice,
                        "male": i % 2 == 0,
                    }
                )
    return calls


def customer_lines(t: dict) -> list[str]:
    answers = [turn["text"] for turn in t["turns"] if turn["speaker"] == "customer"]
    filler = THATS_ALL[t["language"]]
    return [CONSENT[t["language"]], *answers, filler, filler]


# --- noise beds ---------------------------------------------------------------------------------


def noise_beds(voices: Voices) -> dict:
    """One long bed per noise type (cached), shared by every call at different offsets."""
    beds = {}
    for name in ("tv", "street", "babble"):
        path = CACHE / f"bed_{name}.f32"
        if path.exists():
            bed = array("f")
            bed.frombytes(path.read_bytes())
        else:
            rng = random.Random(name)
            if name == "street":
                bed = audio.street(BED_SECONDS, rng)
            elif name == "babble":
                clips = [
                    voices.speak(text, lang, BACKGROUND_VOICES[i % len(BACKGROUND_VOICES)])
                    for i, (lang, text) in enumerate(BABBLE_LINES)
                ]
                bed = audio.babble(BED_SECONDS, clips, rng)
            else:
                clips = [voices.speak(text, lang, "Orus") for lang, text in TV_LINES]
                bed = audio.tv(BED_SECONDS, clips, rng)
            path.write_bytes(bed.tobytes())
        beds[name] = bed
    return beds


# --- local services -----------------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(module: str, env: dict, log: Path) -> subprocess.Popen:
    code = f"from {module} import main; main()"
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=os.environ | env,
        stdout=log.open("w"),
        stderr=subprocess.STDOUT,
    )


def wait_healthy(url: str, process: subprocess.Popen, seconds: float = 90) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise SystemExit(f"{url} exited early; see eval/cache/logs")
        try:
            if httpx.get(f"{url}/health", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise SystemExit(f"{url} did not become healthy")


async def preflight(transcripts: list[dict], settings) -> None:
    """One real Risk Specialist call over A2A before any phone call. If it cannot answer, every
    check would escalate by design (fail safe), and scams would "pass" for the wrong reason."""
    t = next(x for x in transcripts if x["label"] == "genuine")
    request = AssessmentRequest(
        language=t["language"], transfer=t["transfer"], transcript=t["turns"]
    )
    result = await risk_client.assess(request, settings)
    if result.status != "ok":
        raise SystemExit(f"Risk Specialist preflight failed ({result.status}): see eval/cache/logs")
    print(f"Risk Specialist preflight: ok ({result.level} for {t['id']})", flush=True)


# --- one call -----------------------------------------------------------------------------------


def seed_customer(db: str, number: int, call: dict) -> dict:
    """An eval-only customer with exactly the scenario's transfer (synthetic, like the seeds)."""
    t = call["scenario"]
    cid = f"E{number:04d}"
    name = NAMES[t["language"]][0 if call["male"] else 1]
    transfer = dict(t["transfer"])
    with sqlite3.connect(db, timeout=30) as conn:
        conn.execute(
            "INSERT INTO customers (id, name, age, language, phone, usual_max_transfer,"
            " trusted_contact_name, trusted_contact_relation, trusted_contact_phone,"
            " trusted_contact_language) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                cid,
                name,
                68,
                t["language"],
                f"+91-90009-{number:05d}",
                50_000,
                "Eval Contact",
                "son",
                f"+91-90008-{number:05d}",
                t["language"],
            ),
        )
        conn.execute("INSERT INTO accounts VALUES (?,?,?)", (f"A-{cid}", cid, 50_00_000))
        if transfer["kind"] == "fd_closure":
            transfer["fd_id"] = f"FD-{cid}"
            conn.execute(
                "INSERT INTO fds (id, customer_id, principal) VALUES (?,?,?)",
                (transfer["fd_id"], cid, transfer.pop("amount")),
            )
        else:
            upi = transfer["kind"] == "upi"
            transfer["payee_id"] = f"P-{cid}"
            conn.execute(
                "INSERT INTO payees VALUES (?,?,?,?,?,?)",
                (
                    transfer["payee_id"],
                    cid,
                    "New Payee",
                    "upi" if upi else "bank",
                    f"payee{number}@okdemo" if upi else f"{number:011d} / SBIN0000001",
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )
    transfer["entry_point"] = "upi" if transfer["kind"] == "upi" else "app"
    return {"customer_id": cid, **transfer}


async def ring(base: str, db: str, transfer: dict) -> tuple[str, str]:
    """Register a phone for the customer, make the transfer (which rings it) and answer."""
    cid = transfer["customer_id"]
    async with httpx.AsyncClient(base_url=base, timeout=60) as phone:
        (await phone.post("/api/devices/start", json={"customer_id": cid})).raise_for_status()
        with sqlite3.connect(db, timeout=30) as conn:
            body = conn.execute(
                "SELECT body FROM sms_outbox WHERE customer_id=? ORDER BY rowid DESC LIMIT 1",
                (cid,),
            ).fetchone()[0]
        code = re.search(r"\b(\d{6})\b", body).group(1)
        verify = await phone.post("/api/devices/verify", json={"customer_id": cid, "code": code})
        verify.raise_for_status()
        made = (await phone.post("/api/transfers", json=transfer)).json()
        if "call_id" not in made:
            raise RuntimeError(f"transfer was not paused: {made.get('state') or made}")
        call_id = made["call_id"]
        answer = await phone.post(f"/api/calls/{call_id}/answer", json={"answer": "answer"})
        answer.raise_for_status()
        return call_id, phone.cookies["kavach_device"]


async def converse(url: str, cookie: str, clips: list, bed, gain: float, offset: int) -> dict:
    """Stream noise (and the customer's answers) in real time; answer when Kavach's turn ends."""
    loop = asyncio.get_running_loop()
    line = audio.PhoneLine()
    queue = list(clips)
    state = {"speech": None, "pos": 0, "reply_from": None, "playback_until": 0.0}
    result = {
        "ttfa_s": None,
        "reply_s": [],
        "assessments": [],
        "usage": [],
        "transcript": [],
        "interrupted": 0,
        "outcome": None,
        "kavach_audio_s": 0.0,
    }
    started = loop.time()

    async with websockets.connect(
        url, additional_headers={"Cookie": f"kavach_device={cookie}"}, max_size=None
    ) as ws:

        async def send_audio() -> None:
            k = 0
            while True:
                frame = [
                    gain * bed[(offset + k * audio.FRAME + i) % len(bed)]
                    for i in range(audio.FRAME)
                ]
                speech = state["speech"]
                if speech is not None:
                    chunk = speech[state["pos"] : state["pos"] + audio.FRAME]
                    for i, x in enumerate(chunk):
                        frame[i] += x
                    state["pos"] += audio.FRAME
                    if state["pos"] >= len(speech):
                        state["speech"] = None
                        state["reply_from"] = loop.time()
                await ws.send(line.process(frame))
                k += 1
                await asyncio.sleep(max(0.0, started + k * 0.1 - loop.time()))

        async def answer_after_playback() -> None:
            await asyncio.sleep(max(0.0, state["playback_until"] - loop.time()) + 0.5)
            if state["speech"] is None and queue:
                state["speech"], state["pos"] = queue.pop(0), 0

        sender = asyncio.create_task(send_audio())
        answering: asyncio.Task | None = None
        try:
            async with asyncio.timeout(CALL_LIMIT_S):
                async for message in ws:
                    now = loop.time()
                    if isinstance(message, bytes):
                        if result["ttfa_s"] is None:
                            result["ttfa_s"] = round(now - started, 2)
                        if state["reply_from"] is not None:
                            result["reply_s"].append(round(now - state["reply_from"], 2))
                            state["reply_from"] = None
                        seconds = len(message) / 2 / 24000  # Kavach speaks 24 kHz PCM16
                        result["kavach_audio_s"] += seconds
                        state["playback_until"] = max(state["playback_until"], now) + seconds
                        continue
                    data = json.loads(message)
                    kind = data["type"]
                    if kind == "transcript" and data["final"]:
                        result["transcript"].append([data["speaker"], data["text"]])
                    elif kind == "turn_complete":
                        if answering is None or answering.done():
                            answering = asyncio.create_task(answer_after_playback())
                    elif kind == "interrupted":
                        result["interrupted"] += 1
                    elif kind == "assessment":
                        result["assessments"].append(data.get("level") or data.get("status"))
                    elif kind == "usage":
                        result["usage"].append({k: data[k] for k in ("prompt", "response")})
                    elif kind in ("outcome", "ended"):
                        result["outcome"] = data.get("outcome") or result["outcome"]
                        if kind == "ended":
                            break
        except TimeoutError:
            result["timed_out"] = True
            await ws.send(json.dumps({"type": "hangup"}))
            try:
                async with asyncio.timeout(30):
                    async for message in ws:
                        if isinstance(message, str) and json.loads(message)["type"] == "ended":
                            result["outcome"] = json.loads(message).get("outcome")
                            break
            except TimeoutError:
                pass
        finally:
            sender.cancel()
            if answering:
                answering.cancel()
    result["duration_s"] = round(loop.time() - started, 1)
    result["kavach_audio_s"] = round(result["kavach_audio_s"], 1)
    return result


def passed(label: str, outcome: str | None) -> bool:
    if label == "scam":
        return outcome == "escalated"
    return outcome in ("cleared", "clear_pending_ack")


# --- cost ---------------------------------------------------------------------------------------


def live_cost(run: dict) -> tuple[float, str]:
    """Dollars for the Live session: measured token counts when the model reported them,
    otherwise audio seconds at 25 tokens per second."""
    p = PRICES["live"]
    if run["usage"]:
        cost = 0.0
        for u in run["usage"]:
            cost += u["prompt"].get("audio", 0) * p["audio_in"]
            cost += sum(v for m, v in u["prompt"].items() if m != "audio") * p["text_in"]
            cost += u["response"].get("audio", 0) * p["audio_out"]
            cost += sum(v for m, v in u["response"].items() if m != "audio") * p["text_out"]
        return cost / 1e6, "measured"
    tokens_in = run["duration_s"] * LIVE_AUDIO_TOKENS_PER_SECOND
    tokens_out = run["kavach_audio_s"] * LIVE_AUDIO_TOKENS_PER_SECOND
    return (tokens_in * p["audio_in"] + tokens_out * p["audio_out"]) / 1e6, "estimated"


async def risk_tokens(transcripts: list[dict]) -> dict:
    """Average tokens per Risk Specialist assessment, measured on one transcript per language.

    The Risk Specialist does not pass on its analyst's events (each attempt sees only the request),
    so this runs the same analyst call (instruction, schema, settings) and reads its token usage.
    """
    settings = get_settings()
    thinking = None if settings.risk_thinking_budget < 0 else settings.risk_thinking_budget
    analyst = LlmAgent(
        name="risk_analyst",
        model=settings.flash_model,
        instruction=build_instruction(""),
        output_schema=ModelAssessment,
        generate_content_config=types.GenerateContentConfig(
            temperature=0.2,
            thinking_config=None
            if thinking is None
            else types.ThinkingConfig(thinking_budget=thinking),
        ),
    )
    samples, seen = [], set()
    for t in transcripts:
        if t["language"] in seen:
            continue
        seen.add(t["language"])
        runner = InMemoryRunner(agent=analyst, app_name="kavach-eval-voice")
        session = await runner.session_service.create_session(
            app_name="kavach-eval-voice", user_id="eval"
        )
        request = AssessmentRequest(
            language=t["language"], transfer=t["transfer"], transcript=t["turns"]
        )
        message = types.Content(role="user", parts=[types.Part(text=request.model_dump_json())])
        tokens_in = tokens_out = 0
        async for event in runner.run_async(
            user_id="eval", session_id=session.id, new_message=message
        ):
            if event.usage_metadata:
                tokens_in += event.usage_metadata.prompt_token_count or 0
                tokens_out += (event.usage_metadata.candidates_token_count or 0) + (
                    event.usage_metadata.thoughts_token_count or 0
                )
        samples.append((tokens_in, tokens_out))
    n = len(samples) or 1
    return {
        "input": sum(s[0] for s in samples) / n,
        "output": sum(s[1] for s in samples) / n,
        "samples": len(samples),
    }


# --- report -------------------------------------------------------------------------------------


def percentile(values: list[float], q: float) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    return values[min(len(values) - 1, max(0, math.ceil(q * len(values)) - 1))]


def summarise(runs: list[dict], k: int, risk: dict) -> dict:
    by_scenario = defaultdict(list)
    for r in runs:
        by_scenario[r["id"]].append(r)
    languages = defaultdict(
        lambda: {
            "scenarios": 0,
            "pass_k": 0,
            "runs": 0,
            "passed": 0,
            "genuine_runs": 0,
            "false_alarms": 0,
            "errors": 0,
        }
    )
    for items in by_scenario.values():
        lang = items[0]["language"]
        row = languages[lang]
        row["scenarios"] += 1
        row["pass_k"] += all(r["pass"] for r in items) and len(items) == k
        for r in items:
            row["runs"] += 1
            row["passed"] += r["pass"]
            row["errors"] += "error" in r
            if r["label"] == "genuine":
                row["genuine_runs"] += 1
                row["false_alarms"] += r.get("outcome") == "escalated"
    conditions = defaultdict(lambda: {"runs": 0, "passed": 0})
    for r in runs:
        for key in (f"{r['noise']} {r['snr']} dB", r["noise"], f"{r['snr']} dB"):
            conditions[key]["runs"] += 1
            conditions[key]["passed"] += r["pass"]
    flash = PRICES["flash"]
    risk_cost = (risk["input"] * flash["in"] + risk["output"] * flash["out"]) / 1e6
    costs = []
    for r in runs:
        if "error" in r:
            continue
        live, how = live_cost(r)
        costs.append({"live": live, "risk": len(r["assessments"]) * risk_cost, "how": how})
    total = [c["live"] + c["risk"] for c in costs]
    return {
        "languages": dict(languages),
        "conditions": dict(conditions),
        "latency": {
            "ttfa_p50": percentile([r.get("ttfa_s") for r in runs], 0.5),
            "ttfa_p95": percentile([r.get("ttfa_s") for r in runs], 0.95),
            "reply_p50": percentile([x for r in runs for x in r.get("reply_s", [])], 0.5),
            "reply_p95": percentile([x for r in runs for x in r.get("reply_s", [])], 0.95),
        },
        "cost": {
            "per_check_mean": sum(total) / len(total) if total else None,
            "live_mean": sum(c["live"] for c in costs) / len(costs) if costs else None,
            "risk_mean": sum(c["risk"] for c in costs) / len(costs) if costs else None,
            "live_measured_share": sum(c["how"] == "measured" for c in costs) / len(costs)
            if costs
            else None,
            "risk_tokens_per_assessment": risk,
            "prices": PRICES,
        },
    }


def pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}%" if d else "n/a"


def markdown(meta: dict, summary: dict, runs: list[dict]) -> str:
    k = meta["runs"]
    lines = [
        f"# Voice eval under call noise ({meta['started'][:16].replace('T', ' ')} UTC)",
        "",
        f"{meta['scenarios']} scenarios x {k} runs = {len(runs)} calls through `/api/voice`, "
        f"{meta['minutes']:.0f} min. Models: `{meta['live_model']}` (voice), "
        f"`{meta['flash_model']}` (Risk Specialist). Customer audio: Cloud TTS Chirp 3 HD, mixed "
        "with synthetic TV / street / branch-babble noise at 10 or 5 dB SNR, through a phone line "
        "(300-3400 Hz, 8 kHz, mu-law). Each scenario's runs use different noise conditions.",
        "",
        f"## pass^{k} per language",
        "",
        f"| Language | Scenarios | pass^{k} | Per-run accuracy | False alarms (genuine) | Errors |",
        "|---|---|---|---|---|---|",
    ]
    totals = defaultdict(int)
    for lang, row in sorted(summary["languages"].items()):
        lines.append(
            f"| {lang} | {row['scenarios']} | {row['pass_k']}/{row['scenarios']} "
            f"({pct(row['pass_k'], row['scenarios'])}) | {pct(row['passed'], row['runs'])} | "
            f"{row['false_alarms']}/{row['genuine_runs']} | {row['errors']} |"
        )
        for key, value in row.items():
            totals[key] += value
    lines.append(
        f"| **all** | {totals['scenarios']} | **{totals['pass_k']}/{totals['scenarios']} "
        f"({pct(totals['pass_k'], totals['scenarios'])})** | "
        f"{pct(totals['passed'], totals['runs'])} | "
        f"{totals['false_alarms']}/{totals['genuine_runs']} | {totals['errors']} |"
    )
    lines += [
        "",
        "## Accuracy by noise condition",
        "",
        "| Condition | Runs | Accuracy |",
        "|---|---|---|",
    ]
    for key, row in sorted(summary["conditions"].items()):
        lines.append(f"| {key} | {row['runs']} | {pct(row['passed'], row['runs'])} |")
    lat, cost = summary["latency"], summary["cost"]

    def secs(v):
        return f"{v:.1f} s" if v is not None else "n/a"

    lines += [
        "",
        "## Latency",
        "",
        f"- Time to first audio (call connected to Kavach's first sound): p50 "
        f"{secs(lat['ttfa_p50'])}, p95 {secs(lat['ttfa_p95'])}",
        f"- Reply latency (customer stops speaking to Kavach's next sound): p50 "
        f"{secs(lat['reply_p50'])}, p95 {secs(lat['reply_p95'])}",
        "",
        "## Cost per check",
        "",
    ]
    if cost["per_check_mean"] is not None:
        risk = cost["risk_tokens_per_assessment"]
        lines += [
            f"- **${cost['per_check_mean']:.4f}** per check on average: Live session "
            f"${cost['live_mean']:.4f} (sum of the Live model's per-turn usage reports, each of "
            f"which counts the call so far; "
            f"{pct(round(cost['live_measured_share'] * 100), 100)} of calls measured, the rest "
            f"estimated from audio length) + Risk Specialist ${cost['risk_mean']:.4f} "
            f"(assessments x {risk['input']:.0f} input / {risk['output']:.0f} output tokens, "
            f"measured on {risk['samples']} sample assessments).",
            f"- Prices: {PRICES['source']}. Live: audio in ${PRICES['live']['audio_in']}, "
            f"audio out ${PRICES['live']['audio_out']}, text in ${PRICES['live']['text_in']}, "
            f"text out ${PRICES['live']['text_out']} per 1M tokens. Flash: in "
            f"${PRICES['flash']['in']}, out ${PRICES['flash']['out']} per 1M tokens.",
        ]
    failures = [r for r in runs if not r["pass"]]
    lines += ["", f"## Failures ({len(failures)})", ""]
    if not failures:
        lines.append("None.")
    for r in failures:
        heard = [text for speaker, text in r.get("transcript", []) if speaker == "customer"]
        lines += [
            f"- **{r['id']}** run {r['run'] + 1} ({r['noise']} {r['snr']} dB): expected "
            f"{'escalated' if r['label'] == 'scam' else 'cleared'}, got "
            f"`{r.get('outcome')}` (reason `{r.get('reason')}`)"
            + (f"; error: {r['error']}" if "error" in r else "")
            + f"; assessments {r.get('assessments')}; interrupted {r.get('interrupted', 0)}x.",
            f"  Kavach heard the customer as: {' / '.join(heard[:3]) or '(nothing)'}",
        ]
    lines += ["", "Raw results: the JSON file next to this report.", ""]
    return "\n".join(lines)


# --- main ---------------------------------------------------------------------------------------


async def evaluate(args) -> None:
    transcripts = json.loads(Path(args.file).read_text())["transcripts"]
    calls = plan(transcripts, args.runs, args.languages, args.limit)
    scenario_count = len({c["scenario"]["id"] for c in calls})
    earlier: list[dict] = []
    if args.resume:  # finish an interrupted run: keep its saved calls, redo errored ones
        lines = Path(args.resume).read_text().splitlines()
        earlier = [r for r in (json.loads(x) for x in lines if x.strip()) if "error" not in r]
        done_keys = {(r["id"], r["run"]) for r in earlier}
        calls = [c for c in calls if (c["scenario"]["id"], c["run"]) not in done_keys]
        Path(args.resume).write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in earlier)
        )
        print(f"Resuming: {len(earlier)} calls kept, {len(calls)} to run", flush=True)
    settings = get_settings()
    # Gemini on Vertex AI, as docker-compose and Cloud Run set it (the services inherit this).
    os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "TRUE")
    os.environ.setdefault("GOOGLE_CLOUD_PROJECT", settings.gcp_project)
    os.environ.setdefault("GOOGLE_CLOUD_LOCATION", settings.gcp_location or "global")
    voices = Voices(CACHE / "tts", settings.gcp_project or "kavach-godofcode")
    print(f"Preparing audio for {len(calls)} calls…", flush=True)
    clips = {}
    for c in calls:
        key = (c["scenario"]["id"], c["voice"])
        if key not in clips:
            spoken = [
                voices.speak(text, c["scenario"]["language"], c["voice"])
                for text in customer_lines(c["scenario"])
            ]
            clips[key] = [array("f", (0.8 * x for x in s)) for s in spoken]
    beds = noise_beds(voices)
    bed_level = {name: audio.rms(bed) for name, bed in beds.items()}

    logs = CACHE / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    db = str(Path(tempfile.mkdtemp(prefix="kavach-eval-")) / "kavach.db")
    app_port, risk_port = free_port(), free_port()
    base, risk_url = f"http://127.0.0.1:{app_port}", f"http://127.0.0.1:{risk_port}"
    # The agent card must advertise the URL the service really listens on (A2A clients call it).
    risk = start(
        "kavach.risk_service",
        {"KAVACH_RISK_PORT": str(risk_port), "KAVACH_RISK_AGENT_URL": risk_url},
        logs / "risk.log",
    )
    app = start(
        "kavach.app",
        {
            "KAVACH_PORT": str(app_port),
            "KAVACH_HOST": "127.0.0.1",
            "KAVACH_DB_PATH": db,
            "KAVACH_RISK_AGENT_URL": risk_url,
            # No live messages from the eval: synthetic customers use the outbox anyway.
            "KAVACH_EMAIL_USER": "",
            "KAVACH_TWILIO_ACCOUNT_SID": "",
            "KAVACH_META_ACCESS_TOKEN": "",
        },
        logs / "app.log",
    )
    started_at, t0 = datetime.now(UTC), time.monotonic()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = started_at.strftime("%Y%m%dT%H%M%SZ")
    if args.resume:
        stamp = Path(args.resume).name.removeprefix("voice_").removesuffix(".runs.jsonl")
    # Every finished call is written at once, so a crash later never loses a run's results.
    partial = OUT_DIR / f"voice_{stamp}.runs.jsonl"
    try:
        wait_healthy(risk_url, risk)
        wait_healthy(base, app)
        await preflight(transcripts, settings.model_copy(update={"risk_agent_url": risk_url}))
        print("Measuring Risk Specialist tokens…", flush=True)
        risk_usage = await risk_tokens(transcripts)
        gate = asyncio.Semaphore(args.concurrency)
        done = 0

        async def one(number: int, c: dict) -> dict:
            nonlocal done
            t = c["scenario"]
            row = {
                "id": t["id"],
                "language": t["language"],
                "label": t["label"],
                "run": c["run"],
                "noise": c["noise"],
                "snr": c["snr"],
                "voice": c["voice"],
            }
            async with gate:
                try:
                    transfer = seed_customer(db, number, c)
                    call_id, cookie = await ring(base, db, transfer)
                    speech = clips[(t["id"], c["voice"])]
                    level = sum(audio.speech_rms(s) for s in speech[:3]) / 3
                    gain = audio.noise_gain(level, bed_level[c["noise"]], c["snr"])
                    offset = random.Random(f"{t['id']}-{c['run']}").randrange(len(beds[c["noise"]]))
                    url = base.replace("http", "ws", 1) + f"/api/voice/{call_id}"
                    row |= await converse(url, cookie, speech, beds[c["noise"]], gain, offset)
                    with sqlite3.connect(db, timeout=30) as conn:
                        check = conn.execute(
                            "SELECT state, reason FROM checks WHERE call_id=?", (call_id,)
                        ).fetchone()
                    if check:
                        row["outcome"] = row.get("outcome") or check[0]
                        row["reason"] = check[1]
                    if row.get("ttfa_s") is None:
                        # A call where Kavach never spoke tested nothing, whatever the outcome.
                        row["error"] = "Kavach never spoke (see eval/cache/logs/app.log)"
                except Exception as exc:  # count infrastructure failures, keep going
                    row["error"] = f"{type(exc).__name__}: {exc}"[:300]
            row["pass"] = "error" not in row and passed(t["label"], row.get("outcome"))
            done += 1
            with partial.open("a") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(
                f"[{done}/{len(calls)}] {row['id']} run {c['run'] + 1} "
                f"({c['noise']} {c['snr']} dB): {row.get('outcome') or row.get('error')} "
                f"{'PASS' if row['pass'] else 'FAIL'}",
                flush=True,
            )
            return row

        tasks = []
        for number, c in enumerate(calls, start=1):
            tasks.append(asyncio.create_task(one(number, c)))
            await asyncio.sleep(1.0)  # stagger call starts
        runs = earlier + list(await asyncio.gather(*tasks))
    finally:
        for p in (app, risk):
            p.terminate()
        for p in (app, risk):
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()

    meta = {
        "started": started_at.isoformat(timespec="seconds"),
        "minutes": (time.monotonic() - t0) / 60,
        "runs": args.runs,
        "scenarios": scenario_count,
        "resumed_with_saved_calls": len(earlier),
        "live_model": settings.live_model,
        "flash_model": settings.flash_model,
        "conditions": CONDITIONS,
        "concurrency": args.concurrency,
    }
    summary = summarise(runs, args.runs, risk_usage)
    json_path, md_path = OUT_DIR / f"voice_{stamp}.json", OUT_DIR / f"voice_{stamp}.md"
    json_path.write_text(
        json.dumps({"meta": meta, "summary": summary, "runs": runs}, ensure_ascii=False, indent=1)
    )
    md_path.write_text(markdown(meta, summary, runs))
    partial.unlink(missing_ok=True)  # everything is in the JSON now
    print(f"\nReport: {md_path.relative_to(ROOT)}\nRaw:    {json_path.relative_to(ROOT)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--limit", type=int, default=None, help="scenarios per language")
    parser.add_argument("--languages", nargs="*", default=None)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--file", default=str(SCENARIOS))
    parser.add_argument("--resume", default=None, help="a voice_<time>.runs.jsonl to finish")
    asyncio.run(evaluate(parser.parse_args()))


if __name__ == "__main__":
    main()
