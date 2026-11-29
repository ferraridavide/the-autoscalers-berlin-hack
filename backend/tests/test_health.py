from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import app, create_app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body == {"ok": True, "service": "remote-site-check"}
    assert "db_path" not in body
    assert "media_dir" not in body
    assert "telemetry" not in body


def test_health_details_requires_auth(tmp_path: Path) -> None:
    protected_app = create_app(
        settings=Settings(
            data_dir=tmp_path,
            db_path=tmp_path / "app.db",
            media_dir=tmp_path / "media",
            auto_enrich_property=False,
            auth_required=True,
            backoffice_allowed_phones=("+4915100001234",),
        ),
        property_service=None,
    )
    with TestClient(protected_app) as auth_client:
        assert auth_client.get("/api/v1/health/details").status_code == 401
        user, _ = protected_app.state.container.store.upsert_user_on_login("+4915100001234")
        raw_token, _ = protected_app.state.container.store.create_user_session(user.user_id)
        resp = auth_client.get(
            "/api/v1/health/details",
            headers={"Authorization": f"Bearer {raw_token}"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert "db_path" in body
        assert "telemetry" in body


def test_fixtures_endpoints() -> None:
    for name in ("check_in_progress", "check_submitted", "eval_latest"):
        response = client.get(f"/fixtures/{name}")
        assert response.status_code == 200, f"Failed for {name}: {response.text}"


def test_cors_rejects_untrusted_origin_and_allows_configured_origins(
    tmp_path: Path, monkeypatch
) -> None:
    # Untrusted origin must NOT receive Access-Control-Allow-Origin
    evil_resp = client.get("/health", headers={"Origin": "https://evil.example"})
    assert evil_resp.status_code == 200
    assert "access-control-allow-origin" not in evil_resp.headers

    # Local dev frontend origin is explicitly allowed with credentials
    local_resp = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert local_resp.status_code == 200
    assert local_resp.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert local_resp.headers.get("access-control-allow-credentials") == "true"

    # Custom CORS_ALLOW_ORIGINS strips wildcard '*' so arbitrary origins stay blocked
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "https://app.reonic.example/, *")
    custom_settings = Settings.from_env(data_dir=tmp_path)
    assert custom_settings.cors_allow_origins == ("https://app.reonic.example",)
    custom_app = create_app(settings=custom_settings, property_service=None)
    with TestClient(custom_app) as custom_client:
        ok_resp = custom_client.get("/health", headers={"Origin": "https://app.reonic.example"})
        assert ok_resp.headers.get("access-control-allow-origin") == "https://app.reonic.example"
        bad_resp = custom_client.get("/health", headers={"Origin": "https://attacker.example"})
        assert "access-control-allow-origin" not in bad_resp.headers
