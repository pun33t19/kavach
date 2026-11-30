import pytest
from fastapi.testclient import TestClient

from kavach.app import create_app
from kavach.config import Settings


def make_settings(tmp_path, **overrides) -> Settings:
    return Settings(
        _env_file=None,
        db_path=str(tmp_path / "kavach.db"),
        signing_key="test-signing-key-not-secret",
        **overrides,
    )


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(make_settings(tmp_path)))


@pytest.fixture
def client_factory(tmp_path):
    def factory(**overrides):
        return TestClient(create_app(make_settings(tmp_path, **overrides)))

    return factory
