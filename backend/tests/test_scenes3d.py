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

        # Without secret configured, webhook updates succeed
        wh_ok = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            json={
                "status": "reconstructing_3dgs",
                "progress_pct": 55,
                "stage_message": "Training 3DGS on NVIDIA L4...",
            },
        )
        assert wh_ok.status_code == 200
        assert wh_ok.json()["status"] == "reconstructing_3dgs"
        assert wh_ok.json()["progress_pct"] == 55

        # Configure webhook secret -> missing or wrong secret rejected with 401
        monkeypatch.setenv("GCP_3DGS_WEBHOOK_SECRET", "top-secret-l4-token")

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

        # Correct secret succeeds and updates metrics
        wh_valid = client.post(
            f"/api/v1/scenes3d/jobs/{job_id}/webhook",
            headers={"X-Webhook-Secret": "top-secret-l4-token"},
            json={
                "status": "ready",
                "progress_pct": 100,
                "stage_message": "Uploaded compressed SPZ to GCS.",
                "scene_url": "https://storage.googleapis.com/example/scene.spz",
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
