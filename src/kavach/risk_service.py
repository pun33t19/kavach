"""The Risk Specialist service. Ticket 04 turns this into an ADK agent served over A2A."""

import uvicorn
from fastapi import FastAPI

from kavach.config import get_settings


def create_app() -> FastAPI:
    app = FastAPI(title="Kavach Risk Specialist", version="0.1.0")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "kavach-risk"}

    return app


def main() -> None:
    settings = get_settings()
    uvicorn.run(create_app(), host=settings.host, port=settings.risk_port)
