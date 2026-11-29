#!/usr/bin/env python3
"""
Cloud Run Jobs GPU Worker: Video -> 3D Gaussian Splatting (.spz) Reconstruction.

Pipeline stages:
  1. Download input video from GCS (`INPUT_VIDEO_GCS_URI`)
  2. Extract sharpest keyframes via Laplacian variance blur filtering (~2 fps) + `thumbnail.jpg`
  3. Reconstruct 3D Gaussians (`anysplat` | `da3_gsplat` | `pointcloud_fallback`) -> `scene.ply`
  4. Compress `scene.ply` -> `scene.spz` via `@playcanvas/splat-transform` (or pure-Python SPZ v2 fallback)
  5. Upload `scene.spz`, `thumbnail.jpg`, and `metadata.json` to `OUTPUT_GCS_PREFIX`
  6. POST progress & final `ready` / `failed` webhook callbacks to `WEBHOOK_URL`
"""

from __future__ import annotations

import gzip
import inspect
import json
import logging
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import httpx
import numpy as np
from plyfile import PlyData, PlyElement
from scipy.spatial import cKDTree

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
)
logger = logging.getLogger("sitecheck-3dgs-worker")

SH_C0 = 0.28209479177387814
SPZ_MAGIC = 0x5053474E  # "NGSP" little-endian
SPZ_VERSION = 2
SPZ_COLOR_SCALE = 0.15

WORK_DIR = Path(os.getenv("WORK_DIR", "/tmp/work"))
FRAMES_DIR = WORK_DIR / "frames"


@dataclass
class JobConfig:
    job_id: str
    audit_id: str
    zone_name: str
    pipeline_preset: str
    input_video_uri: str
    output_prefix: str
    weights_dir: Path
    webhook_url: str | None
    webhook_secret: str | None
    backend_engine: str

    @classmethod
    def from_env(cls) -> "JobConfig":
        preset = os.getenv("PIPELINE_PRESET", "fast").strip().lower()
        if preset not in ("fast", "quality"):
            logger.warning("Unknown PIPELINE_PRESET=%r, defaulting to 'fast'", preset)
            preset = "fast"

        backend = os.getenv("BACKEND_ENGINE", "auto").strip().lower()
        valid_backends = ("auto", "anysplat", "da3_gsplat", "pointcloud_fallback")
        if backend not in valid_backends:
            logger.warning("Unknown BACKEND_ENGINE=%r, defaulting to 'auto'", backend)
            backend = "auto"

        input_uri = os.getenv("INPUT_VIDEO_GCS_URI", "").strip()
        output_prefix = os.getenv("OUTPUT_GCS_PREFIX", "").strip()
        if not input_uri:
            raise ValueError("INPUT_VIDEO_GCS_URI environment variable is required")
        if not output_prefix:
            raise ValueError("OUTPUT_GCS_PREFIX environment variable is required")

        return cls(
            job_id=os.getenv("JOB_ID", "").strip() or f"job-{uuid.uuid4().hex[:12]}",
            audit_id=os.getenv("AUDIT_ID", "unknown").strip(),
            zone_name=os.getenv("ZONE_NAME", "default").strip(),
            pipeline_preset=preset,
            input_video_uri=input_uri,
            output_prefix=output_prefix.rstrip("/") + "/",
            weights_dir=Path(os.getenv("WEIGHTS_DIR", "/mnt/weights")),
            webhook_url=os.getenv("WEBHOOK_URL", "").strip() or None,
            webhook_secret=os.getenv("WEBHOOK_SECRET", "").strip() or None,
            backend_engine=backend,
        )


@dataclass
class ReconstructionResult:
    ply_path: Path
    camera_poses_path: Path
    gaussian_count: int
    metric_scale_calibrated: bool
    engine_used: str
    camera_presets: list[dict[str, Any]] = field(default_factory=list)
    quality_metrics: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# GCS & Webhook Helpers
# ---------------------------------------------------------------------------

def parse_gcs_uri(uri: str) -> tuple[str, str]:
    if not uri.startswith("gs://"):
        raise ValueError(f"Invalid GCS URI (expected gs://...): {uri}")
    without_scheme = uri[len("gs://") :]
    parts = without_scheme.split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"GCS URI must include bucket and object path: {uri}")
    return parts[0], parts[1]


def get_storage_client():
    from google.cloud import storage  # Lazy import so local tests work without GCP creds

    return storage.Client()


def download_input_video(uri: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if uri.startswith("gs://"):
        bucket_name, blob_name = parse_gcs_uri(uri)
        logger.info("Downloading gs://%s/%s -> %s", bucket_name, blob_name, dest)
        client = get_storage_client()
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_name)
        blob.download_to_filename(str(dest))
    else:
        src = Path(uri)
        if not src.is_file():
            raise FileNotFoundError(f"Local input video not found: {src}")
        logger.info("Copying local input video %s -> %s", src, dest)
        shutil.copy2(src, dest)

    if not dest.is_file() or dest.stat().st_size == 0:
        raise RuntimeError(f"Downloaded video is missing or empty: {dest}")
    logger.info("Input video ready (%.2f MB)", dest.stat().st_size / (1024 * 1024))
    return dest


def upload_output_file(local_path: Path, output_prefix: str, filename: str, content_type: str) -> str:
    if output_prefix.startswith("gs://"):
        bucket_name, prefix_path = parse_gcs_uri(output_prefix)
        blob_name = f"{prefix_path.rstrip('/')}/{filename}"
        client = get_storage_client()
        bucket = client.bucket(bucket_name)
        blob = bucket.blob(blob_name)
        blob.cache_control = "public, max-age=3600"
        blob.upload_from_filename(str(local_path), content_type=content_type)
        uri = f"gs://{bucket_name}/{blob_name}"
        logger.info("Uploaded %s -> %s (%d bytes)", local_path.name, uri, local_path.stat().st_size)
        return uri

    out_dir = Path(output_prefix)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / filename
    shutil.copy2(local_path, dest)
    logger.info("Saved local output %s (%d bytes)", dest, dest.stat().st_size)
    return str(dest)


def send_webhook(
    cfg: JobConfig,
    status: str,
    progress: int,
    message: str,
    extra: dict[str, Any] | None = None,
) -> None:
    if not cfg.webhook_url:
        return

    clamped = max(0, min(100, int(progress)))
    payload: dict[str, Any] = {
        "job_id": cfg.job_id,
        "audit_id": cfg.audit_id,
        "zone_name": cfg.zone_name,
        "pipeline_preset": cfg.pipeline_preset,
        "status": status,
        "progress": clamped,
        "progress_pct": clamped,
        "message": message,
        "stage_message": message,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if extra:
        payload.update(extra)

    headers = {"Content-Type": "application/json"}
    if cfg.webhook_secret:
        headers["X-Webhook-Secret"] = cfg.webhook_secret
        headers["X-Scene3D-Secret"] = cfg.webhook_secret

    for attempt in range(1, 4):
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(cfg.webhook_url, json=payload, headers=headers)
            if 200 <= resp.status_code < 300:
                logger.info("Webhook delivered: status=%s progress=%d%%", status, clamped)
                return
            logger.warning(
                "Webhook attempt %d returned HTTP %d: %s",
                attempt,
                resp.status_code,
                resp.text[:300],
            )
        except Exception as exc:
            logger.warning("Webhook attempt %d failed: %s", attempt, exc)
        time.sleep(min(2 * attempt, 5))


class ProgressReporter:
    """
    Publishes realtime reconstruction progress to `<OUTPUT_GCS_PREFIX>/progress.json`
    (with `no-store` caching) and optionally to `WEBHOOK_URL`.

    Uses a single background coalescing thread so frequent GPU training updates never
    stall reconstruction, while stage transitions and terminal states can flush synchronously.
    """

    def __init__(
        self,
        cfg: JobConfig,
        *,
        min_interval_sec: float = 1.5,
        start_time: float | None = None,
    ) -> None:
        self.cfg = cfg
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self.start_time = start_time if start_time is not None else time.monotonic()
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._stop = False
        self._pending: dict[str, Any] | None = None
        self._last_emit_mono: float = 0.0
        self._last_state: dict[str, Any] = {}
        self._storage_client: Any = None
        self._thread = threading.Thread(
            target=self._worker_loop,
            name="sitecheck-3dgs-progress",
            daemon=True,
        )
        self._thread.start()

    def _build_payload(
        self,
        status: str,
        progress_pct: int,
        message: str,
        *,
        substage: str | None = None,
        engine_used: str | None = None,
        current_step: int | None = None,
        total_steps: int | None = None,
        keyframes_extracted: int | None = None,
        gaussian_count: int | None = None,
        eta_seconds: float | None = None,
        metrics: dict[str, Any] | None = None,
        thumbnail_uri: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clamped = max(0, min(100, int(progress_pct)))
        elapsed = round(max(0.0, time.monotonic() - self.start_time), 2)

        # Carry forward sticky job-level metadata unless explicitly overridden
        if engine_used is not None:
            self._last_state["engine_used"] = engine_used
        if keyframes_extracted is not None:
            self._last_state["keyframes_extracted"] = keyframes_extracted
        if gaussian_count is not None:
            self._last_state["gaussian_count"] = gaussian_count
        if thumbnail_uri is not None:
            self._last_state["thumbnail_uri"] = thumbnail_uri

        payload: dict[str, Any] = {
            "job_id": self.cfg.job_id,
            "audit_id": self.cfg.audit_id,
            "zone_name": self.cfg.zone_name,
            "pipeline_preset": self.cfg.pipeline_preset,
            "status": status,
            "progress_pct": clamped,
            "progress": clamped,
            "stage_message": message,
            "message": message,
            "elapsed_seconds": elapsed,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if substage is not None:
            payload["substage"] = substage
        eff_engine = engine_used if engine_used is not None else self._last_state.get("engine_used")
        if eff_engine is not None:
            payload["engine_used"] = eff_engine
        if current_step is not None:
            payload["current_step"] = int(current_step)
        if total_steps is not None:
            payload["total_steps"] = int(total_steps)
        eff_kf = (
            keyframes_extracted
            if keyframes_extracted is not None
            else self._last_state.get("keyframes_extracted")
        )
        if eff_kf is not None:
            payload["keyframes_extracted"] = int(eff_kf)
        eff_gc = (
            gaussian_count
            if gaussian_count is not None
            else self._last_state.get("gaussian_count")
        )
        if eff_gc is not None:
            payload["gaussian_count"] = int(eff_gc)
        if eta_seconds is not None:
            payload["eta_seconds"] = round(max(0.0, float(eta_seconds)), 1)
        if metrics:
            payload["metrics"] = metrics
        eff_thumb = (
            thumbnail_uri
            if thumbnail_uri is not None
            else self._last_state.get("thumbnail_uri")
        )
        if eff_thumb is not None:
            payload["thumbnail_uri"] = eff_thumb
        if extra:
            payload.update(extra)
        return payload

    def _write_progress_file(self, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, indent=2)
        output_prefix = self.cfg.output_prefix
        try:
            if output_prefix.startswith("gs://"):
                bucket_name, prefix_path = parse_gcs_uri(output_prefix)
                blob_name = f"{prefix_path.rstrip('/')}/progress.json"
                if self._storage_client is None:
                    self._storage_client = get_storage_client()
                blob = self._storage_client.bucket(bucket_name).blob(blob_name)
                blob.cache_control = "no-store, max-age=0"
                blob.upload_from_string(raw, content_type="application/json")
            else:
                out_dir = Path(output_prefix)
                out_dir.mkdir(parents=True, exist_ok=True)
                dest = out_dir / "progress.json"
                tmp = out_dir / f".progress.{uuid.uuid4().hex[:8]}.tmp"
                tmp.write_text(raw, encoding="utf-8")
                tmp.replace(dest)
        except Exception as exc:
            logger.warning("Failed to write progress.json (%s): %s", payload.get("status"), exc)

    def _deliver(self, payload: dict[str, Any]) -> None:
        self._write_progress_file(payload)
        if self.cfg.webhook_url:
            extra_keys = (
                "substage",
                "engine_used",
                "current_step",
                "total_steps",
                "keyframes_extracted",
                "gaussian_count",
                "elapsed_seconds",
                "eta_seconds",
                "metrics",
                "thumbnail_uri",
                "scene_spz_uri",
                "metadata_uri",
                "metadata",
                "error",
            )
            extra = {k: payload[k] for k in extra_keys if k in payload}
            send_webhook(
                self.cfg,
                str(payload["status"]),
                int(payload["progress_pct"]),
                str(payload["stage_message"]),
                extra=extra or None,
            )

    def _worker_loop(self) -> None:
        while True:
            self._event.wait(timeout=0.5)
            self._event.clear()
            while True:
                with self._lock:
                    payload = self._pending
                    self._pending = None
                    should_stop = self._stop
                if payload is not None:
                    self._deliver(payload)
                elif should_stop:
                    return
                else:
                    break

    def emit(
        self,
        status: str,
        progress_pct: int,
        message: str,
        *,
        force: bool = True,
        substage: str | None = None,
        engine_used: str | None = None,
        current_step: int | None = None,
        total_steps: int | None = None,
        keyframes_extracted: int | None = None,
        gaussian_count: int | None = None,
        eta_seconds: float | None = None,
        metrics: dict[str, Any] | None = None,
        thumbnail_uri: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> bool:
        now = time.monotonic()
        with self._lock:
            if not force and (now - self._last_emit_mono) < self.min_interval_sec:
                return False
            self._last_emit_mono = now
            payload = self._build_payload(
                status,
                progress_pct,
                message,
                substage=substage,
                engine_used=engine_used,
                current_step=current_step,
                total_steps=total_steps,
                keyframes_extracted=keyframes_extracted,
                gaussian_count=gaussian_count,
                eta_seconds=eta_seconds,
                metrics=metrics,
                thumbnail_uri=thumbnail_uri,
                extra=extra,
            )
            self._pending = payload
        self._event.set()
        return True

    def emit_sync(
        self,
        status: str,
        progress_pct: int,
        message: str,
        *,
        substage: str | None = None,
        engine_used: str | None = None,
        current_step: int | None = None,
        total_steps: int | None = None,
        keyframes_extracted: int | None = None,
        gaussian_count: int | None = None,
        eta_seconds: float | None = None,
        metrics: dict[str, Any] | None = None,
        thumbnail_uri: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._pending = None
            self._last_emit_mono = time.monotonic()
            payload = self._build_payload(
                status,
                progress_pct,
                message,
                substage=substage,
                engine_used=engine_used,
                current_step=current_step,
                total_steps=total_steps,
                keyframes_extracted=keyframes_extracted,
                gaussian_count=gaussian_count,
                eta_seconds=eta_seconds,
                metrics=metrics,
                thumbnail_uri=thumbnail_uri,
                extra=extra,
            )
        self._deliver(payload)

    def close(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._stop = True
        self._event.set()
        self._thread.join(timeout=timeout)


# ---------------------------------------------------------------------------
# Stage 2: Keyframe Extraction (Laplacian Variance Blur Filtering)
# ---------------------------------------------------------------------------

def extract_keyframes(
    video_path: Path,
    frames_dir: Path,
    thumbnail_path: Path,
    preset: str,
    reporter: ProgressReporter | None = None,
) -> list[Path]:
    """
    Extract sharpest keyframes targeting dense multi-view coverage (32-48 frames for fast,
    48-64 frames for quality, ensuring even short ~8-12s walkthrough clips have dense overlap).
    Divides the video into uniform temporal bins and picks the sharpest frame (highest
    Laplacian variance) from each bin so both sharpness and full room coverage are preserved.
    """
    frames_dir.mkdir(parents=True, exist_ok=True)
    min_frames = 32 if preset == "fast" else 48
    max_frames = 48 if preset == "fast" else 64
    target_fps = 3.0 if preset == "fast" else 4.5

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV failed to open video: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS)
    if not fps or math.isnan(fps) or fps <= 0.1 or fps > 240.0:
        fps = 30.0
    est_total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    # First pass: score every frame on short clips (<=15s) or ~15 fps on longer videos
    if 0 < est_total_frames <= 450:
        sample_stride = 1
    else:
        sample_stride = max(1, int(round(fps / 15.0)))
    scored_frames: list[tuple[int, float]] = []
    frame_idx = 0

    while True:
        ok = cap.grab()
        if not ok:
            break
        if frame_idx % sample_stride == 0:
            ok_ret, frame = cap.retrieve()
            if ok_ret and frame is not None:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                # Downscale for consistent blur metric across 720p/1080p/4K videos
                h, w = gray.shape[:2]
                if w > 640:
                    scale = 640.0 / float(w)
                    gray_small = cv2.resize(
                        gray,
                        (640, max(1, int(round(h * scale)))),
                        interpolation=cv2.INTER_AREA,
                    )
                else:
                    gray_small = gray
                sharpness = float(cv2.Laplacian(gray_small, cv2.CV_64F).var())
                scored_frames.append((frame_idx, sharpness))
                if reporter is not None and est_total_frames > 0:
                    frac = min(1.0, frame_idx / float(est_total_frames))
                    pct = int(round(12 + frac * 10))
                    reporter.emit(
                        "extracting_frames",
                        pct,
                        f"Scoring frame sharpness ({frame_idx}/{est_total_frames} frames)",
                        force=False,
                        substage="score_frames",
                        current_step=frame_idx,
                        total_steps=est_total_frames,
                    )
        frame_idx += 1

    cap.release()

    if not scored_frames:
        raise RuntimeError("No readable video frames found in input video")

    total_frames = max(frame_idx, 1)
    duration_sec = total_frames / fps
    desired_count = min(max_frames, max(min_frames, int(round(duration_sec * target_fps))))
    desired_count = min(desired_count, len(scored_frames))

    # Partition scored frames into desired_count uniform temporal bins; pick sharpest per bin
    selected_indices: list[tuple[int, float]] = []
    bin_size = len(scored_frames) / float(desired_count)
    for b in range(desired_count):
        start = int(math.floor(b * bin_size))
        end = int(math.floor((b + 1) * bin_size))
        if end <= start:
            end = min(start + 1, len(scored_frames))
        best_in_bin = max(scored_frames[start:end], key=lambda item: item[1])
        selected_indices.append(best_in_bin)

    # Filter out extreme motion-blur outliers while keeping at least 80% of bins
    sharpness_vals = np.array([s for _, s in selected_indices], dtype=np.float64)
    median_sharp = float(np.median(sharpness_vals))
    blur_floor = median_sharp * 0.25
    filtered = [item for item in selected_indices if item[1] >= blur_floor]
    if len(filtered) >= max(min(16, len(selected_indices)), int(0.8 * len(selected_indices))):
        selected_indices = filtered

    selected_map = {idx: score for idx, score in selected_indices}
    sharpest_frame_idx = max(selected_indices, key=lambda item: item[1])[0]
    total_selected = len(selected_map)

    if reporter is not None:
        reporter.emit(
            "extracting_frames",
            22,
            f"Saving {total_selected} sharpest keyframes & preview thumbnail",
            force=True,
            substage="save_keyframes",
            current_step=0,
            total_steps=total_selected,
        )

    # Second pass: sequentially decode and save selected frames + thumbnail
    cap = cv2.VideoCapture(str(video_path))
    saved_paths: list[Path] = []
    out_counter = 0
    max_width = 1280 if preset == "fast" else 1600

    idx = 0
    while True:
        ok = cap.grab()
        if not ok:
            break
        if idx in selected_map:
            ok_ret, frame = cap.retrieve()
            if ok_ret and frame is not None:
                h, w = frame.shape[:2]
                if w > max_width:
                    scale = max_width / float(w)
                    frame = cv2.resize(
                        frame,
                        (max_width, max(1, int(round(h * scale)))),
                        interpolation=cv2.INTER_AREA,
                    )
                frame_path = frames_dir / f"frame_{out_counter:04d}.jpg"
                cv2.imwrite(str(frame_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
                saved_paths.append(frame_path)
                out_counter += 1

                if reporter is not None and total_selected > 0:
                    frac = min(1.0, out_counter / float(total_selected))
                    pct = int(round(22 + frac * 6))
                    reporter.emit(
                        "extracting_frames",
                        pct,
                        f"Saved {out_counter}/{total_selected} sharp keyframes",
                        force=False,
                        substage="save_keyframes",
                        current_step=out_counter,
                        total_steps=total_selected,
                    )

                if idx == sharpest_frame_idx:
                    th_h, th_w = frame.shape[:2]
                    thumb = frame
                    if th_w > 1280:
                        t_scale = 1280.0 / float(th_w)
                        thumb = cv2.resize(
                            frame,
                            (1280, max(1, int(round(th_h * t_scale)))),
                            interpolation=cv2.INTER_AREA,
                        )
                    cv2.imwrite(str(thumbnail_path), thumb, [cv2.IMWRITE_JPEG_QUALITY, 88])
        idx += 1

    cap.release()

    if not saved_paths:
        raise RuntimeError("Failed to save any keyframes from input video")
    if not thumbnail_path.is_file():
        shutil.copy2(saved_paths[0], thumbnail_path)

    logger.info(
        "Extracted %d sharp keyframes (video %.1fs @ %.1f fps, median Laplacian=%.1f)",
        len(saved_paths),
        duration_sec,
        fps,
        median_sharp,
    )
    return saved_paths


# ---------------------------------------------------------------------------
# Stage 3: 3D Gaussian Splatting Reconstruction Engines
# ---------------------------------------------------------------------------

def _has_cuda() -> bool:
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _module_available(module_name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def _stage_weights_to_tmp(src_dir: Path, subdir: str) -> str | None:
    """
    Stage weights into Cloud Run's in-memory /tmp/cache/weights/<subdir> so
    safetensors mmap() runs in RAM instead of page-faulting over GCSFuse.

    Prefers parallel chunked downloads directly from WEIGHTS_BUCKET via
    google-cloud-storage transfer_manager (~400-800 MB/s), falling back to
    16 MiB sequential copy from /mnt/weights if WEIGHTS_BUCKET is unset.
    """
    dst_dir = Path("/tmp/cache/weights") / subdir
    dst_dir.mkdir(parents=True, exist_ok=True)
    weights_bucket = os.environ.get("WEIGHTS_BUCKET", "").strip()

    if weights_bucket:
        try:
            from google.cloud import storage
            from google.cloud.storage import transfer_manager

            t0 = time.monotonic()
            client = storage.Client()
            bucket = client.bucket(weights_bucket)
            prefix = f"{subdir.strip('/')}/"
            blobs = [b for b in bucket.list_blobs(prefix=prefix) if not b.name.endswith("/")]
            if blobs:
                total_bytes = 0
                for blob in blobs:
                    rel_name = blob.name[len(prefix) :]
                    if not rel_name or "/" in rel_name:
                        continue
                    target = dst_dir / rel_name
                    if target.exists() and target.stat().st_size == (blob.size or 0):
                        total_bytes += target.stat().st_size
                        continue
                    if (blob.size or 0) >= 64 * 1024 * 1024:
                        transfer_manager.download_chunks_concurrently(
                            blob,
                            str(target),
                            chunk_size=32 * 1024 * 1024,
                            max_workers=8,
                            worker_type=transfer_manager.THREAD,
                        )
                    else:
                        blob.download_to_filename(str(target))
                    total_bytes += target.stat().st_size
                if total_bytes > 0:
                    elapsed = max(time.monotonic() - t0, 1e-3)
                    logger.info(
                        "Parallel GCS staged gs://%s/%s -> %s (%.1f MB in %.2fs, %.0f MB/s)",
                        weights_bucket,
                        prefix,
                        dst_dir,
                        total_bytes / (1024 * 1024),
                        elapsed,
                        (total_bytes / (1024 * 1024)) / elapsed,
                    )
                    return str(dst_dir)
        except Exception as exc:
            logger.warning("Parallel GCS weight staging failed for %s (%s); falling back to FUSE", subdir, exc)

    if not src_dir.is_dir() or not any(src_dir.iterdir()):
        return None
    t0 = time.monotonic()
    total_bytes = 0
    for item in src_dir.iterdir():
        if not item.is_file():
            continue
        target = dst_dir / item.name
        if target.exists() and target.stat().st_size == item.stat().st_size:
            total_bytes += target.stat().st_size
            continue
        with item.open("rb") as fsrc, target.open("wb") as fdst:
            shutil.copyfileobj(fsrc, fdst, length=16 * 1024 * 1024)
        total_bytes += target.stat().st_size
    logger.info(
        "Staged %s -> %s (%.1f MB in %.2fs)",
        src_dir,
        dst_dir,
        total_bytes / (1024 * 1024),
        time.monotonic() - t0,
    )
    return str(dst_dir)


def _weights_exist(weights_dir: Path, subdir: str) -> bool:
    candidate = weights_dir / subdir
    if not candidate.is_dir():
        return False
    return any(candidate.iterdir())


def _write_3dgs_ply(
    ply_path: Path,
    positions: np.ndarray,
    rgb: np.ndarray | None,
    scales: np.ndarray,
    rotations: np.ndarray,
    opacities_logit: np.ndarray,
    *,
    f_dc: np.ndarray | None = None,
    sh_rest: np.ndarray | None = None,
) -> int:
    """
    Write standard Inria 3D Gaussian Splatting binary little-endian PLY file.
    - positions: (N, 3) float32
    - rgb:       (N, 3) float32 in [0, 1] (used when `f_dc` is None)
    - scales:    (N, 3) float32 log-scales
    - rotations: (N, 4) float32 unit quaternions (w, x, y, z)
    - opacities_logit: (N,) float32 logit opacities
    - f_dc:      Optional (N, 3) float32 SH band-0 coefficients (takes precedence over `rgb`)
    - sh_rest:   Optional (N, K, 3) float32 higher-order SH coefficients (K=3 for SH1, K=8 for SH2, K=15 for SH3)
    """
    n = int(positions.shape[0])
    if f_dc is None:
        if rgb is None:
            raise ValueError("Either rgb or f_dc must be provided to _write_3dgs_ply")
        dc_arr = ((np.clip(rgb, 0.0, 1.0) - 0.5) / SH_C0).astype(np.float32)
    else:
        dc_arr = np.asarray(f_dc, dtype=np.float32).reshape(n, 3)

    rest_flat: np.ndarray | None = None
    n_rest = 0
    if sh_rest is not None and sh_rest.size > 0:
        sh_arr = np.asarray(sh_rest, dtype=np.float32)
        if sh_arr.ndim == 3 and sh_arr.shape[0] == n and sh_arr.shape[2] == 3:
            # Inria 3DGS PLY stores f_rest in channel-major order: [R_1..R_K, G_1..G_K, B_1..B_K]
            rest_flat = np.ascontiguousarray(sh_arr.transpose(0, 2, 1).reshape(n, -1))
            n_rest = int(rest_flat.shape[1])

    fields: list[tuple[str, str]] = [
        ("x", "<f4"),
        ("y", "<f4"),
        ("z", "<f4"),
        ("nx", "<f4"),
        ("ny", "<f4"),
        ("nz", "<f4"),
        ("f_dc_0", "<f4"),
        ("f_dc_1", "<f4"),
        ("f_dc_2", "<f4"),
    ]
    for i in range(n_rest):
        fields.append((f"f_rest_{i}", "<f4"))
    fields.extend(
        [
            ("opacity", "<f4"),
            ("scale_0", "<f4"),
            ("scale_1", "<f4"),
            ("scale_2", "<f4"),
            ("rot_0", "<f4"),
            ("rot_1", "<f4"),
            ("rot_2", "<f4"),
            ("rot_3", "<f4"),
        ]
    )

    dtype = np.dtype(fields)
    vertices = np.empty(n, dtype=dtype)
    vertices["x"] = positions[:, 0].astype(np.float32)
    vertices["y"] = positions[:, 1].astype(np.float32)
    vertices["z"] = positions[:, 2].astype(np.float32)
    vertices["nx"] = 0.0
    vertices["ny"] = 0.0
    vertices["nz"] = 0.0
    vertices["f_dc_0"] = dc_arr[:, 0]
    vertices["f_dc_1"] = dc_arr[:, 1]
    vertices["f_dc_2"] = dc_arr[:, 2]
    if rest_flat is not None:
        for i in range(n_rest):
            vertices[f"f_rest_{i}"] = rest_flat[:, i]
    vertices["opacity"] = opacities_logit.astype(np.float32)
    vertices["scale_0"] = scales[:, 0].astype(np.float32)
    vertices["scale_1"] = scales[:, 1].astype(np.float32)
    vertices["scale_2"] = scales[:, 2].astype(np.float32)
    vertices["rot_0"] = rotations[:, 0].astype(np.float32)
    vertices["rot_1"] = rotations[:, 1].astype(np.float32)
    vertices["rot_2"] = rotations[:, 2].astype(np.float32)
    vertices["rot_3"] = rotations[:, 3].astype(np.float32)

    ply_path.parent.mkdir(parents=True, exist_ok=True)
    el = PlyElement.describe(vertices, "vertex")
    PlyData([el], text=False).write(str(ply_path))
    sh_deg = int(round(math.sqrt(n_rest / 3.0 + 1.0) - 1.0)) if n_rest > 0 else 0
    logger.info(
        "Wrote 3DGS PLY: %s (%d Gaussians, SH%d, %.2f MB)",
        ply_path,
        n,
        sh_deg,
        ply_path.stat().st_size / (1024 * 1024),
    )
    return n


def _voxel_downsample_average(
    positions: np.ndarray,
    rgb: np.ndarray,
    voxel_size: float,
    max_points: int,
    seed: int = 42,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Deduplicate overlapping multi-view unprojected points by averaging positions & RGB
    inside uniform 3D voxels, then cap to `max_points` via unbiased uniform sampling.
    """
    if len(positions) == 0:
        return positions, rgb

    voxel_size = max(float(voxel_size), 1e-4)
    v_coords = np.floor(positions.astype(np.float64) / voxel_size).astype(np.int64)
    _, inv = np.unique(v_coords, axis=0, return_inverse=True)
    n_vox = int(inv.max()) + 1
    if n_vox < min(10_000, len(positions)):
        # Degenerate voxel collapse guard
        pos_out = positions.astype(np.float32)
        rgb_out = rgb.astype(np.float32)
    else:
        counts = np.bincount(inv, minlength=n_vox).astype(np.float64)
        inv_counts = 1.0 / np.maximum(counts, 1.0)
        pos_out = np.empty((n_vox, 3), dtype=np.float32)
        rgb_out = np.empty((n_vox, 3), dtype=np.float32)
        for c in range(3):
            pos_out[:, c] = (np.bincount(inv, weights=positions[:, c].astype(np.float64), minlength=n_vox) * inv_counts).astype(np.float32)
            rgb_out[:, c] = (np.bincount(inv, weights=rgb[:, c].astype(np.float64), minlength=n_vox) * inv_counts).astype(np.float32)

    if len(pos_out) > max_points:
        rng = np.random.default_rng(seed)
        keep = rng.choice(len(pos_out), size=max_points, replace=False)
        pos_out = pos_out[keep]
        rgb_out = rgb_out[keep]
    return pos_out, np.clip(rgb_out, 0.0, 1.0)


def _level_scene_opencv_rdf(
    positions: np.ndarray,
    w2c_all: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Apply a rigid SO(3) + translation transform in OpenCV RDF (+X right, +Y down, +Z forward) so:
      - Mean camera down axis aligns to OpenCV +Y (which maps to Three.js +Y up after splat-transform RDF->RUB).
      - First camera horizontal forward aligns to OpenCV +Z (Three.js -Z forward after RDF->RUB).
      - Horizontal room median sits at (x=0, z=0) and floor (~p92 of OpenCV +Y) sits at y=0.
    The exact inverse transform is applied to every w2c matrix so camera projections remain 100% invariant.
    """
    c2w_all = np.linalg.inv(w2c_all.astype(np.float64))

    # Mean camera +Y axis in world space points downward in OpenCV convention
    mean_down = np.mean(c2w_all[:, :3, 1], axis=0)
    down_norm = float(np.linalg.norm(mean_down))
    y_axis = (mean_down / down_norm) if down_norm > 1e-5 else np.array([0.0, 1.0, 0.0], dtype=np.float64)

    # First camera +Z axis projected onto horizontal plane orthogonal to gravity
    fwd0 = c2w_all[0, :3, 2]
    z_proj = fwd0 - float(np.dot(fwd0, y_axis)) * y_axis
    z_norm = float(np.linalg.norm(z_proj))
    if z_norm < 1e-4:
        fallback = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        z_proj = fallback - float(np.dot(fallback, y_axis)) * y_axis
        z_norm = float(np.linalg.norm(z_proj))
        if z_norm < 1e-4:
            fallback = np.array([1.0, 0.0, 0.0], dtype=np.float64)
            z_proj = fallback - float(np.dot(fallback, y_axis)) * y_axis
            z_norm = float(np.linalg.norm(z_proj))
    z_axis = z_proj / max(z_norm, 1e-8)

    # Right-handed OpenCV RDF basis: cross(y_axis, z_axis) = x_axis -> det(R_level) = +1
    x_axis = np.cross(y_axis, z_axis)
    x_axis = x_axis / max(float(np.linalg.norm(x_axis)), 1e-8)
    z_axis = np.cross(x_axis, y_axis)
    z_axis = z_axis / max(float(np.linalg.norm(z_axis)), 1e-8)

    r_level = np.stack([x_axis, y_axis, z_axis], axis=0)  # (3, 3), det == +1

    pos_rot = positions.astype(np.float64) @ r_level.T
    cx = float(np.median(pos_rot[:, 0]))
    cz = float(np.median(pos_rot[:, 2]))
    floor_y = float(np.percentile(pos_rot[:, 1], 92))
    t_shift = np.array([-cx, -floor_y, -cz], dtype=np.float64)

    pos_new = (pos_rot + t_shift[None, :]).astype(np.float32)

    w2c_new = np.repeat(np.eye(4, dtype=np.float64)[None, :, :], len(w2c_all), axis=0)
    r_level_t = r_level.T
    for i in range(len(w2c_all)):
        r_new = w2c_all[i, :3, :3].astype(np.float64) @ r_level_t
        t_new = w2c_all[i, :3, 3].astype(np.float64) - r_new @ t_shift
        w2c_new[i, :3, :3] = r_new
        w2c_new[i, :3, 3] = t_new

    logger.info(
        "Gravity-leveled OpenCV RDF scene (det=%.4f, floor_y=%.3f, center_xz=(%.2f, %.2f))",
        float(np.linalg.det(r_level)),
        floor_y,
        cx,
        cz,
    )
    return pos_new, w2c_new.astype(np.float32)


def _build_camera_presets(
    positions: np.ndarray,
    cam_positions: list[list[float]],
    *,
    rdf_to_rub: bool = False,
    cam_forwards: list[list[float]] | None = None,
) -> list[dict[str, Any]]:
    """
    Build eye-level and overview camera presets in Three.js RUB (+X right, +Y up, -Z forward).
    When `rdf_to_rub=True`, converts OpenCV RDF inputs via `(x, y, z) -> (x, -y, -z)` to match
    the exact coordinate frame emitted by `@playcanvas/splat-transform` in `scene.spz`.
    """
    flip = np.array([1.0, -1.0, -1.0], dtype=np.float64) if rdf_to_rub else np.ones(3, dtype=np.float64)

    if len(positions) > 0:
        pos_rub = positions.astype(np.float64) * flip[None, :]
        center = np.median(pos_rub, axis=0)
        p15 = np.percentile(pos_rub, 15, axis=0)
        p85 = np.percentile(pos_rub, 85, axis=0)
        extent_xz = float(max(p85[0] - p15[0], p85[2] - p15[2], 2.0))
        extent_3d = float(np.linalg.norm(p85 - p15))
        radius = max(extent_xz * 0.58, extent_3d * 0.45, 1.8)
    else:
        center = np.array([0.0, 1.2, 0.0], dtype=np.float64)
        radius = 2.5

    cam_pos_rub = [np.asarray(p, dtype=np.float64) * flip for p in cam_positions]
    cam_fwd_rub = [np.asarray(f, dtype=np.float64) * flip for f in cam_forwards] if cam_forwards else []

    # In Three.js RUB, leveled Camera 0 looks along -Z, so +Z is the entry side looking into the room
    z_side = 1.0 if rdf_to_rub else -1.0

    def _make_preset(
        preset_id: str,
        label: str,
        pos: np.ndarray | list[float],
        tgt: np.ndarray | list[float],
        fov: float,
    ) -> dict[str, Any]:
        return {
            "id": preset_id,
            "name": preset_id,
            "label": label,
            "position": [round(float(v), 3) for v in pos],
            "target": [round(float(v), 3) for v in tgt],
            "fov": round(float(fov), 1),
        }

    presets: list[dict[str, Any]] = [
        _make_preset(
            "overview",
            "Overview",
            [center[0], center[1] + radius * 0.35, center[2] + z_side * radius * 0.85],
            center,
            58.0,
        ),
        _make_preset(
            "side_left",
            "Left Angle",
            [center[0] - radius * 0.78, center[1] + radius * 0.2, center[2] + z_side * radius * 0.52],
            center,
            58.0,
        ),
        _make_preset(
            "side_right",
            "Right Angle",
            [center[0] + radius * 0.78, center[1] + radius * 0.2, center[2] + z_side * radius * 0.52],
            center,
            58.0,
        ),
    ]

    if cam_pos_rub:
        start_cam = cam_pos_rub[0]
        if cam_fwd_rub:
            fwd0 = cam_fwd_rub[0]
            fwd0_norm = float(np.linalg.norm(fwd0))
            if fwd0_norm > 1e-5:
                fwd0 = fwd0 / fwd0_norm
                dist_c = float(np.dot(center - start_cam, fwd0))
                look_dist = float(np.clip(dist_c if dist_c > 0.8 else radius * 0.8, 1.5, 4.5))
                ray_target = start_cam + fwd0 * look_dist
                # Blend ray look point with room interior center if center is in front of entry camera
                entry_target = (0.65 * ray_target + 0.35 * center) if dist_c > 0.8 else ray_target
            else:
                entry_target = center
        else:
            entry_target = center

        presets.insert(0, _make_preset("entry", "Entry View", start_cam, entry_target, 60.0))

        if len(cam_pos_rub) >= 3:
            mid_idx = len(cam_pos_rub) // 2
            mid_cam = cam_pos_rub[mid_idx]
            if cam_fwd_rub and mid_idx < len(cam_fwd_rub):
                fwd_m = cam_fwd_rub[mid_idx]
                fm_norm = float(np.linalg.norm(fwd_m))
                if fm_norm > 1e-5:
                    fwd_m = fwd_m / fm_norm
                    dist_m = float(np.dot(center - mid_cam, fwd_m))
                    look_m = float(np.clip(dist_m if dist_m > 0.8 else radius * 0.75, 1.5, 4.5))
                    mid_target = mid_cam + fwd_m * look_m
                else:
                    mid_target = center
            else:
                mid_target = center
            presets.append(_make_preset("tour_midpoint", "Mid-Tour", mid_cam, mid_target, 60.0))

    return presets


def _run_anysplat(
    frame_paths: list[Path],
    work_dir: Path,
    weights_dir: Path,
    preset: str,
    reporter: ProgressReporter | None = None,
) -> ReconstructionResult:
    """
    Feed-forward 3D Gaussian Splatting via AnySplat (fast preset, NVIDIA L4 GPU).
    Expects `anysplat` installed (INSTALL_ML_BACKENDS=1) and weights in WEIGHTS_DIR/anysplat.
    """
    import torch
    from PIL import Image

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            32,
            "Staging AnySplat model weights to RAM cache",
            force=True,
            substage="stage_weights",
            engine_used="anysplat",
        )

    anysplat_weights = weights_dir / "anysplat"
    model_source = _stage_weights_to_tmp(anysplat_weights, "anysplat") or "lhjiang/anysplat"
    logger.info("Running AnySplat inference on %d frames using %s", len(frame_paths), model_source)

    # Import AnySplat model interface (supports both upstream src.model.model.anysplat and packaged anysplat)
    model_cls = None
    for mod_path in ("src.model.model.anysplat", "anysplat.model", "anysplat"):
        try:
            mod = __import__(mod_path, fromlist=["AnySplat"])
            if hasattr(mod, "AnySplat"):
                model_cls = getattr(mod, "AnySplat")
                break
        except Exception:
            continue

    if model_cls is None:
        raise ImportError("AnySplat Python package not importable")

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            42,
            "Loading AnySplat feed-forward model onto NVIDIA L4 GPU",
            force=True,
            substage="load_anysplat_model",
            engine_used="anysplat",
        )

    device = torch.device("cuda")
    model = model_cls.from_pretrained(model_source).to(device).eval()

    # Cap views for 24GB L4 VRAM safety in feed-forward mode
    max_views = 32 if preset == "fast" else 48
    stride = max(1, len(frame_paths) // max_views)
    chosen = frame_paths[::stride][:max_views]

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            52,
            f"Preparing {len(chosen)} views for AnySplat inference",
            force=True,
            substage="prepare_views",
            engine_used="anysplat",
            current_step=0,
            total_steps=len(chosen),
        )

    imgs = []
    for fp in chosen:
        img = Image.open(fp).convert("RGB").resize((448, 448), Image.Resampling.BILINEAR)
        arr = np.asarray(img, dtype=np.float32) / 255.0
        imgs.append(torch.from_numpy(arr).permute(2, 0, 1))
    batch = torch.stack(imgs, dim=0).unsqueeze(0).to(device)  # (1, V, 3, H, W) in [0, 1]

    ply_path = work_dir / "scene.ply"
    poses_path = work_dir / "camera_poses.json"

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            58,
            f"Running AnySplat feed-forward 3D Gaussian inference on {len(chosen)} views",
            force=True,
            substage="anysplat_inference",
            engine_used="anysplat",
        )

    with torch.no_grad(), torch.amp.autocast("cuda", dtype=torch.bfloat16):
        gaussians, pred_context_pose = model.inference(batch)

    # Extract tensors cleanly from AnySplat Gaussian object
    means = gaussians.means[0].detach().float().cpu().numpy()
    scales = torch.log(torch.clamp(gaussians.scales[0].detach().float(), min=1e-6)).cpu().numpy()
    rotations = gaussians.rotations[0].detach().float().cpu().numpy()
    opacities = gaussians.opacities[0].detach().float().cpu().numpy().reshape(-1)
    opacities = np.clip(opacities, 1e-4, 1.0 - 1e-4)
    opacities_logit = np.log(opacities / (1.0 - opacities))
    harmonics = gaussians.harmonics[0].detach().float().cpu().numpy()
    rgb = np.clip(harmonics[:, :, 0] * SH_C0 + 0.5, 0.0, 1.0)

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            82,
            f"Writing 3DGS PLY ({len(means):,} Gaussians)",
            force=True,
            substage="write_ply",
            engine_used="anysplat",
            gaussian_count=int(len(means)),
        )

    n_gaussians = _write_3dgs_ply(ply_path, means, rgb, scales, rotations, opacities_logit)

    cam_positions: list[list[float]] = []
    extrinsics = getattr(pred_context_pose, "extrinsic", None)
    if extrinsics is not None:
        ext_np = extrinsics[0].detach().float().cpu().numpy()
        cam_positions = [ext_np[i, :3, 3].tolist() for i in range(ext_np.shape[0])]

    poses_data = {
        "engine": "anysplat",
        "frame_count": len(chosen),
        "camera_positions": cam_positions,
    }
    poses_path.write_text(json.dumps(poses_data, indent=2), encoding="utf-8")

    return ReconstructionResult(
        ply_path=ply_path,
        camera_poses_path=poses_path,
        gaussian_count=n_gaussians,
        metric_scale_calibrated=False,
        engine_used="anysplat",
        camera_presets=_build_camera_presets(means, cam_positions),
    )


def _to_numpy_f32(arr: Any) -> np.ndarray:
    if hasattr(arr, "detach"):
        return arr.detach().float().cpu().numpy()
    return np.asarray(arr, dtype=np.float32)


def _create_ssim_window(window_size: int, channels: int, device: Any, dtype: Any):
    import torch

    sigma = 1.5
    coords = torch.arange(window_size, device=device, dtype=dtype) - (window_size // 2)
    g1d = torch.exp(-(coords * coords) / (2.0 * sigma * sigma))
    g1d = g1d / g1d.sum()
    g2d = torch.outer(g1d, g1d)
    return g2d.view(1, 1, window_size, window_size).expand(channels, 1, window_size, window_size).contiguous()


def _compute_ssim(pred_hwc: Any, target_hwc: Any, window: Any):
    import torch
    import torch.nn.functional as F

    x = pred_hwc.permute(2, 0, 1).unsqueeze(0)
    y = target_hwc.permute(2, 0, 1).unsqueeze(0)
    pad = window.shape[-1] // 2
    mu_x = F.conv2d(x, window, padding=pad, groups=3)
    mu_y = F.conv2d(y, window, padding=pad, groups=3)
    mu_x2 = mu_x * mu_x
    mu_y2 = mu_y * mu_y
    mu_xy = mu_x * mu_y
    sigma_x2 = torch.clamp(F.conv2d(x * x, window, padding=pad, groups=3) - mu_x2, min=0.0)
    sigma_y2 = torch.clamp(F.conv2d(y * y, window, padding=pad, groups=3) - mu_y2, min=0.0)
    sigma_xy = F.conv2d(x * y, window, padding=pad, groups=3) - mu_xy
    c1 = 0.01 * 0.01
    c2 = 0.03 * 0.03
    ssim_map = ((2.0 * mu_xy + c1) * (2.0 * sigma_xy + c2)) / (
        (mu_x2 + mu_y2 + c1) * (sigma_x2 + sigma_y2 + c2) + 1e-8
    )
    return ssim_map.mean()


def _compute_psnr(pred_hwc: Any, target_hwc: Any) -> float:
    import torch
    import torch.nn.functional as F

    mse = float(F.mse_loss(torch.clamp(pred_hwc, 0.0, 1.0), torch.clamp(target_hwc, 0.0, 1.0)).item())
    if mse <= 1e-10:
        return 100.0
    return -10.0 * math.log10(mse)


def _run_da3_gsplat(
    frame_paths: list[Path],
    work_dir: Path,
    weights_dir: Path,
    preset: str,
    reporter: ProgressReporter | None = None,
) -> ReconstructionResult:
    """
    Metric multi-view geometry via Depth Anything 3 (`DA3-LARGE-1.1` + `DA3METRIC-LARGE`, Apache-2.0)
    followed by high-fidelity 3D Gaussian optimization using `gsplat` (L1+SSIM, DefaultStrategy ADC,
    progressive SH degree 2, coarse-to-fine high-res training) on NVIDIA L4 GPU.
    """
    import torch
    from concurrent.futures import ThreadPoolExecutor
    from depth_anything_3.api import DepthAnything3

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            32,
            "Staging Depth Anything 3 weights to RAM cache",
            force=True,
            substage="stage_weights",
            engine_used="da3_gsplat",
        )

    da3_large_dir = weights_dir / "da3-large-1.1"
    da3_metric_dir = weights_dir / "da3metric-large"
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_large = pool.submit(_stage_weights_to_tmp, da3_large_dir, "da3-large-1.1")
        fut_metric = pool.submit(_stage_weights_to_tmp, da3_metric_dir, "da3metric-large")
        da3_large_source = fut_large.result() or "depth-anything/DA3-LARGE-1.1"
        da3_metric_source = fut_metric.result() or "depth-anything/da3metric-large"
    logger.info(
        "Running Depth Anything 3 + gsplat (%s preset) on %d frames using %s",
        preset,
        len(frame_paths),
        da3_large_source,
    )

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            38,
            "Loading DA3-LARGE-1.1 multi-view geometry model on NVIDIA L4",
            force=True,
            substage="load_da3_model",
            engine_used="da3_gsplat",
        )

    device = torch.device("cuda")
    model_mv = DepthAnything3.from_pretrained(da3_large_source).to(device).eval()

    max_views = 48 if preset == "fast" else 64
    stride = max(1, len(frame_paths) // max_views)
    chosen = [str(p) for p in frame_paths[::stride][:max_views]]

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            42,
            f"Estimating depth & camera poses across {len(chosen)} views (DA3-LARGE-1.1)",
            force=True,
            substage="da3_inference",
            engine_used="da3_gsplat",
            current_step=0,
            total_steps=len(chosen),
        )

    da3_t0 = time.monotonic()
    da3_res_candidates = [616, 504] if preset == "quality" else [504]
    pred = None
    used_process_res: int | None = None
    for proc_res in da3_res_candidates:
        try:
            with torch.no_grad():
                pred = model_mv.inference(chosen, process_res=proc_res)
            used_process_res = proc_res
            break
        except TypeError:
            with torch.no_grad():
                pred = model_mv.inference(chosen)
            break
        except RuntimeError as exc:
            if "out of memory" in str(exc).lower():
                logger.warning("DA3 inference OOM at process_res=%d; retrying at lower resolution", proc_res)
                torch.cuda.empty_cache()
                continue
            raise
    if pred is None:
        with torch.no_grad():
            pred = model_mv.inference(chosen)

    depths = _to_numpy_f32(pred.depth)  # (V, H, W)
    extrinsics_raw = _to_numpy_f32(pred.extrinsics)  # (V, 3, 4) or (V, 4, 4)
    intrinsics = _to_numpy_f32(pred.intrinsics)  # (V, 3, 3)
    confs_raw = getattr(pred, "conf", None)
    confs = _to_numpy_f32(confs_raw) if confs_raw is not None else None
    logger.info(
        "DA3-LARGE-1.1 complete in %.2fs: depth=%s conf=%s process_res=%s",
        time.monotonic() - da3_t0,
        tuple(depths.shape),
        tuple(confs.shape) if confs is not None else None,
        used_process_res,
    )

    # Metric scale calibration using DA3METRIC-LARGE (local cache or Hugging Face Hub)
    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            54,
            "Calibrating true metric room scale with DA3METRIC-LARGE",
            force=True,
            substage="metric_calibration",
            engine_used="da3_gsplat",
        )
    metric_calibrated = False
    scale_factor = 1.0
    try:
        model_metric = DepthAnything3.from_pretrained(da3_metric_source).to(device).eval()
        sub_step = max(1, len(chosen) // 8)
        sample_indices = list(range(0, len(chosen), sub_step))[:8]
        sample_subset = [chosen[i] for i in sample_indices]
        with torch.no_grad():
            metric_pred = model_metric.inference(sample_subset)
        metric_depths = _to_numpy_f32(metric_pred.depth)
        ratio_samples: list[np.ndarray] = []
        for s_i, orig_idx in enumerate(sample_indices):
            mv_d = depths[orig_idx]
            met_d = metric_depths[s_i]
            if met_d.shape != mv_d.shape:
                met_d = cv2.resize(met_d, (mv_d.shape[1], mv_d.shape[0]), interpolation=cv2.INTER_LINEAR)
            valid = np.isfinite(mv_d) & np.isfinite(met_d) & (mv_d > 1e-3) & (met_d > 0.1) & (met_d < 35.0)
            if confs is not None and confs[orig_idx].shape == mv_d.shape and np.any(valid):
                c_v = confs[orig_idx]
                c_thr = float(np.percentile(c_v[valid], 25))
                valid &= c_v >= c_thr
            if np.any(valid):
                ratio_samples.append(met_d[valid] / mv_d[valid])
        if ratio_samples:
            all_ratios = np.concatenate(ratio_samples, axis=0)
            scale_factor = float(np.median(all_ratios))
            if 0.05 < scale_factor < 100.0:
                depths = depths * scale_factor
                metric_calibrated = True
                logger.info("DA3METRIC-LARGE calibrated metric scale factor: %.4f", scale_factor)
        del model_metric
        torch.cuda.empty_cache()
    except Exception as exc:
        logger.warning("DA3METRIC-LARGE calibration skipped: %s", exc)

    del model_mv
    torch.cuda.empty_cache()

    # Build scaled 4x4 world-to-camera matrices
    num_views = len(chosen)
    w2c_all = np.repeat(np.eye(4, dtype=np.float32)[None, :, :], num_views, axis=0)
    for idx in range(num_views):
        e_i = extrinsics_raw[idx]
        w2c_all[idx, : e_i.shape[0], : e_i.shape[1]] = e_i
        if metric_calibrated:
            w2c_all[idx, :3, 3] *= scale_factor

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            58,
            f"Unprojecting {num_views} metric depth maps with confidence & edge filtering",
            force=True,
            substage="unproject_points",
            engine_used="da3_gsplat",
            current_step=0,
            total_steps=num_views,
        )

    # Unproject high-confidence, non-edge depth pixels into unified world point cloud
    all_pts: list[np.ndarray] = []
    all_rgb: list[np.ndarray] = []
    target_pts_per_view = 12000 if preset == "fast" else 16000
    edge_kernel = np.ones((3, 3), dtype=np.uint8)

    for idx, fp in enumerate(chosen):
        depth = depths[idx]
        h, w = depth.shape[:2]
        img_bgr = cv2.imread(fp)
        img_rgb = cv2.cvtColor(cv2.resize(img_bgr, (w, h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0

        k = intrinsics[idx]
        fx, fy, cx, cy = float(k[0, 0]), float(k[1, 1]), float(k[0, 2]), float(k[1, 2])
        c2w = np.linalg.inv(w2c_all[idx])

        valid_2d = np.isfinite(depth) & (depth > 0.15) & (depth < 35.0)

        # Confidence percentile filtering (drop bottom 25% least confident pixels per view)
        if confs is not None and confs[idx].shape == depth.shape:
            c_map = confs[idx]
            valid_c = valid_2d & np.isfinite(c_map)
            if np.count_nonzero(valid_c) > 200:
                conf_floor = float(np.percentile(c_map[valid_c], 25))
                valid_2d = valid_c & (c_map >= conf_floor)

        # Depth-discontinuity (flying pixel) filter via relative gradient + 1px dilation
        d_clean = np.where(np.isfinite(depth) & (depth > 1e-3), depth, 0.0).astype(np.float32)
        gy, gx = np.gradient(d_clean)
        rel_grad = np.hypot(gx, gy) / np.maximum(d_clean, 1e-3)
        edge_mask = cv2.dilate((rel_grad > 0.045).astype(np.uint8), edge_kernel, iterations=1)
        no_edge = valid_2d & (edge_mask == 0)
        if np.count_nonzero(no_edge) >= max(500, int(0.30 * np.count_nonzero(valid_2d))):
            valid_2d = no_edge

        valid_idx = np.flatnonzero(valid_2d.reshape(-1))
        if len(valid_idx) == 0:
            continue

        # Unbiased 2D uniform random sampling (avoids 1D stride Moire aliasing)
        if len(valid_idx) > target_pts_per_view:
            rng = np.random.default_rng(42 + idx)
            valid_idx = rng.choice(valid_idx, size=target_pts_per_view, replace=False)

        ys, xs = np.divmod(valid_idx, w)
        u = xs.astype(np.float32) + 0.5
        v = ys.astype(np.float32) + 0.5
        zv = depth.reshape(-1)[valid_idx].astype(np.float32)
        x_cam = (u - cx) * zv / max(fx, 1e-5)
        y_cam = (v - cy) * zv / max(fy, 1e-5)
        pts_cam = np.stack([x_cam, y_cam, zv, np.ones_like(zv)], axis=1)
        pts_world = (pts_cam @ c2w.T)[:, :3]
        cols = img_rgb.reshape(-1, 3)[valid_idx]

        all_pts.append(pts_world)
        all_rgb.append(cols)
        if reporter is not None and num_views > 0:
            pct = int(round(58 + ((idx + 1) / float(num_views)) * 4))
            reporter.emit(
                "reconstructing_3dgs",
                pct,
                f"Unprojecting clean depth map {idx + 1}/{num_views}",
                force=False,
                substage="unproject_points",
                engine_used="da3_gsplat",
                current_step=idx + 1,
                total_steps=num_views,
            )

    if not all_pts:
        raise RuntimeError("No valid depth pixels unprojected from DA3 output")

    positions = np.concatenate(all_pts, axis=0).astype(np.float32)
    rgb = np.concatenate(all_rgb, axis=0).astype(np.float32)

    # Filter non-finite points & extreme spatial outliers before leveling/voxel merge
    finite_mask = np.all(np.isfinite(positions), axis=1) & np.all(np.isfinite(rgb), axis=1)
    positions = positions[finite_mask]
    rgb = rgb[finite_mask]
    if len(positions) > 1000:
        med = np.median(positions, axis=0)
        radii = np.linalg.norm(positions - med, axis=1)
        r_limit = max(float(np.percentile(radii, 95)) * 3.5, 2.0)
        keep_r = radii <= r_limit
        if np.count_nonzero(keep_r) >= 1000:
            positions = positions[keep_r]
            rgb = rgb[keep_r]

    raw_pt_count = len(positions)
    p10 = np.percentile(positions, 10, axis=0)
    p90 = np.percentile(positions, 90, axis=0)
    init_extent = float(np.linalg.norm(p90 - p10))
    voxel_size = 0.015 if metric_calibrated else float(np.clip(init_extent * 0.002, 0.008, 0.04))
    max_init_pts = 150_000 if preset == "fast" else 220_000
    positions, rgb = _voxel_downsample_average(positions, rgb, voxel_size=voxel_size, max_points=max_init_pts)
    logger.info(
        "Clean DA3 point cloud: %d raw -> %d voxel-merged Gaussians (voxel=%.3fm)",
        raw_pt_count,
        len(positions),
        voxel_size,
    )

    # Gravity-level & center the scene in OpenCV RDF before gsplat training
    positions, w2c_all = _level_scene_opencv_rdf(positions, w2c_all)
    c2w_leveled = np.linalg.inv(w2c_all.astype(np.float64))
    cam_positions = [c2w_leveled[i, :3, 3].tolist() for i in range(num_views)]
    cam_forwards = [c2w_leveled[i, :3, 2].tolist() for i in range(num_views)]

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            63,
            f"Initializing {len(positions):,} 3D Gaussians via 3-NN scale estimation",
            force=True,
            substage="init_gaussians",
            engine_used="da3_gsplat",
            gaussian_count=int(len(positions)),
        )

    # Estimate isotropic Gaussian scales from 3-NN distances + proper low initial opacity
    tree = cKDTree(positions)
    dists, _ = tree.query(positions, k=min(4, len(positions)))
    mean_nn = np.mean(dists[:, 1:], axis=1) if dists.ndim == 2 and dists.shape[1] > 1 else np.full(len(positions), 0.02)
    max_init_scale = 0.15 if metric_calibrated else max(0.15, init_extent * 0.02)
    log_s = np.log(np.clip(mean_nn * 0.55, 1e-4, max_init_scale)).astype(np.float32)
    scales = np.stack([log_s, log_s, log_s], axis=1)
    rotations = np.zeros((len(positions), 4), dtype=np.float32)
    rotations[:, 0] = 1.0
    # Standard 3DGS low initial opacity (0.15 -> logit -1.7346) allows smooth multi-view blending & ADC pruning
    init_opa_logit = float(math.log(0.15 / 0.85))
    opacities_logit = np.full(len(positions), init_opa_logit, dtype=np.float32)

    # Full-fidelity gsplat 3DGS optimization on GPU
    depth_shapes = [(int(depths[i].shape[0]), int(depths[i].shape[1])) for i in range(num_views)]
    f_dc_out: np.ndarray | None = None
    sh_rest_out: np.ndarray | None = None
    quality_metrics: dict[str, Any] = {}
    gsplat_refined = False
    try:
        (
            positions,
            f_dc_out,
            sh_rest_out,
            scales,
            rotations,
            opacities_logit,
            quality_metrics,
        ) = _refine_with_gsplat(
            chosen_paths=chosen,
            positions=positions,
            rgb=rgb,
            scales=scales,
            rotations=rotations,
            opacities_logit=opacities_logit,
            w2c_all=w2c_all,
            intrinsics=intrinsics,
            depth_shapes=depth_shapes,
            preset=preset,
            metric_calibrated=metric_calibrated,
            reporter=reporter,
        )
        gsplat_refined = True
    except Exception as exc:
        logger.warning(
            "gsplat refinement skipped, keeping DA3 initialized Gaussians: %s\n%s",
            exc,
            traceback.format_exc(),
        )
        # Raise opacity slightly if falling back to unrefined point cloud so it remains visible
        opacities_logit = np.full(len(positions), 1.4, dtype=np.float32)

    if reporter is not None:
        emit_metrics = {"gsplat_refined": gsplat_refined, "metric_scale_calibrated": metric_calibrated}
        emit_metrics.update(quality_metrics)
        reporter.emit(
            "reconstructing_3dgs",
            83,
            f"Writing 3DGS PLY ({len(positions):,} Gaussians)",
            force=True,
            substage="write_ply",
            engine_used="da3_gsplat",
            gaussian_count=int(len(positions)),
            metrics=emit_metrics,
        )

    ply_path = work_dir / "scene.ply"
    poses_path = work_dir / "camera_poses.json"
    n_gaussians = _write_3dgs_ply(
        ply_path,
        positions,
        None if f_dc_out is not None else rgb,
        scales,
        rotations,
        opacities_logit,
        f_dc=f_dc_out,
        sh_rest=sh_rest_out,
    )

    # Convert positions & camera trajectories to Three.js RUB for presets & saved poses
    camera_presets = _build_camera_presets(
        positions,
        cam_positions,
        rdf_to_rub=True,
        cam_forwards=cam_forwards,
    )
    poses_data = {
        "engine": "da3_gsplat",
        "coordinate_frame": "threejs_rub",
        "frame_count": num_views,
        "metric_scale_calibrated": metric_calibrated,
        "camera_positions": [[float(p[0]), float(-p[1]), float(-p[2])] for p in cam_positions],
        "quality_metrics": quality_metrics,
    }
    poses_path.write_text(json.dumps(poses_data, indent=2), encoding="utf-8")

    return ReconstructionResult(
        ply_path=ply_path,
        camera_poses_path=poses_path,
        gaussian_count=n_gaussians,
        metric_scale_calibrated=metric_calibrated,
        engine_used="da3_gsplat",
        camera_presets=camera_presets,
        quality_metrics=quality_metrics,
    )


def _refine_with_gsplat(
    chosen_paths: list[str],
    positions: np.ndarray,
    rgb: np.ndarray,
    scales: np.ndarray,
    rotations: np.ndarray,
    opacities_logit: np.ndarray,
    w2c_all: np.ndarray,
    intrinsics: np.ndarray,
    depth_shapes: list[tuple[int, int]],
    preset: str,
    metric_calibrated: bool,
    reporter: ProgressReporter | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    import torch
    import torch.nn.functional as F
    from gsplat.rendering import rasterization

    DefaultStrategy = None
    try:
        from gsplat.strategy import DefaultStrategy as _DefaultStrategy

        DefaultStrategy = _DefaultStrategy
    except Exception as exc:
        logger.warning("gsplat.strategy.DefaultStrategy unavailable (%s); optimizing without ADC", exc)

    device = torch.device("cuda")
    is_quality = preset == "quality"
    steps = 4000 if is_quality else 1600
    target_width = 1280 if is_quality else 960
    sh_degree = 2
    sh_rest_dim = (sh_degree + 1) ** 2 - 1  # 8 coefficients per RGB channel
    sh_interval = 600 if is_quality else 400
    max_splats = 450_000 if is_quality else 240_000
    coarse_steps = int(steps * 0.20)
    initial_gaussian_count = int(len(positions))

    # Compute scene scale from camera extent & point cloud extent
    c2w_all = np.linalg.inv(w2c_all.astype(np.float64))
    cam_pos = c2w_all[:, :3, 3]
    cam_center = np.mean(cam_pos, axis=0)
    cam_radius = float(np.max(np.linalg.norm(cam_pos - cam_center, axis=1))) if len(cam_pos) > 1 else 1.0
    p10 = np.percentile(positions, 10, axis=0)
    p90 = np.percentile(positions, 90, axis=0)
    pt_extent = float(np.linalg.norm(p90 - p10))
    scene_scale = max(cam_radius * 1.1, pt_extent * 0.5, 1.0)
    max_scale_m = 0.25 if metric_calibrated else max(0.25, scene_scale * 0.06)
    max_log_scale = float(math.log(max_scale_m))

    # Initialize SH0 from RGB and zero higher-order SH bands
    sh0_init = ((np.clip(rgb, 0.0, 1.0) - 0.5) / SH_C0).astype(np.float32)[:, None, :]  # (N, 1, 3)
    shN_init = np.zeros((len(positions), sh_rest_dim, 3), dtype=np.float32)  # (N, 8, 3)

    params = torch.nn.ParameterDict(
        {
            "means": torch.nn.Parameter(torch.from_numpy(positions.astype(np.float32)).to(device)),
            "scales": torch.nn.Parameter(torch.from_numpy(scales.astype(np.float32)).to(device)),
            "quats": torch.nn.Parameter(torch.from_numpy(rotations.astype(np.float32)).to(device)),
            "opacities": torch.nn.Parameter(torch.from_numpy(opacities_logit.astype(np.float32)).to(device)),
            "sh0": torch.nn.Parameter(torch.from_numpy(sh0_init).to(device)),
            "shN": torch.nn.Parameter(torch.from_numpy(shN_init).to(device)),
        }
    )

    optimizers: dict[str, torch.optim.Optimizer] = {
        "means": torch.optim.Adam([{"params": params["means"], "lr": 1.6e-4 * scene_scale, "name": "means"}], eps=1e-15),
        "scales": torch.optim.Adam([{"params": params["scales"], "lr": 5.0e-3, "name": "scales"}], eps=1e-15),
        "quats": torch.optim.Adam([{"params": params["quats"], "lr": 1.0e-3, "name": "quats"}], eps=1e-15),
        "opacities": torch.optim.Adam([{"params": params["opacities"], "lr": 5.0e-2, "name": "opacities"}], eps=1e-15),
        "sh0": torch.optim.Adam([{"params": params["sh0"], "lr": 2.5e-3, "name": "sh0"}], eps=1e-15),
        "shN": torch.optim.Adam([{"params": params["shN"], "lr": 2.5e-3 / 20.0, "name": "shN"}], eps=1e-15),
    }
    means_scheduler = torch.optim.lr_scheduler.ExponentialLR(
        optimizers["means"],
        gamma=0.01 ** (1.0 / max(steps, 1)),
    )

    # Configure gsplat DefaultStrategy (Adaptive Density Control: split/clone/prune/reset)
    strategy = None
    strategy_state = None
    use_absgrad = False
    base_grow_grad2d = 0.00055
    if DefaultStrategy is not None:
        try:
            sig = inspect.signature(DefaultStrategy.__init__).parameters
            use_absgrad = "absgrad" in sig
            base_grow_grad2d = 0.00055 if use_absgrad else 0.0002
            refine_start = 300 if is_quality else 200
            refine_stop = int(steps * 0.72)
            reset_every = 1500 if is_quality else 900
            cand_kwargs: dict[str, Any] = {
                "prune_opa": 0.005,
                "grow_grad2d": base_grow_grad2d,
                "grow_scale3d": 0.01,
                "prune_scale3d": 0.08,
                "refine_start_iter": refine_start,
                "refine_stop_iter": refine_stop,
                "refine_every": 100,
                "reset_every": reset_every,
                "absgrad": use_absgrad,
                "revised_opacity": True,
                "verbose": False,
            }
            supported_kwargs = {k: v for k, v in cand_kwargs.items() if k in sig}
            strategy = DefaultStrategy(**supported_kwargs)
            strategy_state = strategy.initialize_state(scene_scale=scene_scale)
            strategy.check_sanity(params, optimizers)
            logger.info(
                "Enabled gsplat DefaultStrategy (scene_scale=%.2f, absgrad=%s, grow_grad2d=%.5f, max_splats=%d)",
                scene_scale,
                use_absgrad,
                base_grow_grad2d,
                max_splats,
            )
        except Exception as exc:
            logger.warning("Failed to initialize DefaultStrategy (%s); continuing without ADC", exc)
            strategy = None
            strategy_state = None
            use_absgrad = False

    # Preload crisp high-res training views + 0.5x coarse views (intrinsics scaled accurately)
    full_views: list[tuple[Any, Any, Any, int, int]] = []
    coarse_views: list[tuple[Any, Any, Any, int, int]] = []
    actual_tw, actual_th = 0, 0
    for idx, fp in enumerate(chosen_paths):
        img_bgr = cv2.imread(fp)
        orig_h, orig_w = img_bgr.shape[:2]
        dh, dw = depth_shapes[idx]
        tw = min(orig_w, target_width)
        th = max(1, int(round(dh * (tw / float(dw)))))
        # Keep even dimensions for clean GPU rasterization
        tw = max(16, (tw // 2) * 2)
        th = max(16, (th // 2) * 2)
        actual_tw, actual_th = tw, th

        img_rgb = cv2.cvtColor(cv2.resize(img_bgr, (tw, th), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        gt = torch.from_numpy(img_rgb).to(device)

        viewmat = torch.from_numpy(w2c_all[idx].astype(np.float32)).unsqueeze(0).to(device)

        k_full = intrinsics[idx].copy().astype(np.float32)
        k_full[0, :] *= tw / float(dw)
        k_full[1, :] *= th / float(dh)
        k_full_t = torch.from_numpy(k_full).unsqueeze(0).to(device)
        full_views.append((gt, viewmat, k_full_t, tw, th))

        cw = max(16, ((tw // 2) // 2) * 2)
        ch = max(16, ((th // 2) // 2) * 2)
        img_c = cv2.cvtColor(cv2.resize(img_bgr, (cw, ch), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        gt_c = torch.from_numpy(img_c).to(device)
        k_c = intrinsics[idx].copy().astype(np.float32)
        k_c[0, :] *= cw / float(dw)
        k_c[1, :] *= ch / float(dh)
        k_c_t = torch.from_numpy(k_c).unsqueeze(0).to(device)
        coarse_views.append((gt_c, viewmat, k_c_t, cw, ch))

    ssim_window = _create_ssim_window(11, 3, device=device, dtype=torch.float32)
    eval_step = max(1, len(full_views) // 8)
    eval_indices = list(range(0, len(full_views), eval_step))[:8]

    def _evaluate_views(active_sh_deg: int) -> tuple[float, float, float]:
        psnrs: list[float] = []
        ssims: list[float] = []
        l1s: list[float] = []
        with torch.no_grad():
            n_sh = (active_sh_deg + 1) ** 2
            colors_eval = torch.cat([params["sh0"], params["shN"]], dim=1)[:, :n_sh, :]
            scales_eval = torch.exp(torch.clamp(params["scales"], -10.0, max_log_scale))
            quats_eval = F.normalize(params["quats"], dim=-1)
            opac_eval = torch.sigmoid(params["opacities"])
            for ei in eval_indices:
                gt_e, vm_e, kt_e, ew, eh = full_views[ei]
                ren_e, _, _ = rasterization(
                    means=params["means"],
                    quats=quats_eval,
                    scales=scales_eval,
                    opacities=opac_eval,
                    colors=colors_eval,
                    sh_degree=active_sh_deg,
                    viewmats=vm_e,
                    Ks=kt_e,
                    width=ew,
                    height=eh,
                    packed=False,
                )
                pred_rgb = torch.clamp(ren_e[0], 0.0, 1.0)
                l1s.append(float(F.l1_loss(pred_rgb, gt_e).item()))
                ssims.append(float(_compute_ssim(pred_rgb, gt_e, ssim_window).item()))
                psnrs.append(_compute_psnr(pred_rgb, gt_e))
        return float(np.mean(psnrs)), float(np.mean(ssims)), float(np.mean(l1s))

    init_psnr, init_ssim, init_l1 = _evaluate_views(0)
    logger.info(
        "Starting gsplat optimization: %d steps (%d coarse + %d full @ %dx%d), %d views, %d init Gaussians, SH%d (init PSNR=%.2f dB, SSIM=%.4f, L1=%.4f)",
        steps,
        coarse_steps,
        steps - coarse_steps,
        actual_tw,
        actual_th,
        len(full_views),
        initial_gaussian_count,
        sh_degree,
        init_psnr,
        init_ssim,
        init_l1,
    )

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            66,
            f"Optimizing 3D Gaussians ({steps} steps @ {actual_tw}x{actual_th}, SH{sh_degree}, ADC)",
            force=True,
            substage="gsplat_refinement",
            engine_used="da3_gsplat",
            current_step=0,
            total_steps=steps,
            gaussian_count=initial_gaussian_count,
            metrics={
                "initial_psnr": round(init_psnr, 2),
                "initial_ssim": round(init_ssim, 4),
                "initial_l1_loss": round(init_l1, 5),
                "train_resolution": f"{actual_tw}x{actual_th}",
                "sh_degree": sh_degree,
            },
        )

    t0 = time.monotonic()
    rng_order = np.random.default_rng(12345)
    view_order: list[int] = []
    ema_l1 = init_l1
    ema_ssim = init_ssim
    ema_psnr = init_psnr

    for step in range(steps):
        if not view_order:
            view_order = rng_order.permutation(len(full_views)).tolist()
        v_idx = view_order.pop()

        use_coarse = step < coarse_steps
        gt, viewmat, k_t, tw, th = coarse_views[v_idx] if use_coarse else full_views[v_idx]

        active_sh = min(sh_degree, step // sh_interval)
        n_sh = (active_sh + 1) ** 2
        colors_all = torch.cat([params["sh0"], params["shN"]], dim=1)[:, :n_sh, :]
        scales_exp = torch.exp(torch.clamp(params["scales"], -10.0, max_log_scale))
        quats_norm = F.normalize(params["quats"], dim=-1)
        opacs = torch.sigmoid(params["opacities"])
        bg = torch.rand((1, 3), device=device, dtype=torch.float32)

        renders, _, info = rasterization(
            means=params["means"],
            quats=quats_norm,
            scales=scales_exp,
            opacities=opacs,
            colors=colors_all,
            sh_degree=active_sh,
            viewmats=viewmat,
            Ks=k_t,
            width=tw,
            height=th,
            backgrounds=bg,
            packed=False,
            absgrad=use_absgrad,
        )

        if strategy is not None and strategy_state is not None:
            strategy.step_pre_backward(
                params=params,
                optimizers=optimizers,
                state=strategy_state,
                step=step,
                info=info,
            )

        pred_rgb = renders[0]
        l1_val = F.l1_loss(pred_rgb, gt)
        ssim_val = _compute_ssim(torch.clamp(pred_rgb, 0.0, 1.0), gt, ssim_window)

        # Gentle scale & anisotropy regularization to suppress floaters and needle splats
        max_s = scales_exp.max(dim=-1).values
        min_s = scales_exp.min(dim=-1).values
        scale_reg = 1e-3 * scales_exp.mean()
        aniso_reg = 5e-4 * F.relu(max_s / (min_s + 1e-6) - 8.0).mean()

        loss = 0.8 * l1_val + 0.2 * (1.0 - ssim_val) + scale_reg + aniso_reg
        loss.backward()

        for opt in optimizers.values():
            opt.step()
            opt.zero_grad(set_to_none=True)
        means_scheduler.step()

        # Adaptive Density Control (respecting splat cap while keeping pruning active)
        if strategy is not None and strategy_state is not None:
            curr_n = int(params["means"].shape[0])
            if curr_n >= max_splats:
                strategy.grow_grad2d = 1e9
            elif curr_n < int(max_splats * 0.90):
                strategy.grow_grad2d = base_grow_grad2d
            strategy.step_post_backward(
                params=params,
                optimizers=optimizers,
                state=strategy_state,
                step=step,
                info=info,
                packed=False,
            )

        l1_f = float(l1_val.detach().item())
        ssim_f = float(ssim_val.detach().item())
        ema_l1 = 0.95 * ema_l1 + 0.05 * l1_f
        ema_ssim = 0.95 * ema_ssim + 0.05 * ssim_f
        if (step + 1) % 25 == 0 or step == 0 or step == steps - 1:
            ema_psnr = _compute_psnr(pred_rgb.detach(), gt)

        completed = step + 1
        if completed % 500 == 0 or completed == steps:
            logger.info(
                "gsplat step %d/%d | N=%d | L1=%.4f | SSIM=%.4f | PSNR~%.2f dB | SH%d | res=%dx%d",
                completed,
                steps,
                int(params["means"].shape[0]),
                ema_l1,
                ema_ssim,
                ema_psnr,
                active_sh,
                tw,
                th,
            )

        if reporter is not None:
            is_boundary = completed == 1 or completed == steps
            frac = completed / float(max(steps, 1))
            pct = int(round(66 + frac * 16))  # 66% -> 82%
            elapsed_opt = max(time.monotonic() - t0, 1e-3)
            steps_per_sec = completed / elapsed_opt
            rem_opt = max(0.0, (steps - completed) / max(steps_per_sec, 1e-3))
            eta_sec = rem_opt + 6.0
            curr_count = int(params["means"].shape[0])
            reporter.emit(
                "reconstructing_3dgs",
                pct,
                f"Optimizing 3D Gaussians (step {completed}/{steps}, {curr_count:,} splats, PSNR {ema_psnr:.1f} dB)",
                force=is_boundary,
                substage="gsplat_refinement",
                engine_used="da3_gsplat",
                current_step=completed,
                total_steps=steps,
                gaussian_count=curr_count,
                eta_seconds=eta_sec,
                metrics={
                    "l1_loss": round(ema_l1, 5),
                    "ssim": round(ema_ssim, 4),
                    "psnr": round(ema_psnr, 2),
                    "initial_l1_loss": round(init_l1, 5),
                    "initial_psnr": round(init_psnr, 2),
                    "initial_ssim": round(init_ssim, 4),
                    "steps_per_sec": round(steps_per_sec, 1),
                    "sh_degree": active_sh,
                },
            )

    train_seconds = time.monotonic() - t0

    # Post-training cleanup: drop non-finite, near-transparent floaters, extreme spatial outliers, giant blobs
    with torch.no_grad():
        means_np = params["means"].detach().float().cpu().numpy()
        scales_np = np.clip(params["scales"].detach().float().cpu().numpy(), -10.0, max_log_scale)
        quats_np = F.normalize(params["quats"].detach().float(), dim=-1).cpu().numpy()
        opac_np = params["opacities"].detach().float().cpu().numpy().reshape(-1)
        sh0_np = params["sh0"].detach().float().cpu().numpy().reshape(-1, 3)
        shN_np = params["shN"].detach().float().cpu().numpy()

    pre_prune_n = len(means_np)
    alpha_np = 1.0 / (1.0 + np.exp(-np.clip(opac_np, -20.0, 20.0)))
    scale_exp_np = np.exp(scales_np)
    max_s_np = np.max(scale_exp_np, axis=1)

    keep = (
        np.all(np.isfinite(means_np), axis=1)
        & np.all(np.isfinite(scales_np), axis=1)
        & np.all(np.isfinite(quats_np), axis=1)
        & np.isfinite(opac_np)
        & np.all(np.isfinite(sh0_np), axis=1)
        & np.all(np.isfinite(shN_np.reshape(pre_prune_n, -1)), axis=1)
        & (alpha_np >= 0.02)
    )
    if np.count_nonzero(keep) > 1000:
        med_p = np.median(means_np[keep], axis=0)
        dists_p = np.linalg.norm(means_np - med_p, axis=1)
        r_cap = max(float(np.percentile(dists_p[keep], 95)) * 3.2, 2.5)
        keep &= dists_p <= r_cap
        # Drop large translucent background blobs
        blob_limit = min(0.24, max_scale_m * 0.96)
        keep &= ~((max_s_np >= blob_limit) & (alpha_np < 0.45))

    if np.count_nonzero(keep) >= 1000:
        means_np = means_np[keep]
        scales_np = scales_np[keep]
        quats_np = quats_np[keep]
        opac_np = opac_np[keep]
        sh0_np = sh0_np[keep]
        shN_np = shN_np[keep]

    # Re-evaluate quantitative PSNR & SSIM after final cleanup
    with torch.no_grad():
        params["means"] = torch.nn.Parameter(torch.from_numpy(means_np).to(device))
        params["scales"] = torch.nn.Parameter(torch.from_numpy(scales_np).to(device))
        params["quats"] = torch.nn.Parameter(torch.from_numpy(quats_np).to(device))
        params["opacities"] = torch.nn.Parameter(torch.from_numpy(opac_np).to(device))
        params["sh0"] = torch.nn.Parameter(torch.from_numpy(sh0_np[:, None, :]).to(device))
        params["shN"] = torch.nn.Parameter(torch.from_numpy(shN_np).to(device))
    final_psnr, final_ssim, final_l1 = _evaluate_views(sh_degree)

    logger.info(
        "gsplat optimization complete in %.2fs (%d steps @ %dx%d): PSNR %.2f -> %.2f dB | SSIM %.4f -> %.4f | L1 %.4f -> %.4f | Gaussians %d -> %d (pruned %d)",
        train_seconds,
        steps,
        actual_tw,
        actual_th,
        init_psnr,
        final_psnr,
        init_ssim,
        final_ssim,
        init_l1,
        final_l1,
        initial_gaussian_count,
        len(means_np),
        pre_prune_n - len(means_np),
    )

    quality_metrics = {
        "psnr": round(final_psnr, 2),
        "ssim": round(final_ssim, 4),
        "l1_loss": round(final_l1, 5),
        "initial_psnr": round(init_psnr, 2),
        "initial_ssim": round(init_ssim, 4),
        "initial_l1_loss": round(init_l1, 5),
        "final_psnr": round(final_psnr, 2),
        "final_ssim": round(final_ssim, 4),
        "final_l1_loss": round(final_l1, 5),
        "sh_degree": sh_degree,
        "train_resolution": f"{actual_tw}x{actual_th}",
        "training_steps": steps,
        "training_seconds": round(train_seconds, 2),
        "initial_gaussians": initial_gaussian_count,
        "final_gaussians": int(len(means_np)),
        "adc_enabled": strategy is not None,
    }

    return means_np, sh0_np, shN_np, scales_np, quats_np, opac_np, quality_metrics


def _run_pointcloud_fallback(
    frame_paths: list[Path],
    work_dir: Path,
    preset: str,
    reporter: ProgressReporter | None = None,
) -> ReconstructionResult:
    """
    Lightweight, self-contained multi-frame RGB-D / feature-derived 3D Gaussian `.ply`
    reconstructor. Runs cleanly on CPU or GPU with zero external checkpoints required,
    guaranteeing immediate end-to-end smoke testing of Cloud Run Jobs + GCS + SPZ + Viewer.
    """
    logger.info("Running pointcloud_fallback reconstruction on %d keyframes (%s)", len(frame_paths), preset)

    max_views = 24 if preset == "fast" else 48
    stride = max(1, len(frame_paths) // max_views)
    chosen = frame_paths[::stride][:max_views]

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            32,
            f"Estimating camera poses & 3D points across {len(chosen)} keyframes",
            force=True,
            substage="orb_pose_depth",
            engine_used="pointcloud_fallback",
            current_step=0,
            total_steps=len(chosen),
        )

    orb = cv2.ORB_create(nfeatures=1200)
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)

    # Track relative camera poses along the walkthrough trajectory
    poses_c2w: list[np.ndarray] = [np.eye(4, dtype=np.float64)]
    prev_gray = None
    prev_kp = None
    prev_des = None
    prev_k = None

    all_points: list[np.ndarray] = []
    all_colors: list[np.ndarray] = []

    grid_cols = 48 if preset == "fast" else 64
    grid_rows = 32 if preset == "fast" else 44

    for idx, fp in enumerate(chosen):
        img_bgr = cv2.imread(str(fp))
        if img_bgr is None:
            continue
        h, w = img_bgr.shape[:2]
        focal = max(w, h) * 0.85
        cx, cy = w * 0.5, h * 0.5
        k = np.array([[focal, 0.0, cx], [0.0, focal, cy], [0.0, 0.0, 1.0]], dtype=np.float64)

        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        kp, des = orb.detectAndCompute(gray, None)

        if idx > 0:
            step_pose = np.eye(4, dtype=np.float64)
            estimated = False
            if prev_des is not None and des is not None and len(prev_kp) >= 16 and len(kp) >= 16:
                matches = matcher.match(prev_des, des)
                matches = sorted(matches, key=lambda m: m.distance)[:120]
                if len(matches) >= 12:
                    pts1 = np.float64([prev_kp[m.queryIdx].pt for m in matches])
                    pts2 = np.float64([kp[m.trainIdx].pt for m in matches])
                    e_mat, mask = cv2.findEssentialMat(pts1, pts2, prev_k, method=cv2.RANSAC, prob=0.995, threshold=1.5)
                    if e_mat is not None and e_mat.shape == (3, 3):
                        _, r_mat, t_vec, _ = cv2.recoverPose(e_mat, pts1, pts2, prev_k, mask=mask)
                        # Scale step smoothly to ~0.18m per keyframe along walkthrough
                        step_pose[:3, :3] = r_mat.T
                        step_pose[:3, 3] = (-r_mat.T @ t_vec).reshape(3) * 0.18
                        estimated = True
            if not estimated:
                # Smooth gentle walkthrough arc fallback when frames lack parallax
                angle = 0.04
                step_pose[:3, :3] = np.array(
                    [
                        [math.cos(angle), 0.0, math.sin(angle)],
                        [0.0, 1.0, 0.0],
                        [-math.sin(angle), 0.0, math.cos(angle)],
                    ],
                    dtype=np.float64,
                )
                step_pose[:3, 3] = np.array([0.05, 0.0, 0.16], dtype=np.float64)
            poses_c2w.append(poses_c2w[-1] @ step_pose)

        prev_gray, prev_kp, prev_des, prev_k = gray, kp, des, k

        # Estimate lightweight monocular pseudo-depth from image structure & perspective cue
        small_bgr = cv2.resize(img_bgr, (grid_cols, grid_rows), interpolation=cv2.INTER_AREA)
        small_rgb = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        small_gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0

        gx = cv2.Sobel(small_gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(small_gray, cv2.CV_32F, 0, 1, ksize=3)
        grad_mag = np.sqrt(gx * gx + gy * gy)

        ys, xs = np.mgrid[0:grid_rows, 0:grid_cols].astype(np.float32)
        u_norm = (xs + 0.5) / float(grid_cols) - 0.5
        v_norm = (ys + 0.5) / float(grid_rows) - 0.5

        # Room-like curved depth proxy: floor/ceiling closer at edges, deeper toward vanishing center
        radial = np.sqrt(u_norm * u_norm + v_norm * v_norm)
        depth = 3.2 - 1.4 * radial - 0.35 * np.clip(grad_mag, 0.0, 1.0)
        depth = np.clip(depth, 0.8, 5.5)

        u_px = (xs + 0.5) * (w / float(grid_cols))
        v_px = (ys + 0.5) * (h / float(grid_rows))
        x_cam = (u_px - cx) * depth / focal
        y_cam = -(v_px - cy) * depth / focal  # Y-up right-handed room frame
        z_cam = depth

        pts_cam = np.stack([x_cam, y_cam, z_cam, np.ones_like(z_cam)], axis=-1).reshape(-1, 4)
        c2w = poses_c2w[-1]
        pts_world = (pts_cam @ c2w.T)[:, :3].astype(np.float32)
        cols = small_rgb.reshape(-1, 3).astype(np.float32)

        all_points.append(pts_world)
        all_colors.append(cols)

        if reporter is not None and len(chosen) > 0:
            completed = idx + 1
            pct = int(round(32 + (completed / float(len(chosen))) * 46))
            reporter.emit(
                "reconstructing_3dgs",
                pct,
                f"Reconstructing 3D points from keyframe {completed}/{len(chosen)}",
                force=(completed == len(chosen)),
                substage="orb_pose_depth",
                engine_used="pointcloud_fallback",
                current_step=completed,
                total_steps=len(chosen),
            )

    if not all_points:
        raise RuntimeError("Pointcloud fallback could not process any keyframes")

    positions = np.concatenate(all_points, axis=0)
    rgb = np.concatenate(all_colors, axis=0)

    if reporter is not None:
        reporter.emit(
            "reconstructing_3dgs",
            80,
            f"Estimating Gaussian scales & writing PLY ({len(positions):,} Gaussians)",
            force=True,
            substage="write_ply",
            engine_used="pointcloud_fallback",
            gaussian_count=int(len(positions)),
        )

    # Center the reconstructed scene around origin for clean orbit viewing
    scene_center = np.mean(positions, axis=0)
    positions = positions - scene_center
    cam_positions = [(p[:3, 3] - scene_center).tolist() for p in poses_c2w]

    # Compute local spacing scales with KD-tree
    tree = cKDTree(positions)
    k_nn = min(5, len(positions))
    dists, _ = tree.query(positions, k=k_nn)
    nn_dist = np.mean(dists[:, 1:], axis=1) if dists.ndim == 2 and dists.shape[1] > 1 else np.full(len(positions), 0.03)
    log_scale = np.log(np.clip(nn_dist * 0.75, 0.005, 0.18)).astype(np.float32)
    scales = np.stack([log_scale, log_scale, log_scale], axis=1)

    rotations = np.zeros((len(positions), 4), dtype=np.float32)
    rotations[:, 0] = 1.0
    opacities_logit = np.full(len(positions), 1.6, dtype=np.float32)

    ply_path = work_dir / "scene.ply"
    poses_path = work_dir / "camera_poses.json"
    n_gaussians = _write_3dgs_ply(ply_path, positions, rgb, scales, rotations, opacities_logit)

    poses_data = {
        "engine": "pointcloud_fallback",
        "frame_count": len(chosen),
        "metric_scale_calibrated": False,
        "camera_positions": cam_positions,
    }
    poses_path.write_text(json.dumps(poses_data, indent=2), encoding="utf-8")

    return ReconstructionResult(
        ply_path=ply_path,
        camera_poses_path=poses_path,
        gaussian_count=n_gaussians,
        metric_scale_calibrated=False,
        engine_used="pointcloud_fallback",
        camera_presets=_build_camera_presets(positions, cam_positions),
    )


def reconstruct_3dgs(
    cfg: JobConfig,
    frame_paths: list[Path],
    work_dir: Path,
    reporter: ProgressReporter | None = None,
) -> ReconstructionResult:
    cuda_ok = _has_cuda()
    anysplat_ready = cuda_ok and (
        _module_available("src.model.model.anysplat") or _module_available("anysplat")
    )
    da3_ready = cuda_ok and _module_available("depth_anything_3")

    logger.info(
        "Backend probe: requested=%s preset=%s cuda=%s anysplat_ready=%s da3_gsplat_ready=%s gsplat_available=%s",
        cfg.backend_engine,
        cfg.pipeline_preset,
        cuda_ok,
        anysplat_ready,
        da3_ready,
        _module_available("gsplat"),
    )

    if cfg.backend_engine == "pointcloud_fallback":
        return _run_pointcloud_fallback(frame_paths, work_dir, cfg.pipeline_preset, reporter=reporter)

    if cfg.backend_engine == "anysplat":
        return _run_anysplat(frame_paths, work_dir, cfg.weights_dir, cfg.pipeline_preset, reporter=reporter)

    if cfg.backend_engine == "da3_gsplat":
        return _run_da3_gsplat(frame_paths, work_dir, cfg.weights_dir, cfg.pipeline_preset, reporter=reporter)

    # Auto selection: prefer Apache-2.0 DA3 + gsplat (metric-calibrated!), fall back to AnySplat
    preferred_order = ["da3_gsplat", "anysplat"]
    for engine in preferred_order:
        if engine == "da3_gsplat" and da3_ready:
            try:
                return _run_da3_gsplat(frame_paths, work_dir, cfg.weights_dir, cfg.pipeline_preset, reporter=reporter)
            except Exception as exc:
                logger.warning("DA3+gsplat failed (%s), trying next backend", exc)
        elif engine == "anysplat" and anysplat_ready:
            try:
                return _run_anysplat(frame_paths, work_dir, cfg.weights_dir, cfg.pipeline_preset, reporter=reporter)
            except Exception as exc:
                logger.warning("AnySplat failed (%s), trying next backend", exc)

    logger.info("No GPU ML weights/backends ready; using pointcloud_fallback for end-to-end reconstruction")
    return _run_pointcloud_fallback(frame_paths, work_dir, cfg.pipeline_preset, reporter=reporter)


# ---------------------------------------------------------------------------
# Stage 4: PLY -> SPZ Compression (splat-transform CLI + Pure-Python SPZ v2 Fallback)
# ---------------------------------------------------------------------------

def _write_spz_v2_python(ply_path: Path, spz_path: Path, *, rdf_to_rub: bool = True) -> None:
    """
    Pure-Python Niantic SPZ v2 gzipped binary writer (SH degree 0 fallback).
    Specification: 16-byte header + fixed-point 24-bit positions + uint8 alphas, colors, scales, rotations.
    When `rdf_to_rub=True`, applies the 180-deg X-axis flip `(x, -y, -z)` and quaternion `(-x, w, -z, y)`
    matching `@playcanvas/splat-transform` (OpenCV RDF PLY -> Three.js RUB SPZ).
    """
    ply = PlyData.read(str(ply_path))
    v = ply["vertex"].data
    n = len(v)
    if n == 0:
        raise RuntimeError("Cannot encode empty PLY to SPZ")

    fractional_bits = 12
    fixed_scale = float(1 << fractional_bits)

    # 1. Positions: signed 24-bit fixed-point little-endian (N * 3 * 3 bytes)
    pos = np.stack([v["x"], v["y"], v["z"]], axis=1).astype(np.float64)
    if rdf_to_rub:
        pos[:, 1] *= -1.0
        pos[:, 2] *= -1.0
    pos_fixed = np.rint(pos * fixed_scale).astype(np.int64)
    pos_fixed = np.clip(pos_fixed, -(1 << 23), (1 << 23) - 1)
    pos_u32 = (pos_fixed & 0xFFFFFF).astype(np.uint32)
    pos_bytes = np.empty((n, 3, 3), dtype=np.uint8)
    pos_bytes[:, :, 0] = (pos_u32 & 0xFF).astype(np.uint8)
    pos_bytes[:, :, 1] = ((pos_u32 >> 8) & 0xFF).astype(np.uint8)
    pos_bytes[:, :, 2] = ((pos_u32 >> 16) & 0xFF).astype(np.uint8)

    # 2. Alphas: uint8 from sigmoid(opacity)
    op_logit = np.asarray(v["opacity"], dtype=np.float64)
    alpha = 1.0 / (1.0 + np.exp(-np.clip(op_logit, -20.0, 20.0)))
    alpha_u8 = np.clip(np.rint(alpha * 255.0), 0, 255).astype(np.uint8)

    # 3. Colors (SH DC -> Niantic SPZ color encoding)
    f_dc = np.stack([v["f_dc_0"], v["f_dc_1"], v["f_dc_2"]], axis=1).astype(np.float64)
    color_u8 = np.clip(np.rint((f_dc * SPZ_COLOR_SCALE + 0.5) * 255.0), 0, 255).astype(np.uint8)

    # 4. Scales: uint8 = clip(round((log_scale + 10.0) * 16.0), 0, 255)
    scales = np.stack([v["scale_0"], v["scale_1"], v["scale_2"]], axis=1).astype(np.float64)
    scale_u8 = np.clip(np.rint((scales + 10.0) * 16.0), 0, 255).astype(np.uint8)

    # 5. Rotations: normalized quaternion (w, x, y, z) with w >= 0, storing (x, y, z) in uint8
    quats = np.stack([v["rot_0"], v["rot_1"], v["rot_2"], v["rot_3"]], axis=1).astype(np.float64)
    if rdf_to_rub:
        # Left-multiply by q_flip = (0, 1, 0, 0) -> q' = (-x, w, -z, y)
        quats = np.stack([-quats[:, 1], quats[:, 0], -quats[:, 3], quats[:, 2]], axis=1)
    norms = np.linalg.norm(quats, axis=1, keepdims=True)
    norms = np.where(norms < 1e-8, 1.0, norms)
    quats = quats / norms
    flip = quats[:, 0] < 0.0
    quats[flip] *= -1.0
    rot_xyz_u8 = np.clip(np.rint(quats[:, 1:4] * 127.5 + 127.5), 0, 255).astype(np.uint8)

    header = struct.pack(
        "<IIIBBBB",
        SPZ_MAGIC,
        SPZ_VERSION,
        n,
        0,  # shDegree = 0
        fractional_bits,
        0,  # flags
        0,  # reserved
    )

    spz_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(str(spz_path), "wb", compresslevel=6) as gz:
        gz.write(header)
        gz.write(pos_bytes.tobytes())
        gz.write(alpha_u8.tobytes())
        gz.write(color_u8.tobytes())
        gz.write(scale_u8.tobytes())
        gz.write(rot_xyz_u8.tobytes())

    logger.info(
        "Wrote pure-Python SPZ v2: %s (%d Gaussians, %.2f KB)",
        spz_path,
        n,
        spz_path.stat().st_size / 1024.0,
    )


def compress_ply_to_spz(ply_path: Path, spz_path: Path) -> str:
    """
    Compress PLY -> SPZ via `@playcanvas/splat-transform` CLI when installed,
    falling back seamlessly to the built-in pure-Python Niantic SPZ v2 writer.
    """
    splat_bin = shutil.which("splat-transform")
    cmd: list[str] | None = None
    if splat_bin:
        cmd = [splat_bin, str(ply_path), str(spz_path)]
    elif shutil.which("npx"):
        cmd = ["npx", "--no-install", "splat-transform", str(ply_path), str(spz_path)]

    if cmd:
        logger.info("Compressing PLY -> SPZ using CLI: %s", " ".join(cmd))
        try:
            proc = subprocess.run(
                cmd,
                check=False,
                capture_output=True,
                text=True,
                timeout=300,
            )
            if proc.returncode == 0 and spz_path.is_file() and spz_path.stat().st_size > 0:
                logger.info(
                    "splat-transform succeeded: %s (%.2f KB)",
                    spz_path,
                    spz_path.stat().st_size / 1024.0,
                )
                return "splat-transform"
            logger.warning(
                "splat-transform exited with code %d (stderr: %s); falling back to Python SPZ v2 writer",
                proc.returncode,
                (proc.stderr or proc.stdout).strip()[:400],
            )
        except Exception as exc:
            logger.warning("splat-transform invocation failed (%s); falling back to Python SPZ v2 writer", exc)

    _write_spz_v2_python(ply_path, spz_path)
    return "python_spz_v2"


# ---------------------------------------------------------------------------
# Main Orchestrator
# ---------------------------------------------------------------------------

def run_pipeline() -> int:
    start_time = time.monotonic()
    cfg: JobConfig | None = None
    reporter: ProgressReporter | None = None

    try:
        cfg = JobConfig.from_env()
        reporter = ProgressReporter(cfg, start_time=start_time)
        logger.info(
            "Starting 3DGS job_id=%s audit_id=%s zone=%s preset=%s backend=%s",
            cfg.job_id,
            cfg.audit_id,
            cfg.zone_name,
            cfg.pipeline_preset,
            cfg.backend_engine,
        )

        # Prepare clean working directory
        if WORK_DIR.exists():
            shutil.rmtree(WORK_DIR, ignore_errors=True)
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        FRAMES_DIR.mkdir(parents=True, exist_ok=True)

        # 1. Download raw video
        reporter.emit(
            "extracting_frames",
            8,
            "Worker started; downloading walkthrough video from storage",
            force=True,
            substage="download_video",
        )
        video_path = WORK_DIR / "input.mp4"
        download_input_video(cfg.input_video_uri, video_path)
        video_mb = video_path.stat().st_size / (1024 * 1024)

        # 2. Extract sharpest keyframes & thumbnail
        reporter.emit(
            "extracting_frames",
            12,
            f"Video downloaded ({video_mb:.1f} MB); scoring frames for sharpest keyframes",
            force=True,
            substage="score_frames",
        )
        thumbnail_path = WORK_DIR / "thumbnail.jpg"
        frame_paths = extract_keyframes(
            video_path=video_path,
            frames_dir=FRAMES_DIR,
            thumbnail_path=thumbnail_path,
            preset=cfg.pipeline_preset,
            reporter=reporter,
        )

        # Upload preview thumbnail early so clients can show it while 3DGS runs
        thumbnail_uri = upload_output_file(thumbnail_path, cfg.output_prefix, "thumbnail.jpg", "image/jpeg")
        reporter.emit(
            "reconstructing_3dgs",
            30,
            f"Extracted {len(frame_paths)} sharp keyframes; initializing 3D Gaussian reconstruction",
            force=True,
            substage="init_reconstruction",
            keyframes_extracted=len(frame_paths),
            thumbnail_uri=thumbnail_uri,
        )

        # 3. Reconstruct 3D Gaussians
        recon = reconstruct_3dgs(cfg, frame_paths, WORK_DIR, reporter=reporter)

        # 4. Compress scene.ply -> scene.spz
        reporter.emit(
            "compressing_spz",
            86,
            f"Compressing {recon.gaussian_count:,} 3D Gaussian splats into .spz format",
            force=True,
            substage="compress_spz",
            engine_used=recon.engine_used,
            gaussian_count=recon.gaussian_count,
            eta_seconds=5.0,
        )
        spz_path = WORK_DIR / "scene.spz"
        spz_encoder = compress_ply_to_spz(recon.ply_path, spz_path)

        elapsed_seconds = round(time.monotonic() - start_time, 2)
        file_size_bytes = spz_path.stat().st_size

        # 5. Upload scene.spz and metadata.json (thumbnail already uploaded early)
        reporter.emit(
            "compressing_spz",
            94,
            f"Uploading compressed .spz ({file_size_bytes / (1024 * 1024):.2f} MB) to storage",
            force=True,
            substage="upload_outputs",
            engine_used=recon.engine_used,
            gaussian_count=recon.gaussian_count,
            eta_seconds=2.0,
        )
        scene_spz_uri = upload_output_file(spz_path, cfg.output_prefix, "scene.spz", "application/octet-stream")

        metadata = {
            "job_id": cfg.job_id,
            "audit_id": cfg.audit_id,
            "zone_name": cfg.zone_name,
            "pipeline_preset": cfg.pipeline_preset,
            "gaussian_count": recon.gaussian_count,
            "file_size_bytes": file_size_bytes,
            "metric_scale_calibrated": recon.metric_scale_calibrated,
            "camera_presets": recon.camera_presets,
            "engine_used": recon.engine_used,
            "spz_encoder": spz_encoder,
            "keyframes_extracted": len(frame_paths),
            "elapsed_seconds": elapsed_seconds,
            "quality_metrics": recon.quality_metrics,
            "coordinate_frame": "threejs_rub",
            "scene_spz_uri": scene_spz_uri,
            "thumbnail_uri": thumbnail_uri,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        metadata_path = WORK_DIR / "metadata.json"
        metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        metadata_uri = upload_output_file(metadata_path, cfg.output_prefix, "metadata.json", "application/json")
        metadata["metadata_uri"] = metadata_uri

        # 6. Final ready progress.json + webhook callback (synchronous flush)
        reporter.emit_sync(
            "ready",
            100,
            f"3D Gaussian Splatting scene ready ({recon.engine_used}, {recon.gaussian_count:,} Gaussians)",
            substage="complete",
            engine_used=recon.engine_used,
            keyframes_extracted=len(frame_paths),
            gaussian_count=recon.gaussian_count,
            eta_seconds=0.0,
            metrics=recon.quality_metrics or None,
            thumbnail_uri=thumbnail_uri,
            extra={
                "scene_spz_uri": scene_spz_uri,
                "thumbnail_uri": thumbnail_uri,
                "metadata_uri": metadata_uri,
                "metadata": metadata,
            },
        )

        logger.info(
            "Job %s complete in %.2fs (engine=%s, gaussians=%d, spz=%d bytes)",
            cfg.job_id,
            elapsed_seconds,
            recon.engine_used,
            recon.gaussian_count,
            file_size_bytes,
        )
        return 0

    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        logger.error("3DGS reconstruction failed: %s\n%s", err_msg, traceback.format_exc())
        if cfg is not None:
            try:
                err_path = WORK_DIR / "error.json"
                err_path.parent.mkdir(parents=True, exist_ok=True)
                err_path.write_text(
                    json.dumps(
                        {
                            "job_id": cfg.job_id,
                            "status": "failed",
                            "error": err_msg,
                            "failed_at": datetime.now(timezone.utc).isoformat(),
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                upload_output_file(err_path, cfg.output_prefix, "error.json", "application/json")
            except Exception:
                pass
            if reporter is not None:
                reporter.emit_sync(
                    "failed",
                    0,
                    f"Reconstruction failed: {err_msg}",
                    substage="failed",
                    extra={"error": err_msg},
                )
            else:
                send_webhook(
                    cfg,
                    "failed",
                    0,
                    f"Reconstruction failed: {err_msg}",
                    extra={"error": err_msg},
                )
        return 1
    finally:
        if reporter is not None:
            reporter.close()


if __name__ == "__main__":
    sys.exit(run_pipeline())
