"""Tests for 3D House Tour (Gaussian Splatting / Niantic SPZ v2) routes and service."""

from __future__ import annotations

import gzip
import struct
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.scene3d import (
    DEMO_JOB_ID,
    SPZ_FRACTIONAL_BITS,
    SPZ_MAGIC,
    SPZ_VERSION,
    Scene3DService,
)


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
        # Set to empty string so Settings.from_env()'s load_dotenv(override=False) won't re-populate from .env
        monkeypatch.setenv(var, "")


def _make_client(tmp_path: Path, *, demo_step_delay: float = 0.05) -> TestClient:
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
        demo_step_delay=demo_step_delay,
    )
    return TestClient(app)


def _assert_valid_spz_v2(spz_bytes: bytes, expected_points: int | None = None) -> int:
    # Raw bytes must be gzip-compressed (not pre-decompressed)
    assert spz_bytes[:2] == b"\x1f\x8b", "SPZ file must be gzip-compressed"
    raw = gzip.decompress(spz_bytes)
    assert len(raw) >= 16

    magic, version, num_points, sh_degree, frac_bits, flags, reserved = struct.unpack_from(
        "<IIIBBBB", raw, 0
    )
    assert magic == SPZ_MAGIC
    assert version == SPZ_VERSION
    assert num_points > 1000
    assert sh_degree == 0
    assert frac_bits == SPZ_FRACTIONAL_BITS
    assert flags == 0
    assert reserved == 0
    if expected_points is not None:
        assert num_points == expected_points

    # Exact byte length for SPZ v2 with shDegree=0:
    # 16 header + 9*N positions + 1*N alphas + 3*N colors + 3*N scales + 3*N rotations
    assert len(raw) == 16 + 19 * num_points
    return num_points


def _create_tiny_test_video(path: Path) -> bytes:
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    writer = cv2.VideoWriter(str(path), fourcc, 10.0, (160, 120))
    for i in range(6):
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        frame[:, :, 0] = 40 + i * 20
        frame[:, :, 1] = 120
        frame[:, :, 2] = 200 - i * 15
        writer.write(frame)
    writer.release()
    return path.read_bytes()


def test_config_local_demo_and_gcp_toggle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_gcp_env(monkeypatch)
    with _make_client(tmp_path) as client:
        resp = client.get("/api/v1/scenes3d/config")
        assert resp.status_code == 200
        cfg = resp.json()
        assert cfg["mode"] == "local_demo"
        assert cfg["gcp_configured"] is False
        assert cfg["region"] == "europe-west4"
        assert cfg["job_name"] == "sitecheck-3dgs-worker"
        assert cfg["gpu_type"] == "nvidia-l4"

        monkeypatch.setenv("GCP_PROJECT_ID", "sitecheck-demo-proj")
        monkeypatch.setenv("GCP_3DGS_RAW_BUCKET", "sitecheck-raw-videos")
        monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", "sitecheck-3d-scenes")

        resp_gcp = client.get("/api/v1/scenes3d/config")
        assert resp_gcp.status_code == 200
        cfg_gcp = resp_gcp.json()
        assert cfg_gcp["mode"] == "gcp"
        assert cfg_gcp["gcp_configured"] is True
        assert cfg_gcp["project_id"] == "sitecheck-demo-proj"
        assert cfg_gcp["raw_bucket"] == "sitecheck-raw-videos"
        assert cfg_gcp["scenes_bucket"] == "sitecheck-3d-scenes"


def test_preseeded_demo_scene_and_valid_spz_asset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_gcp_env(monkeypatch)
    with _make_client(tmp_path) as client:
        resp = client.get("/api/v1/audits/demo-audit-becker/scenes3d")
        assert resp.status_code == 200
        body = resp.json()
        assert body["audit_id"] == "demo-audit-becker"
        assert body["mode"] == "local_demo"
        assert len(body["scenes"]) == 1

        scene = body["scenes"][0]
        assert scene["job_id"] == DEMO_JOB_ID
        assert scene["status"] == "ready"
        assert scene["progress_pct"] == 100
        assert scene["scene_format"] == "spz"
        assert scene["metric_scale_calibrated"] is True
        assert scene["gaussian_count"] > 5000
        assert scene["file_size_bytes"] > 1000

        preset_labels = [p["label"] for p in scene["camera_presets"]]
        assert preset_labels == [
            "Room Overview",
            "Meter Cabinet",
            "Boiler & Piping",
            "Inverter Wall",
        ]
        pin_labels = [p["label"] for p in scene["risk_pins"]]
        assert pin_labels == [
            "Outdated Meter Cabinet",
            "Missing Hot Water Tank Space",
            "Inverter Clearance Zone",
        ]

        # Download .spz binary and validate Niantic SPZ v2 header
        spz_resp = client.get(scene["scene_url"])
        assert spz_resp.status_code == 200
        assert spz_resp.headers["content-type"].startswith("application/octet-stream")
        assert "cache-control" in spz_resp.headers
        assert spz_resp.headers.get("content-encoding") != "gzip"
        _assert_valid_spz_v2(spz_resp.content, expected_points=scene["gaussian_count"])

        # Download generated JPEG thumbnail
        thumb_resp = client.get(scene["thumbnail_url"])
        assert thumb_resp.status_code == 200
        assert thumb_resp.headers["content-type"].startswith("image/jpeg")
        assert thumb_resp.content[:2] == b"\xff\xd8"

        # Non-Becker audit respects include_demo flag
        empty_no_demo = client.get("/api/v1/audits/custom-audit-99/scenes3d?include_demo=false")
        assert empty_no_demo.status_code == 200
        assert empty_no_demo.json()["scenes"] == []

        with_demo = client.get("/api/v1/audits/custom-audit-99/scenes3d?include_demo=true")
        assert with_demo.status_code == 200
        assert len(with_demo.json()["scenes"]) == 1
        assert with_demo.json()["scenes"][0]["job_id"] == DEMO_JOB_ID


def test_local_demo_full_upload_start_poll_download_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_gcp_env(monkeypatch)
    video_bytes = _create_tiny_test_video(tmp_path / "sample_walkthrough.avi")

    with _make_client(tmp_path, demo_step_delay=0.05) as client:
        # 1. Request upload URL
        create_resp = client.post(
            "/api/v1/audits/audit-live-01/scenes3d/upload-url",
            json={
                "zone_name": "Basement Boiler Room",
                "filename": "boiler_scan.avi",
                "content_type": "video/x-msvideo",
                "preset": "fast",
            },
        )
        assert create_resp.status_code == 200
        upload_session = create_resp.json()
        job_id = upload_session["job_id"]
        assert upload_session["upload_method"] == "PUT"
        assert upload_session["upload_url"] == f"/api/v1/scenes3d/jobs/{job_id}/upload"
        assert upload_session["job"]["status"] == "awaiting_upload"
        assert upload_session["job"]["execution_mode"] == "local_demo"

        # 2. PUT raw video bytes directly to upload_url
        put_resp = client.put(
            upload_session["upload_url"],
            content=video_bytes,
            headers={"Content-Type": "video/x-msvideo"},
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["progress_pct"] >= 10

        # 3. Start reconstruction
        start_resp = client.post(f"/api/v1/scenes3d/jobs/{job_id}/start")
        assert start_resp.status_code == 200
        assert start_resp.json()["status"] in (
            "queued",
            "extracting_frames",
            "reconstructing_3dgs",
            "compressing_spz",
            "ready",
        )

        # 4. Poll until ready
        job_data = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            poll_resp = client.get(f"/api/v1/scenes3d/jobs/{job_id}")
            assert poll_resp.status_code == 200
            job_data = poll_resp.json()
            if job_data["status"] in ("ready", "failed"):
                break
            time.sleep(0.05)

        assert job_data is not None
        assert job_data["status"] == "ready", f"Unexpected job state: {job_data}"
        assert job_data["progress_pct"] == 100
        assert job_data["scene_url"] == f"/api/v1/scenes3d/jobs/{job_id}/asset/scene.spz"
        assert job_data["thumbnail_url"] == f"/api/v1/scenes3d/jobs/{job_id}/asset/thumbnail.jpg"
        assert job_data["metric_scale_calibrated"] is True

        # 5. Download generated .spz and thumbnail
        spz_resp = client.get(job_data["scene_url"])
        assert spz_resp.status_code == 200
        _assert_valid_spz_v2(spz_resp.content, expected_points=job_data["gaussian_count"])

        thumb_resp = client.get(job_data["thumbnail_url"])
        assert thumb_resp.status_code == 200
        assert thumb_resp.content[:2] == b"\xff\xd8"

        # 6. Verify multipart POST fallback also works with tiny non-video test bytes
        create_resp2 = client.post(
            "/api/v1/audits/audit-live-01/scenes3d/upload-url",
            json={"zone_name": "Utility Closet", "filename": "clip.mp4", "preset": "fast"},
        )
        assert create_resp2.status_code == 200
        job2_id = create_resp2.json()["job_id"]
        post_upload = client.post(
            f"/api/v1/scenes3d/jobs/{job2_id}/upload",
            files={"file": ("clip.mp4", b"synthetic-small-video-bytes", "video/mp4")},
        )
        assert post_upload.status_code == 200
        assert post_upload.json()["video_filename"] == "clip.mp4"


def test_webhook_updates_and_secret_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_gcp_env(monkeypatch)
    with _make_client(tmp_path) as client:
        create_resp = client.post(
            "/api/v1/audits/audit-webhook-01/scenes3d/upload-url",
            json={"zone_name": "Plant Room", "filename": "plant.mp4"},
        )
        assert create_resp.status_code == 200
        job_id = create_resp.json()["job_id"]

        # Without secret configured, webhook must FAIL CLOSED (503)
        wh_disabled = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            json={
                "status": "reconstructing_3dgs",
                "progress_pct": 55,
                "stage_message": "Training 3DGS on NVIDIA L4...",
            },
        )
        assert wh_disabled.status_code == 503

        # Configure webhook secret -> missing or wrong secret rejected with 401
        monkeypatch.setenv("GCP_3DGS_WEBHOOK_SECRET", "top-secret-l4-token")
        monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", "sitecheck-scenes-prod")

        wh_missing = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            json={"status": "ready", "progress_pct": 100},
        )
        assert wh_missing.status_code == 401

        wh_wrong = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": "wrong-token"},
            json={"status": "ready", "progress_pct": 100},
        )
        assert wh_wrong.status_code == 401

        # Arbitrary GCS bucket / cross-audit prefix / unsafe scheme must be rejected (400)
        wh_evil_bucket = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": "top-secret-l4-token"},
            json={
                "status": "reconstructing_3dgs",
                "gcs_scene_uri": f"gs://other-secret-bucket/scenes/audit-webhook-01/{job_id}/scene.spz",
            },
        )
        assert wh_evil_bucket.status_code == 400

        wh_evil_prefix = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": "top-secret-l4-token"},
            json={
                "status": "reconstructing_3dgs",
                "gcs_scene_uri": f"gs://sitecheck-scenes-prod/scenes/other-audit/{job_id}/scene.spz",
            },
        )
        assert wh_evil_prefix.status_code == 400

        wh_evil_url = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": "top-secret-l4-token"},
            json={
                "status": "reconstructing_3dgs",
                "scene_url": "file:///etc/passwd",
            },
        )
        assert wh_evil_url.status_code == 400

        # Invalid/traversal audit_id on upload-url must be rejected (400)
        bad_audit = client.post(
            "/api/v1/audits/..bad-audit/scenes3d/upload-url",
            json={"zone_name": "Plant Room", "filename": "plant.mp4"},
        )
        assert bad_audit.status_code == 400

        # Correct secret + valid bucket/prefix succeeds and updates metrics
        wh_valid = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": "top-secret-l4-token"},
            json={
                "status": "ready",
                "progress_pct": 100,
                "stage_message": "Uploaded compressed SPZ to GCS.",
                "gcs_scene_uri": f"gs://sitecheck-scenes-prod/scenes/audit-webhook-01/{job_id}/scene.spz",
                "scene_url": f"https://storage.googleapis.com/sitecheck-scenes-prod/scenes/audit-webhook-01/{job_id}/scene.spz",
                "gaussian_count": 245000,
                "file_size_bytes": 3840120,
                "metric_scale_calibrated": True,
            },
        )
        assert wh_valid.status_code == 200
        updated = wh_valid.json()
        assert updated["status"] == "ready"
        assert updated["gaussian_count"] == 245000
        assert updated["file_size_bytes"] == 3840120
        assert updated["metric_scale_calibrated"] is True


def test_asset_path_traversal_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_gcp_env(monkeypatch)
    with _make_client(tmp_path) as client:
        # Ensure demo scene + jobs.json exist
        assert client.get("/api/v1/audits/demo-audit-becker/scenes3d").status_code == 200

        # Attempt traversal to jobs.json or nested paths
        for bad_path in (
            f"/api/v1/scenes3d/jobs/{DEMO_JOB_ID}/asset/..%2Fjobs.json",
            f"/api/v1/scenes3d/jobs/{DEMO_JOB_ID}/asset/subdir/scene.spz",
            f"/api/v1/scenes3d/jobs/{DEMO_JOB_ID}/asset/..%5Cjobs.json",
            f"/api/v1/scenes3d/jobs/{DEMO_JOB_ID}/asset/.hidden",
        ):
            resp = client.get(bad_path)
            assert resp.status_code in (400, 404), f"Expected rejection for {bad_path}, got {resp.status_code}"
            assert "s3d_demo_becker_utility" not in resp.text

        # Non-existent valid filename returns 404
        missing = client.get(f"/api/v1/scenes3d/jobs/{DEMO_JOB_ID}/asset/does_not_exist.spz")
        assert missing.status_code == 404


def test_realtime_progress_polling_and_sse_local_demo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_gcp_env(monkeypatch)
    video_bytes = _create_tiny_test_video(tmp_path / "progress_walkthrough.avi")

    with _make_client(tmp_path, demo_step_delay=0.06) as client:
        create_resp = client.post(
            "/api/v1/audits/audit-progress-01/scenes3d/upload-url",
            json={
                "zone_name": "Utility Basement",
                "filename": "progress_walkthrough.avi",
                "content_type": "video/x-msvideo",
                "preset": "quality",
            },
        )
        assert create_resp.status_code == 200
        job_id = create_resp.json()["job_id"]
        assert client.put(create_resp.json()["upload_url"], content=video_bytes).status_code == 200
        assert client.post(f"/api/v1/scenes3d/jobs/{job_id}/start").status_code == 200

        # Poll dedicated /progress endpoint and capture granular updates
        seen_statuses: list[str] = []
        seen_steps: list[int] = []
        last_snap = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            p_resp = client.get(f"/api/v1/scenes3d/jobs/{job_id}/progress")
            assert p_resp.status_code == 200
            snap = p_resp.json()
            last_snap = snap
            if snap["status"] not in seen_statuses:
                seen_statuses.append(snap["status"])
            detail = snap.get("progress_detail") or {}
            if isinstance(detail.get("current_step"), int):
                seen_steps.append(detail["current_step"])
            if snap["is_terminal"]:
                break
            time.sleep(0.03)

        assert last_snap is not None
        assert last_snap["status"] == "ready"
        assert last_snap["is_terminal"] is True
        assert last_snap["progress_pct"] == 100
        assert last_snap["progress_detail"]["substage"] == "complete"
        assert last_snap["progress_detail"]["source"] == "local_demo"
        assert last_snap["scene_url"] == f"/api/v1/scenes3d/jobs/{job_id}/asset/scene.spz"
        assert len(seen_steps) >= 1

        # SSE /events on a completed job immediately streams a terminal ready event and closes
        with client.stream("GET", f"/api/v1/scenes3d/jobs/{job_id}/events?poll_interval=0.1") as sse:
            assert sse.status_code == 200
            assert sse.headers["content-type"].startswith("text/event-stream")
            body = "".join(sse.iter_text())
        assert "event: ready" in body
        assert '"progress_pct": 100' in body


def test_gcp_gcs_progress_json_and_cloud_run_fallback_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json as _json
    from datetime import datetime, timezone

    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-proj")
    monkeypatch.setenv("GCP_3DGS_RAW_BUCKET", "demo-raw")
    monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", "demo-scenes")

    class _FakeBlob:
        def __init__(self, store: dict[str, str], name: str) -> None:
            self._store = store
            self._name = name

        def exists(self) -> bool:
            return self._name in self._store

        def download_as_text(self, encoding: str = "utf-8") -> str:
            return self._store[self._name]

    class _FakeBucket:
        def __init__(self, store: dict[str, str]) -> None:
            self._store = store

        def blob(self, name: str) -> _FakeBlob:
            return _FakeBlob(self._store, name)

    class _FakeClient:
        def __init__(self, store: dict[str, str]) -> None:
            self._store = store

        def bucket(self, _name: str) -> _FakeBucket:
            return _FakeBucket(self._store)

    gcs_store: dict[str, str] = {}
    cloud_run_state: dict[str, object] = {
        "runningCount": 0,
        "failedCount": 0,
        "cancelledCount": 0,
        "createTime": datetime.now(timezone.utc).isoformat(),
    }

    with _make_client(tmp_path) as client:
        service: Scene3DService = client.app.state.scene3d_service
        monkeypatch.setattr(service, "_get_gcs_client", lambda: _FakeClient(gcs_store))
        monkeypatch.setattr(service, "_fetch_cloud_run_execution_status", lambda _name: dict(cloud_run_state))
        monkeypatch.setattr(
            service,
            "_sign_gcs_url",
            lambda bucket, blob, **_kw: f"https://signed.example/{bucket}/{blob}",
        )

        # Create GCP job and simulate Cloud Run dispatch
        create_resp = client.post(
            "/api/v1/audits/audit-gcp-01/scenes3d/upload-url",
            json={"zone_name": "Boiler Room L4", "filename": "tour.mp4", "preset": "quality"},
        )
        assert create_resp.status_code == 200
        job_id = create_resp.json()["job_id"]
        service._update_job(
            job_id,
            status="queued",
            progress_pct=15,
            stage_message="Dispatched Cloud Run GPU job.",
            gcp_execution_name="projects/demo-proj/locations/europe-west4/jobs/sitecheck-3dgs-worker/executions/exec-001",
        )

        # 1. Before progress.json exists -> Cloud Run provisioning state surfaced
        p1 = client.get(f"/api/v1/scenes3d/jobs/{job_id}/progress").json()
        assert p1["status"] == "queued"
        assert p1["progress_detail"]["source"] == "cloud_run"
        assert p1["progress_detail"]["cloud_run_state"] == "provisioning"

        # 2. Container starts running (reset throttle for deterministic test)
        service._cloud_run_check_ts.clear()
        cloud_run_state["runningCount"] = 1
        p2 = client.get(f"/api/v1/scenes3d/jobs/{job_id}/progress").json()
        assert p2["progress_pct"] == 18
        assert p2["progress_detail"]["cloud_run_state"] == "running"

        # 3. Worker writes realtime progress.json during gsplat optimization
        prefix = f"scenes/audit-gcp-01/{job_id}"
        gcs_store[f"{prefix}/progress.json"] = _json.dumps(
            {
                "job_id": job_id,
                "status": "reconstructing_3dgs",
                "progress_pct": 74,
                "stage_message": "Optimizing 3D Gaussians with gsplat (step 500/1000, L1 loss 0.0412)",
                "substage": "gsplat_refinement",
                "engine_used": "da3_gsplat",
                "current_step": 500,
                "total_steps": 1000,
                "keyframes_extracted": 96,
                "gaussian_count": 148200,
                "elapsed_seconds": 52.4,
                "eta_seconds": 18.5,
                "metrics": {"l1_loss": 0.0412, "steps_per_sec": 34.2},
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        )
        p3 = client.get(f"/api/v1/scenes3d/jobs/{job_id}/progress").json()
        assert p3["status"] == "reconstructing_3dgs"
        assert p3["progress_pct"] == 74
        assert p3["is_terminal"] is False
        assert p3["gaussian_count"] == 148200
        assert p3["progress_detail"]["source"] == "worker_gcs"
        assert p3["progress_detail"]["current_step"] == 500
        assert p3["progress_detail"]["total_steps"] == 1000
        assert p3["progress_detail"]["metrics"]["l1_loss"] == 0.0412

        # 4. Worker finishes and writes metadata.json -> ready 100%
        gcs_store[f"{prefix}/metadata.json"] = _json.dumps(
            {
                "engine_used": "da3_gsplat",
                "gaussian_count": 148200,
                "file_size_bytes": 2450100,
                "metric_scale_calibrated": True,
                "keyframes_extracted": 96,
                "elapsed_seconds": 71.2,
                "scene_spz_uri": f"gs://demo-scenes/{prefix}/scene.spz",
                "thumbnail_uri": f"gs://demo-scenes/{prefix}/thumbnail.jpg",
            }
        )
        p4 = client.get(f"/api/v1/scenes3d/jobs/{job_id}/progress").json()
        assert p4["status"] == "ready"
        assert p4["progress_pct"] == 100
        assert p4["is_terminal"] is True
        assert p4["progress_detail"]["substage"] == "complete"
        assert p4["scene_url"].startswith("https://signed.example/")


def test_gcp_cloud_run_failure_detected_without_error_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-proj")
    monkeypatch.setenv("GCP_3DGS_RAW_BUCKET", "demo-raw")
    monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", "demo-scenes")

    class _EmptyBucket:
        def blob(self, _name: str):
            class _NoBlob:
                def exists(self) -> bool:
                    return False

            return _NoBlob()

    class _EmptyClient:
        def bucket(self, _name: str) -> _EmptyBucket:
            return _EmptyBucket()

    with _make_client(tmp_path) as client:
        service: Scene3DService = client.app.state.scene3d_service
        monkeypatch.setattr(service, "_get_gcs_client", lambda: _EmptyClient())
        monkeypatch.setattr(
            service,
            "_sign_gcs_url",
            lambda bucket, blob, **_kw: f"https://signed.example/{bucket}/{blob}",
        )
        monkeypatch.setattr(
            service,
            "_fetch_cloud_run_execution_status",
            lambda _name: {
                "failedCount": 1,
                "conditions": [{"type": "Completed", "state": "CONDITION_FAILED", "message": "Container killed (OOM)"}],
            },
        )

        create_resp = client.post(
            "/api/v1/audits/audit-gcp-fail/scenes3d/upload-url",
            json={"zone_name": "Attic", "filename": "attic.mp4"},
        )
        job_id = create_resp.json()["job_id"]
        service._update_job(
            job_id,
            status="queued",
            progress_pct=15,
            gcp_execution_name="projects/demo-proj/locations/europe-west4/jobs/sitecheck-3dgs-worker/executions/exec-oom",
        )

        snap = client.get(f"/api/v1/scenes3d/jobs/{job_id}/progress").json()
        assert snap["status"] == "failed"
        assert snap["is_terminal"] is True
        assert "OOM" in (snap["error_message"] or "")
        assert snap["progress_detail"]["cloud_run_state"] == "failed"


def test_webhook_worker_header_and_progress_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_3DGS_WEBHOOK_SECRET", "worker-secret-xyz")
    with _make_client(tmp_path) as client:
        create_resp = client.post(
            "/api/v1/audits/audit-wh-alias/scenes3d/upload-url",
            json={"zone_name": "Roof", "filename": "roof.mp4"},
        )
        job_id = create_resp.json()["job_id"]
        resp = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Scene3D-Secret": "worker-secret-xyz"},
            json={
                "status": "reconstructing_3dgs",
                "progress": 67,
                "message": "Step 200/250",
                "substage": "gsplat_refinement",
                "engine_used": "da3_gsplat",
                "current_step": 200,
                "total_steps": 250,
                "eta_seconds": 12.0,
                "metrics": {"l1_loss": 0.048},
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["progress_pct"] == 67
        assert body["stage_message"] == "Step 200/250"
        assert body["progress_detail"]["source"] == "webhook"
        assert body["progress_detail"]["current_step"] == 200
        assert body["progress_detail"]["metrics"]["l1_loss"] == 0.048


def test_save_uploaded_video_preserves_content_type_for_gcs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_gcp_env(monkeypatch)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-proj")
    monkeypatch.setenv("GCP_3DGS_RAW_BUCKET", "demo-raw")
    monkeypatch.setenv("GCP_3DGS_SCENES_BUCKET", "demo-scenes")

    service = Scene3DService(state_dir=tmp_path, demo_step_delay=0.01)
    uploaded_calls: list[tuple[str, str]] = []

    def _fake_upload(gcs_uri: str, data: bytes, content_type: str) -> None:
        uploaded_calls.append((gcs_uri, content_type))

    monkeypatch.setattr(service, "_upload_bytes_to_gcs", _fake_upload)
    session = service.create_upload_session(
        audit_id="audit-ct-1",
        zone_name="Utility",
        filename="walkthrough.mov",
        content_type="video/quicktime",
    )

    # Explicit header content_type preserved
    service.save_uploaded_video(
        session.job_id,
        b"fake-mov-bytes",
        content_type="video/quicktime; charset=binary",
    )
    assert uploaded_calls[-1][1] == "video/quicktime"

    # Generic octet-stream falls back to extension-derived media type (.webm -> video/webm)
    service.save_uploaded_video(
        session.job_id,
        b"fake-webm-bytes",
        filename="clip.webm",
        content_type="application/octet-stream",
    )
    assert uploaded_calls[-1][1] == "video/webm"


def test_bounded_chunked_uploads_enforce_413_on_media_voice_and_scenes3d(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import Settings
    from app.main import create_app
    from app.routes import scenes3d as scenes3d_route

    _clear_gcp_env(monkeypatch)
    monkeypatch.setattr(scenes3d_route, "MAX_VIDEO_UPLOAD_BYTES", 256)

    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        max_upload_bytes=128,
        auto_enrich_property=False,
        auth_required=False,
    )
    app = create_app(settings=settings, property_service=None, voice_service=None)
    with TestClient(app) as client:
        # 1. /api/v1/media/upload rejects >128 bytes with 413
        big_media = client.post(
            "/api/v1/media/upload",
            files={"file": ("big.bin", b"x" * 300, "application/octet-stream")},
        )
        assert big_media.status_code == 413

        # 2. /api/v1/voice/memos rejects >128 bytes with 413
        big_voice = client.post(
            "/api/v1/voice/memos",
            files={"file": ("big.wav", b"x" * 300, "audio/wav")},
        )
        assert big_voice.status_code == 413

        # 3. /api/v1/scenes3d PUT & POST reject >256 bytes with 413
        created = client.post(
            "/api/v1/audits/audit-limit-01/scenes3d/upload-url",
            json={"zone_name": "Basement", "filename": "walk.mp4"},
        )
        assert created.status_code == 200
        job_id = created.json()["job_id"]

        big_put = client.put(
            f"/api/v1/scenes3d/jobs/{job_id}/upload",
            content=b"v" * 512,
            headers={"Content-Type": "video/mp4"},
        )
        assert big_put.status_code == 413

        big_post = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/upload",
            files={"file": ("walk.mp4", b"v" * 512, "video/mp4")},
        )
        assert big_post.status_code == 413

        # Within-limit streamed PUT still succeeds
        ok_put = client.put(
            f"/api/v1/scenes3d/jobs/{job_id}/upload",
            content=b"v" * 100,
            headers={"Content-Type": "video/mp4"},
        )
        assert ok_put.status_code == 200
        assert ok_put.json()["video_filename"] == "walk.mp4"
