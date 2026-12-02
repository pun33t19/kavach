"""Staff console API: sign-in, case queue, case card, confirmation tokens, hold and release.

Every route except /login depends on `current_staff`, which accepts only a signed session cookie
for a seeded staff member whose role (checked against the database, not just the cookie) is a
staff role. Agent roles and the customer app have no session, so they cannot reach any of this.
"""

import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from kavach import risk_client
from kavach.bank import holds, security, store
from kavach.bank.service import BankError, audit, get_customer, get_transfer
from kavach.config import Settings
from kavach.risk.assessment import AssessmentRequest, Turn

router = APIRouter(prefix="/api/staff")

SESSION_COOKIE = "kavach_staff"
MAX_LOGIN_FAILURES = 5
LOGIN_WINDOW_SECONDS = 300


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _keys(request: Request) -> security.Keys:
    return request.app.state.keys


def _run(request: Request, fn, *args, **kwargs):
    try:
        with store.connect(_settings(request).db_path) as conn:
            return fn(conn, *args, **kwargs)
    except BankError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


def current_staff(request: Request) -> dict:
    """The signed-in staff member, re-read from the database on every request."""
    raw = request.cookies.get(SESSION_COOKIE)
    payload = security.unsign(raw, _keys(request).session) if raw else None
    if (
        payload is None
        or payload.get("typ") != "session"
        or payload.get("role") not in security.STAFF_ROLES
    ):
        raise HTTPException(status_code=401, detail="Staff sign-in required")
    staff = _run(request, holds.get_staff, payload.get("sub", ""))
    if staff is None or staff["role"] != payload["role"] or not staff["password_hash"]:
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


def _recent_failures(request: Request, username: str) -> list[float]:
    failures = request.app.state.login_failures
    cutoff = time.time() - LOGIN_WINDOW_SECONDS
    failures[username] = [t for t in failures.get(username, []) if t > cutoff]
    return failures[username]


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    staff = _run(request, holds.find_staff_by_username, body.username.strip().lower())
    if (
        staff is not None
        and len(_recent_failures(request, staff["username"])) >= MAX_LOGIN_FAILURES
    ):
        raise HTTPException(status_code=429, detail="Too many failed sign-ins. Try again later.")
    if staff is None or not security.verify_password(body.password, staff["password_hash"]):
        if staff is not None:  # only known usernames are tracked, so memory stays bounded
            _recent_failures(request, staff["username"]).append(time.time())
        raise HTTPException(status_code=401, detail="Wrong username or password")
    request.app.state.login_failures.pop(staff["username"], None)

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
    _run(request, audit, actor=staff | {"type": "staff"}, action="signed_in")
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
    return _run(request, holds.list_cases)


@router.get("/cases/{case_id}")
def case(case_id: str, staff: Staff, request: Request):
    return _run(request, holds.get_case, case_id)


@router.post("/cases/{case_id}/tokens", status_code=201)
def mint_token(case_id: str, body: TokenRequest, staff: Staff, request: Request):
    ttl = _settings(request).confirmation_token_seconds
    token = _run(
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
    return _run(
        request,
        holds.place_hold,
        staff=staff,
        case_id=case_id,
        token=body.token,
        key=_keys(request).confirm,
    )


@router.post("/cases/{case_id}/release")
def release(case_id: str, body: ReleaseRequest, staff: Staff, request: Request):
    return _run(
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
    return _run(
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
        t = _run(request, get_transfer, body.transfer_id)
        customer = _run(request, get_customer, t["customer_id"])
        transfer = {k: t[k] for k in ("kind", "entry_point", "amount", "flag_reasons")}
        language = body.language or customer["language"]
    assessment_request = AssessmentRequest(
        language=language, transfer=transfer, transcript=body.transcript
    )
    result = await risk_client.assess(assessment_request, _settings(request))
    return result.model_dump() | {"can_clear": result.can_clear}
