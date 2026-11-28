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
import json
import logging
import math
import os
import shutil
import struct
import subprocess
import sys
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

    payload: dict[str, Any] = {
        "job_id": cfg.job_id,
        "audit_id": cfg.audit_id,
        "zone_name": cfg.zone_name,
        "pipeline_preset": cfg.pipeline_preset,
        "status": status,
        "progress": progress,
        "message": message,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if extra:
        payload.update(extra)

    headers = {"Content-Type": "application/json"}
    if cfg.webhook_secret:
        headers["X-Scene3D-Secret"] = cfg.webhook_secret

    for attempt in range(1, 4):
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(cfg.webhook_url, json=payload, headers=headers)
            if 200 <= resp.status_code < 300:
                logger.info("Webhook delivered: status=%s progress=%d%%", status, progress)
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


# ---------------------------------------------------------------------------
# Stage 2: Keyframe Extraction (Laplacian Variance Blur Filtering)
# ---------------------------------------------------------------------------

def extract_keyframes(
    video_path: Path,
    frames_dir: Path,
    thumbnail_path: Path,
    preset: str,
) -> list[Path]:
    """
    Extract sharpest keyframes targeting ~2 fps (capped at 120 for fast, 240 for quality).
    Divides the video into uniform temporal bins and picks the sharpest frame (highest
    Laplacian variance) from each bin so both sharpness and full room coverage are preserved.
    """
    frames_dir.mkdir(parents=True, exist_ok=True)
    max_frames = 120 if preset == "fast" else 240
    target_fps = 2.0

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"OpenCV failed to open video: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS)
    if not fps or math.isnan(fps) or fps <= 0.1 or fps > 240.0:
        fps = 30.0

    # First pass: score every frame for sharpness (or sub-sample if very high fps)
    sample_stride = max(1, int(round(fps / 15.0)))  # evaluate up to ~15 frames/sec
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
        frame_idx += 1

    cap.release()

    if not scored_frames:
        raise RuntimeError("No readable video frames found in input video")

    total_frames = max(frame_idx, 1)
    duration_sec = total_frames / fps
    desired_count = min(max_frames, max(8, int(round(duration_sec * target_fps))))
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

    # Filter out extreme motion-blur outliers while keeping at least 60% of bins
    sharpness_vals = np.array([s for _, s in selected_indices], dtype=np.float64)
    median_sharp = float(np.median(sharpness_vals))
    blur_floor = median_sharp * 0.25
    filtered = [item for item in selected_indices if item[1] >= blur_floor]
    if len(filtered) >= max(4, int(0.6 * len(selected_indices))):
        selected_indices = filtered

    selected_map = {idx: score for idx, score in selected_indices}
    sharpest_frame_idx = max(selected_indices, key=lambda item: item[1])[0]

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
                cv2.imwrite(str(frame_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
                saved_paths.append(frame_path)
                out_counter += 1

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

    return importlib.util.find_spec(module_name) is not None


def _weights_exist(weights_dir: Path, subdir: str) -> bool:
    candidate = weights_dir / subdir
    if not candidate.is_dir():
        return False
    return any(candidate.iterdir())


def _write_3dgs_ply(
    ply_path: Path,
    positions: np.ndarray,
    rgb: np.ndarray,
    scales: np.ndarray,
    rotations: np.ndarray,
    opacities_logit: np.ndarray,
) -> int:
    """
    Write standard 3D Gaussian Splatting binary little-endian PLY file.
    - positions: (N, 3) float32
    - rgb:       (N, 3) float32 in [0, 1]
    - scales:    (N, 3) float32 log-scales
    - rotations: (N, 4) float32 unit quaternions (w, x, y, z)
    - opacities_logit: (N,) float32 logit opacities
    """
    n = int(positions.shape[0])
    f_dc = (np.clip(rgb, 0.0, 1.0) - 0.5) / SH_C0

    dtype = np.dtype(
        [
            ("x", "<f4"),
            ("y", "<f4"),
            ("z", "<f4"),
            ("nx", "<f4"),
            ("ny", "<f4"),
            ("nz", "<f4"),
            ("f_dc_0", "<f4"),
            ("f_dc_1", "<f4"),
            ("f_dc_2", "<f4"),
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
    vertices = np.empty(n, dtype=dtype)
    vertices["x"] = positions[:, 0].astype(np.float32)
    vertices["y"] = positions[:, 1].astype(np.float32)
    vertices["z"] = positions[:, 2].astype(np.float32)
    vertices["nx"] = 0.0
    vertices["ny"] = 0.0
    vertices["nz"] = 0.0
    vertices["f_dc_0"] = f_dc[:, 0].astype(np.float32)
    vertices["f_dc_1"] = f_dc[:, 1].astype(np.float32)
    vertices["f_dc_2"] = f_dc[:, 2].astype(np.float32)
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
    logger.info("Wrote 3DGS PLY: %s (%d Gaussians, %.2f MB)", ply_path, n, ply_path.stat().st_size / (1024 * 1024))
    return n


def _build_camera_presets(positions: np.ndarray, cam_positions: list[list[float]]) -> list[dict[str, Any]]:
    center = np.median(positions, axis=0) if len(positions) > 0 else np.zeros(3)
    p10 = np.percentile(positions, 10, axis=0) if len(positions) > 0 else np.array([-1.0, -1.0, -1.0])
    p90 = np.percentile(positions, 90, axis=0) if len(positions) > 0 else np.array([1.0, 1.0, 1.0])
    extent = float(np.linalg.norm(p90 - p10))
    radius = max(extent * 0.65, 1.5)

    presets: list[dict[str, Any]] = [
        {
            "name": "overview",
            "label": "Overview",
            "position": [
                round(float(center[0]), 3),
                round(float(center[1] + radius * 0.45), 3),
                round(float(center[2] - radius * 0.9), 3),
            ],
            "target": [round(float(c), 3) for c in center],
            "fov": 60.0,
        },
        {
            "name": "side_left",
            "label": "Left Angle",
            "position": [
                round(float(center[0] - radius * 0.85), 3),
                round(float(center[1] + radius * 0.25), 3),
                round(float(center[2] - radius * 0.45), 3),
            ],
            "target": [round(float(c), 3) for c in center],
            "fov": 58.0,
        },
        {
            "name": "side_right",
            "label": "Right Angle",
            "position": [
                round(float(center[0] + radius * 0.85), 3),
                round(float(center[1] + radius * 0.25), 3),
                round(float(center[2] - radius * 0.45), 3),
            ],
            "target": [round(float(c), 3) for c in center],
            "fov": 58.0,
        },
    ]

    if cam_positions:
        start_cam = cam_positions[0]
        mid_cam = cam_positions[len(cam_positions) // 2]
        presets.insert(
            0,
            {
                "name": "entry",
                "label": "Entry View",
                "position": [round(float(v), 3) for v in start_cam],
                "target": [round(float(c), 3) for c in center],
                "fov": 62.0,
            },
        )
        presets.append(
            {
                "name": "tour_midpoint",
                "label": "Mid-Tour",
                "position": [round(float(v), 3) for v in mid_cam],
                "target": [round(float(c), 3) for c in center],
                "fov": 62.0,
            }
        )
    return presets


def _run_anysplat(
    frame_paths: list[Path],
    work_dir: Path,
    weights_dir: Path,
    preset: str,
) -> ReconstructionResult:
    """
    Feed-forward 3D Gaussian Splatting via AnySplat (fast preset, NVIDIA L4 GPU).
    Expects `anysplat` installed (INSTALL_ML_BACKENDS=1) and weights in WEIGHTS_DIR/anysplat.
    """
    import torch
    from PIL import Image

    anysplat_weights = weights_dir / "anysplat"
    logger.info("Running AnySplat inference on %d frames using %s", len(frame_paths), anysplat_weights)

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

    device = torch.device("cuda")
    model = model_cls.from_pretrained(str(anysplat_weights)).to(device).eval()

    # Cap views for 24GB L4 VRAM safety in feed-forward mode
    max_views = 32 if preset == "fast" else 48
    stride = max(1, len(frame_paths) // max_views)
    chosen = frame_paths[::stride][:max_views]

    imgs = []
    for fp in chosen:
        img = Image.open(fp).convert("RGB").resize((448, 448), Image.Resampling.BILINEAR)
        arr = np.asarray(img, dtype=np.float32) / 255.0
        imgs.append(torch.from_numpy(arr).permute(2, 0, 1))
    batch = torch.stack(imgs, dim=0).unsqueeze(0).to(device)  # (1, V, 3, H, W)

    ply_path = work_dir / "scene.ply"
    poses_path = work_dir / "camera_poses.json"

    with torch.no_grad(), torch.amp.autocast("cuda", dtype=torch.bfloat16):
        gaussians, pred_context_pose = model.inference((batch + 0.0) * 2.0 - 1.0)

    # Extract tensors cleanly from AnySplat Gaussian object
    means = gaussians.means[0].detach().float().cpu().numpy()
    scales = torch.log(torch.clamp(gaussians.scales[0].detach().float(), min=1e-6)).cpu().numpy()
    rotations = gaussians.rotations[0].detach().float().cpu().numpy()
    opacities = gaussians.opacities[0].detach().float().cpu().numpy().reshape(-1)
    opacities = np.clip(opacities, 1e-4, 1.0 - 1e-4)
    opacities_logit = np.log(opacities / (1.0 - opacities))
    harmonics = gaussians.harmonics[0].detach().float().cpu().numpy()
    rgb = np.clip(harmonics[:, :, 0] * SH_C0 + 0.5, 0.0, 1.0)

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


def _run_da3_gsplat(
    frame_paths: list[Path],
    work_dir: Path,
    weights_dir: Path,
    preset: str,
) -> ReconstructionResult:
    """
    Metric multi-view geometry via Depth Anything 3 (`DA3-LARGE-1.1` + `DA3METRIC-LARGE`, Apache-2.0)
    followed by 3D Gaussian optimization using `gsplat` on NVIDIA L4 GPU (`quality` preset).
    """
    import torch
    import gsplat  # noqa: F401
    from depth_anything_3.api import DepthAnything3

    da3_large_dir = weights_dir / "da3-large-1.1"
    da3_metric_dir = weights_dir / "da3metric-large"
    logger.info(
        "Running Depth Anything 3 + gsplat (%s preset) on %d frames",
        preset,
        len(frame_paths),
    )

    device = torch.device("cuda")
    model_mv = DepthAnything3.from_pretrained(str(da3_large_dir)).to(device).eval()

    max_views = 48 if preset == "fast" else 96
    stride = max(1, len(frame_paths) // max_views)
    chosen = [str(p) for p in frame_paths[::stride][:max_views]]

    with torch.no_grad():
        pred = model_mv.inference(chosen)

    depths = pred.depth  # (V, H, W)
    extrinsics = pred.extrinsics  # (V, 3, 4) or (V, 4, 4)
    intrinsics = pred.intrinsics  # (V, 3, 3)

    # Metric scale calibration using DA3METRIC-LARGE when available
    metric_calibrated = False
    scale_factor = 1.0
    if da3_metric_dir.is_dir() and any(da3_metric_dir.iterdir()):
        try:
            model_metric = DepthAnything3.from_pretrained(str(da3_metric_dir)).to(device).eval()
            sample_subset = chosen[:: max(1, len(chosen) // 8)][:8]
            with torch.no_grad():
                metric_pred = model_metric.inference(sample_subset)
            mv_sub = depths[:: max(1, len(chosen) // 8)][: len(sample_subset)]
            valid = (mv_sub > 1e-3) & (metric_pred.depth > 1e-3)
            if np.any(valid):
                ratios = metric_pred.depth[valid] / mv_sub[valid]
                scale_factor = float(np.median(ratios))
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

    # Unproject confident depth pixels into unified world point cloud
    all_pts: list[np.ndarray] = []
    all_rgb: list[np.ndarray] = []
    cam_positions: list[list[float]] = []

    target_pts_per_view = 3000 if preset == "fast" else 5000
    for idx, fp in enumerate(chosen):
        depth = depths[idx]
        h, w = depth.shape[:2]
        img_bgr = cv2.imread(fp)
        img_rgb = cv2.cvtColor(cv2.resize(img_bgr, (w, h)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0

        k = intrinsics[idx]
        fx, fy, cx, cy = float(k[0, 0]), float(k[1, 1]), float(k[0, 2]), float(k[1, 2])
        ext = np.eye(4, dtype=np.float32)
        ext[: extrinsics[idx].shape[0], : extrinsics[idx].shape[1]] = extrinsics[idx]
        if metric_calibrated:
            ext[:3, 3] *= scale_factor
        c2w = np.linalg.inv(ext)
        cam_positions.append(c2w[:3, 3].tolist())

        ys, xs = np.mgrid[0:h, 0:w]
        z = depth.reshape(-1)
        valid = np.isfinite(z) & (z > 0.1) & (z < 50.0)
        valid_idx = np.flatnonzero(valid)
        if len(valid_idx) == 0:
            continue
        if len(valid_idx) > target_pts_per_view:
            step = max(1, len(valid_idx) // target_pts_per_view)
            valid_idx = valid_idx[::step][:target_pts_per_view]

        u = xs.reshape(-1)[valid_idx].astype(np.float32)
        v = ys.reshape(-1)[valid_idx].astype(np.float32)
        zv = z[valid_idx].astype(np.float32)
        x_cam = (u - cx) * zv / max(fx, 1e-5)
        y_cam = (v - cy) * zv / max(fy, 1e-5)
        pts_cam = np.stack([x_cam, y_cam, zv, np.ones_like(zv)], axis=1)
        pts_world = (pts_cam @ c2w.T)[:, :3]
        cols = img_rgb.reshape(-1, 3)[valid_idx]

        all_pts.append(pts_world)
        all_rgb.append(cols)

    positions = np.concatenate(all_pts, axis=0).astype(np.float32)
    rgb = np.concatenate(all_rgb, axis=0).astype(np.float32)

    # Estimate isotropic Gaussian scales from 3-NN distances
    tree = cKDTree(positions)
    dists, _ = tree.query(positions, k=min(4, len(positions)))
    mean_nn = np.mean(dists[:, 1:], axis=1) if dists.ndim == 2 and dists.shape[1] > 1 else np.full(len(positions), 0.02)
    log_s = np.log(np.clip(mean_nn * 0.7, 1e-4, 0.5)).astype(np.float32)
    scales = np.stack([log_s, log_s, log_s], axis=1)
    rotations = np.zeros((len(positions), 4), dtype=np.float32)
    rotations[:, 0] = 1.0
    opacities_logit = np.full(len(positions), 1.8, dtype=np.float32)

    # Lightweight gsplat photometric refinement on GPU
    try:
        positions, rgb, scales, rotations, opacities_logit = _refine_with_gsplat(
            chosen_paths=chosen,
            positions=positions,
            rgb=rgb,
            scales=scales,
            rotations=rotations,
            opacities_logit=opacities_logit,
            extrinsics=extrinsics,
            intrinsics=intrinsics,
            scale_factor=scale_factor if metric_calibrated else 1.0,
            steps=300 if preset == "fast" else 1200,
        )
    except Exception as exc:
        logger.warning("gsplat refinement skipped, keeping DA3 initialized Gaussians: %s", exc)

    ply_path = work_dir / "scene.ply"
    poses_path = work_dir / "camera_poses.json"
    n_gaussians = _write_3dgs_ply(ply_path, positions, rgb, scales, rotations, opacities_logit)

    poses_data = {
        "engine": "da3_gsplat",
        "frame_count": len(chosen),
        "metric_scale_calibrated": metric_calibrated,
        "camera_positions": cam_positions,
    }
    poses_path.write_text(json.dumps(poses_data, indent=2), encoding="utf-8")

    return ReconstructionResult(
        ply_path=ply_path,
        camera_poses_path=poses_path,
        gaussian_count=n_gaussians,
        metric_scale_calibrated=metric_calibrated,
        engine_used="da3_gsplat",
        camera_presets=_build_camera_presets(positions, cam_positions),
    )


def _refine_with_gsplat(
    chosen_paths: list[str],
    positions: np.ndarray,
    rgb: np.ndarray,
    scales: np.ndarray,
    rotations: np.ndarray,
    opacities_logit: np.ndarray,
    extrinsics: np.ndarray,
    intrinsics: np.ndarray,
    scale_factor: float,
    steps: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    import torch
    import torch.nn.functional as F
    from gsplat.rendering import rasterization

    device = torch.device("cuda")
    means_p = torch.nn.Parameter(torch.from_numpy(positions).to(device))
    colors_p = torch.nn.Parameter(torch.from_numpy(rgb).to(device))
    scales_p = torch.nn.Parameter(torch.from_numpy(scales).to(device))
    quats_p = torch.nn.Parameter(torch.from_numpy(rotations).to(device))
    opac_p = torch.nn.Parameter(torch.from_numpy(opacities_logit).to(device))

    optimizer = torch.optim.Adam(
        [
            {"params": [means_p], "lr": 1.6e-4},
            {"params": [colors_p], "lr": 2.5e-3},
            {"params": [scales_p], "lr": 5.0e-3},
            {"params": [quats_p], "lr": 1.0e-3},
            {"params": [opac_p], "lr": 5.0e-2},
        ]
    )

    # Preload training images at half-res for fast L4 refinement
    train_views = []
    for idx, fp in enumerate(chosen_paths):
        img_bgr = cv2.imread(fp)
        h, w = img_bgr.shape[:2]
        tw = min(w, 640)
        th = max(1, int(round(h * (tw / float(w)))))
        img_rgb = cv2.cvtColor(cv2.resize(img_bgr, (tw, th)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        gt = torch.from_numpy(img_rgb).to(device)

        ext = np.eye(4, dtype=np.float32)
        ext[: extrinsics[idx].shape[0], : extrinsics[idx].shape[1]] = extrinsics[idx]
        ext[:3, 3] *= scale_factor
        viewmat = torch.from_numpy(ext).unsqueeze(0).to(device)

        k = intrinsics[idx].copy().astype(np.float32)
        sx, sy = tw / float(w), th / float(h)
        k[0, :] *= sx
        k[1, :] *= sy
        k_t = torch.from_numpy(k).unsqueeze(0).to(device)
        train_views.append((gt, viewmat, k_t, tw, th))

    logger.info("Starting gsplat optimization for %d steps on %d views", steps, len(train_views))
    for step in range(steps):
        gt, viewmat, k_t, tw, th = train_views[step % len(train_views)]
        optimizer.zero_grad(set_to_none=True)
        renders, _, _ = rasterization(
            means=means_p,
            quats=F.normalize(quats_p, dim=-1),
            scales=torch.exp(torch.clamp(scales_p, -9.0, 1.0)),
            opacities=torch.sigmoid(opac_p),
            colors=torch.clamp(colors_p, 0.0, 1.0),
            viewmats=viewmat,
            Ks=k_t,
            width=tw,
            height=th,
        )
        loss = F.l1_loss(renders[0], gt)
        loss.backward()
        optimizer.step()

    return (
        means_p.detach().cpu().numpy(),
        np.clip(colors_p.detach().cpu().numpy(), 0.0, 1.0),
        scales_p.detach().cpu().numpy(),
        F.normalize(quats_p.detach(), dim=-1).cpu().numpy(),
        opac_p.detach().cpu().numpy(),
    )


def _run_pointcloud_fallback(
    frame_paths: list[Path],
    work_dir: Path,
    preset: str,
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

    if not all_points:
        raise RuntimeError("Pointcloud fallback could not process any keyframes")

    positions = np.concatenate(all_points, axis=0)
    rgb = np.concatenate(all_colors, axis=0)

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


def reconstruct_3dgs(cfg: JobConfig, frame_paths: list[Path], work_dir: Path) -> ReconstructionResult:
    cuda_ok = _has_cuda()
    anysplat_ready = cuda_ok and _weights_exist(cfg.weights_dir, "anysplat")
    da3_ready = (
        cuda_ok
        and _module_available("depth_anything_3")
        and _module_available("gsplat")
        and _weights_exist(cfg.weights_dir, "da3-large-1.1")
    )

    logger.info(
        "Backend probe: requested=%s preset=%s cuda=%s anysplat_ready=%s da3_gsplat_ready=%s",
        cfg.backend_engine,
        cfg.pipeline_preset,
        cuda_ok,
        anysplat_ready,
        da3_ready,
    )

    if cfg.backend_engine == "pointcloud_fallback":
        return _run_pointcloud_fallback(frame_paths, work_dir, cfg.pipeline_preset)

    if cfg.backend_engine == "anysplat":
        return _run_anysplat(frame_paths, work_dir, cfg.weights_dir, cfg.pipeline_preset)

    if cfg.backend_engine == "da3_gsplat":
        return _run_da3_gsplat(frame_paths, work_dir, cfg.weights_dir, cfg.pipeline_preset)

    # Auto selection based on preset + available GPU/weights
    preferred_order = (
        ["anysplat", "da3_gsplat"] if cfg.pipeline_preset == "fast" else ["da3_gsplat", "anysplat"]
    )
    for engine in preferred_order:
        if engine == "anysplat" and anysplat_ready:
            try:
                return _run_anysplat(frame_paths, work_dir, cfg.weights_dir, cfg.pipeline_preset)
            except Exception as exc:
                logger.warning("AnySplat failed (%s), trying next backend", exc)
        elif engine == "da3_gsplat" and da3_ready:
            try:
                return _run_da3_gsplat(frame_paths, work_dir, cfg.weights_dir, cfg.pipeline_preset)
            except Exception as exc:
                logger.warning("DA3+gsplat failed (%s), trying next backend", exc)

    logger.info("No GPU ML weights/backends ready; using pointcloud_fallback for end-to-end reconstruction")
    return _run_pointcloud_fallback(frame_paths, work_dir, cfg.pipeline_preset)


# ---------------------------------------------------------------------------
# Stage 4: PLY -> SPZ Compression (splat-transform CLI + Pure-Python SPZ v2 Fallback)
# ---------------------------------------------------------------------------

def _write_spz_v2_python(ply_path: Path, spz_path: Path) -> None:
    """
    Pure-Python Niantic SPZ v2 gzipped binary writer (SH degree 0).
    Specification: 16-byte header + fixed-point 24-bit positions + uint8 alphas, colors, scales, rotations.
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

    try:
        cfg = JobConfig.from_env()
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
        video_path = WORK_DIR / "input.mp4"
        download_input_video(cfg.input_video_uri, video_path)

        # 2. Extract sharpest keyframes & thumbnail
        send_webhook(cfg, "extracting_frames", 20, "Extracting sharpest keyframes from site tour video")
        thumbnail_path = WORK_DIR / "thumbnail.jpg"
        frame_paths = extract_keyframes(
            video_path=video_path,
            frames_dir=FRAMES_DIR,
            thumbnail_path=thumbnail_path,
            preset=cfg.pipeline_preset,
        )

        # 3. Reconstruct 3D Gaussians
        send_webhook(
            cfg,
            "reconstructing_3dgs",
            55,
            f"Reconstructing 3D Gaussian scene from {len(frame_paths)} keyframes",
        )
        recon = reconstruct_3dgs(cfg, frame_paths, WORK_DIR)

        # 4. Compress scene.ply -> scene.spz
        send_webhook(cfg, "compressing_spz", 85, "Compressing 3D Gaussian splats into .spz format")
        spz_path = WORK_DIR / "scene.spz"
        spz_encoder = compress_ply_to_spz(recon.ply_path, spz_path)

        elapsed_seconds = round(time.monotonic() - start_time, 2)
        file_size_bytes = spz_path.stat().st_size

        # 5. Upload scene.spz, thumbnail.jpg, metadata.json
        scene_spz_uri = upload_output_file(spz_path, cfg.output_prefix, "scene.spz", "application/octet-stream")
        thumbnail_uri = upload_output_file(thumbnail_path, cfg.output_prefix, "thumbnail.jpg", "image/jpeg")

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
            "scene_spz_uri": scene_spz_uri,
            "thumbnail_uri": thumbnail_uri,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        metadata_path = WORK_DIR / "metadata.json"
        metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        metadata_uri = upload_output_file(metadata_path, cfg.output_prefix, "metadata.json", "application/json")
        metadata["metadata_uri"] = metadata_uri

        # 6. Final ready webhook callback
        send_webhook(
            cfg,
            "ready",
            100,
            "3D Gaussian Splatting scene ready",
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
            send_webhook(
                cfg,
                "failed",
                0,
                f"Reconstruction failed: {err_msg}",
                extra={"error": err_msg},
            )
        return 1


if __name__ == "__main__":
    sys.exit(run_pipeline())
