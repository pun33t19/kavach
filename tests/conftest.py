import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from kavach.app import create_app
from kavach.config import Settings

TEST_SIGNING_KEY = "test-signing-key-not-secret"
STAFF_PASSWORD = "test-staff-password-not-secret"


def make_settings(tmp_path, **overrides) -> Settings:
    defaults = {
        "db_path": str(tmp_path / "kavach.db"),
        "signing_key": TEST_SIGNING_KEY,
        "demo_staff_password": STAFF_PASSWORD,
        "synthetic_history": False,  # tests/test_insights.py turns it on
    }
    return Settings(_env_file=None, **(defaults | overrides))


def api_routes(app) -> list[APIRoute]:
    """Every API route, including those of included routers. FastAPI 0.165 wraps an included
    router in one entry of `app.routes`, so a plain loop over `app.routes` misses them. (Our
    routers carry their prefix themselves and are included without one.)"""
    routes, pending = [], list(app.routes)
    while pending:
        route = pending.pop(0)
        if isinstance(route, APIRoute):
            routes.append(route)
        elif hasattr(route, "original_router"):
            pending.extend(route.original_router.routes)
    return routes


def sign_in(client: TestClient, username: str) -> TestClient:
    response = client.post(
        "/api/staff/login", json={"username": username, "password": STAFF_PASSWORD}
    )
    assert response.status_code == 200, response.text
    return client


@pytest.fixture
def app(tmp_path):
    return create_app(make_settings(tmp_path))


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def staff_client(app):
    """Return a new client for `app`, signed in as the given username (teller/manager/fraudops)."""

    def factory(username: str) -> TestClient:
        return sign_in(TestClient(app), username)

    return factory


@pytest.fixture
def client_factory(tmp_path):
    def factory(**overrides):
        return TestClient(create_app(make_settings(tmp_path, **overrides)))

    return factory
