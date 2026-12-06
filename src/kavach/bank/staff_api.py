"""Staff console API: sign-in, case queue, case card, confirmation tokens, hold and release.

Every route except /login depends on `current_staff`, which accepts only a signed session cookie
for a seeded staff member whose role (checked against the database, not just the cookie) is a
staff role. Agent roles and the customer app have no session, so they cannot reach any of this.
"""

import logging
import time
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from kavach import alerts, risk_client
from kavach.bank import assistant, checks, holds, protect, security, store
from kavach.bank.delivery import deliver, sender_named
from kavach.bank.service import BankError, audit, get_customer, get_transfer
from kavach.config import Settings
from kavach.risk.assessment import AssessmentRequest, Turn

router = APIRouter(prefix="/api/staff")
log = logging.getLogger("kavach")

SESSION_COOKIE = "kavach_staff"
MAX_LOGIN_FAILURES = 5
LOGIN_WINDOW_SECONDS = 300


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _keys(request: Request) -> security.Keys:
    return request.app.state.keys


def run(request: Request, fn, *args, **kwargs):
    """Run one bank operation in one DB transaction and map BankError to an HTTP error."""
    try:
        with store.connect(_settings(request).db_path) as conn:
            return fn(conn, *args, **kwargs)
    except BankError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


def client_ip(request: Request) -> str:
    """The caller's address, for rate limits. On Cloud Run every request arrives from Google's
    front end (169.254.169.126), which adds the real address as the last X-Forwarded-For entry;
    a client can only add entries before it, so the last one cannot be faked."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.rsplit(",", 1)[-1].strip()
    return request.client.host if request.client else "unknown"


def staff_from_cookies(conn) -> dict | None:
    """The signed-in staff member behind a request or WebSocket, re-read from the database."""
    raw = conn.cookies.get(SESSION_COOKIE)
    payload = security.unsign(raw, _keys(conn).session) if raw else None
    if (
        payload is None
        or payload.get("typ") != "session"
        or payload.get("role") not in security.STAFF_ROLES
    ):
        return None
    staff = run(conn, holds.get_staff, payload.get("sub", ""))
    if staff is None or staff["role"] != payload["role"] or not staff["password_hash"]:
        return None
    return staff


def current_staff(request: Request) -> dict:
    """The signed-in staff member, re-read from the database on every request."""
    staff = staff_from_cookies(request)
    if staff is None:
        raise HTTPException(status_code=401, detail="Staff sign-in required")
    return staff


Staff = Annotated[dict, Depends(current_staff)]


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)


class TokenRequest(BaseModel):
    action: Literal["hold", "release", "ack_clear"]


class HoldRequest(BaseModel):
    token: str = Field(max_length=2000)


class AckRequest(BaseModel):
    token: str = Field(max_length=2000)


class ReleaseRequest(BaseModel):
    token: str = Field(max_length=2000)
    reason: str = Field(max_length=1000)


def _recent_failures(request: Request, key: str) -> list[float]:
    failures = request.app.state.login_failures
    cutoff = time.time() - LOGIN_WINDOW_SECONDS
    failures[key] = [t for t in failures.get(key, []) if t > cutoff]
    return failures[key]


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    staff = run(request, holds.find_staff_by_username, body.username.strip().lower())
    # Per username and address: the demo usernames are public, so a stranger's wrong passwords
    # lock out only the stranger, never the real teller or manager.
    key = f"{staff['username']}@{client_ip(request)}" if staff is not None else ""
    if staff is not None and len(_recent_failures(request, key)) >= MAX_LOGIN_FAILURES:
        raise HTTPException(status_code=429, detail="Too many failed sign-ins. Try again later.")
    if staff is None or not security.verify_password(body.password, staff["password_hash"]):
        if staff is not None:  # only known usernames are tracked
            _recent_failures(request, key).append(time.time())
        raise HTTPException(status_code=401, detail="Wrong username or password")
    request.app.state.login_failures.pop(key, None)

    settings = _settings(request)
    max_age = settings.session_hours * 3600
    cookie = security.sign(
        {"typ": "session", "sub": staff["id"], "role": staff["role"], "exp": time.time() + max_age},
        _keys(request).session,
    )
    response.set_cookie(
        SESSION_COOKIE,
        cookie,
        max_age=max_age,
        httponly=True,
        samesite="strict",
        secure=settings.cookie_secure,
        path="/",
    )
    run(request, audit, actor=staff | {"type": "staff"}, action="signed_in")
    return holds.public_staff(staff)


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"status": "signed_out"}


@router.get("/me")
def me(staff: Staff):
    return holds.public_staff(staff)


@router.get("/session")
def session(request: Request):
    """Who is signed in, or null. Lets the console decide what to show without a 401."""
    try:
        return {"staff": holds.public_staff(current_staff(request))}
    except HTTPException:
        return {"staff": None}


@router.get("/cases")
def cases(staff: Staff, request: Request):
    from kavach.bank.scheduler import maybe_tick  # late import: scheduler imports device routes

    maybe_tick(request)
    return run(request, holds.list_cases)


FINAL_ALERT_STATES = ("delivered", "read", "failed", "undelivered")


def _alerts_with_fresh_status(request: Request, case_id: str) -> list[dict]:
    """Twilio's delivery status (WhatsApp and SMS) is polled here; Meta pushes it to
    /api/whatsapp/webhook; email has none."""
    rows = run(request, protect.alerts_for_case, case_id)
    for alert in rows:
        sender = sender_named(request, alert["provider"])
        if (
            alert["provider"] in ("twilio", "twilio_sms")
            and sender
            and alert["provider_id"]
            and (alert["status"] not in FINAL_ALERT_STATES)
        ):
            status, error = sender.status(alert["provider_id"])
            run(request, protect.set_alert_status, alert["id"], status, error)
            alert["status"], alert["error"] = status, error or alert["error"]
    return rows


@router.get("/cases/{case_id}")
def case(case_id: str, staff: Staff, request: Request):
    result = run(request, holds.get_case, case_id)
    result["alerts"] = _alerts_with_fresh_status(request, case_id)
    return result


def _send(
    request: Request,
    *,
    staff: dict,
    phone: str | None,
    email: str | None,
    body: str,
    kind: str,
    case_id: str,
    customer_id: str,
    live: bool,
    fields: dict | None = None,
) -> dict:
    """Send on every live channel and record it, naming the staff member. Only staff routes call
    this; real messages go only to people who joined the demo themselves (see `deliver`)."""
    sent = deliver(
        request,
        kind=kind,
        body=body,
        phone=phone,
        email=email,
        live=live,
        customer_id=customer_id,
        case_id=case_id,
        sent_by=staff["id"],
        fields=fields,
    )
    run(
        request,
        audit,
        actor=staff | {"type": "staff"},
        action=f"{kind}_sent",
        case_id=case_id,
        detail={
            "sent": [
                {
                    "alert_id": a["id"],
                    "via": a["provider"],
                    "to": a["to_masked"],
                    "status": a["status"],
                }
                for a in sent
            ]
        },
    )
    return {"alerts": sent}


class Observation(BaseModel):
    on_call: Literal[True]  # it can only be switched on


@router.post("/cases/{case_id}/observations", status_code=201)
def observe(case_id: str, body: Observation, staff: Staff, request: Request):
    """The teller saw the customer on a phone call at the counter (ticket #7)."""
    run(request, checks.observe_on_call, staff=staff, case_id=case_id)
    return run(request, holds.get_case, case_id)


@router.post("/cases/{case_id}/alert-contact", status_code=201)
def alert_contact(case_id: str, staff: Staff, request: Request):
    facts = run(request, protect.contact_alert_facts, case_id)
    body = alerts.trusted_contact_text(
        facts["language"],
        customer=facts["customer"],
        relation=facts["relation"],
        amount=facts["amount"],
        number=_settings(request).callback_number_display,
        case=case_id,
    )
    return _send(
        request,
        staff=staff,
        phone=facts["to"],
        email=facts["email"],
        body=body,
        kind="trusted_contact",
        case_id=case_id,
        customer_id=facts["customer_id"],
        live=facts["participant"],
        fields={"subject": alerts.trusted_contact_subject(facts["relation"])},
    )


def _public_packet(packet: dict) -> dict:
    hidden = (
        "contact_phone",
        "customer_phone",
        "contact_email",
        "customer_email",
        "participant",
        "relation_to_contact",
    )
    return {k: v for k, v in packet.items() if k not in hidden}


@router.get("/cases/{case_id}/packet")
def get_packet(case_id: str, staff: Staff, request: Request):
    return _public_packet(run(request, protect.packet, case_id))


class PacketSend(BaseModel):
    to: Literal["contact", "customer"] = "contact"


@router.post("/cases/{case_id}/packet/send", status_code=201)
def send_packet(case_id: str, body: PacketSend, staff: Staff, request: Request):
    packet = run(request, protect.packet, case_id)
    who = "contact" if body.to == "contact" else "customer"
    phone, email = packet[f"{who}_phone"], packet[f"{who}_email"]
    if not phone and not email:
        raise HTTPException(
            status_code=409, detail="No phone number or email on file for that person"
        )
    summary = dict(packet["packet_summary"])
    if who == "contact":  # "Customer: Suresh (your father)"
        summary["customer"] = alerts.packet_customer(
            summary["customer"], packet["relation_to_contact"]
        )
    text = alerts.PACKET_SUMMARY.format(**summary)
    return _send(
        request,
        staff=staff,
        phone=phone,
        email=email,
        body=text,
        kind="packet",
        case_id=case_id,
        customer_id=packet["customer_id"],
        live=packet["participant"],
    )


@router.post("/cases/{case_id}/tokens", status_code=201)
def mint_token(case_id: str, body: TokenRequest, staff: Staff, request: Request):
    ttl = _settings(request).confirmation_token_seconds
    token = run(
        request,
        holds.mint_token,
        staff=staff,
        case_id=case_id,
        action=body.action,
        key=_keys(request).confirm,
        ttl_seconds=ttl,
    )
    return {"token": token, "expires_in": ttl}


@router.post("/cases/{case_id}/hold")
def hold(case_id: str, body: HoldRequest, staff: Staff, request: Request):
    return run(
        request,
        holds.place_hold,
        staff=staff,
        case_id=case_id,
        token=body.token,
        key=_keys(request).confirm,
    )


@router.post("/cases/{case_id}/release")
def release(case_id: str, body: ReleaseRequest, staff: Staff, request: Request):
    return run(
        request,
        holds.release_hold,
        staff=staff,
        case_id=case_id,
        token=body.token,
        reason=body.reason,
        key=_keys(request).confirm,
    )


@router.post("/cases/{case_id}/ack-clear")
def ack_clear(case_id: str, body: AckRequest, staff: Staff, request: Request):
    return run(
        request,
        holds.acknowledge_clear,
        staff=staff,
        case_id=case_id,
        token=body.token,
        key=_keys(request).confirm,
    )


class RiskAssessRequest(BaseModel):
    transcript: list[Turn] = Field(min_length=1, max_length=60)
    transfer_id: str | None = Field(default=None, max_length=40)
    language: str | None = Field(default=None, max_length=20)


@router.post("/risk/assess")
async def assess_risk(body: RiskAssessRequest, staff: Staff, request: Request):
    """Ask the Risk Specialist about a transcript. A staff tool; the voice agent uses the same
    client."""
    transfer, language = {}, body.language or "hinglish"
    if body.transfer_id:
        t = run(request, get_transfer, body.transfer_id)
        customer = run(request, get_customer, t["customer_id"])
        transfer = {k: t[k] for k in ("kind", "entry_point", "amount", "flag_reasons")}
        language = body.language or customer["language"]
    assessment_request = AssessmentRequest(
        language=language, transfer=transfer, transcript=body.transcript
    )
    result = await risk_client.assess(assessment_request, _settings(request))
    return result.model_dump() | {"can_clear": result.can_clear}


class AssistantQuestion(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    session_id: str | None = Field(default=None, pattern=r"^\d{1,30}$")


@router.post("/assistant")
async def ask_assistant(body: AssistantQuestion, staff: Staff, request: Request):
    """Ask Kavach: a staff member's question to the read-only back-office agent (ticket 12)."""
    settings = _settings(request)
    if not settings.back_office_agent:
        raise HTTPException(status_code=503, detail="Ask Kavach is not set up on this server")
    try:
        answer = await assistant.ask(
            settings.back_office_agent,
            user_id=staff["id"],
            message=body.message,
            session_id=body.session_id,
            timeout=settings.back_office_agent_timeout_seconds,
        )
    except (assistant.AssistantError, httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("Ask Kavach failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=502, detail="Ask Kavach is not available right now. Try again in a minute."
        ) from exc
    run(request, audit, actor=staff, action="assistant_asked", detail={"tools": answer["tools"]})
    return answer
