import pytest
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
    }
    return Settings(_env_file=None, **(defaults | overrides))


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
