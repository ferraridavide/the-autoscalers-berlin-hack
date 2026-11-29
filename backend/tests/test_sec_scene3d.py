"""Security regression tests for 3DGS webhook authentication and GCS URI authorization."""

from __future__ import annotations

import hmac as hmac_mod
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.scene3d import (
    Scene3DAuthError,
    Scene3DService,
    Scene3DUnavailableError,
    Scene3DValidationError,
    Scene3DWebhookPayload,
)

EXPECTED_SCENES_BUCKET = "sitecheck-scenes-prod"
EXPECTED_RAW_BUCKET = "sitecheck-raw-prod"
WEBHOOK_SECRET = "s3d-prod-secret-token-9f3a"


def _clear_gcp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "GCP_PROJECT_ID",
        "GCP_REGION",
        "GCP_3DGS_RAW_BUCKET",
        "GCP_3DGS_SCENES_BUCKET",
        "GCP_3DGS_JOB_NAME",
        "GCP_3DGS_SIGNING_SA",
        "GCP_3DGS_WEBHOOK_URL",
        "GCP_3DGS_WEBHOOK_SECRET",
    ):
        monkeypatch.setenv(var, "")


def _make_client(tmp_path: Path) -> TestClient:
    base_settings = Settings.from_env(data_dir=tmp_path)
    settings = Settings(
        data_dir=base_settings.data_dir,
        db_path=base_settings.db_path,
        media_dir=base_settings.media_dir,
        auth_required=False,
    )
    app = create_app(settings=settings, property_service=None)
    app.state.scene3d_service = Scene3DService(
        state_dir=settings.data_dir,
        demo_step_delay=0.01,
    )
    return TestClient(app)


def _create_job(client: TestClient, audit_id: str = "audit-sec-01") -> str:
    resp = client.post(
        f"/api/v1/audits/{audit_id}/scenes3d/upload-url",
        json={"zone_name": "Utility Room", "filename": "scan.mp4"},
    )
    assert resp.status_code == 200
    return str(resp.json()["job_id"])


# ---------------------------------------------------------------------------
# 1. Webhook authentication fails closed & uses constant-time comparison
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("secret_env_value", [None, "", "   ", "\t\n"])
def test_webhook_fails_closed_when_secret_unset_or_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    secret_env_value: str | None,
) -> None:
    _clear_gcp_env(monkeypatch)
    with _make_client(tmp_path) as client:
        # Apply unset/empty value after Settings.from_env() so load_dotenv() cannot repopulate from .env
        if secret_env_value is None:
            monkeypatch.delenv("GCP_3DGS_WEBHOOK_SECRET", raising=False)
        else:
            monkeypatch.setenv("GCP_3DGS_WEBHOOK_SECRET", secret_env_value)
        job_id = _create_job(client)

        # No header, empty header, and arbitrary header MUST all fail closed with 503
        for headers in (
            {},
            {"X-Webhook-Secret": ""},
            {"X-Webhook-Secret": "   "},
            {"X-Webhook-Secret": "anything"},
            {"Authorization": "Bearer anything"},
        ):
            resp = client.post(
                f"/api/v1/scenes3d/jobs/{job_id}/webhook",
                headers=headers,
                json={"status": "reconstructing_3dgs", "progress_pct": 50},
            )
            assert resp.status_code == 503, f"Expected 503 for headers={headers}, got {resp.status_code}"

        # Confirm job state was never mutated
        job = client.get(f"/api/v1/scenes3d/jobs/{job_id}").json()
        assert job["status"] == "awaiting_upload"
        assert job["progress_pct"] == 0


def test_webhook_rejects_missing_wrong_and_non_ascii_secrets_and_accepts_valid_headers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_3DGS_WEBHOOK_SECRET", WEBHOOK_SECRET)

    compare_calls: list[tuple[Any, Any]] = []
    real_compare_digest = hmac_mod.compare_digest

    def _spy_compare_digest(a: Any, b: Any) -> bool:
        compare_calls.append((a, b))
        return real_compare_digest(a, b)

    monkeypatch.setattr("app.services.scene3d.hmac.compare_digest", _spy_compare_digest)

    with _make_client(tmp_path) as client:
        job_id = _create_job(client)
        service: Scene3DService = client.app.state.scene3d_service

        # Missing / whitespace / wrong secrets rejected with 401
        for bad_headers in (
            {},
            {"X-Webhook-Secret": ""},
            {"X-Webhook-Secret": "   "},
            {"X-Webhook-Secret": "wrong-secret"},
            {"X-Scene3D-Secret": WEBHOOK_SECRET + "x"},
            {"Authorization": "Bearer wrong-secret"},
            {"Authorization": f"Basic {WEBHOOK_SECRET}"},
        ):
            resp = client.post(
                f"/api/v1/scenes3d/jobs/{job_id}/webhook",
                headers=bad_headers,
                json={"status": "reconstructing_3dgs", "progress_pct": 45},
            )
            assert resp.status_code == 401, f"Expected 401 for {bad_headers}, got {resp.status_code}"

        # Non-ASCII secret must cleanly fail with Scene3DAuthError (not TypeError / 500)
        with pytest.raises(Scene3DAuthError):
            service.handle_webhook(
                job_id,
                Scene3DWebhookPayload(status="reconstructing_3dgs", progress_pct=45),
                secret_header="sëcrét-🔑",
            )

        # Valid secret succeeds across all supported header aliases
        for idx, good_headers in enumerate(
            (
                {"X-Webhook-Secret": WEBHOOK_SECRET},
                {"X-Scene3D-Webhook-Secret": WEBHOOK_SECRET},
                {"X-Scene3D-Secret": WEBHOOK_SECRET},
                {"Authorization": f"Bearer {WEBHOOK_SECRET}"},
            ),
            start=1,
        ):
            resp = client.post(
                f"/api/v1/scenes3d/jobs/{job_id}/webhook",
                headers=good_headers,
                json={"status": "reconstructing_3dgs", "progress_pct": 50 + idx},
            )
            assert resp.status_code == 200, f"Expected 200 for {good_headers}, got {resp.status_code}"
            assert resp.json()["progress_pct"] == 50 + idx

        # Constant-time comparison used with UTF-8 bytes
        assert len(compare_calls) >= 5
        assert all(isinstance(a, bytes) and isinstance(b, bytes) for a, b in compare_calls)


# ---------------------------------------------------------------------------
# 2. Webhook GCS URI & Asset URL authorization (ingestion)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field_name,bad_uri",
    [
        # Cross-bucket attacks
        ("gcs_scene_uri", "gs://other-secret-bucket/scenes/audit-sec-01/{job_id}/scene.spz"),
        ("scene_spz_uri", "gs://other-secret-bucket/scenes/audit-sec-01/{job_id}/scene.spz"),
        ("gcs_thumbnail_uri", "gs://other-secret-bucket/scenes/audit-sec-01/{job_id}/thumbnail.jpg"),
        ("thumbnail_uri", "gs://other-secret-bucket/scenes/audit-sec-01/{job_id}/thumbnail.jpg"),
        # Cross-audit and cross-job prefix attacks
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/other-audit/{{job_id}}/scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/s3d_other_job/scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}_evil/scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/uploads/audit-sec-01/{{job_id}}/video.mp4"),
        # Path traversal & encoding & query tricks
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/../other/scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/../../other-audit/j/scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/%2e%2e/other/scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/%252e%252e/other/scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/sub/..\\other/scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/./scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}//scene.spz"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/scene.spz?alt=media"),
        ("gcs_scene_uri", f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/scene.spz#frag"),
        ("gcs_scene_uri", ""),
        ("gcs_scene_uri", f"GS://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/scene.spz"),
        # HTTPS GCS URL bypasses (wrong bucket, wrong job, arbitrary host, userinfo, query, traversal)
        ("scene_url", "https://storage.googleapis.com/other-bucket/scenes/audit-sec-01/{job_id}/scene.spz"),
        ("scene_url", "https://other-bucket.storage.googleapis.com/scenes/audit-sec-01/{job_id}/scene.spz"),
        ("scene_url", f"https://storage.googleapis.com/{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/other-job/scene.spz"),
        ("scene_url", f"https://storage.googleapis.com/{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/../other/scene.spz"),
        ("scene_url", f"https://storage.googleapis.com/{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/%2e%2e/other/scene.spz"),
        ("scene_url", f"https://storage.googleapis.com/{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/scene.spz?alt=media"),
        ("scene_url", f"https://storage.googleapis.com/{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/scene.spz#x"),
        ("scene_url", f"https://storage.googleapis.com@evil.example/{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/scene.spz"),
        ("scene_url", "https://evil.example/scenes/audit-sec-01/{job_id}/scene.spz"),
        ("scene_url", "https://storage.googleapis.com/storage/v1/b/other-bucket/o/secret?alt=media"),
        # Unsupported schemes and relative URL traversal / cross-job
        ("scene_url", "file:///etc/passwd"),
        ("scene_url", f"http://storage.googleapis.com/{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{{job_id}}/scene.spz"),
        ("scene_url", "javascript:alert(1)"),
        ("scene_url", "/api/v1/scenes3d/jobs/other-job/asset/scene.spz"),
        ("scene_url", "/api/v1/scenes3d/jobs/{job_id}/asset/../../other-job/asset/scene.spz"),
        ("scene_url", "/api/v1/scenes3d/jobs/{job_id}/asset/"),
        ("thumbnail_url", "https://storage.googleapis.com/other-bucket/thumb.jpg"),
        ("thumbnail_url", "data:image/svg+xml,<svg onload=alert(1)>"),
    ],
)
def test_webhook_rejects_unauthorized_gcs_and_asset_uris(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field_name: str,
    bad_uri: str,
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_3DGS_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", EXPECTED_SCENES_BUCKET)

    with _make_client(tmp_path) as client:
        job_id = _create_job(client, audit_id="audit-sec-01")
        uri = bad_uri.format(job_id=job_id)

        resp = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": WEBHOOK_SECRET},
            json={
                "status": "reconstructing_3dgs",
                field_name: uri,
            },
        )
        assert resp.status_code == 400, f"Expected 400 for {field_name}={uri!r}, got {resp.status_code}: {resp.text}"


def test_webhook_rejects_evil_uri_in_nested_metadata_or_conflicting_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_3DGS_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", EXPECTED_SCENES_BUCKET)

    with _make_client(tmp_path) as client:
        job_id = _create_job(client, audit_id="audit-sec-01")
        valid_scene = f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{job_id}/scene.spz"

        # Malicious metadata.scene_spz_uri alongside valid gcs_scene_uri must still be rejected
        resp1 = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": WEBHOOK_SECRET},
            json={
                "status": "ready",
                "gcs_scene_uri": valid_scene,
                "metadata": {"scene_spz_uri": "gs://other-bucket/secret.spz"},
            },
        )
        assert resp1.status_code == 400

        # Malicious metadata.thumbnail_uri must be rejected
        resp2 = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": WEBHOOK_SECRET},
            json={
                "status": "ready",
                "metadata": {"thumbnail_uri": f"gs://{EXPECTED_SCENES_BUCKET}/scenes/other-audit/{job_id}/thumbnail.jpg"},
            },
        )
        assert resp2.status_code == 400


def test_webhook_accepts_valid_job_scoped_gcs_and_https_uris(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_3DGS_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", EXPECTED_SCENES_BUCKET)

    with _make_client(tmp_path) as client:
        job_id = _create_job(client, audit_id="audit-sec-01")
        valid_gs_scene = f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{job_id}/scene.spz"
        valid_https_scene = (
            f"https://storage.googleapis.com/{EXPECTED_SCENES_BUCKET}/scenes/audit-sec-01/{job_id}/scene.spz"
        )
        valid_vhost_thumb = (
            f"https://{EXPECTED_SCENES_BUCKET}.storage.googleapis.com/scenes/audit-sec-01/{job_id}/thumbnail.jpg"
        )

        resp = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": WEBHOOK_SECRET},
            json={
                "status": "ready",
                "progress_pct": 100,
                "gcs_scene_uri": valid_gs_scene,
                "scene_url": valid_https_scene,
                "thumbnail_url": valid_vhost_thumb,
                "gaussian_count": 120000,
                "file_size_bytes": 1500000,
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "ready"
        assert body["gcs_scene_uri"] == valid_gs_scene
        assert body["scene_url"] == valid_https_scene
        assert body["thumbnail_url"] == valid_vhost_thumb


def test_webhook_fails_closed_when_scenes_bucket_unset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_3DGS_WEBHOOK_SECRET", WEBHOOK_SECRET)
    # GCP_3DGS_SCENES_BUCKET intentionally empty

    with _make_client(tmp_path) as client:
        job_id = _create_job(client, audit_id="audit-sec-01")
        resp = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": WEBHOOK_SECRET},
            json={
                "status": "ready",
                "gcs_scene_uri": f"gs://any-bucket/scenes/audit-sec-01/{job_id}/scene.spz",
            },
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 3. Defense-in-depth: validate stored GCS URIs before signing / syncing / downloading
# ---------------------------------------------------------------------------


def test_stored_tampered_gcs_uris_are_never_signed_synced_or_downloaded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-proj")
    monkeypatch.setenv("GCP_3DGS_RAW_BUCKET", EXPECTED_RAW_BUCKET)
    monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", EXPECTED_SCENES_BUCKET)

    with _make_client(tmp_path) as client:
        service: Scene3DService = client.app.state.scene3d_service
        sign_calls: list[tuple[str, str]] = []
        gcs_client_calls: list[str] = []

        def _forbid_sign(bucket: str, blob: str, **_kw: Any) -> str:
            sign_calls.append((bucket, blob))
            return f"https://signed.example/{bucket}/{blob}"

        def _forbid_gcs_client() -> Any:
            gcs_client_calls.append("called")
            raise AssertionError("_get_gcs_client must not be called for tampered GCS URIs")

        monkeypatch.setattr(service, "_sign_gcs_url", _forbid_sign)

        job_id = _create_job(client, audit_id="audit-sec-01")
        # Clear create_upload_session's legitimate PUT sign call
        sign_calls.clear()

        # Tamper jobs.json directly to simulate a pre-existing poisoned record
        jobs_raw = json.loads(service.jobs_file.read_text(encoding="utf-8"))
        jobs_raw[job_id]["status"] = "reconstructing_3dgs"
        jobs_raw[job_id]["gcs_scene_uri"] = f"gs://other-secret-bucket/scenes/audit-sec-01/{job_id}/scene.spz"
        jobs_raw[job_id]["scene_url"] = "https://storage.googleapis.com/other-secret-bucket/secret.spz"
        jobs_raw[job_id]["thumbnail_url"] = f"gs://{EXPECTED_SCENES_BUCKET}/scenes/other-audit/other-job/thumbnail.jpg"
        service.jobs_file.write_text(json.dumps(jobs_raw, indent=2), encoding="utf-8")

        monkeypatch.setattr(service, "_get_gcs_client", _forbid_gcs_client)
        monkeypatch.setattr(service, "_fetch_cloud_run_execution_status", lambda _name: None)

        # 1. GET job must NOT sign or touch GCS, and must clear invalid URLs in response
        get_resp = client.get(f"/api/v1/scenes3d/jobs/{job_id}")
        assert get_resp.status_code == 200
        body = get_resp.json()
        assert sign_calls == [], f"Unexpected signing of tampered URIs: {sign_calls}"
        assert gcs_client_calls == [], "Unexpected GCS sync on tampered gcs_scene_uri"
        assert body["gcs_scene_uri"] is None
        assert body["scene_url"] is None
        assert body["thumbnail_url"] is None

        # 2. Asset download endpoint must NOT download from GCS for tampered URI -> 404
        asset_resp = client.get(f"/api/v1/scenes3d/jobs/{job_id}/asset/scene.spz")
        assert asset_resp.status_code == 404
        assert gcs_client_calls == [], "Unexpected GCS download on tampered gcs_scene_uri"


def test_gcs_metadata_and_progress_reject_tampered_uris(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-proj")
    monkeypatch.setenv("GCP_3DGS_RAW_BUCKET", EXPECTED_RAW_BUCKET)
    monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", EXPECTED_SCENES_BUCKET)

    service = Scene3DService(state_dir=tmp_path, demo_step_delay=0.01)
    monkeypatch.setattr(
        service,
        "_sign_gcs_url",
        lambda bucket, blob, **_kw: f"https://signed.example/{bucket}/{blob}",
    )
    session = service.create_upload_session(
        audit_id="audit-meta-01",
        zone_name="Boiler Room",
        filename="room.mp4",
    )
    job = session.job

    # progress.json with cross-bucket thumbnail_uri must be ignored (not stored)
    updated_prog = service._apply_gcs_progress(
        job,
        {
            "status": "reconstructing_3dgs",
            "progress_pct": 60,
            "stage_message": "Training...",
            "thumbnail_uri": "gs://other-secret-bucket/stolen.jpg",
        },
    )
    assert updated_prog.thumbnail_url is None

    # metadata.json with cross-bucket scene_spz_uri must raise Scene3DValidationError
    with pytest.raises(Scene3DValidationError):
        service._apply_gcs_metadata(
            job,
            {
                "scene_spz_uri": "gs://other-secret-bucket/secret.spz",
                "thumbnail_uri": f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-meta-01/{job.job_id}/thumbnail.jpg",
            },
        )

    # metadata.json with cross-job thumbnail_uri must raise Scene3DValidationError
    with pytest.raises(Scene3DValidationError):
        service._apply_gcs_metadata(
            job,
            {
                "scene_spz_uri": f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-meta-01/{job.job_id}/scene.spz",
                "thumbnail_uri": f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-meta-01/other-job/thumbnail.jpg",
            },
        )

    # Valid job-scoped metadata.json succeeds and hydrates signed URLs cleanly
    ready_job = service._apply_gcs_metadata(
        job,
        {
            "scene_spz_uri": f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-meta-01/{job.job_id}/scene.spz",
            "thumbnail_uri": f"gs://{EXPECTED_SCENES_BUCKET}/scenes/audit-meta-01/{job.job_id}/thumbnail.jpg",
            "gaussian_count": 99000,
            "file_size_bytes": 123456,
        },
    )
    hydrated = service._hydrate_job_urls(ready_job)
    assert hydrated.status == "ready"
    assert hydrated.scene_url == (
        f"https://signed.example/{EXPECTED_SCENES_BUCKET}/scenes/audit-meta-01/{job.job_id}/scene.spz"
    )
    assert hydrated.thumbnail_url == (
        f"https://signed.example/{EXPECTED_SCENES_BUCKET}/scenes/audit-meta-01/{job.job_id}/thumbnail.jpg"
    )
