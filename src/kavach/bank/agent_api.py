"""Read-only API for the back-office agent (ticket 12): cases, one case, the daily digest and the
scam-trend brief.

The agent sends `Authorization: Bearer <credential>`, a token signed with the agent key (its own
purpose, so no staff session, confirmation token or device cookie is accepted here, and this
credential is accepted nowhere else). Every route is a GET: the agent can read cases, never act
on one (invariant 1). Each read is written to the audit log with the agent's role.

Mint a credential with `kavach-agent-token` (scripts/deploy-agent.sh pipes it straight into
Secret Manager; it is never printed to a terminal).
"""

import argparse
import sys
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request

from kavach.bank import back_office, security, store
from kavach.bank.service import BankError, audit
from kavach.config import Settings, get_settings

router = APIRouter(prefix="/api/agent")

BACK_OFFICE = "back_office_agent"


def current_agent(request: Request, authorization: Annotated[str, Header()] = "") -> dict:
    """The agent behind a request: a valid, unexpired back-office credential, or 401."""
    scheme, _, token = authorization.partition(" ")
    payload = (
        security.unsign(token, request.app.state.keys.agent)
        if scheme.lower() == "bearer" and token
        else None
    )
    if payload is None or payload.get("typ") != "agent" or payload.get("role") != BACK_OFFICE:
        raise HTTPException(
            status_code=401,
            detail="Back-office agent credential required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "type": "agent",
        "id": BACK_OFFICE,
        "name": "Kavach back-office agent",
        "role": BACK_OFFICE,
    }


Agent = Annotated[dict, Depends(current_agent)]


def _read(request: Request, agent: dict, what: str, fn, **kwargs):
    """Run one read-only view and audit that the agent read it."""
    settings: Settings = request.app.state.settings
    try:
        with store.connect(settings.db_path) as conn:
            result = fn(conn, **kwargs)
            audit(conn, actor=agent, action="agent_read", detail={"view": what, **kwargs})
            return result
    except BankError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("/cases")
def cases(
    request: Request,
    agent: Agent,
    day: Annotated[str, Query(max_length=10)] = "today",
    state: Annotated[str, Query(max_length=10)] = "all",
):
    """Cases opened on one day in India (today, yesterday or YYYY-MM-DD), by state group."""
    return _read(request, agent, "cases", back_office.list_cases, day=day, state=state)


@router.get("/cases/{case_id}")
def case(request: Request, agent: Agent, case_id: Annotated[str, Path(max_length=40)]):
    return _read(request, agent, "case", back_office.get_case, case_id=case_id)


@router.get("/digest")
def digest(request: Request, agent: Agent, day: Annotated[str, Query(max_length=10)] = "today"):
    return _read(request, agent, "digest", back_office.daily_digest, day=day)


@router.get("/trends")
def trends(request: Request, agent: Agent, days: Annotated[int, Query(ge=1, le=90)] = 7):
    return _read(request, agent, "trends", back_office.scam_trends, days=days)


def mint_token_cli() -> None:
    """Write a back-office agent credential to stdout, for piping into Secret Manager."""
    parser = argparse.ArgumentParser(description=mint_token_cli.__doc__)
    parser.add_argument("--days", type=int, default=30, help="valid for this many days (1-90)")
    args = parser.parse_args()
    if not 1 <= args.days <= 90:
        parser.error("--days must be between 1 and 90")
    settings = get_settings()
    if not settings.signing_key:
        sys.exit("KAVACH_SIGNING_KEY is not set: the app would not accept this credential")
    if sys.stdout.isatty():
        sys.exit("Refusing to print a credential to a terminal: pipe it into Secret Manager")
    keys = security.Keys.from_signing_key(settings.signing_key)
    sys.stdout.write(security.agent_credential(keys, BACK_OFFICE, args.days))
