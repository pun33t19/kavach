"""App-side client for the Risk Specialist, over A2A.

The app does not trust the network reply blindly: it re-runs the schema check, the citation guard
and the level rule on whatever comes back. Any failure (service down, bad reply, guard failure)
becomes an "escalated" assessment, so an outage can never clear a check.
"""

import asyncio
import logging
import uuid

import httpx
from a2a.client import ClientConfig, create_client
from a2a.types import Message, Part, Role, SendMessageRequest
from pydantic import ValidationError

from kavach.config import Settings
from kavach.risk.assessment import (
    AssessmentRequest,
    ModelAssessment,
    RiskAssessment,
    escalated,
    finalize,
    guard,
)

log = logging.getLogger("kavach.risk_client")
TIMEOUT_SECONDS = 90


def _identity_token(audience: str) -> str:
    """A Google-signed identity token for calling a private Cloud Run service (from the metadata
    server on Cloud Run). Imported lazily: only needed for HTTPS targets."""
    import google.auth.transport.requests
    import google.oauth2.id_token

    return google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), audience)


async def _auth_headers(url: str) -> dict[str, str]:
    if not url.startswith("https://"):
        return {}  # local or Docker network: no auth layer in front of the service
    token = await asyncio.to_thread(_identity_token, url.rstrip("/"))
    return {"Authorization": f"Bearer {token}"}


def _texts(response) -> list[str]:
    """All text parts in one A2A stream response (task, message, status or artifact update)."""
    parts = []
    kind = response.WhichOneof("payload") if hasattr(response, "WhichOneof") else None
    if kind == "task":
        for artifact in response.task.artifacts:
            parts.extend(artifact.parts)
        parts.extend(response.task.status.message.parts)
    elif kind == "message":
        parts.extend(response.message.parts)
    elif kind == "artifact_update":
        parts.extend(response.artifact_update.artifact.parts)
    elif kind == "status_update":
        parts.extend(response.status_update.status.message.parts)
    return [p.text for p in parts if p.text]


def _last_assessment(texts: list[str]) -> RiskAssessment | None:
    for text in reversed(texts):
        try:
            return RiskAssessment.model_validate_json(text)
        except ValidationError:
            continue
    return None


def recheck(
    result: RiskAssessment, request: AssessmentRequest, settings: Settings
) -> RiskAssessment:
    """Re-run the guard and the level rule locally: the app never takes the remote level on
    trust."""
    if result.status != "ok" or result.score is None or result.emotion_cue is None:
        return result if result.status == "escalated" else escalated(result.attempts, ["bad reply"])
    model = ModelAssessment(
        score=result.score,
        signals=result.signals,
        staff_prompt=result.staff_prompt,
        emotion_cue=result.emotion_cue,
    )
    errors = guard(model, request)
    if errors:
        return escalated(result.attempts, [f"app re-check: {e}" for e in errors])
    return finalize(
        model,
        attempts=result.attempts,
        high=settings.risk_high_threshold,
        medium=settings.risk_medium_threshold,
    )


HEDGE_AFTER_SECONDS = 6.0


async def assess(
    request: AssessmentRequest, settings: Settings, *, httpx_client: httpx.AsyncClient | None = None
) -> RiskAssessment:
    """Ask the Risk Specialist, with a hedge against slow model responses.

    Gemini's latency has a long tail (seconds usually, a minute occasionally). If no answer arrives
    within HEDGE_AFTER_SECONDS, a second identical request starts; the first verified answer wins
    and the other is cancelled. Always returns an assessment; failures come back as escalated.
    """
    if httpx_client is not None:  # tests: one in-process transport, no hedging
        return await _assess_once(request, settings, httpx_client=httpx_client)
    first = asyncio.create_task(_assess_once(request, settings))
    done, _ = await asyncio.wait({first}, timeout=HEDGE_AFTER_SECONDS)
    if done:
        return first.result()
    second = asyncio.create_task(_assess_once(request, settings))
    pending = {first, second}
    fallback = None
    while pending:
        done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            result = task.result()
            if result.status == "ok":
                for other in pending:
                    other.cancel()
                return result
            fallback = result
    return fallback


async def _assess_once(
    request: AssessmentRequest, settings: Settings, *, httpx_client: httpx.AsyncClient | None = None
) -> RiskAssessment:
    """One A2A call. Always returns an assessment; failures come back as escalated."""
    url = settings.risk_agent_url
    try:
        headers = await _auth_headers(url)
        owns_client = httpx_client is None
        http = httpx_client or httpx.AsyncClient(timeout=TIMEOUT_SECONDS)
        http.headers.update(headers)
        try:
            client = await create_client(
                url, client_config=ClientConfig(streaming=False, httpx_client=http)
            )
            message = Message(
                message_id=uuid.uuid4().hex,
                role=Role.ROLE_USER,
                parts=[Part(text=request.model_dump_json())],
            )
            texts: list[str] = []
            async for response in client.send_message(SendMessageRequest(message=message)):
                texts.extend(_texts(response))
        finally:
            if owns_client:
                await http.aclose()
    except Exception as exc:  # network, auth or protocol failure: fail safe
        log.warning("Risk Specialist call failed: %s", type(exc).__name__)
        return escalated(0, [f"risk service unavailable ({type(exc).__name__})"])
    result = _last_assessment(texts)
    if result is None:
        return escalated(0, ["risk service reply had no assessment"])
    return recheck(result, request, settings)
