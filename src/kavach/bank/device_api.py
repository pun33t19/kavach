"""Customer device registration, push subscriptions and the bank call.

Customer side (needs the signed device cookie after registration): register a phone, save its push
subscription, see and answer a ringing bank call. Staff side (demo panel): read the simulated SMS
inbox, ring a customer, clear devices.
"""

import time
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

from kavach import alerts, push
from kavach.bank import devices, protect, security, store
from kavach.bank.delivery import deliver
from kavach.bank.service import BankError, get_customer, statement
from kavach.bank.staff_api import Staff
from kavach.config import Settings

router = APIRouter(prefix="/api")

DEVICE_COOKIE = "kavach_device"
DEVICE_DAYS = 30


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _run(request: Request, fn, *args, **kwargs):
    try:
        with store.connect(_settings(request).db_path) as conn:
            return fn(conn, *args, **kwargs)
    except BankError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


def _device_from_cookie(request: Request) -> dict | None:
    raw = request.cookies.get(DEVICE_COOKIE)
    payload = security.unsign(raw, request.app.state.keys.device) if raw else None
    if payload is None or payload.get("typ") != "device":
        return None
    device = _run(request, devices.get_device, payload.get("sub", ""))
    if device is None or device["customer_id"] != payload.get("cus"):
        return None  # removed, replaced by a newer device, or cleared by the demo panel
    return device


def current_device(request: Request) -> dict:
    device = _device_from_cookie(request)
    if device is None:
        raise HTTPException(status_code=401, detail="Register this phone first")
    return device


Device = Annotated[dict, Depends(current_device)]


def _label(request: Request) -> str:
    agent = request.headers.get("user-agent", "")
    if "iPhone" in agent or "iPad" in agent:
        return "iPhone"
    if "Android" in agent:
        return "Android"
    return "Computer"


def _customer_summary(request: Request, customer_id: str) -> dict:
    customer = _run(request, get_customer, customer_id)
    return {k: customer[k] for k in ("id", "name", "language")}


def ring_customer(request: Request, customer_id: str, transfer_id: str) -> dict:
    """Start a bank call and push it to the customer's registered devices that allow alerts."""
    call, targets, language = _run(
        request, devices.ring, customer_id=customer_id, transfer_id=transfer_id
    )
    sender: push.Sender | None = request.app.state.push_sender
    delivered, gone = 0, []
    if sender is not None:
        payload = {
            "type": "bank-call",
            "call_id": call["id"],
            "title": push.NOTIFICATION_TITLE,
            "body": push.notification_body(language),
            "url": f"/customer/?call={call['id']}",
        }
        subject = f"https://{request.url.hostname}"
        for device_id, subscription in targets:
            result = sender.send(subscription, payload, subject)
            if result == "sent":
                delivered += 1
            elif result == "gone":
                gone.append(device_id)
    for device_id in gone:  # the push service says this subscription no longer exists
        _run(request, devices.save_subscription, device_id, None)
    return {"call": call, "devices_with_alerts": len(targets), "delivered": delivered}


# --- Models ------------------------------------------------------------------------------------


class StartRegistration(BaseModel):
    customer_id: str = Field(min_length=1, max_length=20)


class VerifyRegistration(BaseModel):
    customer_id: str = Field(min_length=1, max_length=20)
    code: str = Field(pattern=r"^\d{6}$")


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=200)
    auth: str = Field(min_length=1, max_length=100)


class PushSubscription(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: PushKeys

    @field_validator("endpoint")
    @classmethod
    def known_push_service(cls, endpoint: str) -> str:
        parts = urlsplit(endpoint)
        if parts.scheme != "https" or not push.is_push_service(parts.hostname or ""):
            raise ValueError("Not a recognised browser push service")
        return endpoint


class CallAnswer(BaseModel):
    answer: Literal["answer", "decline"]


class RingRequest(BaseModel):
    customer_id: str = Field(min_length=1, max_length=20)


# --- Customer device routes --------------------------------------------------------------------


@router.get("/push/public-key")
def push_public_key(request: Request):
    return {"key": request.app.state.vapid_public_key}


def _send_code(request: Request, result: dict, customer_id: str) -> list[dict]:
    """People who joined as themselves also get the code on every live channel (WhatsApp, SMS,
    email). The synthetic customers' code stays in the simulated SMS inbox only.

    Returns where the code really went (masked) so the code screen can say so."""
    if not result.get("_participant"):
        return []
    sent = deliver(
        request,
        kind="registration_code",
        body=result["_body"],
        phone=result["_phone"],
        email=result["_email"],
        live=True,
        customer_id=customer_id,
        case_id=None,
        sent_by="system",
        fields={"code": result["_code"]},
    )
    live = [a for a in sent if a["provider"] != "outbox" and a["status"] != "failed"]
    return [{"via": a["provider"], "to": a["to_masked"]} for a in live]


def _public(result: dict) -> dict:
    return {k: v for k, v in result.items() if not k.startswith("_")}


@router.post("/devices/start")
def start(body: StartRegistration, request: Request):
    result = _run(request, devices.start_registration, body.customer_id, request.app.state.keys.otp)
    sent = _send_code(request, result, body.customer_id)
    return _public(result) | {"sent": sent}


@router.post("/devices/verify")
def verify(body: VerifyRegistration, request: Request, response: Response):
    device, message, status = _run(
        request,
        devices.verify_registration,
        body.customer_id,
        body.code,
        _label(request),
        request.app.state.keys.otp,
    )
    if device is None:
        raise HTTPException(status_code=status, detail=message)
    max_age = DEVICE_DAYS * 24 * 3600
    cookie = security.sign(
        {
            "typ": "device",
            "sub": device["id"],
            "cus": device["customer_id"],
            "exp": time.time() + max_age,
        },
        request.app.state.keys.device,
    )
    response.set_cookie(
        DEVICE_COOKIE,
        cookie,
        max_age=max_age,
        httponly=True,
        samesite="strict",
        secure=_settings(request).cookie_secure,
        path="/",
    )
    return {"device": device, "customer": _customer_summary(request, device["customer_id"])}


@router.get("/devices/me")
def me(request: Request):
    """Which customer this phone is registered to, or null. No 401, so the app can decide."""
    device = _device_from_cookie(request)
    if device is None:
        return {"device": None, "customer": None}
    return {"device": device, "customer": _customer_summary(request, device["customer_id"])}


@router.delete("/devices/me")
def unregister(device: Device, request: Request, response: Response):
    _run(request, devices.remove_device, device["id"])
    response.delete_cookie(DEVICE_COOKIE, path="/")
    return {"status": "removed"}


@router.put("/devices/me/push")
def save_push(body: PushSubscription, device: Device, request: Request):
    _run(request, devices.save_subscription, device["id"], body.model_dump())
    return {"alerts": True}


@router.delete("/devices/me/push")
def delete_push(device: Device, request: Request):
    _run(request, devices.save_subscription, device["id"], None)
    return {"alerts": False}


@router.get("/devices/me/calls")
def my_calls(device: Device, request: Request):
    from kavach.bank.scheduler import maybe_tick  # late import: the scheduler imports this module

    maybe_tick(request)
    return _run(request, devices.ringing_calls, device["customer_id"])


@router.get("/devices/me/statement")
def my_statement(device: Device, request: Request):
    """The account statement of the customer this phone is registered to, and nobody else's."""
    return _run(request, statement, device["customer_id"])


# --- Join the demo as yourself (invariant 6: consent, masked, deleted after 24 h) ---------------

PHONE_PATTERN = r"^\+[1-9]\d{7,14}$"  # international format, e.g. +919876543210
JOIN_LIMIT_PER_NUMBER, JOIN_LIMIT_PER_IP, JOIN_WINDOW = 3, 10, 3600


def normalize_phone(value: str) -> str:
    """Accept the ways people type Indian mobiles: 98765 43210, 919876543210, 0091…, +91-…"""
    digits = "".join(c for c in str(value) if c.isdigit())
    if str(value).strip().startswith("+"):
        return "+" + digits
    if digits.startswith("00"):
        return "+" + digits[2:]
    if len(digits) == 10:
        return "+91" + digits
    if len(digits) == 11 and digits.startswith("0"):
        return "+91" + digits[1:]
    if len(digits) == 12 and digits.startswith("91"):
        return "+" + digits
    return "+" + digits


class Participant(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    phone: str = Field(pattern=PHONE_PATTERN)
    language: Literal["hinglish", "hi", "ta", "te", "mr"]
    age: int = Field(ge=18, le=110)
    contact_name: str = Field(min_length=2, max_length=60)
    contact_phone: str = Field(pattern=PHONE_PATTERN)
    email: str | None = None  # optional: the code and alerts also go by email
    contact_email: str | None = None
    # Optional: what the account holder is to the contact ("your father Suresh" in their alert).
    relation_to_contact: Literal[tuple(alerts.RELATIONS)] | None = None
    consent: bool

    @field_validator("phone", "contact_phone", mode="before")
    @classmethod
    def international(cls, value):
        return normalize_phone(value) if isinstance(value, str) else value

    @field_validator("relation_to_contact", mode="before")
    @classmethod
    def relation_or_none(cls, value):
        return None if value == "" else value

    @field_validator("email", "contact_email", mode="before")
    @classmethod
    def email_or_none(cls, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str) or not alerts.valid_email(value.strip()):
            raise ValueError("Enter an email address like name@example.com, or leave it empty")
        return value.strip()


def _rate_limited(request: Request, key: str, limit: int) -> bool:
    log_ = request.app.state.join_attempts
    cutoff = time.time() - JOIN_WINDOW
    log_[key] = [t for t in log_.get(key, []) if t > cutoff]
    if len(log_[key]) >= limit:
        return True
    log_[key].append(time.time())
    return False


@router.get("/participants/info")
def participant_info(request: Request):
    settings = _settings(request)
    senders = request.app.state.senders
    whatsapp = next((s.name for s in senders if s.channel == "whatsapp"), None)
    if whatsapp == "meta":  # any message opens the 24-hour window
        phrase, number = "Hi", settings.meta_whatsapp_number
    elif whatsapp == "twilio":
        phrase = settings.twilio_join_phrase
        number = settings.twilio_whatsapp_from.removeprefix("whatsapp:")
    else:
        phrase, number = "", ""
    return {
        "channels": [s.channel for s in senders],
        "whatsapp_provider": whatsapp,
        "join_phrase": phrase,
        "whatsapp_number": number,
        "hours": settings.participant_hours,
    }


@router.post("/participants", status_code=201)
def join(body: Participant, request: Request):
    if not body.consent:
        raise HTTPException(status_code=422, detail="Please tick the consent box to join")
    if body.phone == body.contact_phone and not _settings(request).demo_mode:
        # Demo mode lets one phone play both roles (test WhatsApp senders reach few phones).
        raise HTTPException(status_code=422, detail="The trusted contact needs a different number")
    client = request.client.host if request.client else "unknown"
    if _rate_limited(request, f"ip:{client}", JOIN_LIMIT_PER_IP) or _rate_limited(
        request, f"n:{body.phone}", JOIN_LIMIT_PER_NUMBER
    ):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    settings = _settings(request)
    customer_id = _run(
        request,
        protect.create_participant,
        name=body.name.strip(),
        phone=body.phone,
        language=body.language,
        age=body.age,
        contact_name=body.contact_name.strip(),
        contact_phone=body.contact_phone,
        hours=settings.participant_hours,
        email=body.email,
        contact_email=body.contact_email,
        relation_to_contact=body.relation_to_contact,
    )
    result = _run(request, devices.start_registration, customer_id, request.app.state.keys.otp)
    sent = _send_code(request, result, customer_id)
    return {"customer_id": customer_id} | _public(result) | {"sent": sent}


@router.post("/calls/{call_id}/answer")
def answer(call_id: str, body: CallAnswer, device: Device, request: Request):
    return _run(request, devices.answer_call, call_id=call_id, device=device, answer=body.answer)


# --- Staff demo routes -------------------------------------------------------------------------


def _demo_only(request: Request) -> None:
    if not _settings(request).demo_mode:
        raise HTTPException(status_code=404, detail="Not found")


@router.get("/demo/sms")
def sms_inbox(staff: Staff, request: Request):
    _demo_only(request)
    return _run(request, devices.list_sms)


@router.post("/demo/call")
def call_now(body: RingRequest, staff: Staff, request: Request):
    _demo_only(request)
    transfer_id = _run(request, devices.latest_paused_transfer, body.customer_id)
    return ring_customer(request, body.customer_id, transfer_id)


@router.get("/demo/alerts")
def demo_alerts(staff: Staff, request: Request):
    _demo_only(request)
    providers = [s.name for s in request.app.state.senders]
    return {"providers": providers, "alerts": _run(request, protect.recent_alerts)}


@router.delete("/demo/devices")
def clear(staff: Staff, request: Request):
    _demo_only(request)
    return {"removed": _run(request, devices.clear_devices)}
