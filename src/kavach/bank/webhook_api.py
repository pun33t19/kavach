"""Delivery status from Meta's WhatsApp Cloud API, pushed to a public webhook.

Meta calls this URL, not a person, so there is no sign-in. Instead:
- setting it up (GET) needs the verify token we gave Meta;
- every update (POST) must carry Meta's HMAC-SHA256 signature of the exact body, made with the app
  secret. Unsigned or wrongly signed requests are refused before the body is read as JSON.

Only delivery statuses of messages we sent are used. Incoming messages (people sending "Hi") hold
phone numbers and text: they are ignored, never stored and never logged.
"""

import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

from kavach import alerts
from kavach.bank import protect, store

log = logging.getLogger("kavach.webhook")
router = APIRouter(prefix="/api/whatsapp")
MAX_BODY_BYTES = 4 * 1024 * 1024  # Meta sends at most 3 MB


def _settings(request: Request):
    return request.app.state.settings


@router.get("/webhook")
def verify(request: Request):
    """Meta's one-time check when the webhook URL is saved in its dashboard."""
    expected = _settings(request).meta_verify_token
    if not expected:
        raise HTTPException(status_code=404)
    q = request.query_params
    token = q.get("hub.verify_token", "")
    if q.get("hub.mode") != "subscribe" or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=403)
    return PlainTextResponse(q.get("hub.challenge", "")[:200])


def signature_ok(secret: str, body: bytes, header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


def statuses(payload: dict, phone_number_id: str) -> list[tuple[str, str, int | None]]:
    """(message id, status, error code) for our number's delivery statuses; nothing else."""
    found = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            if change.get("field") != "messages":
                continue
            if (value.get("metadata") or {}).get("phone_number_id") != phone_number_id:
                continue
            for s in value.get("statuses") or []:
                errors = s.get("errors") or [{}]
                if s.get("id") and s.get("status"):
                    found.append((s["id"], s["status"], errors[0].get("code")))
    return found


@router.post("/webhook")
async def receive(request: Request):
    settings = _settings(request)
    if not settings.meta_app_secret:
        raise HTTPException(status_code=404)
    length = request.headers.get("content-length", "0")
    if not length.isdigit() or int(length) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413)
    body = await request.body()
    signature = request.headers.get("x-hub-signature-256", "")
    if len(body) > MAX_BODY_BYTES or not signature_ok(settings.meta_app_secret, body, signature):
        raise HTTPException(status_code=403)
    try:
        payload = json.loads(body)
        updates = statuses(payload, settings.meta_phone_number_id)
    except (ValueError, AttributeError, TypeError):
        # Signed by Meta but not what we expect: acknowledge, or Meta retries it for 7 days.
        log.warning("Ignored a WhatsApp webhook we could not read")
        return {"ok": True}
    changed = 0
    with store.connect(settings.db_path) as conn:
        for message_id, status, code in updates:
            error = alerts.explain(code, "Meta") if status == "failed" else None
            changed += protect.apply_delivery_status(conn, "meta", message_id, status, error)
    return {"ok": True, "updated": changed}
