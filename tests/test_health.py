from fastapi.testclient import TestClient

from kavach import app as kavach_app
from kavach import risk_service


def test_app_health():
    client = TestClient(kavach_app.create_app())
    assert client.get("/health").json() == {"status": "ok", "service": "kavach-app"}


def test_app_serves_home_page():
    client = TestClient(kavach_app.create_app())
    response = client.get("/")
    assert response.status_code == 200
    assert "Kavach" in response.text


def test_risk_service_health():
    client = TestClient(risk_service.create_app())
    assert client.get("/health").json() == {"status": "ok", "service": "kavach-risk"}
