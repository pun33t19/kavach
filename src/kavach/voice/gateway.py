"""The voice gateway and the silent alternatives to talking.

WebSocket /api/voice/{call_id}: the registered phone that owns the call streams microphone audio
(16 kHz PCM16) in; Kavach's voice (24 kHz PCM16) comes back as binary frames, and transcripts,
assessments and the outcome come back as JSON. The browser never holds Google credentials.

GET/POST /api/calls/{call_id}/tap-check: the same check by tapping full-sentence answers, for a
customer who cannot talk (or whose microphone is busy with the scammer's call).
POST /api/calls/{call_id}/busy: the microphone could not be opened; the bank calls again later.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Literal, Protocol

from fastapi import APIRouter, HTTPException, Request, WebSocket
from google.adk.agents import LiveRequestQueue
from google.adk.runners import InMemoryRunner
from google.genai import types
from opentelemetry import trace
from pydantic import BaseModel, Field

from kavach import risk_client
from kavach.bank import checks, devices, security, store
from kavach.bank.device_api import DEVICE_COOKIE, Device
from kavach.bank.service import BankError, audit, get_customer, get_transfer
from kavach.bank.staff_api import staff_from_cookies
from kavach.bank.store import iso, now
from kavach.config import Settings
from kavach.risk.assessment import AssessmentRequest, Turn
from kavach.voice import scripts
from kavach.voice.agent import build_voice_agent, live_run_config
from kavach.voice.check import CheckController

log = logging.getLogger("kavach.voice")
tracer = trace.get_tracer("kavach.voice")
router = APIRouter()

IN_RATE = "audio/pcm;rate=16000"


# --- The live session (real: ADK run_live; tests: a fake) ---------------------------------------


NO_SPACE_BEFORE = set(".,!?;:)।")  # । is the Devanagari full stop


def join_chunks(before: str, chunk: str) -> str:
    """Join two Live transcription chunks. The chunks often drop the space between words
    ("Namaste, main" + "Kavach hoon"), which glues words for the reader and the Risk Specialist."""
    if (
        before
        and chunk
        and not before[-1].isspace()
        and not chunk[0].isspace()
        and chunk[0] not in NO_SPACE_BEFORE
    ):
        return f"{before} {chunk}"
    return before + chunk


class LiveSession(Protocol):
    def send_audio(self, pcm16k: bytes) -> None: ...
    def send_text(self, text: str) -> None: ...
    def events(self) -> AsyncIterator[dict]: ...
    def close(self) -> None: ...


class AdkLiveSession:
    """Wraps ADK run_live and turns its events into small dicts for the gateway."""

    def __init__(self, agent, run_config):
        self._runner = InMemoryRunner(agent=agent, app_name="kavach-voice")
        self._queue = LiveRequestQueue()
        self._run_config = run_config

    def send_audio(self, pcm16k: bytes) -> None:
        self._queue.send_realtime(types.Blob(data=pcm16k, mime_type=IN_RATE))

    def send_text(self, text: str) -> None:
        self._queue.send_content(types.Content(role="user", parts=[types.Part(text=text)]))

    async def events(self) -> AsyncIterator[dict]:
        session = await self._runner.session_service.create_session(
            app_name="kavach-voice", user_id="customer"
        )
        # Live transcription arrives in chunks; the "finished" chunk may hold only the last piece.
        pending = {"customer": "", "kavach": ""}

        def transcript(speaker: str, text: str, finished: bool) -> dict:
            if not finished:
                pending[speaker] = join_chunks(pending[speaker], text)
                return {"type": "transcript", "speaker": speaker, "text": text, "final": False}
            full = (
                text if len(text) >= len(pending[speaker]) else join_chunks(pending[speaker], text)
            )
            pending[speaker] = ""
            return {"type": "transcript", "speaker": speaker, "text": full.strip(), "final": True}

        async for ev in self._runner.run_live(
            user_id="customer",
            session_id=session.id,
            live_request_queue=self._queue,
            run_config=self._run_config,
        ):
            if ev.content and ev.content.parts:
                for part in ev.content.parts:
                    if part.inline_data and part.inline_data.data:
                        yield {"type": "audio", "data": part.inline_data.data}
            for speaker, tr in (
                ("customer", ev.input_transcription),
                ("kavach", ev.output_transcription),
            ):
                if tr and tr.text:
                    yield transcript(speaker, tr.text, bool(tr.finished))
            if ev.interrupted:
                yield {"type": "interrupted"}
            if ev.usage_metadata:
                yield usage_event(ev.usage_metadata)
            if ev.turn_complete:
                for speaker, text in list(pending.items()):  # a turn that never said "finished"
                    if text.strip():
                        yield transcript(speaker, "", True)
                yield {"type": "turn_complete"}

    def close(self) -> None:
        self._queue.close()


def usage_event(usage) -> dict:
    """Live API token counts by modality (prompt = what Kavach heard, response = what it said).
    Forwarded to the phone so the voice eval can report cost per check; no content."""

    def by_modality(details) -> dict:
        return {
            str(getattr(d.modality, "value", d.modality)).lower(): d.token_count or 0
            for d in details or []
        }

    return {
        "type": "usage",
        "prompt": by_modality(usage.prompt_tokens_details),
        "response": by_modality(usage.candidates_tokens_details),
        "total": usage.total_token_count or 0,
    }


def adk_session_factory(agent, run_config) -> LiveSession:
    return AdkLiveSession(agent, run_config)


# --- Shared helpers -----------------------------------------------------------------------------


def _settings(app) -> Settings:
    return app.state.settings


def _db(settings: Settings, fn, *args, **kwargs):
    with store.connect(settings.db_path) as conn:
        return fn(conn, *args, **kwargs)


def _owned_call(conn, call_id: str, device: dict) -> dict:
    call = devices.get_call(conn, call_id)
    if call["customer_id"] != device["customer_id"]:
        raise BankError("Call not found", 404)  # same answer as a missing call
    return call


def _set_call_state(conn, call_id: str, state: str) -> None:
    conn.execute("UPDATE calls SET state=?, updated_at=? WHERE id=?", (state, iso(now()), call_id))


def _device_for_websocket(ws: WebSocket) -> dict | None:
    raw = ws.cookies.get(DEVICE_COOKIE)
    payload = security.unsign(raw, ws.app.state.keys.device) if raw else None
    if payload is None or payload.get("typ") != "device":
        return None
    device = _db(_settings(ws.app), devices.get_device, payload.get("sub", ""))
    if device is None or device["customer_id"] != payload.get("cus"):
        return None
    return device


def _prepare_check(conn, call_id: str, device: dict, channel: str) -> tuple[dict, dict, str]:
    call = _owned_call(conn, call_id, device)
    if call["state"] not in ("ringing", "answered", "busy"):
        raise BankError("This call has ended", 409)
    transfer = get_transfer(conn, call["transfer_id"])
    language = get_customer(conn, transfer["customer_id"])["language"]
    check = checks.start_check(conn, transfer_id=transfer["id"], channel=channel, call_id=call_id)
    _set_call_state(conn, call_id, "answered")
    return check, transfer, language


# --- WebSocket voice gateway --------------------------------------------------------------------


@router.websocket("/api/voice/{call_id}")
async def voice(ws: WebSocket, call_id: str):
    """The bank's call on the customer's registered phone (app and UPI entry points)."""
    settings = _settings(ws.app)
    device = _device_for_websocket(ws)
    if device is None:
        await ws.close(code=4401)
        return
    try:
        check, transfer, language = _db(settings, _prepare_check, call_id, device, "voice")
    except BankError as exc:
        await ws.close(code=4404 if exc.status == 404 else 4409)
        return
    await ws.accept()
    await run_check(
        ws,
        settings,
        check,
        transfer,
        language,
        staff_view=False,
        on_end=lambda: _db(settings, _set_call_state, call_id, "ended"),
    )


@router.websocket("/api/staff/cases/{case_id}/voice")
async def counter_voice(ws: WebSocket, case_id: str):
    """The same check at the branch counter, through the teller's tablet (ticket #7). Only a
    signed-in staff member opens it, and only for a branch transfer. The teller's screen also gets
    what the customer must never hear: the Risk Specialist's private prompt."""
    settings = _settings(ws.app)
    if staff_from_cookies(ws) is None:
        await ws.close(code=4401)
        return
    try:
        check, transfer, language = _db(settings, _prepare_counter_check, case_id)
    except BankError as exc:
        await ws.close(code=4404 if exc.status == 404 else 4409)
        return
    await ws.accept()
    await run_check(ws, settings, check, transfer, language, staff_view=True, on_end=None)


def _prepare_counter_check(conn, case_id: str) -> tuple[dict, dict, str]:
    row = conn.execute("SELECT transfer_id FROM cases WHERE id=?", (case_id,)).fetchone()
    if row is None:
        raise BankError("Case not found", 404)
    transfer = get_transfer(conn, row[0])
    if transfer["entry_point"] != "branch":
        raise BankError("Counter checks are for branch transfers", 409)
    language = get_customer(conn, transfer["customer_id"])["language"]
    check = checks.start_check(conn, transfer_id=transfer["id"], channel="branch")
    return check, transfer, language


async def run_check(
    ws: WebSocket,
    settings,
    check: dict,
    transfer: dict,
    language: str,
    *,
    staff_view: bool,
    on_end,
) -> None:
    """One brain for every entry point: the same controller, agent, Risk Specialist and rules.

    The whole check is one span; the agent's model and tool calls and the Risk Specialist's A2A
    calls are made inside it, so they land in the same trace. Ids and the outcome only: no names,
    numbers or words the customer said.
    """
    attributes = {
        "kavach.check_id": check["id"],
        "kavach.transfer_kind": transfer["kind"],
        "kavach.channel": "counter" if staff_view else "phone",
        "kavach.language": language,
    }
    with tracer.start_as_current_span("voice_check", attributes=attributes) as span:
        outcome = await _run_check(
            ws, settings, check, transfer, language, staff_view=staff_view, on_end=on_end
        )
        span.set_attribute("kavach.outcome", outcome or "")


async def _run_check(
    ws: WebSocket,
    settings,
    check: dict,
    transfer: dict,
    language: str,
    *,
    staff_view: bool,
    on_end,
) -> str | None:
    ctrl = CheckController(
        settings=settings, check_id=check["id"], transfer=transfer, language=language
    )
    # Memory across checks: a deterministic lookup of this customer's last case, not a model.
    prior = _db(settings, checks.prior_check_note, transfer["customer_id"], transfer["id"])
    agent = build_voice_agent(ctrl, settings, prior=prior)
    session: LiveSession = ws.app.state.live_session_factory(agent, live_run_config(language))
    session.send_text(f"[Call connected. Customer language: {language}. Begin with step 1.]")
    await ws.send_json(
        {"type": "started", "check_id": check["id"], "language": language, "kind": transfer["kind"]}
    )

    # The call ends once Kavach has spoken after the outcome was decided (its closing line).
    progress = {
        "kavach_turns": 0,
        "turns_at_outcome": None,
        "outcome_at": None,
        "interrupted": False,
    }
    loop = asyncio.get_running_loop()

    async def from_phone() -> None:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("bytes"):
                session.send_audio(message["bytes"])
            elif message.get("text"):
                data = json.loads(message["text"])
                if data.get("type") == "hangup":
                    return
                if data.get("type") == "latency":
                    ctrl.add_latency(int(data.get("ms", -1)))

    def closing_spoken() -> bool:
        at = progress["turns_at_outcome"]
        if at is None:
            return False
        # Kavach spoke after the outcome and was not cut off: that was the closing line.
        if progress["kavach_turns"] > at and not progress["interrupted"]:
            return True
        # Safety net: never keep a decided call open long if the closing never completes.
        return loop.time() - progress["outcome_at"] > 60

    async def to_phone() -> None:
        async for event in session.events():
            kind = event["type"]
            if kind == "audio":
                await ws.send_bytes(event["data"])
            elif kind == "transcript":
                await ws.send_json(event)
                if event["final"]:
                    ctrl.add_turn(event["speaker"], event["text"])
                    if event["speaker"] == "kavach":
                        progress["kavach_turns"] += 1
            elif kind == "interrupted":
                progress["interrupted"] = True
                await ws.send_json({"type": "interrupted"})
            elif kind == "usage":
                await ws.send_json(event)
            elif kind == "turn_complete":
                await ws.send_json({"type": "turn_complete"})
                if closing_spoken():
                    return
                progress["interrupted"] = False

    async def from_controller() -> None:
        while True:
            kind, payload = await ctrl.events.get()
            if kind == "outcome":
                progress["turns_at_outcome"] = progress["kavach_turns"]
                progress["outcome_at"] = loop.time()
            if kind == "assessment" and not staff_view:
                # A scammer may be watching the phone. The risk level, signals and private prompt
                # would show them what Kavach noticed and what to coach the victim to say next, so
                # the phone only gets the emotion cue for its demo HUD. Staff see everything.
                payload = {"emotion_cue": payload.get("emotion_cue")}
            await ws.send_json({"type": kind, **payload})
            if kind == "control":
                session.send_text(payload["text"])

    tasks = [asyncio.create_task(c()) for c in (from_phone, to_phone, from_controller)]
    try:
        await asyncio.wait(tasks[:2], return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        session.close()
        outcome = await ctrl.finish()
        if on_end:
            on_end()
        with contextlib.suppress(Exception):
            await ws.send_json({"type": "ended", "outcome": outcome})
            await ws.close()
    return outcome


# --- Tap check: the same check without talking -------------------------------------------------


class TapAnswers(BaseModel):
    consent: bool
    answers: list[Literal[0, 1]] = Field(default_factory=list, max_length=3)


class Busy(BaseModel):
    reason: Literal["busy", "denied", "unsupported"]


@router.get("/api/calls/{call_id}/tap-check")
def tap_questions(call_id: str, device: Device, request: Request):
    settings = _settings(request.app)
    try:
        call = _db(settings, _owned_call, call_id, device)
        language = _db(settings, checks.customer_language, call["transfer_id"])
    except BankError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    t = scripts.tap(language)
    transfer = _db(settings, get_transfer, call["transfer_id"])
    return {
        "language": language,
        "kind": transfer["kind"],
        "intro": t["intro"],
        "consent": {"question": t["consent"][0], "yes": t["consent"][1], "no": t["consent"][2]},
        "questions": [{"question": q, "options": [yes, no]} for q, yes, no in t["questions"]],
    }


def tap_transcript(language: str, answers: list[int]) -> list[Turn]:
    """Questions as Kavach's turns, the tapped full sentences as the customer's turns."""
    t = scripts.tap(language)
    turns = []
    for (question, yes, no), answer in zip(t["questions"], answers, strict=False):
        turns.append(Turn(speaker="kavach", text=question))
        turns.append(Turn(speaker="customer", text=yes if answer == 0 else no))
    return turns


@router.post("/api/calls/{call_id}/tap-check")
async def tap_check(call_id: str, body: TapAnswers, device: Device, request: Request):
    settings = _settings(request.app)
    if body.consent and len(body.answers) != 3:  # before a check exists, so none is left running
        raise HTTPException(status_code=422, detail="Answer all three questions")
    try:
        check, transfer, language = _db(settings, _prepare_check, call_id, device, "tap")
    except BankError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    lines = {
        k: v.format(number=settings.callback_number_display)
        for k, v in scripts.lines(language).items()
    }
    if transfer["kind"] == "upi":
        lines["cleared"] = lines["cleared_upi"]
    ctrl = CheckController(
        settings=settings, check_id=check["id"], transfer=transfer, language=language
    )
    if ctrl.record_consent(body.consent) == "declined_consent":
        outcome = ctrl.outcome
    else:
        request_ = AssessmentRequest(
            language=language,
            transfer=ctrl.transfer_summary(),
            transcript=tap_transcript(language, body.answers),
        )
        ctrl.adopt_assessment(await risk_client.assess(request_, settings))
        outcome = await ctrl.decide(timeout=1)
    _db(settings, _set_call_state, call_id, "ended")
    message = {
        "cleared": lines["cleared"],
        "clear_pending_ack": lines["pending_ack"],
        "declined_consent": lines["declined"],
    }.get(outcome, lines["safe_close"])
    return {"outcome": outcome, "message": message}


@router.post("/api/calls/{call_id}/busy")
def busy(call_id: str, body: Busy, device: Device, request: Request):
    """The microphone could not be opened (often: the scammer's call is holding it)."""
    settings = _settings(request.app)

    def mark(conn):
        call = _owned_call(conn, call_id, device)
        if call["state"] in ("ended",):
            raise BankError("This call has ended", 409)
        _set_call_state(conn, call_id, "busy")
        row = conn.execute("SELECT id FROM cases WHERE transfer_id=?", (call["transfer_id"],))
        case = row.fetchone()
        audit(
            conn,
            actor={"type": "system", "id": "bank_call", "name": "Kavach", "role": None},
            action="bank_call_busy",
            case_id=case["id"] if case else None,
            detail={"call_id": call_id, "reason": body.reason},
        )
        return checks.customer_language(conn, call["transfer_id"])

    try:
        language = _db(settings, mark)
    except BankError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    return {"state": "busy", "message": scripts.lines(language)["busy"]}
