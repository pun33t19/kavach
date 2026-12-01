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

from kavach import push
from kavach.bank import devices, security, store
from kavach.bank.service import BankError, get_customer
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


@router.post("/devices/start")
def start(body: StartRegistration, request: Request):
    return _run(request, devices.start_registration, body.customer_id, request.app.state.keys.otp)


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
    return _run(request, devices.ringing_calls, device["customer_id"])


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


@router.delete("/demo/devices")
def clear(staff: Staff, request: Request):
    _demo_only(request)
    return {"removed": _run(request, devices.clear_devices)}
