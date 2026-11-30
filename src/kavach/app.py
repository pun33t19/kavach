"""Kavach app service: mock core banking, consoles, customer app, voice gateway."""

from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from kavach.bank import api as bank_api
from kavach.bank import store
from kavach.config import Settings, get_settings

STATIC_DIR = Path(__file__).parent / "web" / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    store.init_db(settings.db_path)

    app = FastAPI(title="Kavach", version="0.1.0")
    app.state.settings = settings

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
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


def main() -> None:
    settings = get_settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
