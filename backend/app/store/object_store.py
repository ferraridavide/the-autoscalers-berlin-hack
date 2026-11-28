"""Local directory object storage for uploaded photos and future file types."""

from __future__ import annotations

import hashlib
import io
import mimetypes
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from PIL import Image, ImageOps, UnidentifiedImageError

from app.models import AttachmentKind

MIME_EXTENSION_OVERRIDES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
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
}

THUMBNAIL_MAX_SIZE = (480, 480)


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
