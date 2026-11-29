"""Fast deterministic code-only photo quality check (< 100 ms per photo)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from app.models import PhotoQuality

# Calibrated thresholds for phone cameras and Reonic hackathon photos
DARK_BRIGHTNESS_THRESHOLD = 55.0
SEVERE_DARK_THRESHOLD = 42.0
OVEREXPOSED_BRIGHTNESS_THRESHOLD = 232.0
CLIPPED_HIGHLIGHT_RATIO_THRESHOLD = 0.35
BLUR_LAPLACIAN_THRESHOLD = 55.0
MIN_DIMENSION_PX = 320

SPOKEN_REASON_MAP: dict[str, str] = {
    "too_dark": "Too dark — please turn on the light and take another photo.",
    "glare_or_overexposed": "Too much glare or overexposure — step slightly to the side or turn off the flash and try again.",
    "blurry": "Photo looks blurry — hold the phone steady, tap to focus, and try again.",
    "too_small": "Photo resolution is too low — please take a full-size photo closer to the subject.",
    "finger_in_frame": "A finger or object is covering part of the lens — please check the lens and retake.",
    "glare": "There's reflection or glare hiding important details — angle the phone slightly and retake.",
    "door_closed": "The cabinet door looks closed — please open the outer door only (don't touch anything inside) and retake.",
    "cut_off": "Part of the subject is cut off — take a step back so the whole area fits in the frame.",
    "wrong_subject": "That doesn't look like the right subject — please check the instructions and try again.",
    "corrupted_image": "The image file appears corrupted or unreadable — please take another photo and try again.",
}


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_gray_and_dims(image_path: Path) -> tuple[np.ndarray, int, int]:
    """Load grayscale numpy image and original (width, height), with PIL fallback."""
    bgr = cv2.imread(str(image_path))
    if bgr is not None:
        h, w = bgr.shape[:2]
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        return gray, int(w), int(h)

    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        arr = np.asarray(rgb)
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        return gray, int(w), int(h)


def check_photo_quality(image_path: Path) -> tuple[PhotoQuality, str]:
    """Run fast OpenCV quality metrics (blur, brightness, highlights, resolution) + SHA-256."""
    sha = compute_sha256(image_path)
    try:
        gray, width, height = _load_gray_and_dims(image_path)
    except Exception:
        quality = PhotoQuality(
            blur=0.0,
            brightness=0.0,
            width=0,
            height=0,
            issues=["corrupted_image"],
            spoken_reasons=[SPOKEN_REASON_MAP["corrupted_image"]],
        )
        return quality, sha

    if gray.size == 0 or width <= 0 or height <= 0:
        quality = PhotoQuality(
            blur=0.0,
            brightness=0.0,
            width=max(0, width),
            height=max(0, height),
            issues=["corrupted_image"],
            spoken_reasons=[SPOKEN_REASON_MAP["corrupted_image"]],
        )
        return quality, sha

    # Normalize size to max 800px on longest edge so Laplacian variance is consistent across resolutions
    max_edge = max(width, height)
    if max_edge > 800:
        scale = 800.0 / max_edge
        resized = cv2.resize(
            gray,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        resized = gray

    brightness = float(np.mean(resized))
    clipped_ratio = float(np.mean(resized >= 248))
    blur = float(cv2.Laplacian(resized, cv2.CV_64F).var())

    issues: list[str] = []
    spoken_reasons: list[str] = []

    if min(width, height) < MIN_DIMENSION_PX:
        issues.append("too_small")
        spoken_reasons.append(SPOKEN_REASON_MAP["too_small"])

    if brightness < DARK_BRIGHTNESS_THRESHOLD:
        issues.append("too_dark")
        spoken_reasons.append(SPOKEN_REASON_MAP["too_dark"])
    elif brightness > OVEREXPOSED_BRIGHTNESS_THRESHOLD or clipped_ratio > CLIPPED_HIGHLIGHT_RATIO_THRESHOLD:
        issues.append("glare_or_overexposed")
        spoken_reasons.append(SPOKEN_REASON_MAP["glare_or_overexposed"])

    # Only flag blur if image isn't pitch-black (pitch-black images naturally have ~0 variance)
    if brightness >= DARK_BRIGHTNESS_THRESHOLD and blur < BLUR_LAPLACIAN_THRESHOLD:
        issues.append("blurry")
        spoken_reasons.append(SPOKEN_REASON_MAP["blurry"])

    quality = PhotoQuality(
        blur=round(blur, 2),
        brightness=round(brightness, 2),
        width=width,
        height=height,
        issues=issues,
        spoken_reasons=spoken_reasons,
    )
    return quality, sha


def is_severely_unreadable(quality: PhotoQuality) -> bool:
    """True when code-only checks alone decisively warrant an instant retake without spending a vision call."""
    if "corrupted_image" in quality.issues:
        return True
    if quality.brightness < SEVERE_DARK_THRESHOLD:
        return True
    if "too_small" in quality.issues:
        return True
    if "blurry" in quality.issues and quality.blur < 18.0:
        return True
    return False
