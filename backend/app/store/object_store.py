"""Local directory object storage for uploaded photos and future file types."""

from __future__ import annotations

import hashlib
import io
import mimetypes
import re
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from PIL import Image, ImageOps, UnidentifiedImageError

from app.models import AttachmentKind

SAFE_INLINE_IMAGE_MIMES: frozenset[str] = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/gif",
        "image/heic",
        "image/heif",
    }
)

SAFE_INLINE_AUDIO_MIMES: frozenset[str] = frozenset(
    {
        "audio/mpeg",
        "audio/mp4",
        "audio/x-m4a",
        "audio/ogg",
        "audio/opus",
        "audio/wav",
        "audio/x-wav",
        "audio/vnd.wave",
        "audio/webm",
        "audio/aac",
        "audio/flac",
    }
)

SAFE_INLINE_MEDIA_MIMES: frozenset[str] = SAFE_INLINE_IMAGE_MIMES | SAFE_INLINE_AUDIO_MIMES

SAFE_DOCUMENT_MIMES: frozenset[str] = frozenset(
    {
        "application/pdf",
        "text/plain",
    }
)

ALLOWED_UPLOAD_MIMES: frozenset[str] = SAFE_INLINE_MEDIA_MIMES | SAFE_DOCUMENT_MIMES

DISALLOWED_UPLOAD_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".html",
        ".htm",
        ".xhtml",
        ".svg",
        ".svgz",
        ".xml",
        ".js",
        ".mjs",
        ".cjs",
        ".css",
        ".swf",
        ".php",
        ".jsp",
        ".asp",
        ".aspx",
        ".sh",
        ".bat",
        ".exe",
    }
)

_ACTIVE_WEB_PREFIXES: tuple[bytes, ...] = (
    b"<!doctype html",
    b"<html",
    b"<script",
    b"<svg",
    b"<?xml",
    b"<iframe",
    b"<object",
    b"<embed",
    b"<body",
    b"<head",
)

_ACTIVE_WEB_MARKERS_RE = re.compile(
    rb"(?:<\s*(?:script|svg|html|iframe|object|embed)\b|<!doctype\s+html\b)",
    re.IGNORECASE,
)

MIME_EXTENSION_OVERRIDES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/heic": ".heic",
    "image/heif": ".heif",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/vnd.wave": ".wav",
    "audio/webm": ".webm",
    "audio/aac": ".aac",
    "audio/flac": ".flac",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
}

THUMBNAIL_MAX_SIZE = (480, 480)


def _has_known_binary_magic(data: bytes) -> bool:
    """Return True if bytes start with a recognized binary image/audio/PDF signature."""
    if len(data) < 4:
        return False
    return (
        data.startswith(b"\x89PNG\r\n\x1a\n")
        or data.startswith(b"\xff\xd8\xff")
        or data.startswith(b"GIF87a")
        or data.startswith(b"GIF89a")
        or (data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] in (b"WEBP", b"WAVE"))
        or data.startswith(b"%PDF-")
        or data.startswith(b"OggS")
        or data.startswith(b"fLaC")
        or data.startswith(b"ID3")
        or data.startswith(b"\x1a\x45\xdf\xa3")  # WebM / Matroska
        or (len(data) >= 12 and data[4:8] == b"ftyp")  # MP4 / M4A / HEIC / HEIF
        or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0)  # MP3 / AAC ADTS frame sync
    )


def validate_upload_content(
    data: bytes,
    *,
    mime_type: str | None,
    original_filename: str | None,
) -> str:
    """Validate uploaded MIME type, filename extension, and payload against XSS/active content.

    Returns the resolved safe MIME type or raises ValueError if rejected.
    """
    if original_filename:
        suffix = Path(original_filename).suffix.lower()
        if suffix in DISALLOWED_UPLOAD_EXTENSIONS:
            raise ValueError(f"File extension '{suffix}' is not allowed for media uploads.")

    resolved_mime = infer_mime_type(mime_type, original_filename)
    if resolved_mime not in ALLOWED_UPLOAD_MIMES:
        raise ValueError(f"Unsupported or unsafe media type: '{resolved_mime}'.")

    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    head_lower = head.lower()
    if any(head_lower.startswith(prefix) for prefix in _ACTIVE_WEB_PREFIXES):
        raise ValueError("Uploaded file appears to contain active HTML/SVG/XML content.")
    if not _has_known_binary_magic(data) and _ACTIVE_WEB_MARKERS_RE.search(head):
        raise ValueError("Uploaded file contains disallowed HTML/SVG/script markup.")

    return resolved_mime


@dataclass(frozen=True)
class StoredObject:
    """Metadata for a file saved in local object storage."""

    media_id: str
    kind: AttachmentKind
    mime_type: str
    original_filename: str | None
    storage_key: str
    thumbnail_key: str | None
    size_bytes: int
    width: int | None
    height: int | None
    sha256: str
    duration_seconds: float | None = None


class ObjectStore(Protocol):
    """Abstract object storage interface (backed by local app directory today)."""

    def put_bytes(
        self,
        data: bytes,
        *,
        mime_type: str | None = None,
        original_filename: str | None = None,
        media_id: str | None = None,
    ) -> StoredObject:
        ...

    def resolve_path(self, storage_key: str) -> Path:
        ...

    def read_bytes(self, storage_key: str) -> bytes:
        ...

    def exists(self, storage_key: str) -> bool:
        ...

    def delete(self, storage_key: str) -> None:
        ...


def infer_mime_type(mime_type: str | None, filename: str | None) -> str:
    if mime_type and mime_type != "application/octet-stream":
        return mime_type.split(";")[0].strip().lower()
    if filename:
        guessed, _ = mimetypes.guess_type(filename)
        if guessed:
            return guessed.lower()
    return (mime_type or "application/octet-stream").split(";")[0].strip().lower()


def infer_attachment_kind(mime_type: str) -> AttachmentKind:
    if mime_type.startswith("image/"):
        return "image"
    if mime_type.startswith("audio/"):
        return "audio"
    return "document"


def infer_extension(mime_type: str, filename: str | None) -> str:
    if mime_type in MIME_EXTENSION_OVERRIDES:
        return MIME_EXTENSION_OVERRIDES[mime_type]
    if filename:
        suffix = Path(filename).suffix.lower()
        if suffix and len(suffix) <= 10 and suffix[1:].isalnum():
            return suffix
    guessed = mimetypes.guess_extension(mime_type)
    if guessed:
        return guessed
    return ".bin"


class LocalObjectStore:
    """Stores media blobs and voice memos on disk inside the configured local app directory."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = base_dir.resolve()
        self._blobs_dir = self._base_dir / "blobs"
        self._voice_memos_dir = self._base_dir / "voice_memos"
        self._thumbs_dir = self._base_dir / "thumbs"
        self._blobs_dir.mkdir(parents=True, exist_ok=True)
        self._voice_memos_dir.mkdir(parents=True, exist_ok=True)
        self._thumbs_dir.mkdir(parents=True, exist_ok=True)

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    @property
    def voice_memos_dir(self) -> Path:
        return self._voice_memos_dir

    def put_bytes(
        self,
        data: bytes,
        *,
        mime_type: str | None = None,
        original_filename: str | None = None,
        media_id: str | None = None,
    ) -> StoredObject:
        resolved_id = media_id or f"med_{uuid4().hex}"
        resolved_mime = infer_mime_type(mime_type, original_filename)
        kind = infer_attachment_kind(resolved_mime)
        ext = infer_extension(resolved_mime, original_filename)

        sha256 = hashlib.sha256(data).hexdigest()
        subdir = "voice_memos" if kind == "audio" else "blobs"
        storage_key = f"{subdir}/{resolved_id}{ext}"
        target_path = self.resolve_path(storage_key)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(data)

        width: int | None = None
        height: int | None = None
        thumbnail_key: str | None = None
        duration_seconds: float | None = None

        if kind == "image" and resolved_mime != "image/svg+xml":
            width, height, thumbnail_key = self._inspect_and_thumbnail(data, resolved_id)
        elif kind == "audio":
            duration_seconds = self._inspect_audio_duration(target_path, resolved_mime)

        return StoredObject(
            media_id=resolved_id,
            kind=kind,
            mime_type=resolved_mime,
            original_filename=original_filename,
            storage_key=storage_key,
            thumbnail_key=thumbnail_key,
            size_bytes=len(data),
            width=width,
            height=height,
            sha256=sha256,
            duration_seconds=duration_seconds,
        )

    def _inspect_audio_duration(self, path: Path, mime_type: str) -> float | None:
        if mime_type in ("audio/wav", "audio/x-wav", "audio/vnd.wave") or path.suffix.lower() == ".wav":
            try:
                with wave.open(str(path), "rb") as wf:
                    rate = wf.getframerate()
                    if rate > 0:
                        return round(wf.getnframes() / float(rate), 3)
            except (wave.Error, EOFError, OSError):
                return None

        ffprobe_bin = shutil.which("ffprobe")
        if not ffprobe_bin:
            return None
        try:
            proc = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode == 0:
                raw = proc.stdout.strip()
                if raw and raw != "N/A":
                    val = float(raw)
                    if val >= 0.0:
                        return round(val, 3)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        return None

    def _inspect_and_thumbnail(
        self, data: bytes, media_id: str
    ) -> tuple[int | None, int | None, str | None]:
        try:
            with Image.open(io.BytesIO(data)) as img:
                transposed = ImageOps.exif_transpose(img)
                width, height = transposed.size
                thumb = transposed.copy()
                thumb.thumbnail(THUMBNAIL_MAX_SIZE)
                if thumb.mode not in ("RGB", "L"):
                    thumb = thumb.convert("RGB")
                thumb_key = f"thumbs/{media_id}.jpg"
                thumb_path = self.resolve_path(thumb_key)
                thumb_path.parent.mkdir(parents=True, exist_ok=True)
                thumb.save(thumb_path, format="JPEG", quality=82, optimize=True)
                return width, height, thumb_key
        except (UnidentifiedImageError, OSError, ValueError):
            return None, None, None

    def resolve_path(self, storage_key: str) -> Path:
        candidate = (self._base_dir / storage_key).resolve()
        if not candidate.is_relative_to(self._base_dir):
            raise ValueError(f"Invalid storage key outside base dir: {storage_key}")
        return candidate

    def read_bytes(self, storage_key: str) -> bytes:
        return self.resolve_path(storage_key).read_bytes()

    def exists(self, storage_key: str) -> bool:
        try:
            return self.resolve_path(storage_key).is_file()
        except ValueError:
            return False

    def delete(self, storage_key: str) -> None:
        path = self.resolve_path(storage_key)
        if path.is_file():
            path.unlink()
