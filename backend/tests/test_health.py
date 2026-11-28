from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True


def test_fixtures_endpoints() -> None:
    for name in ("check_in_progress", "check_submitted", "eval_latest"):
        response = client.get(f"/fixtures/{name}")
        assert response.status_code == 200, f"Failed for {name}: {response.text}"
