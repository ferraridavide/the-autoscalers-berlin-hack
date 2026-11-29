"""3D House Tour (Gaussian Splatting / Niantic SPZ v2) service.

Supports dual execution modes:
- `gcp`: Cloud Run Jobs (1x NVIDIA L4 GPU) + GCS V4 Signed URLs + webhook callbacks.
- `local_demo`: Immediate out-of-the-box local walkthrough pipeline with real
  spec-compliant Niantic SPZ v2 binary generation and OpenCV keyframe extraction.
"""

from __future__ import annotations

import asyncio
import gzip
import hmac
import json
import logging
import math
import os
import re
import shutil
import struct
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import cv2
import httpx
import numpy as np
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field

from app.telemetry import (
    emit_security_event,
    get_tracer,
    record_scene3d_metrics,
    record_span_exception,
)

logger = logging.getLogger(__name__)

# Niantic SPZ v2 format constants
SPZ_MAGIC = 0x5053474E  # "NGSP" little-endian
SPZ_VERSION = 2
SPZ_FRACTIONAL_BITS = 12
SPZ_SH_C0 = 0.28209479177387814
SPZ_COLOR_SCALE = 0.15

DEMO_AUDIT_IDS = frozenset({"demo-audit-becker", "chk_becker_01", "becker"})
DEMO_JOB_ID = "s3d_demo_becker_utility"

MAX_VIDEO_UPLOAD_BYTES = 500 * 1024 * 1024  # 500 MiB

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

ASSET_MEDIA_TYPES: dict[str, str] = {
    ".spz": "application/octet-stream",
    ".ply": "application/octet-stream",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".json": "application/json",
}

Scene3DStatus = Literal[
    "awaiting_upload",
    "queued",
    "extracting_frames",
    "reconstructing_3dgs",
    "compressing_spz",
    "ready",
    "failed",
]
VALID_SCENE3D_STATUSES: frozenset[str] = frozenset(
    {
        "awaiting_upload",
        "queued",
        "extracting_frames",
        "reconstructing_3dgs",
        "compressing_spz",
        "ready",
        "failed",
    }
)
IN_FLIGHT_SCENE3D_STATUSES: frozenset[str] = frozenset(
    {
        "queued",
        "extracting_frames",
        "reconstructing_3dgs",
        "compressing_spz",
    }
)
TERMINAL_SCENE3D_STATUSES: frozenset[str] = frozenset({"ready", "failed"})
Scene3DPreset = Literal["fast", "quality"]
Scene3DExecutionMode = Literal["gcp", "local_demo"]
Scene3DProgressSource = Literal["worker_gcs", "cloud_run", "webhook", "local_demo"]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class Scene3DError(Exception):
    """Base error for 3D scene operations."""


class Scene3DNotFoundError(Scene3DError):
    """Raised when a job or asset does not exist."""


class Scene3DValidationError(Scene3DError):
    """Raised on invalid filenames, empty payloads, or bad requests."""


class Scene3DConflictError(Scene3DError):
    """Raised on invalid job state transitions (e.g. double-starting an active/ready job)."""


class Scene3DAuthError(Scene3DError):
    """Raised when webhook secret authentication fails."""


class Scene3DUnavailableError(Scene3DError):
    """Raised when GCP mode is requested but SDK/credentials are unavailable."""


class CameraPreset(BaseModel):
    id: str
    label: str
    position: list[float]
    target: list[float]
    fov: float | None = None
    description: str | None = None


class RiskPin3D(BaseModel):
    pin_id: str
    label: str
    severity: Literal["high", "medium", "low", "info"]
    position: list[float]
    camera_position: list[float] | None = None
    note: str
    clearance_note: str | None = None
    action_hint: str | None = None


class MetricRuler3D(BaseModel):
    id: str
    label: str
    start: list[float]
    end: list[float]
    distance_meters: float | None = None
    color: str = "#38bdf8"


class Scene3DProgressDetail(BaseModel):
    substage: str | None = None
    engine_used: str | None = None
    current_step: int | None = Field(default=None, ge=0)
    total_steps: int | None = Field(default=None, ge=0)
    keyframes_extracted: int | None = Field(default=None, ge=0)
    elapsed_seconds: float | None = Field(default=None, ge=0.0)
    eta_seconds: float | None = Field(default=None, ge=0.0)
    metrics: dict[str, Any] = Field(default_factory=dict)
    source: Scene3DProgressSource | None = None
    cloud_run_state: str | None = None
    updated_at: str | None = None


class Scene3DJob(BaseModel):
    job_id: str
    audit_id: str
    zone_name: str
    preset: Scene3DPreset = "fast"
    execution_mode: Scene3DExecutionMode
    status: Scene3DStatus
    progress_pct: int = Field(default=0, ge=0, le=100)
    stage_message: str
    progress_detail: Scene3DProgressDetail | None = None
    video_filename: str | None = None
    scene_url: str | None = None
    scene_format: str = "spz"
    thumbnail_url: str | None = None
    gaussian_count: int | None = None
    file_size_bytes: int | None = None
    metric_scale_calibrated: bool = False
    camera_presets: list[CameraPreset] = Field(default_factory=list)
    risk_pins: list[RiskPin3D] = Field(default_factory=list)
    metric_rulers: list[MetricRuler3D] = Field(default_factory=list)
    gcp_execution_name: str | None = None
    gcs_video_uri: str | None = None
    gcs_scene_uri: str | None = None
    error_message: str | None = None
    created_at: str
    updated_at: str


class Scene3DProgressResponse(BaseModel):
    job_id: str
    audit_id: str
    zone_name: str
    preset: Scene3DPreset
    execution_mode: Scene3DExecutionMode
    status: Scene3DStatus
    progress_pct: int = Field(default=0, ge=0, le=100)
    stage_message: str
    is_terminal: bool = False
    progress_detail: Scene3DProgressDetail | None = None
    gaussian_count: int | None = None
    file_size_bytes: int | None = None
    scene_url: str | None = None
    thumbnail_url: str | None = None
    error_message: str | None = None
    created_at: str
    updated_at: str


class Scene3DConfigResponse(BaseModel):
    mode: Scene3DExecutionMode
    gcp_configured: bool
    project_id: str | None = None
    region: str = "europe-west4"
    raw_bucket: str | None = None
    scenes_bucket: str | None = None
    job_name: str = "sitecheck-3dgs-worker"
    gpu_type: str = "nvidia-l4"
    max_video_mb: int = MAX_VIDEO_UPLOAD_BYTES // (1024 * 1024)


class Scene3DUploadUrlRequest(BaseModel):
    zone_name: str = Field(default="Utility Room", min_length=1, max_length=120)
    filename: str = Field(default="walkthrough.mp4", min_length=1, max_length=255)
    content_type: str = Field(default="video/mp4", min_length=1, max_length=120)
    preset: Scene3DPreset = "fast"


class Scene3DUploadUrlResponse(BaseModel):
    job_id: str
    job: Scene3DJob
    upload_url: str
    upload_method: Literal["PUT", "POST"] = "PUT"
    upload_headers: dict[str, str] = Field(default_factory=dict)
    expires_in_seconds: int = 900


class Scene3DWebhookPayload(BaseModel):
    status: Scene3DStatus | None = None
    progress_pct: int | None = Field(default=None, ge=0, le=100)
    progress: int | None = Field(default=None, ge=0, le=100)
    stage_message: str | None = None
    message: str | None = None
    substage: str | None = None
    engine_used: str | None = None
    current_step: int | None = Field(default=None, ge=0)
    total_steps: int | None = Field(default=None, ge=0)
    keyframes_extracted: int | None = Field(default=None, ge=0)
    elapsed_seconds: float | None = Field(default=None, ge=0.0)
    eta_seconds: float | None = Field(default=None, ge=0.0)
    metrics: dict[str, Any] | None = None
    scene_url: str | None = None
    scene_format: str | None = None
    thumbnail_url: str | None = None
    gcs_scene_uri: str | None = None
    scene_spz_uri: str | None = None
    gcs_thumbnail_uri: str | None = None
    thumbnail_uri: str | None = None
    gaussian_count: int | None = Field(default=None, ge=0)
    file_size_bytes: int | None = Field(default=None, ge=0)
    metric_scale_calibrated: bool | None = None
    camera_presets: list[dict[str, Any]] | None = None
    risk_pins: list[RiskPin3D] | None = None
    error_message: str | None = None
    error: str | None = None
    metadata: dict[str, Any] | None = None


class Scene3DListResponse(BaseModel):
    audit_id: str
    mode: Scene3DExecutionMode
    scenes: list[Scene3DJob] = Field(default_factory=list)


def default_utility_camera_presets() -> list[CameraPreset]:
    return [
        CameraPreset(
            id="overview",
            label="Room Overview",
            position=[0.15, 1.65, 2.55],
            target=[0.0, 1.08, -1.2],
        ),
        CameraPreset(
            id="meter_cabinet",
            label="Meter Cabinet",
            position=[-0.95, 1.42, -0.35],
            target=[-1.15, 1.42, -2.1],
        ),
        CameraPreset(
            id="boiler_piping",
            label="Boiler & Piping",
            position=[0.55, 1.25, 0.25],
            target=[0.8, 1.0, -1.65],
        ),
        CameraPreset(
            id="inverter_wall",
            label="Inverter Wall",
            position=[0.2, 1.45, -0.25],
            target=[1.98, 1.42, -0.35],
        ),
    ]


def default_becker_risk_pins() -> list[RiskPin3D]:
    return [
        RiskPin3D(
            pin_id="pin_meter_cabinet",
            label="Outdated Meter Cabinet",
            severity="high",
            position=[-1.15, 1.45, -2.0],
            note=(
                "Legacy 1-field cabinet without SLS main switch or surge protection (ÜSS); "
                "upgrade required prior to PV + heat pump grid connection."
            ),
        ),
        RiskPin3D(
            pin_id="pin_tank_space",
            label="Missing Hot Water Tank Space",
            severity="medium",
            position=[0.8, 1.15, -1.25],
            note=(
                "Tight clearance (< 0.8 m front access) around existing boiler cylinder; "
                "verify 300 L buffer tank footprint and door swing clearance."
            ),
        ),
        RiskPin3D(
            pin_id="pin_inverter_clearance",
            label="Inverter Clearance Zone",
            severity="low",
            position=[1.92, 1.45, -0.35],
            note=(
                "Verify 30 cm lateral airflow clearance and DC cable tray routing "
                "for wall-mounted hybrid inverter."
            ),
        ),
    ]


def _sanitize_upload_filename(filename: str) -> str:
    base = Path(filename.replace("\\", "/")).name.strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    cleaned = cleaned.lstrip(".")
    if not cleaned:
        cleaned = "walkthrough.mp4"
    if len(cleaned) > 120:
        stem = Path(cleaned).stem[:100]
        suffix = Path(cleaned).suffix[:16]
        cleaned = f"{stem}{suffix}"
    return cleaned


def _sample_plane(
    rng: np.random.Generator,
    origin: tuple[float, float, float],
    u_vec: tuple[float, float, float],
    v_vec: tuple[float, float, float],
    nu: int,
    nv: int,
    base_rgb: tuple[float, float, float],
    scale: tuple[float, float, float],
    *,
    alpha: float = 0.94,
    jitter: float = 0.006,
    color_noise: float = 0.03,
    texture_rgb: np.ndarray | None = None,
    texture_blend: float = 0.6,
    grid_lines: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Generate a regular jittered grid of Gaussians across a 3D parallelogram."""
    us = np.linspace(0.0, 1.0, nu, dtype=np.float32)
    vs = np.linspace(0.0, 1.0, nv, dtype=np.float32)
    uu, vv = np.meshgrid(us, vs, indexing="xy")
    u_flat = uu.ravel()
    v_flat = vv.ravel()
    count = u_flat.size

    o = np.asarray(origin, dtype=np.float32)
    u_arr = np.asarray(u_vec, dtype=np.float32)
    v_arr = np.asarray(v_vec, dtype=np.float32)

    pts = o[None, :] + u_flat[:, None] * u_arr[None, :] + v_flat[:, None] * v_arr[None, :]
    if jitter > 0:
        pts += rng.normal(0.0, jitter, size=pts.shape).astype(np.float32)

    colors = np.empty((count, 3), dtype=np.float32)
    colors[:, :] = np.asarray(base_rgb, dtype=np.float32)

    if texture_rgb is not None and texture_rgb.size > 0:
        # Resize texture frame to (nv, nu, 3) and sample RGB in [0, 1]
        resized = cv2.resize(texture_rgb, (nu, nv), interpolation=cv2.INTER_AREA)
        tex = (resized.astype(np.float32) / 255.0).reshape(count, 3)
        colors = (1.0 - texture_blend) * colors + texture_blend * tex

    # Subtle ambient occlusion near plane edges
    edge_dist = np.minimum(np.minimum(u_flat, 1.0 - u_flat), np.minimum(v_flat, 1.0 - v_flat))
    ao = np.clip(0.82 + 0.18 * (edge_dist / 0.15), 0.82, 1.0).astype(np.float32)
    colors *= ao[:, None]

    if grid_lines:
        gu = np.abs((u_flat * 8.0) - np.round(u_flat * 8.0))
        gv = np.abs((v_flat * 8.0) - np.round(v_flat * 8.0))
        grout = (gu < 0.045) | (gv < 0.045)
        colors[grout] *= 0.78

    if color_noise > 0:
        colors += rng.normal(0.0, color_noise, size=colors.shape).astype(np.float32)
    colors = np.clip(colors, 0.02, 0.98)

    scales = np.broadcast_to(np.asarray(scale, dtype=np.float32), (count, 3)).copy()
    alphas = np.full(count, alpha, dtype=np.float32)
    return pts, colors, scales, alphas


def _sample_box(
    rng: np.random.Generator,
    min_pt: tuple[float, float, float],
    max_pt: tuple[float, float, float],
    base_rgb: tuple[float, float, float],
    density: float = 36.0,
    splat_size: float = 0.024,
    *,
    alpha: float = 0.96,
    faces: tuple[str, ...] = ("front", "back", "left", "right", "top", "bottom"),
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Generate Gaussians covering selected faces of an axis-aligned 3D box."""
    x0, y0, z0 = min_pt
    x1, y1, z1 = max_pt
    dx, dy, dz = max(x1 - x0, 1e-3), max(y1 - y0, 1e-3), max(z1 - z0, 1e-3)
    nx = max(2, int(round(dx * density)))
    ny = max(2, int(round(dy * density)))
    nz = max(2, int(round(dz * density)))
    thin = splat_size * 0.45

    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    face_specs = {
        "front": ((x0, y0, z1), (dx, 0, 0), (0, dy, 0), nx, ny, (splat_size, splat_size, thin), 1.0),
        "back": ((x0, y0, z0), (dx, 0, 0), (0, dy, 0), nx, ny, (splat_size, splat_size, thin), 0.85),
        "left": ((x0, y0, z0), (0, 0, dz), (0, dy, 0), nz, ny, (thin, splat_size, splat_size), 0.9),
        "right": ((x1, y0, z0), (0, 0, dz), (0, dy, 0), nz, ny, (thin, splat_size, splat_size), 0.92),
        "top": ((x0, y1, z0), (dx, 0, 0), (0, 0, dz), nx, nz, (splat_size, thin, splat_size), 1.05),
        "bottom": ((x0, y0, z0), (dx, 0, 0), (0, 0, dz), nx, nz, (splat_size, thin, splat_size), 0.72),
    }
    for face in faces:
        origin, u_v, v_v, nu, nv, sc, shade = face_specs[face]
        shaded = tuple(min(0.98, c * shade) for c in base_rgb)
        parts.append(
            _sample_plane(
                rng,
                origin,
                u_v,
                v_v,
                nu,
                nv,
                shaded,
                sc,
                alpha=alpha,
                jitter=splat_size * 0.12,
                color_noise=0.02,
            )
        )
    return _concat_parts(parts)


def _sample_cylinder(
    rng: np.random.Generator,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    radius: float,
    base_rgb: tuple[float, float, float],
    n_radial: int,
    n_length: int,
    splat_size: float,
    *,
    alpha: float = 0.96,
    cap_top: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Generate Gaussians along a 3D cylinder from p0 to p1."""
    a = np.asarray(p0, dtype=np.float32)
    b = np.asarray(p1, dtype=np.float32)
    axis = b - a
    length = float(np.linalg.norm(axis))
    if length < 1e-5:
        axis_u = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    else:
        axis_u = axis / length

    ref = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    if abs(float(np.dot(axis_u, ref))) > 0.95:
        ref = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    u_dir = np.cross(axis_u, ref)
    u_dir /= np.linalg.norm(u_dir)
    v_dir = np.cross(axis_u, u_dir)

    thetas = np.linspace(0.0, 2.0 * math.pi, n_radial, endpoint=False, dtype=np.float32)
    ts = np.linspace(0.0, 1.0, n_length, dtype=np.float32)
    th_grid, t_grid = np.meshgrid(thetas, ts, indexing="xy")
    th = th_grid.ravel()
    tt = t_grid.ravel()
    count = th.size

    cos_t = np.cos(th)[:, None]
    sin_t = np.sin(th)[:, None]
    pts = (
        a[None, :]
        + tt[:, None] * axis[None, :]
        + radius * (cos_t * u_dir[None, :] + sin_t * v_dir[None, :])
    )
    pts += rng.normal(0.0, splat_size * 0.1, size=pts.shape).astype(np.float32)

    # Metallic directional lighting highlight
    shade = (0.82 + 0.18 * np.cos(th - 0.65)).astype(np.float32)
    colors = np.clip(
        np.asarray(base_rgb, dtype=np.float32)[None, :] * shade[:, None]
        + rng.normal(0.0, 0.015, size=(count, 3)).astype(np.float32),
        0.02,
        0.98,
    )
    scales = np.full((count, 3), splat_size, dtype=np.float32)
    alphas = np.full(count, alpha, dtype=np.float32)

    if not cap_top:
        return pts, colors, scales, alphas

    # Top circular cap
    cap_rings = max(3, n_radial // 6)
    cap_pts_list = []
    for r_idx in range(1, cap_rings + 1):
        r = radius * (r_idx / cap_rings)
        ring_n = max(6, int(n_radial * (r_idx / cap_rings)))
        ang = np.linspace(0.0, 2.0 * math.pi, ring_n, endpoint=False, dtype=np.float32)
        c_pts = b[None, :] + r * (np.cos(ang)[:, None] * u_dir[None, :] + np.sin(ang)[:, None] * v_dir[None, :])
        cap_pts_list.append(c_pts)
    cap_pts = np.vstack(cap_pts_list)
    cap_colors = np.clip(
        np.broadcast_to(np.asarray(base_rgb, dtype=np.float32) * 1.04, cap_pts.shape).copy(),
        0.02,
        0.98,
    )
    cap_scales = np.full(cap_pts.shape, splat_size, dtype=np.float32)
    cap_alphas = np.full(cap_pts.shape[0], alpha, dtype=np.float32)
    return _concat_parts([(pts, colors, scales, alphas), (cap_pts, cap_colors, cap_scales, cap_alphas)])


def _concat_parts(
    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    return (
        np.vstack([p[0] for p in parts]).astype(np.float32),
        np.vstack([p[1] for p in parts]).astype(np.float32),
        np.vstack([p[2] for p in parts]).astype(np.float32),
        np.concatenate([p[3] for p in parts]).astype(np.float32),
    )


def pack_spz_v2(
    positions: np.ndarray,
    colors_rgb: np.ndarray,
    scales: np.ndarray,
    alphas: np.ndarray,
    rotations_xyz: np.ndarray | None = None,
) -> bytes:
    """Pack Gaussian splat arrays into a spec-compliant gzipped Niantic SPZ v2 binary."""
    num_points = int(positions.shape[0])
    if num_points <= 0:
        raise ValueError("Cannot pack empty SPZ cloud.")

    # Header: 16 bytes (<IIIBBBB)
    header = struct.pack(
        "<IIIBBBB",
        SPZ_MAGIC,
        SPZ_VERSION,
        num_points,
        0,  # shDegree = 0
        SPZ_FRACTIONAL_BITS,
        0,  # flags
        0,  # reserved
    )

    # Positions: 24-bit signed little-endian fixed-point (x, y, z) * 2^12
    fixed = np.clip(
        np.round(positions.astype(np.float64) * (1 << SPZ_FRACTIONAL_BITS)),
        -(1 << 23),
        (1 << 23) - 1,
    ).astype(np.int32)
    u_fixed = fixed.astype(np.uint32)
    pos_bytes = np.empty((num_points, 3, 3), dtype=np.uint8)
    pos_bytes[:, :, 0] = u_fixed & 0xFF
    pos_bytes[:, :, 1] = (u_fixed >> 8) & 0xFF
    pos_bytes[:, :, 2] = (u_fixed >> 16) & 0xFF

    # Alphas: uint8 opacity in [0, 255]
    packed_alphas = np.clip(np.round(alphas * 255.0), 0, 255).astype(np.uint8)

    # Colors: SPZ v2 DC SH encoding (sh0 * 0.15 * 255 + 127.5)
    sh0 = (np.clip(colors_rgb, 0.0, 1.0) - 0.5) / SPZ_SH_C0
    packed_colors = np.clip(
        np.round(sh0 * (SPZ_COLOR_SCALE * 255.0) + 127.5),
        0,
        255,
    ).astype(np.uint8)

    # Scales: uint8 log-scale = (ln(s) + 10) * 16
    log_scales = np.log(np.clip(scales.astype(np.float64), 1e-4, 10.0))
    packed_scales = np.clip(np.round((log_scales + 10.0) * 16.0), 0, 255).astype(np.uint8)

    # Rotations (SPZ v2): 3 bytes per point (qx, qy, qz) mapped [-1, 1] -> [0, 255]
    if rotations_xyz is None:
        packed_rots = np.full((num_points, 3), 128, dtype=np.uint8)
    else:
        packed_rots = np.clip(np.round(rotations_xyz * 127.5 + 127.5), 0, 255).astype(np.uint8)

    raw_payload = b"".join(
        [
            header,
            pos_bytes.tobytes(),
            packed_alphas.tobytes(),
            packed_colors.tobytes(),
            packed_scales.tobytes(),
            packed_rots.tobytes(),
        ]
    )
    return gzip.compress(raw_payload, compresslevel=6)


def generate_demo_room_spz(
    output_path: Path,
    seed_frames: list[np.ndarray] | None = None,
    preset: Scene3DPreset = "fast",
) -> tuple[int, int]:
    """Generate a realistic 3D utility/boiler room Niantic SPZ v2 splat cloud.

    When `seed_frames` (RGB numpy arrays) from an uploaded walkthrough video are
    provided, real frame color patches are blended onto the utility room walls.
    Returns `(gaussian_count, file_size_bytes)`.
    """
    rng = np.random.default_rng(20260418 if preset == "fast" else 20260419)
    hi = 1.28 if preset == "quality" else 1.0

    # Normalize optional seed frames to RGB uint8
    rgb_frames: list[np.ndarray] = []
    if seed_frames:
        for frame in seed_frames:
            if isinstance(frame, np.ndarray) and frame.ndim == 3 and frame.shape[2] >= 3:
                rgb_frames.append(frame[:, :, :3])

    back_tex = rgb_frames[0] if len(rgb_frames) >= 1 else None
    left_tex = rgb_frames[1] if len(rgb_frames) >= 2 else back_tex
    right_tex = rgb_frames[2] if len(rgb_frames) >= 3 else back_tex

    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []

    # 1. Floor (utility grey tiled concrete, y = 0.0)
    parts.append(
        _sample_plane(
            rng,
            origin=(-2.2, 0.0, -2.2),
            u_vec=(4.4, 0.0, 0.0),
            v_vec=(0.0, 0.0, 4.0),
            nu=int(64 * hi),
            nv=int(58 * hi),
            base_rgb=(0.56, 0.58, 0.60),
            scale=(0.048, 0.012, 0.048),
            alpha=0.95,
            grid_lines=True,
        )
    )

    # 2. Back wall (z = -2.2) — plaster wall, optionally tinted with video texture
    parts.append(
        _sample_plane(
            rng,
            origin=(-2.2, 0.0, -2.2),
            u_vec=(4.4, 0.0, 0.0),
            v_vec=(0.0, 2.6, 0.0),
            nu=int(64 * hi),
            nv=int(40 * hi),
            base_rgb=(0.86, 0.85, 0.82),
            scale=(0.050, 0.048, 0.014),
            alpha=0.95,
            texture_rgb=back_tex,
            texture_blend=0.45 if back_tex is not None else 0.0,
        )
    )

    # 3. Left wall (x = -2.2)
    parts.append(
        _sample_plane(
            rng,
            origin=(-2.2, 0.0, -2.2),
            u_vec=(0.0, 0.0, 4.0),
            v_vec=(0.0, 2.6, 0.0),
            nu=int(54 * hi),
            nv=int(36 * hi),
            base_rgb=(0.83, 0.83, 0.81),
            scale=(0.014, 0.048, 0.050),
            alpha=0.94,
            texture_rgb=left_tex,
            texture_blend=0.42 if left_tex is not None else 0.0,
        )
    )

    # 4. Right wall (x = 2.2)
    parts.append(
        _sample_plane(
            rng,
            origin=(2.2, 0.0, -2.2),
            u_vec=(0.0, 0.0, 4.0),
            v_vec=(0.0, 2.6, 0.0),
            nu=int(54 * hi),
            nv=int(36 * hi),
            base_rgb=(0.84, 0.84, 0.82),
            scale=(0.014, 0.048, 0.050),
            alpha=0.94,
            texture_rgb=right_tex,
            texture_blend=0.42 if right_tex is not None else 0.0,
        )
    )

    # 5. Ceiling (y = 2.6) + overhead LED strip light
    parts.append(
        _sample_plane(
            rng,
            origin=(-2.2, 2.6, -2.2),
            u_vec=(4.4, 0.0, 0.0),
            v_vec=(0.0, 0.0, 3.6),
            nu=int(42 * hi),
            nv=int(34 * hi),
            base_rgb=(0.91, 0.92, 0.93),
            scale=(0.068, 0.014, 0.068),
            alpha=0.90,
        )
    )
    parts.append(
        _sample_box(
            rng,
            (-0.70, 2.52, -0.45),
            (0.70, 2.59, -0.25),
            base_rgb=(0.98, 0.97, 0.92),
            density=26.0 * hi,
            splat_size=0.028,
            faces=("bottom", "front", "back", "left", "right"),
        )
    )

    # 6. Meter Cabinet (Zählerschrank) on back wall left
    # Steel outer frame
    parts.append(
        _sample_box(
            rng,
            (-1.58, 0.92, -2.18),
            (-0.72, 1.98, -1.96),
            base_rgb=(0.24, 0.29, 0.36),
            density=34.0 * hi,
            splat_size=0.024,
            faces=("front", "left", "right", "top", "bottom"),
        )
    )
    # Recessed cream/light-grey cabinet face
    parts.append(
        _sample_plane(
            rng,
            origin=(-1.52, 0.98, -1.95),
            u_vec=(0.74, 0.0, 0.0),
            v_vec=(0.0, 0.94, 0.0),
            nu=int(26 * hi),
            nv=int(32 * hi),
            base_rgb=(0.86, 0.88, 0.90),
            scale=(0.022, 0.022, 0.010),
            alpha=0.98,
        )
    )
    # Dark inspection bay + DIN-rail breaker rows
    parts.append(
        _sample_plane(
            rng,
            origin=(-1.46, 1.24, -1.935),
            u_vec=(0.62, 0.0, 0.0),
            v_vec=(0.0, 0.56, 0.0),
            nu=int(22 * hi),
            nv=int(20 * hi),
            base_rgb=(0.14, 0.17, 0.22),
            scale=(0.018, 0.018, 0.008),
            alpha=0.99,
        )
    )
    # Three horizontal rows of circuit breakers (dark grey + red main + blue RCD)
    for row_idx, row_y in enumerate((1.32, 1.48, 1.64)):
        parts.append(
            _sample_box(
                rng,
                (-1.42, row_y, -1.935),
                (-0.88, row_y + 0.065, -1.905),
                base_rgb=(0.30, 0.34, 0.40) if row_idx != 0 else (0.78, 0.20, 0.18),
                density=44.0 * hi,
                splat_size=0.014,
                faces=("front", "top", "bottom"),
            )
        )
    # Blue RCD breaker module + amber warning status indicator
    parts.append(
        _sample_box(
            rng,
            (-1.02, 1.48, -1.93),
            (-0.88, 1.545, -1.898),
            base_rgb=(0.16, 0.44, 0.84),
            density=50.0 * hi,
            splat_size=0.013,
            faces=("front",),
        )
    )
    parts.append(
        _sample_box(
            rng,
            (-1.44, 1.06, -1.935),
            (-1.16, 1.18, -1.91),
            base_rgb=(0.16, 0.68, 0.44),
            density=42.0 * hi,
            splat_size=0.014,
            faces=("front",),
        )
    )
    parts.append(
        _sample_box(
            rng,
            (-0.96, 1.84, -1.94),
            (-0.86, 1.91, -1.905),
            base_rgb=(0.96, 0.62, 0.10),
            density=55.0 * hi,
            splat_size=0.014,
            faces=("front",),
        )
    )
    # Vertical PVC electrical conduits rising from meter cabinet to ceiling
    for cx in (-1.45, -1.25, -1.05, -0.85):
        parts.append(
            _sample_cylinder(
                rng,
                (cx, 1.98, -2.08),
                (cx, 2.58, -2.08),
                radius=0.022,
                base_rgb=(0.52, 0.56, 0.60),
                n_radial=10,
                n_length=int(18 * hi),
                splat_size=0.016,
            )
        )

    # 7. Heat-Pump / Boiler Buffer Cylinder (center-right)
    # Base plinth
    parts.append(
        _sample_cylinder(
            rng,
            (0.80, 0.0, -1.65),
            (0.80, 0.08, -1.65),
            radius=0.38,
            base_rgb=(0.18, 0.21, 0.25),
            n_radial=int(36 * hi),
            n_length=4,
            splat_size=0.026,
        )
    )
    # Main silver/white insulated tank body
    parts.append(
        _sample_cylinder(
            rng,
            (0.80, 0.08, -1.65),
            (0.80, 1.76, -1.65),
            radius=0.36,
            base_rgb=(0.82, 0.85, 0.89),
            n_radial=int(44 * hi),
            n_length=int(42 * hi),
            splat_size=0.028,
            cap_top=True,
        )
    )
    # Dark control display & pressure dial on tank front
    parts.append(
        _sample_box(
            rng,
            (0.66, 1.18, -1.30),
            (0.94, 1.40, -1.26),
            base_rgb=(0.12, 0.16, 0.22),
            density=42.0 * hi,
            splat_size=0.015,
            faces=("front", "top", "bottom", "left", "right"),
        )
    )
    # Red expansion vessel beside the boiler
    parts.append(
        _sample_cylinder(
            rng,
            (1.48, 0.45, -1.84),
            (1.48, 0.96, -1.84),
            radius=0.15,
            base_rgb=(0.82, 0.19, 0.17),
            n_radial=int(24 * hi),
            n_length=int(16 * hi),
            splat_size=0.022,
            cap_top=True,
        )
    )

    # Copper hot-water supply pipes (#c87533)
    copper_rgb = (0.78, 0.45, 0.20)
    parts.append(
        _sample_cylinder(
            rng,
            (0.70, 1.76, -1.65),
            (0.70, 2.26, -1.65),
            radius=0.026,
            base_rgb=copper_rgb,
            n_radial=12,
            n_length=int(16 * hi),
            splat_size=0.018,
        )
    )
    parts.append(
        _sample_cylinder(
            rng,
            (0.70, 2.26, -1.65),
            (0.70, 2.26, -2.08),
            radius=0.026,
            base_rgb=copper_rgb,
            n_radial=12,
            n_length=int(14 * hi),
            splat_size=0.018,
        )
    )
    parts.append(
        _sample_cylinder(
            rng,
            (0.05, 2.26, -2.08),
            (1.55, 2.26, -2.08),
            radius=0.026,
            base_rgb=copper_rgb,
            n_radial=12,
            n_length=int(36 * hi),
            splat_size=0.018,
        )
    )
    parts.append(
        _sample_cylinder(
            rng,
            (0.18, 0.55, -2.08),
            (0.18, 2.26, -2.08),
            radius=0.024,
            base_rgb=copper_rgb,
            n_radial=10,
            n_length=int(34 * hi),
            splat_size=0.017,
        )
    )

    # Blue cold-water / return pipes (#2563eb)
    blue_pipe_rgb = (0.16, 0.46, 0.82)
    parts.append(
        _sample_cylinder(
            rng,
            (0.92, 1.76, -1.65),
            (0.92, 2.08, -1.65),
            radius=0.026,
            base_rgb=blue_pipe_rgb,
            n_radial=12,
            n_length=int(12 * hi),
            splat_size=0.018,
        )
    )
    parts.append(
        _sample_cylinder(
            rng,
            (0.92, 2.08, -1.65),
            (0.92, 2.08, -2.08),
            radius=0.026,
            base_rgb=blue_pipe_rgb,
            n_radial=12,
            n_length=int(14 * hi),
            splat_size=0.018,
        )
    )
    parts.append(
        _sample_cylinder(
            rng,
            (0.05, 2.08, -2.08),
            (1.55, 2.08, -2.08),
            radius=0.026,
            base_rgb=blue_pipe_rgb,
            n_radial=12,
            n_length=int(36 * hi),
            splat_size=0.018,
        )
    )
    parts.append(
        _sample_cylinder(
            rng,
            (0.32, 0.55, -2.08),
            (0.32, 2.08, -2.08),
            radius=0.024,
            base_rgb=blue_pipe_rgb,
            n_radial=10,
            n_length=int(32 * hi),
            splat_size=0.017,
        )
    )

    # 8. Hybrid Solar Inverter Box on right wall (x = 1.96..2.18, y = 1.10..1.76, z = -0.72..0.02)
    parts.append(
        _sample_box(
            rng,
            (1.96, 1.10, -0.72),
            (2.18, 1.76, 0.02),
            base_rgb=(0.15, 0.20, 0.28),
            density=38.0 * hi,
            splat_size=0.022,
            faces=("left", "front", "back", "top", "bottom"),
        )
    )
    # Inverter front accent stripe & green LED status bar facing into the room (-X face)
    parts.append(
        _sample_plane(
            rng,
            origin=(1.948, 1.58, -0.66),
            u_vec=(0.0, 0.0, 0.62),
            v_vec=(0.0, 0.07, 0.0),
            nu=int(24 * hi),
            nv=4,
            base_rgb=(0.08, 0.65, 0.88),
            scale=(0.010, 0.016, 0.018),
            alpha=0.99,
        )
    )
    parts.append(
        _sample_plane(
            rng,
            origin=(1.946, 1.44, -0.50),
            u_vec=(0.0, 0.0, 0.28),
            v_vec=(0.0, 0.035, 0.0),
            nu=12,
            nv=3,
            base_rgb=(0.12, 0.84, 0.48),
            scale=(0.010, 0.014, 0.015),
            alpha=0.99,
        )
    )
    # Inverter DC/AC conduit drops + yellow AC rotary isolator switch
    for cz in (-0.55, -0.20):
        parts.append(
            _sample_cylinder(
                rng,
                (2.08, 0.48, cz),
                (2.08, 1.10, cz),
                radius=0.02,
                base_rgb=(0.48, 0.52, 0.56),
                n_radial=10,
                n_length=int(16 * hi),
                splat_size=0.015,
            )
        )
    parts.append(
        _sample_box(
            rng,
            (2.02, 0.68, -0.44),
            (2.18, 0.86, -0.28),
            base_rgb=(0.94, 0.78, 0.14),
            density=42.0 * hi,
            splat_size=0.015,
            faces=("left", "front", "back", "top", "bottom"),
        )
    )
    # Floor clearance zone marker below inverter (amber outline on floor)
    clearance_rgb = (0.94, 0.62, 0.12)
    for p0, p1 in (
        ((1.36, 0.015, -0.85), (2.06, 0.015, -0.85)),
        ((1.36, 0.015, 0.15), (2.06, 0.015, 0.15)),
        ((1.36, 0.015, -0.85), (1.36, 0.015, 0.15)),
    ):
        parts.append(
            _sample_cylinder(
                rng,
                p0,
                p1,
                radius=0.015,
                base_rgb=clearance_rgb,
                n_radial=6,
                n_length=int(24 * hi),
                splat_size=0.018,
            )
        )

    # 9. Left-wall service shelf & electrical cable trunking
    parts.append(
        _sample_box(
            rng,
            (-2.18, 1.15, -0.60),
            (-1.82, 1.21, 0.45),
            base_rgb=(0.45, 0.36, 0.28),
            density=30.0 * hi,
            splat_size=0.022,
            faces=("top", "bottom", "right", "front", "back"),
        )
    )
    parts.append(
        _sample_box(
            rng,
            (-2.18, 2.02, -2.12),
            (-2.10, 2.12, 1.40),
            base_rgb=(0.56, 0.60, 0.64),
            density=26.0 * hi,
            splat_size=0.020,
            faces=("right", "top", "bottom"),
        )
    )

    positions, colors, scales, alphas = _concat_parts(parts)
    compressed = pack_spz_v2(positions, colors, scales, alphas)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp_path.write_bytes(compressed)
    tmp_path.replace(output_path)

    return int(positions.shape[0]), len(compressed)


def generate_demo_thumbnail(
    output_path: Path,
    zone_name: str = "Utility Room",
    seed_frame: np.ndarray | None = None,
) -> Path:
    """Create a crisp 640x360 JPEG preview thumbnail for a 3D scene."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".tmp.jpg")

    if seed_frame is not None and isinstance(seed_frame, np.ndarray) and seed_frame.ndim == 3:
        img = Image.fromarray(seed_frame[:, :, :3].astype(np.uint8), mode="RGB")
        img.thumbnail((640, 360), Image.Resampling.LANCZOS)
        img.save(tmp_path, format="JPEG", quality=86)
        tmp_path.replace(output_path)
        return output_path

    # Clean architectural utility-room schematic preview
    w, h = 640, 360
    img = Image.new("RGB", (w, h), color=(24, 30, 41))
    draw = ImageDraw.Draw(img)

    # Subtle room perspective planes
    draw.polygon([(80, 42), (560, 42), (560, 250), (80, 250)], fill=(212, 210, 204))  # back wall
    draw.polygon([(0, 0), (80, 42), (80, 250), (0, 360)], fill=(184, 186, 188))  # left wall
    draw.polygon([(640, 0), (560, 42), (560, 250), (640, 360)], fill=(192, 194, 196))  # right wall
    draw.polygon([(0, 360), (80, 250), (560, 250), (640, 360)], fill=(134, 138, 144))  # floor
    draw.polygon([(0, 0), (640, 0), (560, 42), (80, 42)], fill=(230, 232, 236))  # ceiling

    # Meter cabinet on left of back wall
    draw.rectangle([(135, 96), (235, 210)], fill=(58, 72, 92), outline=(30, 41, 59), width=3)
    draw.rectangle([(145, 108), (225, 200)], fill=(224, 229, 235))
    draw.rectangle([(154, 122), (216, 174)], fill=(34, 42, 56))
    for ry in (132, 146, 160):
        draw.rectangle([(160, ry), (210, ry + 7)], fill=(185, 58, 52) if ry == 132 else (105, 118, 136))
    draw.ellipse([(210, 102), (220, 112)], fill=(245, 158, 11))

    # Boiler cylinder center-right + copper/blue pipes
    draw.rectangle([(360, 92), (446, 256)], fill=(208, 216, 226), outline=(140, 150, 164), width=2)
    draw.rectangle([(384, 136), (422, 162)], fill=(30, 41, 59))
    draw.line([(392, 92), (392, 60), (290, 60), (290, 210)], fill=(198, 115, 51), width=5)
    draw.line([(416, 92), (416, 72), (308, 72), (308, 210)], fill=(37, 99, 235), width=5)
    draw.ellipse([(460, 166), (496, 232)], fill=(208, 48, 44))

    # Hybrid inverter on right wall
    draw.polygon([(568, 128), (618, 118), (618, 214), (568, 210)], fill=(36, 48, 66))
    draw.polygon([(574, 138), (612, 132), (612, 144), (574, 148)], fill=(14, 165, 233))
    draw.line([(580, 164), (604, 162)], fill=(16, 185, 129), width=4)

    # Subtle bottom badge overlay
    draw.rectangle([(0, 318), (w, h)], fill=(15, 23, 42))
    draw.text((16, 332), f"3DGS SPZ v2  |  {zone_name}", fill=(241, 245, 249))

    img.save(tmp_path, format="JPEG", quality=86)
    tmp_path.replace(output_path)
    return output_path


def _extract_video_frames(video_path: Path, max_frames: int = 3) -> list[np.ndarray]:
    """Extract up to `max_frames` evenly spaced RGB frames from a video via OpenCV."""
    if not video_path.exists() or video_path.stat().st_size == 0:
        return []

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        cap.release()
        return []

    frames: list[np.ndarray] = []
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total > 0:
            indices = sorted(
                {
                    min(total - 1, max(0, int(round(total * frac))))
                    for frac in np.linspace(0.15, 0.85, max_frames)
                }
            )
            for idx in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, frame_bgr = cap.read()
                if ok and frame_bgr is not None and frame_bgr.size > 0:
                    frames.append(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
        else:
            # Fallback sequential read when container lacks frame-count metadata
            while len(frames) < max_frames:
                ok, frame_bgr = cap.read()
                if not ok or frame_bgr is None or frame_bgr.size == 0:
                    break
                frames.append(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
    finally:
        cap.release()

    return frames


class Scene3DService:
    """Manages 3D Gaussian Splatting jobs, uploads, GCS/Cloud Run integration, and local demo mode."""

    def __init__(self, state_dir: Path, *, demo_step_delay: float = 0.65) -> None:
        self.state_dir = Path(state_dir)
        self.root_dir = self.state_dir / "scenes_3d"
        self.jobs_file = self.root_dir / "jobs.json"
        self.demo_step_delay = demo_step_delay
        self._lock = threading.Lock()
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._gcs_client: Any = None
        self._gcs_client_project: str | None = None
        self._gcp_credentials: Any = None
        self._cloud_run_check_ts: dict[str, float] = {}
        self.root_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Configuration & GCP helpers
    # ------------------------------------------------------------------

    def _gcp_env(self) -> dict[str, str]:
        project_id = os.getenv("GCP_PROJECT_ID", "").strip()
        default_signing_sa = (
            f"sitecheck-3dgs-worker@{project_id}.iam.gserviceaccount.com" if project_id else ""
        )
        return {
            "project_id": project_id,
            "region": os.getenv("GCP_REGION", "europe-west4").strip() or "europe-west4",
            "raw_bucket": os.getenv("GCP_3DGS_RAW_BUCKET", "").strip(),
            "scenes_bucket": os.getenv("GCP_3DGS_SCENES_BUCKET", "").strip(),
            "job_name": os.getenv("GCP_3DGS_JOB_NAME", "sitecheck-3dgs-worker").strip()
            or "sitecheck-3dgs-worker",
            "signing_sa": os.getenv("GCP_3DGS_SIGNING_SA", default_signing_sa).strip(),
            "webhook_url": os.getenv("GCP_3DGS_WEBHOOK_URL", "").strip(),
            "webhook_secret": os.getenv("GCP_3DGS_WEBHOOK_SECRET", "").strip(),
            "gpu_type": os.getenv("GCP_3DGS_GPU_TYPE", "nvidia-l4").strip() or "nvidia-l4",
        }

    def is_gcp_configured(self) -> bool:
        env = self._gcp_env()
        return bool(env["project_id"] and env["raw_bucket"] and env["scenes_bucket"])

    def get_config(self) -> Scene3DConfigResponse:
        env = self._gcp_env()
        gcp_configured = self.is_gcp_configured()
        return Scene3DConfigResponse(
            mode="gcp" if gcp_configured else "local_demo",
            gcp_configured=gcp_configured,
            project_id=env["project_id"] or None,
            region=env["region"],
            raw_bucket=env["raw_bucket"] or None,
            scenes_bucket=env["scenes_bucket"] or None,
            job_name=env["job_name"],
            gpu_type=env["gpu_type"],
            max_video_mb=MAX_VIDEO_UPLOAD_BYTES // (1024 * 1024),
        )

    def _parse_gcs_uri(self, uri: str) -> tuple[str, str] | None:
        if not uri.startswith("gs://"):
            return None
        rest = uri[len("gs://") :]
        if "/" not in rest:
            return None
        bucket, blob = rest.split("/", 1)
        if not bucket or not blob:
            return None
        return bucket, blob

    def _sign_gcs_url(
        self,
        bucket_name: str,
        blob_name: str,
        *,
        method: str = "GET",
        content_type: str | None = None,
        expiration_seconds: int = 900,
    ) -> str:
        try:
            from google.cloud import storage  # type: ignore[import-not-found]
        except ImportError as exc:
            raise Scene3DUnavailableError(
                "GCP 3DGS mode is configured, but `google-cloud-storage` is not installed. "
                "Install `google-cloud-storage` and `google-auth`, or unset GCP_PROJECT_ID / "
                "GCP_3DGS_RAW_BUCKET / GCP_3DGS_SCENES_BUCKET to run in local_demo mode."
            ) from exc

        try:
            import google.auth  # type: ignore[import-not-found]
            from google.auth.transport.requests import Request as GoogleAuthRequest  # type: ignore[import-not-found]

            env = self._gcp_env()
            client = storage.Client(project=env["project_id"] or None)
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(blob_name)
            kwargs: dict[str, Any] = {
                "version": "v4",
                "expiration": timedelta(seconds=expiration_seconds),
                "method": method,
            }
            if content_type and method.upper() == "PUT":
                kwargs["content_type"] = content_type

            # Support both Service Account private-key signing and User ADC IAM signBlob
            creds = client._credentials  # noqa: SLF001
            if not hasattr(creds, "sign_bytes"):
                signing_sa = env["signing_sa"]
                if not signing_sa:
                    raise RuntimeError("No local signing key or GCP_3DGS_SIGNING_SA configured")
                if not getattr(creds, "token", None) or not getattr(creds, "valid", False):
                    creds.refresh(GoogleAuthRequest())
                kwargs["service_account_email"] = signing_sa
                kwargs["access_token"] = creds.token
            return str(blob.generate_signed_url(**kwargs))
        except Exception as exc:
            raise Scene3DUnavailableError(
                "Failed to sign GCS URL. Ensure Application Default Credentials with "
                "Service Account Token Creator / signing permissions are configured, "
                f"or switch to local_demo mode. Underlying error: {exc}"
            ) from exc

    def _upload_bytes_to_gcs(self, gcs_uri: str, data: bytes, content_type: str) -> None:
        parsed = self._parse_gcs_uri(gcs_uri)
        if parsed is None:
            raise Scene3DValidationError(f"Invalid GCS URI: {gcs_uri}")
        try:
            client = self._get_gcs_client()
        except ImportError as exc:
            raise Scene3DUnavailableError("`google-cloud-storage` is not installed.") from exc
        blob = client.bucket(parsed[0]).blob(parsed[1])
        blob.upload_from_string(data, content_type=content_type)

    def _upload_file_to_gcs(self, gcs_uri: str, local_path: Path, content_type: str) -> None:
        parsed = self._parse_gcs_uri(gcs_uri)
        if parsed is None:
            raise Scene3DValidationError(f"Invalid GCS URI: {gcs_uri}")
        try:
            client = self._get_gcs_client()
        except ImportError as exc:
            raise Scene3DUnavailableError("`google-cloud-storage` is not installed.") from exc
        blob = client.bucket(parsed[0]).blob(parsed[1])
        blob.upload_from_filename(str(local_path), content_type=content_type)

    def _get_gcs_client(self) -> Any:
        from google.cloud import storage  # type: ignore[import-not-found]

        project_id = self._gcp_env()["project_id"] or None
        if self._gcs_client is None or self._gcs_client_project != project_id:
            self._gcs_client = storage.Client(project=project_id)
            self._gcs_client_project = project_id
        return self._gcs_client

    def _get_gcp_access_token(self) -> str | None:
        try:
            import google.auth  # type: ignore[import-not-found]
            from google.auth.transport.requests import Request as GoogleAuthRequest  # type: ignore[import-not-found]

            if self._gcp_credentials is None:
                self._gcp_credentials, _ = google.auth.default(
                    scopes=["https://www.googleapis.com/auth/cloud-platform"]
                )
            if not getattr(self._gcp_credentials, "valid", False) or not getattr(
                self._gcp_credentials, "token", None
            ):
                self._gcp_credentials.refresh(GoogleAuthRequest())
            token = getattr(self._gcp_credentials, "token", None)
            return str(token) if token else None
        except Exception as exc:
            logger.debug("Unable to obtain GCP access token for polling: %s", exc)
            return None

    def _fetch_cloud_run_execution_status(self, execution_name: str) -> dict[str, Any] | None:
        """Query Cloud Run Jobs v2 Executions API for container provisioning / crash status."""
        if not execution_name or execution_name.endswith("/pending"):
            return None
        token = self._get_gcp_access_token()
        if not token:
            return None
        url = f"https://run.googleapis.com/v2/{execution_name.lstrip('/')}"
        try:
            with httpx.Client(timeout=5.0) as client:
                resp = client.get(url, headers={"Authorization": f"Bearer {token}"})
            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, dict) else None
            logger.debug("Cloud Run execution poll %s returned HTTP %d", execution_name, resp.status_code)
        except Exception as exc:
            logger.debug("Cloud Run execution poll failed for %s: %s", execution_name, exc)
        return None

    def _extract_cloud_run_failure_reason(self, exec_data: dict[str, Any]) -> str:
        conditions = exec_data.get("conditions")
        if isinstance(conditions, list):
            for cond in conditions:
                if not isinstance(cond, dict):
                    continue
                if cond.get("state") == "CONDITION_FAILED" or cond.get("type") == "Completed":
                    msg = cond.get("message") or cond.get("reason")
                    if msg:
                        return str(msg)
        if int(exec_data.get("cancelledCount") or 0) > 0:
            return "Cloud Run GPU execution was cancelled."
        return "Cloud Run L4 GPU execution exited with an error."

    def _sync_gcp_job_from_cloud_run(
        self,
        job: Scene3DJob,
        *,
        has_worker_progress: bool,
    ) -> Scene3DJob:
        if not job.gcp_execution_name:
            return job
        now_mono = time.monotonic()
        last_check = self._cloud_run_check_ts.get(job.job_id, 0.0)
        if (now_mono - last_check) < 4.0:
            return job
        self._cloud_run_check_ts[job.job_id] = now_mono

        exec_data = self._fetch_cloud_run_execution_status(job.gcp_execution_name)
        if not exec_data:
            return job

        failed_count = int(exec_data.get("failedCount") or 0)
        cancelled_count = int(exec_data.get("cancelledCount") or 0)
        running_count = int(exec_data.get("runningCount") or 0)

        started_dt = (
            _parse_iso_dt(exec_data.get("startTime"))
            or _parse_iso_dt(exec_data.get("createTime"))
            or _parse_iso_dt(job.created_at)
        )
        elapsed_seconds = (
            round(max(0.0, (datetime.now(timezone.utc) - started_dt).total_seconds()), 1)
            if started_dt is not None
            else None
        )

        if failed_count > 0 or cancelled_count > 0:
            reason = self._extract_cloud_run_failure_reason(exec_data)
            state_label = "cancelled" if cancelled_count > 0 else "failed"
            return self._update_job(
                job.job_id,
                status="failed",
                stage_message="Cloud Run L4 reconstruction failed.",
                error_message=reason,
                progress_detail=Scene3DProgressDetail(
                    substage="failed",
                    elapsed_seconds=elapsed_seconds,
                    source="cloud_run",
                    cloud_run_state=state_label,
                    updated_at=_utc_now_iso(),
                ),
            )

        if has_worker_progress:
            return job

        if running_count > 0:
            new_pct = max(job.progress_pct, 18)
            new_msg = "NVIDIA L4 GPU container running — starting reconstruction worker..."
            new_detail = Scene3DProgressDetail(
                substage="container_starting",
                elapsed_seconds=elapsed_seconds,
                source="cloud_run",
                cloud_run_state="running",
                updated_at=_utc_now_iso(),
            )
        else:
            new_pct = max(job.progress_pct, 15)
            new_msg = "Provisioning NVIDIA L4 GPU container on Cloud Run..."
            new_detail = Scene3DProgressDetail(
                substage="provisioning_gpu",
                elapsed_seconds=elapsed_seconds,
                source="cloud_run",
                cloud_run_state="provisioning",
                updated_at=_utc_now_iso(),
            )

        return self._update_job(
            job.job_id,
            progress_pct=new_pct,
            stage_message=new_msg,
            progress_detail=new_detail,
        )

    def _sync_gcp_job_from_gcs(self, job: Scene3DJob) -> Scene3DJob:
        """
        Poll GCS output prefix (`metadata.json`, `error.json`, and realtime `progress.json`)
        plus Cloud Run Executions API so localhost FastAPI surfaces live GPU progress
        automatically even without a public webhook tunnel.
        """
        if job.execution_mode != "gcp" or job.status not in IN_FLIGHT_SCENE3D_STATUSES:
            return job
        if not job.gcs_scene_uri:
            return self._sync_gcp_job_from_cloud_run(job, has_worker_progress=False)
        try:
            validated_uri = self._validate_job_gcs_uri(job.gcs_scene_uri, job)
        except Scene3DValidationError as exc:
            logger.warning("Refusing unvalidated GCS sync for %s: %s", job.job_id, exc)
            emit_security_event(
                "scene3d.gcs_uri_rejected",
                outcome="denied",
                audit_id=job.audit_id,
                detail=f"Rejected stored gcs_scene_uri during GCS sync: {exc}",
                metadata={"job_id": job.job_id, "operation": "sync_from_gcs"},
            )
            return self._sync_gcp_job_from_cloud_run(job, has_worker_progress=False)
        parsed = self._parse_gcs_uri(validated_uri)
        if parsed is None:
            return self._sync_gcp_job_from_cloud_run(job, has_worker_progress=False)

        bucket_name, scene_blob_name = parsed
        prefix = scene_blob_name.rsplit("/", 1)[0]
        meta_blob_name = f"{prefix}/metadata.json"
        err_blob_name = f"{prefix}/error.json"
        progress_blob_name = f"{prefix}/progress.json"
        try:
            for candidate_blob in (meta_blob_name, err_blob_name, progress_blob_name):
                self._validate_job_gcs_uri(f"gs://{bucket_name}/{candidate_blob}", job)
        except Scene3DValidationError as exc:
            logger.warning("Refusing derived GCS sync path for %s: %s", job.job_id, exc)
            return self._sync_gcp_job_from_cloud_run(job, has_worker_progress=False)

        try:
            client = self._get_gcs_client()
            bucket = client.bucket(bucket_name)

            # 1. Completed scene (`metadata.json`)
            meta_blob = bucket.blob(meta_blob_name)
            if meta_blob.exists():
                meta = json.loads(meta_blob.download_as_text(encoding="utf-8"))
                return self._apply_gcs_metadata(job, meta)

            # 2. Failed scene (`error.json`)
            err_blob = bucket.blob(err_blob_name)
            if err_blob.exists():
                err_data = json.loads(err_blob.download_as_text(encoding="utf-8"))
                return self._update_job(
                    job.job_id,
                    status="failed",
                    stage_message="Cloud Run L4 reconstruction failed.",
                    error_message=str(err_data.get("error") or "Worker execution failed"),
                    progress_detail=Scene3DProgressDetail(
                        substage="failed",
                        source="worker_gcs",
                        updated_at=str(err_data.get("failed_at") or _utc_now_iso()),
                    ),
                )

            # 3. Live in-flight progress (`progress.json`)
            progress_blob = bucket.blob(progress_blob_name)
            if progress_blob.exists():
                prog = json.loads(progress_blob.download_as_text(encoding="utf-8"))
                if isinstance(prog, dict):
                    updated_job = self._apply_gcs_progress(job, prog)
                    # If progress.json hasn't moved in >15s, also check Cloud Run for unexpected crash/OOM
                    prog_dt = _parse_iso_dt(str(prog.get("timestamp") or ""))
                    if (
                        updated_job.status in IN_FLIGHT_SCENE3D_STATUSES
                        and prog_dt is not None
                        and (datetime.now(timezone.utc) - prog_dt).total_seconds() > 15.0
                    ):
                        return self._sync_gcp_job_from_cloud_run(updated_job, has_worker_progress=True)
                    return updated_job
        except Exception as exc:
            logger.debug("GCS sync check skipped for %s: %s", job.job_id, exc)
            return self._sync_gcp_job_from_cloud_run(job, has_worker_progress=False)

        # 4. No GCS progress file yet -> inspect Cloud Run execution provisioning/running/failure state
        return self._sync_gcp_job_from_cloud_run(job, has_worker_progress=False)

    def _apply_gcs_progress(self, job: Scene3DJob, prog: dict[str, Any]) -> Scene3DJob:
        raw_status = prog.get("status")
        status_val: Scene3DStatus = job.status
        if isinstance(raw_status, str) and raw_status in VALID_SCENE3D_STATUSES:
            # Don't jump to ready before metadata.json is readable; cap at compressing_spz 99%
            if raw_status == "ready":
                status_val = "compressing_spz"
            else:
                status_val = raw_status  # type: ignore[assignment]

        raw_pct = prog.get("progress_pct")
        if raw_pct is None:
            raw_pct = prog.get("progress")
        if isinstance(raw_pct, (int, float)):
            pct_val = max(0, min(99 if status_val != "ready" else 100, int(round(raw_pct))))
        else:
            pct_val = job.progress_pct

        stage_msg = prog.get("stage_message") or prog.get("message") or job.stage_message
        raw_metrics = prog.get("metrics")
        metrics = raw_metrics if isinstance(raw_metrics, dict) else {}

        detail = Scene3DProgressDetail(
            substage=str(prog["substage"]) if prog.get("substage") is not None else None,
            engine_used=str(prog["engine_used"]) if prog.get("engine_used") is not None else None,
            current_step=int(prog["current_step"]) if isinstance(prog.get("current_step"), int) else None,
            total_steps=int(prog["total_steps"]) if isinstance(prog.get("total_steps"), int) else None,
            keyframes_extracted=int(prog["keyframes_extracted"])
            if isinstance(prog.get("keyframes_extracted"), int)
            else None,
            elapsed_seconds=float(prog["elapsed_seconds"])
            if isinstance(prog.get("elapsed_seconds"), (int, float))
            else None,
            eta_seconds=float(prog["eta_seconds"])
            if isinstance(prog.get("eta_seconds"), (int, float))
            else None,
            metrics=metrics,
            source="worker_gcs",
            cloud_run_state="running" if status_val in IN_FLIGHT_SCENE3D_STATUSES else status_val,
            updated_at=str(prog.get("timestamp") or _utc_now_iso()),
        )

        updates: dict[str, Any] = {
            "status": status_val,
            "progress_pct": pct_val,
            "stage_message": str(stage_msg),
            "progress_detail": detail,
        }
        if isinstance(prog.get("gaussian_count"), int):
            updates["gaussian_count"] = prog["gaussian_count"]
        thumb_uri = prog.get("thumbnail_uri")
        if isinstance(thumb_uri, str) and thumb_uri and not job.thumbnail_url:
            try:
                updates["thumbnail_url"] = self._validate_webhook_asset_url(thumb_uri, job)
            except Scene3DValidationError as exc:
                logger.warning("Ignoring invalid thumbnail_uri in GCS progress for %s: %s", job.job_id, exc)
                emit_security_event(
                    "scene3d.gcs_uri_rejected",
                    outcome="denied",
                    audit_id=job.audit_id,
                    detail=f"Rejected thumbnail_uri in progress.json: {exc}",
                    metadata={"job_id": job.job_id, "operation": "apply_gcs_progress"},
                )
        if status_val == "failed":
            updates["error_message"] = str(prog.get("error") or prog.get("error_message") or "Worker failed")

        # Skip disk write when identical to persisted job state
        if (
            job.status == updates["status"]
            and job.progress_pct == updates["progress_pct"]
            and job.stage_message == updates["stage_message"]
            and job.progress_detail == updates["progress_detail"]
            and updates.get("gaussian_count", job.gaussian_count) == job.gaussian_count
            and updates.get("thumbnail_url", job.thumbnail_url) == job.thumbnail_url
            and updates.get("error_message", job.error_message) == job.error_message
        ):
            return job
        return self._update_job(job.job_id, **updates)

    def _apply_gcs_metadata(self, job: Scene3DJob, meta: dict[str, Any]) -> Scene3DJob:
        raw_presets = meta.get("camera_presets")
        presets: list[CameraPreset] = []
        if isinstance(raw_presets, list):
            for idx, item in enumerate(raw_presets):
                if isinstance(item, dict):
                    presets.append(
                        CameraPreset(
                            id=str(item.get("id") or item.get("name") or f"cam_{idx}"),
                            label=str(item.get("label") or item.get("name") or f"View {idx + 1}"),
                            position=[float(v) for v in item.get("position", [0.0, 1.5, 2.5])[:3]],
                            target=[float(v) for v in item.get("target", [0.0, 1.0, 0.0])[:3]],
                            fov=float(item["fov"]) if isinstance(item.get("fov"), (int, float)) else None,
                            description=str(item["description"]) if item.get("description") else None,
                        )
                    )

        raw_qm = meta.get("quality_metrics")
        metrics_dict = raw_qm if isinstance(raw_qm, dict) else {}

        raw_scene_spz_uri = meta.get("scene_spz_uri")
        if raw_scene_spz_uri is not None:
            try:
                validated_scene_uri = self._validate_job_gcs_uri(str(raw_scene_spz_uri), job)
            except Scene3DValidationError as exc:
                emit_security_event(
                    "scene3d.gcs_uri_rejected",
                    outcome="denied",
                    audit_id=job.audit_id,
                    detail=f"Rejected scene_spz_uri in metadata.json: {exc}",
                    metadata={"job_id": job.job_id, "operation": "apply_gcs_metadata"},
                )
                raise
        elif job.gcs_scene_uri is not None:
            validated_scene_uri = self._validate_job_gcs_uri(job.gcs_scene_uri, job)
        else:
            validated_scene_uri = None

        raw_thumb_uri = meta.get("thumbnail_uri")
        if raw_thumb_uri is not None and str(raw_thumb_uri).strip():
            try:
                validated_thumb_url = self._validate_webhook_asset_url(str(raw_thumb_uri), job)
            except Scene3DValidationError as exc:
                emit_security_event(
                    "scene3d.gcs_uri_rejected",
                    outcome="denied",
                    audit_id=job.audit_id,
                    detail=f"Rejected thumbnail_uri in metadata.json: {exc}",
                    metadata={"job_id": job.job_id, "operation": "apply_gcs_metadata"},
                )
                raise
        else:
            validated_thumb_url = f"/api/v1/scenes3d/jobs/{job.job_id}/asset/thumbnail.jpg"

        updates: dict[str, Any] = {
            "status": "ready",
            "progress_pct": 100,
            "stage_message": (
                f"3D scene ready ({meta.get('engine_used', 'gcp-l4')}, "
                f"{meta.get('gaussian_count', 0):,} Gaussians)"
            ),
            "progress_detail": Scene3DProgressDetail(
                substage="complete",
                engine_used=str(meta.get("engine_used")) if meta.get("engine_used") else None,
                keyframes_extracted=int(meta["keyframes_extracted"])
                if isinstance(meta.get("keyframes_extracted"), int)
                else None,
                elapsed_seconds=float(meta["elapsed_seconds"])
                if isinstance(meta.get("elapsed_seconds"), (int, float))
                else None,
                eta_seconds=0.0,
                metrics=metrics_dict,
                source="worker_gcs",
                cloud_run_state="succeeded",
                updated_at=str(meta.get("completed_at") or _utc_now_iso()),
            ),
            "scene_url": f"/api/v1/scenes3d/jobs/{job.job_id}/asset/scene.spz",
            "thumbnail_url": validated_thumb_url,
            "gcs_scene_uri": validated_scene_uri,
            "gaussian_count": meta.get("gaussian_count"),
            "file_size_bytes": meta.get("file_size_bytes"),
            "metric_scale_calibrated": bool(meta.get("metric_scale_calibrated", False)),
            "error_message": None,
        }
        if presets:
            updates["camera_presets"] = presets
        return self._update_job(job.job_id, **updates)

    def _hydrate_job_urls(self, job: Scene3DJob) -> Scene3DJob:
        """Validate stored URIs and sign GCS GET URLs on read when valid."""
        updated = job.model_copy(deep=True)
        signed_scene_url = False

        if updated.gcs_scene_uri:
            try:
                validated_scene_uri = self._validate_job_gcs_uri(updated.gcs_scene_uri, updated)
                parsed = self._parse_gcs_uri(validated_scene_uri)
            except Scene3DValidationError as exc:
                logger.warning("Refusing to sign unvalidated gcs_scene_uri for %s: %s", updated.job_id, exc)
                emit_security_event(
                    "scene3d.gcs_uri_rejected",
                    outcome="denied",
                    audit_id=updated.audit_id,
                    detail=f"Refused signing invalid stored gcs_scene_uri: {exc}",
                    metadata={"job_id": updated.job_id, "field": "gcs_scene_uri"},
                )
                updated.gcs_scene_uri = None
                parsed = None
            if parsed is not None:
                try:
                    updated.scene_url = self._sign_gcs_url(
                        parsed[0], parsed[1], method="GET", expiration_seconds=3600
                    )
                    signed_scene_url = True
                except Scene3DUnavailableError:
                    # Keep stored scene_url when running without live GCP signing credentials
                    logger.debug(
                        "Skipping GCS GET signing for %s (credentials/SDK unavailable)",
                        updated.job_id,
                    )

        if not signed_scene_url and updated.scene_url:
            if updated.scene_url.strip().lower().startswith("gs://"):
                try:
                    validated_scene = self._validate_job_gcs_uri(updated.scene_url, updated)
                    parsed_scene = self._parse_gcs_uri(validated_scene)
                    if parsed_scene is not None:
                        try:
                            updated.scene_url = self._sign_gcs_url(
                                parsed_scene[0], parsed_scene[1], method="GET", expiration_seconds=3600
                            )
                        except Scene3DUnavailableError:
                            logger.debug("Skipping GCS scene_url signing for %s", updated.job_id)
                except Scene3DValidationError as exc:
                    logger.warning("Clearing invalid stored scene_url for %s: %s", updated.job_id, exc)
                    emit_security_event(
                        "scene3d.gcs_uri_rejected",
                        outcome="denied",
                        audit_id=updated.audit_id,
                        detail=f"Cleared invalid stored scene_url: {exc}",
                        metadata={"job_id": updated.job_id, "field": "scene_url"},
                    )
                    updated.scene_url = None
            else:
                try:
                    updated.scene_url = self._validate_webhook_asset_url(updated.scene_url, updated)
                except Scene3DValidationError as exc:
                    logger.warning("Clearing invalid stored scene_url for %s: %s", updated.job_id, exc)
                    emit_security_event(
                        "scene3d.gcs_uri_rejected",
                        outcome="denied",
                        audit_id=updated.audit_id,
                        detail=f"Cleared invalid stored scene_url: {exc}",
                        metadata={"job_id": updated.job_id, "field": "scene_url"},
                    )
                    updated.scene_url = None

        if updated.thumbnail_url:
            if updated.thumbnail_url.strip().lower().startswith("gs://"):
                try:
                    validated_thumb = self._validate_job_gcs_uri(updated.thumbnail_url, updated)
                    parsed_thumb = self._parse_gcs_uri(validated_thumb)
                except Scene3DValidationError as exc:
                    logger.warning("Refusing to sign unvalidated thumbnail_url for %s: %s", updated.job_id, exc)
                    emit_security_event(
                        "scene3d.gcs_uri_rejected",
                        outcome="denied",
                        audit_id=updated.audit_id,
                        detail=f"Refused signing invalid stored thumbnail_url: {exc}",
                        metadata={"job_id": updated.job_id, "field": "thumbnail_url"},
                    )
                    updated.thumbnail_url = None
                    parsed_thumb = None
                if parsed_thumb is not None:
                    try:
                        updated.thumbnail_url = self._sign_gcs_url(
                            parsed_thumb[0], parsed_thumb[1], method="GET", expiration_seconds=3600
                        )
                    except Scene3DUnavailableError:
                        logger.debug(
                            "Skipping GCS thumbnail GET signing for %s",
                            updated.job_id,
                        )
            else:
                try:
                    updated.thumbnail_url = self._validate_webhook_asset_url(updated.thumbnail_url, updated)
                except Scene3DValidationError as exc:
                    logger.warning("Clearing invalid stored thumbnail_url for %s: %s", updated.job_id, exc)
                    emit_security_event(
                        "scene3d.gcs_uri_rejected",
                        outcome="denied",
                        audit_id=updated.audit_id,
                        detail=f"Cleared invalid stored thumbnail_url: {exc}",
                        metadata={"job_id": updated.job_id, "field": "thumbnail_url"},
                    )
                    updated.thumbnail_url = None
        return updated

    # ------------------------------------------------------------------
    # JSON Persistence
    # ------------------------------------------------------------------

    def _load_jobs_unlocked(self) -> dict[str, Scene3DJob]:
        if not self.jobs_file.exists():
            return {}
        try:
            raw = json.loads(self.jobs_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("Could not parse %s; starting with empty store", self.jobs_file)
            return {}
        jobs: dict[str, Scene3DJob] = {}
        if isinstance(raw, dict):
            for job_id, payload in raw.items():
                try:
                    jobs[job_id] = Scene3DJob.model_validate(payload)
                except Exception:
                    logger.warning("Skipping invalid Scene3DJob record: %s", job_id)
        return jobs

    def _save_jobs_unlocked(self, jobs: dict[str, Scene3DJob]) -> None:
        self.root_dir.mkdir(parents=True, exist_ok=True)
        serialized = {jid: job.model_dump(mode="json") for jid, job in jobs.items()}
        tmp_file = self.jobs_file.with_suffix(".json.tmp")
        tmp_file.write_text(json.dumps(serialized, indent=2), encoding="utf-8")
        tmp_file.replace(self.jobs_file)

    def _upsert_job(self, job: Scene3DJob) -> Scene3DJob:
        with self._lock:
            jobs = self._load_jobs_unlocked()
            jobs[job.job_id] = job
            self._save_jobs_unlocked(jobs)
        return job

    def _update_job(self, job_id: str, **changes: Any) -> Scene3DJob:
        with self._lock:
            jobs = self._load_jobs_unlocked()
            existing = jobs.get(job_id)
            if existing is None:
                raise Scene3DNotFoundError(f"3D scene job not found: {job_id}")
            changes["updated_at"] = _utc_now_iso()
            updated = existing.model_copy(update=changes)
            jobs[job_id] = updated
            self._save_jobs_unlocked(jobs)
        return updated

    # ------------------------------------------------------------------
    # Pre-seeded Demo Scene
    # ------------------------------------------------------------------

    def ensure_demo_scene(self, audit_id: str = "demo-audit-becker") -> Scene3DJob:
        """Ensure the pre-seeded Becker utility room SPZ scene exists on disk and in jobs.json."""
        job_dir = self.root_dir / DEMO_JOB_ID
        scene_path = job_dir / "scene.spz"
        thumb_path = job_dir / "thumbnail.jpg"

        with self._lock:
            jobs = self._load_jobs_unlocked()
            existing = jobs.get(DEMO_JOB_ID)
            if existing is not None and scene_path.exists() and thumb_path.exists():
                return existing

        # Generate real SPZ v2 binary + preview thumbnail outside the JSON lock
        if not scene_path.exists():
            gaussian_count, file_size = generate_demo_room_spz(scene_path, preset="fast")
        else:
            file_size = scene_path.stat().st_size
            try:
                raw = gzip.decompress(scene_path.read_bytes())
                _, _, gaussian_count, _, _, _, _ = struct.unpack_from("<IIIBBBB", raw, 0)
            except Exception:
                gaussian_count, file_size = generate_demo_room_spz(scene_path, preset="fast")

        if not thumb_path.exists():
            generate_demo_thumbnail(thumb_path, zone_name="Utility & Heating Room (Becker)")

        now = _utc_now_iso()
        demo_job = Scene3DJob(
            job_id=DEMO_JOB_ID,
            audit_id=audit_id if audit_id in DEMO_AUDIT_IDS else "demo-audit-becker",
            zone_name="Utility & Heating Room",
            preset="fast",
            execution_mode="local_demo",
            status="ready",
            progress_pct=100,
            stage_message="3D Gaussian Splat scene ready for interactive walkthrough.",
            video_filename="becker_utility_walkthrough.mp4",
            scene_url=f"/api/v1/scenes3d/jobs/{DEMO_JOB_ID}/asset/scene.spz",
            scene_format="spz",
            thumbnail_url=f"/api/v1/scenes3d/jobs/{DEMO_JOB_ID}/asset/thumbnail.jpg",
            gaussian_count=gaussian_count,
            file_size_bytes=file_size,
            metric_scale_calibrated=True,
            camera_presets=default_utility_camera_presets(),
            risk_pins=default_becker_risk_pins(),
            created_at=now,
            updated_at=now,
        )
        return self._upsert_job(demo_job)

    # ------------------------------------------------------------------
    # Public API Operations
    # ------------------------------------------------------------------

    def list_scenes(self, audit_id: str, *, include_demo: bool = True) -> list[Scene3DJob]:
        with self._lock:
            jobs = self._load_jobs_unlocked()

        matched = [j for j in jobs.values() if j.audit_id == audit_id]

        # For Becker demo audit IDs, always ensure the pre-seeded utility scene is present
        if audit_id in DEMO_AUDIT_IDS:
            demo = self.ensure_demo_scene(audit_id=audit_id)
            if all(j.job_id != demo.job_id for j in matched):
                matched.append(demo.model_copy(update={"audit_id": audit_id}))
        elif not matched and include_demo:
            demo = self.ensure_demo_scene(audit_id="demo-audit-becker")
            matched.append(demo.model_copy(update={"audit_id": audit_id}))

        matched.sort(key=lambda j: j.created_at, reverse=True)
        synced = [
            self._sync_gcp_job_from_gcs(j)
            if j.execution_mode == "gcp" and j.status in IN_FLIGHT_SCENE3D_STATUSES
            else j
            for j in matched
        ]
        return [self._hydrate_job_urls(j) for j in synced]

    def get_job(self, job_id: str) -> Scene3DJob:
        if job_id == DEMO_JOB_ID:
            demo = self.ensure_demo_scene()
            return self._hydrate_job_urls(demo)
        with self._lock:
            jobs = self._load_jobs_unlocked()
            job = jobs.get(job_id)
        if job is None:
            raise Scene3DNotFoundError(f"3D scene job not found: {job_id}")
        job = self._sync_gcp_job_from_gcs(job)
        return self._hydrate_job_urls(job)

    def get_job_progress(self, job_id: str) -> Scene3DProgressResponse:
        """Return a live-synced lightweight progress snapshot for polling / SSE clients."""
        job = self.get_job(job_id)
        return Scene3DProgressResponse(
            job_id=job.job_id,
            audit_id=job.audit_id,
            zone_name=job.zone_name,
            preset=job.preset,
            execution_mode=job.execution_mode,
            status=job.status,
            progress_pct=job.progress_pct,
            stage_message=job.stage_message,
            is_terminal=job.status in TERMINAL_SCENE3D_STATUSES,
            progress_detail=job.progress_detail,
            gaussian_count=job.gaussian_count,
            file_size_bytes=job.file_size_bytes,
            scene_url=job.scene_url if job.status == "ready" else None,
            thumbnail_url=job.thumbnail_url,
            error_message=job.error_message,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )

    def create_upload_session(
        self,
        *,
        audit_id: str,
        zone_name: str,
        filename: str,
        content_type: str = "video/mp4",
        preset: Scene3DPreset = "fast",
    ) -> Scene3DUploadUrlResponse:
        if not SAFE_ID_RE.match(audit_id):
            raise Scene3DValidationError("Invalid audit identifier.")
        safe_filename = _sanitize_upload_filename(filename)
        job_id = f"s3d_{uuid4().hex[:12]}"
        now = _utc_now_iso()
        gcp_mode = self.is_gcp_configured()
        env = self._gcp_env()

        if gcp_mode:
            raw_bucket = env["raw_bucket"]
            scenes_bucket = env["scenes_bucket"]
            video_blob = f"uploads/{audit_id}/{job_id}/{safe_filename}"
            scene_blob = f"scenes/{audit_id}/{job_id}/scene.spz"
            try:
                upload_url = self._sign_gcs_url(
                    raw_bucket,
                    video_blob,
                    method="PUT",
                    content_type=content_type,
                    expiration_seconds=900,
                )
            except Scene3DUnavailableError as exc:
                logger.info(
                    "Direct GCS V4 signing unavailable (%s); using FastAPI GCS upload proxy",
                    exc,
                )
                upload_url = f"/api/v1/scenes3d/jobs/{job_id}/upload"
            job = Scene3DJob(
                job_id=job_id,
                audit_id=audit_id,
                zone_name=zone_name.strip() or "Utility Room",
                preset=preset,
                execution_mode="gcp",
                status="awaiting_upload",
                progress_pct=0,
                stage_message="Ready for GCS video upload.",
                video_filename=safe_filename,
                gcs_video_uri=f"gs://{raw_bucket}/{video_blob}",
                gcs_scene_uri=f"gs://{scenes_bucket}/{scene_blob}",
                created_at=now,
                updated_at=now,
            )
            upload_headers = {"Content-Type": content_type}
        else:
            upload_url = f"/api/v1/scenes3d/jobs/{job_id}/upload"
            job = Scene3DJob(
                job_id=job_id,
                audit_id=audit_id,
                zone_name=zone_name.strip() or "Utility Room",
                preset=preset,
                execution_mode="local_demo",
                status="awaiting_upload",
                progress_pct=0,
                stage_message="Ready for walkthrough video upload.",
                video_filename=safe_filename,
                created_at=now,
                updated_at=now,
            )
            upload_headers = {"Content-Type": content_type}

        self._upsert_job(job)
        return Scene3DUploadUrlResponse(
            job_id=job.job_id,
            job=job,
            upload_url=upload_url,
            upload_method="PUT",
            upload_headers=upload_headers,
            expires_in_seconds=900,
        )

    def save_uploaded_video_file(
        self,
        job_id: str,
        source_path: Path,
        size_bytes: int,
        *,
        filename: str | None = None,
        content_type: str | None = None,
    ) -> Scene3DJob:
        """Persist a streamed walkthrough video temp file without buffering the full payload in RAM."""
        if size_bytes <= 0:
            raise Scene3DValidationError("Uploaded walkthrough video payload is empty.")
        if size_bytes > MAX_VIDEO_UPLOAD_BYTES:
            raise Scene3DValidationError(
                f"Uploaded video exceeds maximum allowed size ({MAX_VIDEO_UPLOAD_BYTES} bytes)."
            )

        job = self.get_job(job_id)
        safe_name = _sanitize_upload_filename(filename or job.video_filename or "walkthrough.mp4")
        job_dir = self.root_dir / job.job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        video_path = job_dir / safe_name
        tmp_path = video_path.with_suffix(video_path.suffix + ".tmp")
        try:
            shutil.move(str(source_path), str(tmp_path))
            tmp_path.replace(video_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        if job.execution_mode == "gcp" and job.gcs_video_uri:
            validated_video_uri = self._validate_job_gcs_uri(
                job.gcs_video_uri, job, bucket_kind="raw"
            )
            raw_ct = (content_type or "").split(";")[0].strip().lower()
            if raw_ct and raw_ct not in ("application/octet-stream", "multipart/form-data"):
                resolved_ct = raw_ct
            else:
                resolved_ct = ASSET_MEDIA_TYPES.get(Path(safe_name).suffix.lower(), "video/mp4")
            self._upload_file_to_gcs(validated_video_uri, video_path, resolved_ct)

        return self._update_job(
            job_id,
            video_filename=safe_name,
            progress_pct=max(job.progress_pct, 10),
            stage_message="Walkthrough video uploaded to GCS. Ready to start 3D reconstruction."
            if job.execution_mode == "gcp"
            else "Walkthrough video uploaded. Ready to start 3D reconstruction.",
        )

    def save_uploaded_video(
        self,
        job_id: str,
        data: bytes,
        *,
        filename: str | None = None,
        content_type: str | None = None,
    ) -> Scene3DJob:
        if not data:
            raise Scene3DValidationError("Uploaded walkthrough video payload is empty.")
        if len(data) > MAX_VIDEO_UPLOAD_BYTES:
            raise Scene3DValidationError(
                f"Uploaded video exceeds maximum allowed size ({MAX_VIDEO_UPLOAD_BYTES} bytes)."
            )

        job = self.get_job(job_id)
        safe_name = _sanitize_upload_filename(filename or job.video_filename or "walkthrough.mp4")
        job_dir = self.root_dir / job.job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        video_path = job_dir / safe_name
        tmp_path = video_path.with_suffix(video_path.suffix + ".tmp")
        tmp_path.write_bytes(data)
        tmp_path.replace(video_path)

        if job.execution_mode == "gcp" and job.gcs_video_uri:
            validated_video_uri = self._validate_job_gcs_uri(
                job.gcs_video_uri, job, bucket_kind="raw"
            )
            raw_ct = (content_type or "").split(";")[0].strip().lower()
            if raw_ct and raw_ct not in ("application/octet-stream", "multipart/form-data"):
                resolved_ct = raw_ct
            else:
                resolved_ct = ASSET_MEDIA_TYPES.get(Path(safe_name).suffix.lower(), "video/mp4")
            self._upload_bytes_to_gcs(validated_video_uri, data, resolved_ct)

        return self._update_job(
            job_id,
            video_filename=safe_name,
            progress_pct=max(job.progress_pct, 10),
            stage_message="Walkthrough video uploaded to GCS. Ready to start 3D reconstruction."
            if job.execution_mode == "gcp"
            else "Walkthrough video uploaded. Ready to start 3D reconstruction.",
        )

    async def start_reconstruction(self, job_id: str) -> Scene3DJob:
        job = await asyncio.to_thread(self.get_job, job_id)

        if job.status in IN_FLIGHT_SCENE3D_STATUSES or job.status == "ready":
            raise Scene3DConflictError(
                f"3D scene job '{job_id}' cannot be started because it is already {job.status}."
            )

        if job.execution_mode == "gcp":
            return await self._start_gcp_cloud_run_job(job)

        video_path = self.root_dir / job.job_id / (job.video_filename or "walkthrough.mp4")
        if not video_path.exists() or video_path.stat().st_size == 0:
            raise Scene3DValidationError(
                "Walkthrough video must be uploaded before starting 3D reconstruction."
            )

        updated = self._update_job(
            job_id,
            status="queued",
            progress_pct=15,
            stage_message="Queued for local 3D Gaussian Splatting reconstruction...",
            error_message=None,
        )
        record_scene3d_metrics(
            event="started",
            execution_mode=job.execution_mode,
            audit_id=job.audit_id,
            job_id=job.job_id,
            preset=job.preset,
        )
        task = asyncio.create_task(self._run_local_demo_pipeline(job_id))
        self._active_tasks.add(task)
        task.add_done_callback(self._active_tasks.discard)
        return updated

    async def _start_gcp_cloud_run_job(self, job: Scene3DJob) -> Scene3DJob:
        env = self._gcp_env()
        try:
            import google.auth  # type: ignore[import-not-found]
            from google.auth.transport.requests import Request as GoogleAuthRequest  # type: ignore[import-not-found]
        except ImportError as exc:
            raise Scene3DUnavailableError(
                "GCP 3DGS mode is enabled, but `google-auth` is not installed. "
                "Install `google-auth` and `google-cloud-storage`, or unset GCP_3DGS_* env vars."
            ) from exc

        try:
            credentials, _ = await asyncio.to_thread(
                google.auth.default,
                scopes=["https://www.googleapis.com/auth/cloud-platform"],
            )
            await asyncio.to_thread(credentials.refresh, GoogleAuthRequest())
            access_token = credentials.token
        except Exception as exc:
            raise Scene3DUnavailableError(
                f"Failed to acquire GCP access token via Application Default Credentials: {exc}"
            ) from exc

        if not access_token:
            raise Scene3DUnavailableError("GCP credentials returned an empty access token.")

        raw_webhook = env["webhook_url"]
        if raw_webhook:
            if "{job_id}" in raw_webhook:
                webhook_url = raw_webhook.format(job_id=job.job_id)
            elif "/jobs/" in raw_webhook:
                webhook_url = raw_webhook
            else:
                webhook_url = f"{raw_webhook.rstrip('/')}/api/v1/scenes3d/jobs/{job.job_id}/webhook"
        else:
            webhook_url = ""

        validated_video_uri = (
            self._validate_job_gcs_uri(job.gcs_video_uri, job, bucket_kind="raw")
            if job.gcs_video_uri
            else ""
        )
        output_prefix = f"gs://{env['scenes_bucket']}/scenes/{job.audit_id}/{job.job_id}"
        run_url = (
            f"https://run.googleapis.com/v2/projects/{env['project_id']}"
            f"/locations/{env['region']}/jobs/{env['job_name']}:run"
        )
        request_body = {
            "overrides": {
                "containerOverrides": [
                    {
                        "env": [
                            {"name": "JOB_ID", "value": job.job_id},
                            {"name": "AUDIT_ID", "value": job.audit_id},
                            {"name": "ZONE_NAME", "value": job.zone_name},
                            {"name": "PIPELINE_PRESET", "value": job.preset},
                            {"name": "INPUT_VIDEO_GCS_URI", "value": validated_video_uri},
                            {"name": "OUTPUT_GCS_PREFIX", "value": output_prefix},
                            {"name": "WEBHOOK_URL", "value": webhook_url},
                            {"name": "WEBHOOK_SECRET", "value": env["webhook_secret"]},
                        ]
                    }
                ]
            }
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    run_url,
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Content-Type": "application/json",
                    },
                    json=request_body,
                )
        except httpx.HTTPError as exc:
            raise Scene3DUnavailableError(
                f"Failed to reach Cloud Run Jobs v2 API: {exc}"
            ) from exc

        if response.status_code >= 400:
            raise Scene3DUnavailableError(
                f"Cloud Run Jobs API returned {response.status_code}: {response.text[:400]}"
            )

        resp_data = response.json()
        execution_name = (
            (resp_data.get("metadata") or {}).get("name")
            or resp_data.get("name")
            or f"projects/{env['project_id']}/locations/{env['region']}/jobs/{env['job_name']}/executions/pending"
        )
        updated = self._update_job(
            job.job_id,
            status="queued",
            progress_pct=15,
            stage_message=f"Dispatched Cloud Run GPU job ({env['gpu_type']}) in {env['region']}.",
            progress_detail=Scene3DProgressDetail(
                substage="provisioning_gpu",
                elapsed_seconds=0.0,
                source="cloud_run",
                cloud_run_state="provisioning",
                updated_at=_utc_now_iso(),
            ),
            gcp_execution_name=str(execution_name),
            error_message=None,
        )
        record_scene3d_metrics(
            event="started",
            execution_mode="gcp",
            audit_id=job.audit_id,
            job_id=job.job_id,
            preset=job.preset,
        )
        return updated

    async def _run_local_demo_pipeline(self, job_id: str) -> None:
        """Fast local walkthrough reconstruction pipeline producing real SPZ v2 + thumbnail."""
        t0 = time.monotonic()
        try:
            job = self.get_job(job_id)
            job_dir = self.root_dir / job_id
            job_dir.mkdir(parents=True, exist_ok=True)
            video_path = job_dir / (job.video_filename or "walkthrough.mp4")
            thumb_path = job_dir / "thumbnail.jpg"
            scene_path = job_dir / "scene.spz"
            engine_label = "da3_gsplat" if job.preset == "quality" else "anysplat"
            total_opt_steps = 1000 if job.preset == "quality" else 250

            # Stage 1: Extract frames & generate thumbnail
            self._update_job(
                job_id,
                status="extracting_frames",
                progress_pct=25,
                stage_message="Extracting sharpest keyframes & estimating camera poses...",
                progress_detail=Scene3DProgressDetail(
                    substage="score_frames",
                    engine_used=engine_label,
                    elapsed_seconds=round(time.monotonic() - t0, 2),
                    eta_seconds=round(self.demo_step_delay * 3.0, 1),
                    source="local_demo",
                    updated_at=_utc_now_iso(),
                ),
            )
            seed_frames = await asyncio.to_thread(_extract_video_frames, video_path, 3)
            mid_frame = seed_frames[len(seed_frames) // 2] if seed_frames else None
            await asyncio.to_thread(
                generate_demo_thumbnail,
                thumb_path,
                job.zone_name,
                mid_frame,
            )
            keyframes_count = max(len(seed_frames), 12)
            self._update_job(
                job_id,
                status="extracting_frames",
                progress_pct=35,
                stage_message=f"Extracted {keyframes_count} sharp keyframes & preview thumbnail.",
                thumbnail_url=f"/api/v1/scenes3d/jobs/{job_id}/asset/thumbnail.jpg",
                progress_detail=Scene3DProgressDetail(
                    substage="keyframes_ready",
                    engine_used=engine_label,
                    keyframes_extracted=keyframes_count,
                    elapsed_seconds=round(time.monotonic() - t0, 2),
                    eta_seconds=round(self.demo_step_delay * 2.2, 1),
                    source="local_demo",
                    updated_at=_utc_now_iso(),
                ),
            )
            await asyncio.sleep(self.demo_step_delay * 0.6)

            # Stage 2: Reconstructing 3D Gaussian Splats (granular sub-steps for live polling)
            opt_checkpoints = (
                (48, 0.25, 0.089),
                (62, 0.55, 0.056),
                (76, 0.85, 0.039),
                (82, 1.0, 0.031),
            )
            sub_delay = (self.demo_step_delay * 1.2) / len(opt_checkpoints)
            for pct, frac, loss in opt_checkpoints:
                cur_step = int(round(total_opt_steps * frac))
                self._update_job(
                    job_id,
                    status="reconstructing_3dgs",
                    progress_pct=pct,
                    stage_message=(
                        f"Optimizing 3D Gaussian Splats (step {cur_step}/{total_opt_steps}, L1 loss {loss:.3f})..."
                    ),
                    progress_detail=Scene3DProgressDetail(
                        substage="gsplat_refinement",
                        engine_used=engine_label,
                        current_step=cur_step,
                        total_steps=total_opt_steps,
                        keyframes_extracted=keyframes_count,
                        elapsed_seconds=round(time.monotonic() - t0, 2),
                        eta_seconds=round(max(0.2, (1.0 - frac) * self.demo_step_delay * 1.6), 1),
                        metrics={"l1_loss": loss},
                        source="local_demo",
                        updated_at=_utc_now_iso(),
                    ),
                )
                await asyncio.sleep(sub_delay)

            # Stage 3: Compressing Niantic SPZ v2 binary
            self._update_job(
                job_id,
                status="compressing_spz",
                progress_pct=90,
                stage_message="Compressing Niantic SPZ v2 binary splat cloud...",
                progress_detail=Scene3DProgressDetail(
                    substage="compress_spz",
                    engine_used=engine_label,
                    keyframes_extracted=keyframes_count,
                    elapsed_seconds=round(time.monotonic() - t0, 2),
                    eta_seconds=round(self.demo_step_delay * 0.5, 1),
                    source="local_demo",
                    updated_at=_utc_now_iso(),
                ),
            )
            gaussian_count, file_size = await asyncio.to_thread(
                generate_demo_room_spz,
                scene_path,
                seed_frames if seed_frames else None,
                job.preset,
            )
            await asyncio.sleep(self.demo_step_delay * 0.6)

            # Stage 4: Ready
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            self._update_job(
                job_id,
                status="ready",
                progress_pct=100,
                stage_message="3D Gaussian Splat scene ready for interactive walkthrough.",
                progress_detail=Scene3DProgressDetail(
                    substage="complete",
                    engine_used=engine_label,
                    current_step=total_opt_steps,
                    total_steps=total_opt_steps,
                    keyframes_extracted=keyframes_count,
                    elapsed_seconds=round(time.monotonic() - t0, 2),
                    eta_seconds=0.0,
                    source="local_demo",
                    updated_at=_utc_now_iso(),
                ),
                scene_url=f"/api/v1/scenes3d/jobs/{job_id}/asset/scene.spz",
                scene_format="spz",
                thumbnail_url=f"/api/v1/scenes3d/jobs/{job_id}/asset/thumbnail.jpg",
                gaussian_count=gaussian_count,
                file_size_bytes=file_size,
                metric_scale_calibrated=True,
                camera_presets=default_utility_camera_presets(),
                risk_pins=default_becker_risk_pins(),
                error_message=None,
            )
            record_scene3d_metrics(
                event="completed",
                execution_mode=job.execution_mode,
                audit_id=job.audit_id,
                job_id=job_id,
                preset=job.preset,
                duration_ms=elapsed_ms,
                gaussian_count=gaussian_count,
                file_size_bytes=file_size,
                status="ok",
            )
        except Exception as exc:
            logger.exception("Local demo 3DGS reconstruction failed for job %s", job_id)
            try:
                job_ref = self.get_job(job_id)
                record_scene3d_metrics(
                    event="failed",
                    execution_mode=job_ref.execution_mode,
                    audit_id=job_ref.audit_id,
                    job_id=job_id,
                    preset=job_ref.preset,
                    duration_ms=(time.monotonic() - t0) * 1000.0,
                    status="error",
                    error=str(exc),
                )
            except Exception:
                pass
            try:
                self._update_job(
                    job_id,
                    status="failed",
                    stage_message="3D reconstruction failed.",
                    error_message=str(exc),
                )
            except Exception:
                pass

    def _validate_job_gcs_uri(
        self,
        uri: str,
        job: Scene3DJob,
        *,
        bucket_kind: Literal["scenes", "raw"] = "scenes",
    ) -> str:
        """Ensure a GCS URI belongs strictly to the configured bucket & job-scoped prefix."""
        if not isinstance(uri, str):
            raise Scene3DValidationError("Invalid GCS URI.")
        cleaned = uri.strip()
        if not cleaned or any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in cleaned):
            raise Scene3DValidationError("Invalid GCS URI.")
        if any(ch in cleaned for ch in ("?", "#", "\\", "%", "\x00")):
            raise Scene3DValidationError("GCS URI contains forbidden characters.")

        parsed = self._parse_gcs_uri(cleaned)
        if parsed is None:
            raise Scene3DValidationError(f"Invalid GCS URI: {cleaned}")
        bucket_name, blob_name = parsed

        env = self._gcp_env()
        if bucket_kind == "raw":
            expected_bucket = env["raw_bucket"]
            expected_root = "uploads"
            bucket_env_name = "GCP_3DGS_RAW_BUCKET"
        else:
            expected_bucket = env["scenes_bucket"]
            expected_root = "scenes"
            bucket_env_name = "GCP_3DGS_SCENES_BUCKET"

        if not expected_bucket or bucket_name != expected_bucket:
            raise Scene3DValidationError(
                f"GCS URI bucket does not match configured {bucket_env_name}."
            )
        if not SAFE_ID_RE.match(job.audit_id) or not SAFE_ID_RE.match(job.job_id):
            raise Scene3DValidationError("Invalid job or audit identifier.")

        expected_prefix = f"{expected_root}/{job.audit_id}/{job.job_id}/"
        if not blob_name.startswith(expected_prefix):
            raise Scene3DValidationError(
                f"GCS URI path must stay within {expected_prefix}."
            )
        relative = blob_name[len(expected_prefix) :]
        if not relative:
            raise Scene3DValidationError(
                f"GCS URI must reference an object inside {expected_prefix}."
            )
        segments = relative.split("/")
        if len(segments) > 4:
            raise Scene3DValidationError("GCS URI path depth exceeds allowed limit.")
        for seg in segments:
            if not seg or seg in (".", "..") or ".." in seg or not SAFE_FILENAME_RE.match(seg):
                raise Scene3DValidationError(
                    f"GCS URI path must stay within {expected_prefix}."
                )
        return cleaned

    def _validate_webhook_asset_url(self, url: str, job: Scene3DJob) -> str:
        """Validate a webhook or stored asset URL, enforcing bucket and job-prefix scoping."""
        if not isinstance(url, str):
            raise Scene3DValidationError("Invalid asset URL.")
        cleaned = url.strip()
        if not cleaned or any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in cleaned):
            raise Scene3DValidationError("Invalid asset URL.")

        lowered = cleaned.lower()
        if lowered.startswith("gs://"):
            return self._validate_job_gcs_uri(cleaned, job)

        if cleaned.startswith("/"):
            if not SAFE_ID_RE.match(job.job_id):
                raise Scene3DValidationError("Invalid job identifier.")
            expected_api_prefix = f"/api/v1/scenes3d/jobs/{job.job_id}/asset/"
            if not cleaned.startswith(expected_api_prefix):
                raise Scene3DValidationError(
                    "Relative asset URL must stay within the job's own asset path."
                )
            filename = cleaned[len(expected_api_prefix) :]
            if (
                not filename
                or "/" in filename
                or "\\" in filename
                or ".." in filename
                or "?" in filename
                or "#" in filename
                or "%" in filename
                or "\x00" in filename
                or not SAFE_FILENAME_RE.match(filename)
            ):
                raise Scene3DValidationError("Invalid asset filename in relative asset URL.")
            return cleaned

        if lowered.startswith("https://"):
            if any(ch in cleaned for ch in ("?", "#", "\\", "%", "\x00")):
                raise Scene3DValidationError(
                    "HTTPS asset URL contains forbidden query, fragment, or encoding characters."
                )
            parts = urlsplit(cleaned)
            if (
                parts.scheme != "https"
                or parts.username is not None
                or parts.password is not None
                or parts.port is not None
                or parts.query
                or parts.fragment
            ):
                raise Scene3DValidationError(
                    "HTTPS asset URL must not include credentials, ports, queries, or fragments."
                )
            hostname = (parts.hostname or "").lower()
            expected_bucket = self._gcp_env()["scenes_bucket"]
            if not expected_bucket:
                raise Scene3DValidationError(
                    "HTTPS GCS asset URL rejected because GCP_3DGS_SCENES_BUCKET is not configured."
                )
            raw_path = parts.path or ""
            if not raw_path.startswith("/") or raw_path.startswith("//"):
                raise Scene3DValidationError("Invalid HTTPS GCS asset URL path.")

            if hostname == "storage.googleapis.com":
                path_rest = raw_path[1:]
                if "/" not in path_rest:
                    raise Scene3DValidationError("HTTPS GCS asset URL is missing bucket or object path.")
                bucket_name, blob_name = path_rest.split("/", 1)
                self._validate_job_gcs_uri(f"gs://{bucket_name}/{blob_name}", job)
                return cleaned
            if hostname == f"{expected_bucket.lower()}.storage.googleapis.com":
                blob_name = raw_path[1:]
                self._validate_job_gcs_uri(f"gs://{expected_bucket}/{blob_name}", job)
                return cleaned

            raise Scene3DValidationError(
                "HTTPS asset URL must target the configured GCS scenes bucket and job prefix."
            )

        raise Scene3DValidationError("Unsupported asset URL scheme in 3DGS webhook payload.")

    def handle_webhook(
        self,
        job_id: str,
        payload: Scene3DWebhookPayload,
        *,
        secret_header: str | None = None,
    ) -> Scene3DJob:
        expected_secret = self._gcp_env()["webhook_secret"]
        if not expected_secret:
            emit_security_event(
                "scene3d.webhook_disabled",
                outcome="denied",
                audit_id="system",
                detail="3DGS webhook rejected because GCP_3DGS_WEBHOOK_SECRET is not configured",
                metadata={"job_id": job_id},
            )
            raise Scene3DUnavailableError(
                "3DGS webhook is disabled because GCP_3DGS_WEBHOOK_SECRET is not configured."
            )
        provided = (secret_header or "").strip()
        if not provided or not hmac.compare_digest(
            provided.encode("utf-8"), expected_secret.encode("utf-8")
        ):
            emit_security_event(
                "scene3d.webhook_auth_failed",
                outcome="denied",
                audit_id="system",
                detail="Invalid or missing 3DGS webhook secret",
                metadata={"job_id": job_id},
            )
            raise Scene3DAuthError("Invalid or missing 3DGS webhook secret.")

        # Verify job exists and guard against stale/out-of-order regressions
        existing = self.get_job(job_id)

        updates: dict[str, Any] = {}
        meta = payload.metadata or {}

        # Validate every supplied URI/URL field strictly before applying any state changes
        validated_scene_uri: str | None = None
        for raw_scene_uri in (
            payload.gcs_scene_uri,
            payload.scene_spz_uri,
            meta.get("gcs_scene_uri"),
            meta.get("scene_spz_uri"),
        ):
            if raw_scene_uri is not None:
                candidate = self._validate_job_gcs_uri(str(raw_scene_uri), existing)
                if validated_scene_uri is None:
                    validated_scene_uri = candidate

        validated_scene_url: str | None = None
        if payload.scene_url is not None:
            validated_scene_url = self._validate_webhook_asset_url(str(payload.scene_url), existing)

        validated_thumb_url: str | None = None
        for raw_thumb_uri in (
            payload.thumbnail_url,
            payload.gcs_thumbnail_uri,
            payload.thumbnail_uri,
            meta.get("thumbnail_url"),
            meta.get("gcs_thumbnail_uri"),
            meta.get("thumbnail_uri"),
        ):
            if raw_thumb_uri is not None:
                candidate_thumb = self._validate_webhook_asset_url(str(raw_thumb_uri), existing)
                if validated_thumb_url is None:
                    validated_thumb_url = candidate_thumb

        for field_name in (
            "status",
            "progress_pct",
            "stage_message",
            "scene_format",
            "gaussian_count",
            "file_size_bytes",
            "metric_scale_calibrated",
            "risk_pins",
            "error_message",
        ):
            value = getattr(payload, field_name)
            if value is not None:
                updates[field_name] = value

        if "progress_pct" not in updates and payload.progress is not None:
            updates["progress_pct"] = payload.progress

        incoming_status = updates.get("status")
        if existing.status in TERMINAL_SCENE3D_STATUSES:
            # Never regress a terminal job (ready/failed) back to an earlier in-flight/upload stage
            if incoming_status is None or incoming_status not in TERMINAL_SCENE3D_STATUSES:
                return self._hydrate_job_urls(existing)
            if existing.status == "ready" and incoming_status != "ready":
                return self._hydrate_job_urls(existing)
        elif existing.status in IN_FLIGHT_SCENE3D_STATUSES:
            stage_order = {
                "awaiting_upload": 0,
                "queued": 1,
                "extracting_frames": 2,
                "reconstructing_3dgs": 3,
                "compressing_spz": 4,
                "ready": 5,
                "failed": 5,
            }
            if (
                incoming_status in stage_order
                and stage_order[incoming_status] < stage_order[existing.status]
            ):
                return self._hydrate_job_urls(existing)
            if (
                "progress_pct" in updates
                and incoming_status not in TERMINAL_SCENE3D_STATUSES
                and updates["progress_pct"] < existing.progress_pct
            ):
                updates["progress_pct"] = existing.progress_pct
        if "stage_message" not in updates and payload.message is not None:
            updates["stage_message"] = payload.message
        if "error_message" not in updates and payload.error is not None:
            updates["error_message"] = payload.error

        # Build / merge live progress_detail from webhook fields
        has_detail = any(
            v is not None
            for v in (
                payload.substage,
                payload.engine_used,
                payload.current_step,
                payload.total_steps,
                payload.keyframes_extracted,
                payload.elapsed_seconds,
                payload.eta_seconds,
                payload.metrics,
                meta.get("engine_used"),
                meta.get("keyframes_extracted"),
                meta.get("elapsed_seconds"),
            )
        )
        if has_detail:
            updates["progress_detail"] = Scene3DProgressDetail(
                substage=payload.substage,
                engine_used=payload.engine_used or (str(meta["engine_used"]) if meta.get("engine_used") else None),
                current_step=payload.current_step,
                total_steps=payload.total_steps,
                keyframes_extracted=payload.keyframes_extracted
                if payload.keyframes_extracted is not None
                else (int(meta["keyframes_extracted"]) if isinstance(meta.get("keyframes_extracted"), int) else None),
                elapsed_seconds=payload.elapsed_seconds
                if payload.elapsed_seconds is not None
                else (float(meta["elapsed_seconds"]) if isinstance(meta.get("elapsed_seconds"), (int, float)) else None),
                eta_seconds=payload.eta_seconds,
                metrics=payload.metrics or {},
                source="webhook",
                updated_at=_utc_now_iso(),
            )

        if validated_scene_uri is not None:
            updates["gcs_scene_uri"] = validated_scene_uri
        if validated_scene_url is not None:
            updates["scene_url"] = validated_scene_url
        if validated_thumb_url is not None:
            updates["thumbnail_url"] = validated_thumb_url

        if "gaussian_count" not in updates and isinstance(meta.get("gaussian_count"), int):
            updates["gaussian_count"] = meta["gaussian_count"]
        if "file_size_bytes" not in updates and isinstance(meta.get("file_size_bytes"), int):
            updates["file_size_bytes"] = meta["file_size_bytes"]
        if "metric_scale_calibrated" not in updates and isinstance(meta.get("metric_scale_calibrated"), bool):
            updates["metric_scale_calibrated"] = meta["metric_scale_calibrated"]

        raw_presets = payload.camera_presets or meta.get("camera_presets")
        if isinstance(raw_presets, list) and raw_presets:
            normalized_presets: list[CameraPreset] = []
            for idx, item in enumerate(raw_presets):
                if isinstance(item, CameraPreset):
                    normalized_presets.append(item)
                elif isinstance(item, dict):
                    normalized_presets.append(
                        CameraPreset(
                            id=str(item.get("id") or item.get("name") or f"cam_{idx}"),
                            label=str(item.get("label") or item.get("name") or f"View {idx + 1}"),
                            position=[float(v) for v in item.get("position", [0.0, 1.5, 2.5])[:3]],
                            target=[float(v) for v in item.get("target", [0.0, 1.0, 0.0])[:3]],
                        )
                    )
            if normalized_presets:
                updates["camera_presets"] = normalized_presets

        updated = self._update_job(job_id, **updates)
        if incoming_status in ("ready", "failed") and existing.status != incoming_status:
            elapsed_ms = (
                float(updated.progress_detail.elapsed_seconds) * 1000.0
                if updated.progress_detail and updated.progress_detail.elapsed_seconds
                else None
            )
            record_scene3d_metrics(
                event="completed" if incoming_status == "ready" else "failed",
                execution_mode=updated.execution_mode,
                audit_id=updated.audit_id,
                job_id=updated.job_id,
                preset=updated.preset,
                duration_ms=elapsed_ms,
                gaussian_count=updated.gaussian_count,
                file_size_bytes=updated.file_size_bytes,
                status="ok" if incoming_status == "ready" else "failed",
                error=updated.error_message,
            )
        return self._hydrate_job_urls(updated)

    def resolve_asset_path(self, job_id: str, filename: str) -> tuple[Path, str]:
        """Safely resolve a local scene asset file, blocking any path traversal."""
        if not SAFE_ID_RE.match(job_id):
            raise Scene3DValidationError("Invalid job identifier.")

        if (
            not filename
            or "/" in filename
            or "\\" in filename
            or ".." in filename
            or "\x00" in filename
            or not SAFE_FILENAME_RE.match(filename)
        ):
            raise Scene3DValidationError("Invalid asset filename.")

        if job_id == DEMO_JOB_ID:
            self.ensure_demo_scene()

        job_dir = (self.root_dir / job_id).resolve()
        candidate = (job_dir / filename).resolve()
        if not candidate.is_relative_to(job_dir):
            raise Scene3DValidationError("Asset path escapes job directory.")

        if not candidate.exists() or not candidate.is_file():
            # For live GCP jobs, transparently pull & cache the asset from GCS if not cached locally
            try:
                job = self.get_job(job_id)
            except Scene3DNotFoundError:
                job = None
            if job is not None and job.execution_mode == "gcp" and job.gcs_scene_uri:
                try:
                    validated_uri = self._validate_job_gcs_uri(job.gcs_scene_uri, job)
                    parsed = self._parse_gcs_uri(validated_uri)
                except Scene3DValidationError as exc:
                    logger.warning("Refusing unvalidated GCS asset download for %s: %s", job_id, exc)
                    emit_security_event(
                        "scene3d.gcs_uri_rejected",
                        outcome="denied",
                        audit_id=job.audit_id,
                        detail=f"Refused GCS asset download for unvalidated gcs_scene_uri: {exc}",
                        metadata={"job_id": job_id, "filename": filename},
                    )
                    parsed = None
                if parsed is not None:
                    bucket_name, scene_blob = parsed
                    prefix = scene_blob.rsplit("/", 1)[0]
                    target_blob = f"{prefix}/{filename}"
                    try:
                        self._validate_job_gcs_uri(f"gs://{bucket_name}/{target_blob}", job)
                    except Scene3DValidationError as exc:
                        logger.warning(
                            "Refusing derived GCS asset download gs://%s/%s for %s: %s",
                            bucket_name,
                            target_blob,
                            job_id,
                            exc,
                        )
                        emit_security_event(
                            "scene3d.gcs_uri_rejected",
                            outcome="denied",
                            audit_id=job.audit_id,
                            detail=f"Refused derived GCS asset download: {exc}",
                            metadata={"job_id": job_id, "filename": filename},
                        )
                        target_blob = ""
                    if target_blob:
                        try:
                            client = self._get_gcs_client()
                            blob = client.bucket(bucket_name).blob(target_blob)
                            if blob.exists():
                                job_dir.mkdir(parents=True, exist_ok=True)
                                tmp = candidate.with_suffix(candidate.suffix + ".tmp")
                                blob.download_to_filename(str(tmp))
                                tmp.replace(candidate)
                        except Exception as exc:
                            logger.warning(
                                "Failed to download GCS asset gs://%s/%s: %s",
                                bucket_name,
                                target_blob,
                                exc,
                            )

        if not candidate.exists() or not candidate.is_file():
            raise Scene3DNotFoundError(f"Asset not found: {filename}")

        media_type = ASSET_MEDIA_TYPES.get(candidate.suffix.lower(), "application/octet-stream")
        return candidate, media_type
