"""Insights and the morning digest over HTTP.

GET  /api/staff/insights?period=weeks|months|years   any signed-in staff member
GET  /api/staff/digest                                the latest morning digest (or null)
POST /api/staff/digest                                make yesterday's digest now (audited)
POST /api/jobs/morning-digest                         Cloud Scheduler, 9:00 India time; also
                                                      deletes participants whose 24 hours are up

Everything here reads and counts; nothing touches a transfer, a case or a hold. The job route takes
only a Google-signed identity token for the configured scheduler service account, with the
audience digest.AUDIENCE.
"""

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from kavach.bank import digest, insights, protect, store
from kavach.bank.service import audit
from kavach.bank.staff_api import Staff
from kavach.config import Settings

router = APIRouter()
SCHEDULER = {"type": "system", "id": "scheduler", "name": "Cloud Scheduler", "role": None}


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _db(request: Request, fn, *args, **kwargs):
    with store.connect(_settings(request).db_path) as conn:
        return fn(conn, *args, **kwargs)


@router.get("/api/staff/insights")
def get_insights(
    staff: Staff,
    request: Request,
    period: Literal["weeks", "months", "years"] = Query("weeks"),
):
    return _db(request, insights.insights, period)


@router.get("/api/staff/digest")
def get_digest(staff: Staff, request: Request):
    return {"digest": _db(request, digest.latest)}


async def _make(request: Request, actor: dict) -> dict:
    day = digest.yesterday()
    numbers = _db(request, insights.day_numbers, day)
    summary = await digest.summarise(_settings(request), numbers)

    def save(conn):
        made = digest.save(conn, numbers, summary, actor["name"])  # shown on the card
        audit(conn, actor=actor, action="digest_made", detail={"day": numbers["day"]})
        return made

    return {"digest": _db(request, save)}


@router.post("/api/staff/digest")
async def make_digest(staff: Staff, request: Request):
    return await _make(request, staff)


def _verify(token: str, audience: str) -> dict:
    """The claims of a Google-signed identity token (fetches Google's public keys, cached)."""
    import google.auth.transport.requests
    import google.oauth2.id_token

    return google.oauth2.id_token.verify_oauth2_token(
        token, google.auth.transport.requests.Request(), audience=audience
    )


@router.post("/api/jobs/morning-digest")
async def scheduled_digest(request: Request):
    account = _settings(request).scheduler_service_account
    if not account:
        raise HTTPException(status_code=404, detail="Not found")
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Identity token required")
    try:
        claims = await asyncio.to_thread(_verify, token, digest.AUDIENCE)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid identity token") from exc
    if claims.get("email") != account or not claims.get("email_verified"):
        raise HTTPException(status_code=403, detail="Not the scheduler")
    # Deletion normally rides on polling; this daily run covers quiet days (invariant 6).
    _db(request, protect.purge_participants)
    return await _make(request, SCHEDULER)
