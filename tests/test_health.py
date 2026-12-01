from fastapi.testclient import TestClient

from kavach import risk_service


def test_app_health(client):
    assert client.get("/health").json() == {"status": "ok", "service": "kavach-app"}


def test_app_serves_home_page(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Kavach" in response.text


def test_risk_service_health():
    client = TestClient(risk_service.create_app())
    assert client.get("/health").json() == {"status": "ok", "service": "kavach-risk"}


def test_static_files_are_revalidated_on_every_load(client):
    response = client.get("/customer/customer.js")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    again = client.get("/customer/customer.js", headers={"If-None-Match": response.headers["etag"]})
    assert again.status_code == 304
