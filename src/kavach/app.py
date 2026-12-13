"""Kavach app service: mock core banking, consoles, customer app, voice gateway."""

import logging
import secrets
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from kavach import alerts, push
from kavach.bank import (
    agent_api,
    device_api,
    insights_api,
    security,
    staff_api,
    store,
    webhook_api,
)
from kavach.bank import api as bank_api
from kavach.config import Settings, get_settings, use_vertex_ai
from kavach.tracing import setup_tracing
from kavach.voice import gateway

log = logging.getLogger("kavach")

STATIC_DIR = Path(__file__).parent / "web" / "static"


# Every page loads scripts, styles and data only from this app, plus the two web-font services.
# No inline scripts: a script injected into a page (say, through a customer name) cannot run.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' https://api.fontshare.com https://fonts.googleapis.com",
        "font-src 'self' https://cdn.fontshare.com https://fonts.gstatic.com",
        "img-src 'self' data:",
        "connect-src 'self'",  # API calls and the voice WebSocket, same origin only
        "worker-src 'self'",
        "manifest-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",  # older browsers; frame-ancestors covers the rest
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",  # browsers ignore it over plain http
}


class RevalidatingStaticFiles(StaticFiles):
    """Browsers re-check every file on each load (a cheap 304 when unchanged), so a redeploy shows
    up at once instead of phones running yesterday's JavaScript or service worker."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    signing_key = settings.signing_key
    if not signing_key:
        if not settings.demo_mode:
            raise RuntimeError("KAVACH_SIGNING_KEY must be set outside demo mode")
        log.warning("KAVACH_SIGNING_KEY is not set: using a random key; sessions end on restart")
        signing_key = secrets.token_urlsafe(48)
    staff_password_hash = None
    if settings.demo_staff_password:
        staff_password_hash = security.hash_password(settings.demo_staff_password)
    else:
        log.warning("KAVACH_DEMO_STAFF_PASSWORD is not set: staff sign-in is disabled")
    store.init_db(
        settings.db_path, staff_password_hash, synthetic_history=settings.synthetic_history
    )

    # No /docs, /redoc or /openapi.json: a public map of every route helps an attacker, not a user.
    app = FastAPI(title="Kavach", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    app.state.settings = settings
    app.state.keys = security.Keys.from_signing_key(signing_key)
    app.state.staff_password_hash = staff_password_hash
    app.state.login_failures = {}
    app.state.senders = alerts.senders_from_settings(settings)
    app.state.join_attempts = {}
    app.state.last_tick = 0.0
    app.state.push_sender = None
    app.state.live_session_factory = gateway.adk_session_factory
    app.state.vapid_public_key = None
    if settings.vapid_private_key:
        app.state.push_sender = push.WebPushSender(settings.vapid_private_key)
        app.state.vapid_public_key = push.public_key_from_private(settings.vapid_private_key)
    else:
        log.warning("KAVACH_VAPID_PRIVATE_KEY is not set: push notifications are off")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "kavach-app"}

    @app.get("/api/config")
    def public_config() -> dict:
        return {
            "demo_mode": settings.demo_mode,
            "callback_number": settings.callback_number_display,
        }

    app.include_router(bank_api.router)
    app.include_router(staff_api.router)
    app.include_router(agent_api.router)
    app.include_router(insights_api.router)
    app.include_router(device_api.router)
    app.include_router(webhook_api.router)
    app.include_router(gateway.router)
    app.mount("/", RevalidatingStaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    settings = get_settings()
    use_vertex_ai(settings)
    setup_tracing(settings, "kavach-app")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
