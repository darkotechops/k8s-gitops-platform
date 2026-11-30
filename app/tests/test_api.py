from fastapi.testclient import TestClient

from shortener.main import app

client = TestClient(app)


def test_health_and_readiness():
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"


def test_create_and_follow_link():
    created = client.post("/links", json={"url": "https://example.com/docs"})
    assert created.status_code == 201
    code = created.json()["code"]
    assert len(code) == 7

    lookup = client.get(f"/links/{code}")
    assert lookup.json()["url"] == "https://example.com/docs"

    redirect = client.get(f"/{code}", follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers["location"] == "https://example.com/docs"


def test_invalid_url_is_rejected():
    assert client.post("/links", json={"url": "not-a-url"}).status_code == 422


def test_unknown_code_returns_404():
    assert client.get("/links/doesnotexist").status_code == 404
    assert client.get("/doesnotexist", follow_redirects=False).status_code == 404


def test_metrics_are_exposed():
    client.get("/healthz")
    body = client.get("/metrics").text
    assert "http_requests_total" in body
    assert 'route="/healthz"' in body
    assert "http_request_duration_seconds_bucket" in body
