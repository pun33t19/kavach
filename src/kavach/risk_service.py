"""The Risk Specialist service: the ADK agent served over A2A, plus /health.

ADK's `to_a2a` builds the A2A server and the agent card (/.well-known/agent-card.json). The card
advertises KAVACH_RISK_AGENT_URL, the address other services use to reach this one (locally
http://localhost:8081, in Docker http://risk:8081, on Cloud Run the service's HTTPS URL).
"""

from urllib.parse import urlsplit

import uvicorn
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from kavach.config import Settings, get_settings, use_vertex_ai
from kavach.risk.agent import build_agent
from kavach.tracing import setup_tracing


async def health(_request) -> JSONResponse:
    return JSONResponse({"status": "ok", "service": "kavach-risk"})


def create_app(settings: Settings | None = None, model=None) -> Starlette:
    settings = settings or get_settings()
    agent = build_agent(
        model or settings.flash_model,
        high=settings.risk_high_threshold,
        medium=settings.risk_medium_threshold,
        thinking_budget=None
        if settings.risk_thinking_budget < 0
        else settings.risk_thinking_budget,
    )
    url = urlsplit(settings.risk_agent_url)
    app = to_a2a(
        agent,
        host=url.hostname or "localhost",
        port=url.port or (443 if url.scheme == "https" else 80),
        protocol=url.scheme or "http",
    )
    app.router.routes.append(Route("/health", health))
    return app


def main() -> None:
    settings = get_settings()
    use_vertex_ai(settings)
    setup_tracing(settings, "kavach-risk")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.risk_port)
