"""HTTP API for the mock core banking system (customer app and demo panel).

Customer endpoints take the customer id in the path because the customer app is a demo surface with
no login (a known gap, documented in docs/learn/03-staff-signoff.md). They can create transfers and
answer the pause screen, never touch holds or cases. Staff routes live in staff_api.py.
"""

from dataclasses import fields
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from kavach.alerts import mask
from kavach.bank import checks, service, store
from kavach.bank.device_api import ring_customer
from kavach.bank.rules import Thresholds
from kavach.bank.staff_api import Staff
from kavach.config import Settings

router = APIRouter(prefix="/api")


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


def thresholds_of(settings: Settings) -> Thresholds:
    """Every threshold is configuration: KAVACH_RULE_<NAME> sets Thresholds.<name>."""
    return Thresholds(**{f.name: getattr(settings, f"rule_{f.name}") for f in fields(Thresholds)})


def run(request: Request, fn, *args, **kwargs):
    """Run one bank operation in one DB transaction and map BankError to an HTTP error."""
    try:
        with store.connect(settings_of(request).db_path) as conn:
            return fn(conn, *args, **kwargs)
    except service.BankError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


class NewPayee(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["bank", "upi"]
    identifier: str = Field(min_length=3, max_length=80)


class NewTransfer(BaseModel):
    customer_id: str
    entry_point: Literal["app", "branch", "upi"]
    kind: Literal["fd_closure", "bank_transfer", "upi"]
    amount: int | None = Field(default=None, gt=0)
    payee_id: str | None = None
    fd_id: str | None = None


class PauseAnswer(BaseModel):
    answer: Literal["yes", "no"]


@router.get("/customers")
def list_customers(request: Request):
    return run(request, service.list_customers)


@router.get("/customers/{customer_id}")
def get_customer(customer_id: str, request: Request):
    """Phone numbers are masked: this demo endpoint has no customer login (known gap)."""
    customer = run(request, service.get_customer, customer_id)
    for key in ("phone", "trusted_contact_phone", "email", "trusted_contact_email"):
        if customer.get(key):
            customer[key] = mask(customer[key])
    customer.pop("expires_at", None)
    return customer


@router.post("/customers/{customer_id}/payees", status_code=201)
def add_payee(customer_id: str, body: NewPayee, request: Request):
    return run(request, service.add_payee, customer_id, body.name, body.kind, body.identifier)


@router.post("/transfers", status_code=201)
def create_transfer(body: NewTransfer, request: Request):
    settings = settings_of(request)
    transfer = run(
        request,
        service.create_transfer,
        customer_id=body.customer_id,
        entry_point=body.entry_point,
        kind=body.kind,
        amount=body.amount,
        payee_id=body.payee_id,
        fd_id=body.fd_id,
        thresholds=thresholds_of(settings),
    )
    return _after_transfer(request, transfer)


def _after_transfer(request: Request, transfer: dict) -> dict:
    settings = settings_of(request)
    transfer.pop("case_id", None)  # staff-side detail
    transfer["callback_number"] = settings.callback_number_display
    if transfer["state"] == "declined_pending_verify":
        run(request, service.notify_upi_declined, transfer, settings.callback_number_display)
    # The bank calls back on the customer's registered phone. A branch customer is already at the
    # counter with a teller, so only app and UPI transfers ring the phone.
    if transfer["state"] in PAUSED_STATES and transfer["entry_point"] in ("app", "upi"):
        transfer["call_id"] = ring_customer(request, transfer["customer_id"], transfer["id"])[
            "call"
        ]["id"]
    return transfer


PAUSED_STATES = ("cooling_off", "declined_pending_verify")


class UpiPayment(BaseModel):
    """A UPI debit request as the bank receives it from any UPI app (the customer app stands in)."""

    customer_id: str
    upi_id: str = Field(min_length=3, max_length=100)
    amount: int = Field(gt=0, le=service.UPI_LIMIT)
    name: str | None = Field(default=None, max_length=80)  # as the UPI app shows the payee


@router.post("/upi/payments", status_code=201)
def pay_upi(body: UpiPayment, request: Request):
    transfer = run(
        request,
        service.pay_upi,
        customer_id=body.customer_id,
        upi_id=body.upi_id,
        amount=body.amount,
        name=body.name,
        thresholds=thresholds_of(settings_of(request)),
    )
    return _after_transfer(request, transfer)


@router.get("/transfers/{transfer_id}")
def get_transfer(transfer_id: str, request: Request):
    transfer = run(request, service.get_transfer, transfer_id)
    transfer["callback_number"] = settings_of(request).callback_number_display
    return transfer


@router.post("/transfers/{transfer_id}/pause-answer")
def pause_answer(transfer_id: str, body: PauseAnswer, request: Request):
    return run(request, checks.record_pause_answer, transfer_id, body.answer)


class UpiHistory(BaseModel):
    customer_id: str
    pattern: Literal["max_size", "rapid_repeat"]


@router.post("/demo/upi-history", status_code=201)
def demo_upi_history(body: UpiHistory, request: Request, staff: Staff):
    """Demo only: earlier UPI payments, so the time-based rules can be shown live on stage."""
    if not settings_of(request).demo_mode:
        raise HTTPException(status_code=404, detail="Not found")
    return run(request, service.seed_upi_history, body.customer_id, body.pattern)


@router.post("/demo/reset")
def demo_reset(request: Request, staff: Staff):
    """Wipe and reseed. Needs a signed-in staff member, so a stranger cannot wipe a live demo."""
    settings = settings_of(request)
    if not settings.demo_mode:
        raise HTTPException(status_code=404, detail="Not found")
    store.reset_db(
        settings.db_path,
        request.app.state.staff_password_hash,
        synthetic_history=settings.synthetic_history,
    )
    return {"status": "reset"}
