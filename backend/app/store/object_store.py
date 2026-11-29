"""Local directory object storage for uploaded photos and future file types."""

from __future__ import annotations

import hashlib
import io
import mimetypes
import re
import shutil
import struct
import subprocess
import threading
import warnings
import wave
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from PIL import Image, PngImagePlugin, UnidentifiedImageError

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

# Unambiguous active-web / polyglot markers scanned across the entire payload
# (including files with recognized binary magic headers such as GIF/PNG/JPEG/WebP).
# Tag names require an HTML5 tag-name delimiter (whitespace, '/', '>', or EOF) to
# avoid false positives on benign compressed binary streams.
_ACTIVE_WEB_MARKERS_RE = re.compile(
    rb"(?:"
    rb"<[ \t\r\n\f]{0,16}(?:script|svg|html|iframe|object|embed)(?:[ \t\r\n\f/>]|\Z)"
    rb"|<!doctype[ \t\r\n\f]{1,16}(?:html|svg)(?:[ \t\r\n\f/>]|\Z)"
    rb"|javascript[ \t\r\n\f]{0,16}:"
    rb")",
    re.IGNORECASE,
)

_ACTIVE_WEB_SCAN_CHUNK_BYTES: int = 64 * 1024
_ACTIVE_WEB_SCAN_OVERLAP_BYTES: int = 64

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

# Conservative decoded-image limits (defense-in-depth against decompression bombs / OOM DoS)
MAX_IMAGE_PIXELS: int = 25_000_000  # 25 MP (well below Pillow's ~89.5M default)
MAX_IMAGE_DIMENSION: int = 10_000  # Max width or height in px (blocks e.g. 100,000x10)
MAX_IMAGE_FRAMES: int = 64  # Max frames/pages for animated/multi-frame images
MAX_ANIMATED_TOTAL_PIXELS: int = 50_000_000  # Max cumulative pixels across all frames
MAX_PNG_TEXT_CHUNK_BYTES: int = 256 * 1024  # 256 KiB per PNG zTXt/iTXt/iCCP chunk
MAX_PNG_TEXT_MEMORY_BYTES: int = 1 * 1024 * 1024  # 1 MiB total decompressed PNG metadata
MAX_EXIF_BYTES: int = 256 * 1024  # Cap EXIF blob size parsed for orientation

# Harden Pillow global limits once at import time (thread-safe; never weakens tighter settings).
if Image.MAX_IMAGE_PIXELS is None or Image.MAX_IMAGE_PIXELS > MAX_IMAGE_PIXELS:
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
if PngImagePlugin.MAX_TEXT_CHUNK > MAX_PNG_TEXT_CHUNK_BYTES:
    PngImagePlugin.MAX_TEXT_CHUNK = MAX_PNG_TEXT_CHUNK_BYTES
if PngImagePlugin.MAX_TEXT_MEMORY > MAX_PNG_TEXT_MEMORY_BYTES:
    PngImagePlugin.MAX_TEXT_MEMORY = MAX_PNG_TEXT_MEMORY_BYTES
warnings.filterwarnings("error", category=Image.DecompressionBombWarning)
_PIL_WARNING_LOCK = threading.Lock()

# Bounded, thread-safe memoization of validated image header dimensions so the
# upload flow (validate_upload_content -> LocalObjectStore.put_bytes) validates
# headers/frames at most once per upload without holding image buffers in memory.
_CACHE_MISS = object()
_VALIDATED_IMAGE_CACHE_MAX = 128
_VALIDATED_IMAGE_CACHE: OrderedDict[
    tuple[str, int, tuple[object, ...]], tuple[int, int] | None
] = OrderedDict()
_VALIDATED_IMAGE_CACHE_LOCK = threading.Lock()


def _image_validation_limits_key() -> tuple[object, ...]:
    return (
        Image.MAX_IMAGE_PIXELS,
        MAX_IMAGE_PIXELS,
        MAX_IMAGE_DIMENSION,
        MAX_IMAGE_FRAMES,
        MAX_ANIMATED_TOTAL_PIXELS,
        PngImagePlugin.MAX_TEXT_CHUNK,
        PngImagePlugin.MAX_TEXT_MEMORY,
    )


def _cache_validated_image(
    data: bytes,
    result: tuple[int, int] | None,
    *,
    sha256: str | None = None,
) -> None:
    digest = sha256 or hashlib.sha256(data).hexdigest()
    key = (digest, len(data), _image_validation_limits_key())
    with _VALIDATED_IMAGE_CACHE_LOCK:
        _VALIDATED_IMAGE_CACHE[key] = result
        _VALIDATED_IMAGE_CACHE.move_to_end(key)
        while len(_VALIDATED_IMAGE_CACHE) > _VALIDATED_IMAGE_CACHE_MAX:
            _VALIDATED_IMAGE_CACHE.popitem(last=False)


def _pop_validated_image(
    data: bytes,
    *,
    sha256: str | None = None,
) -> tuple[int, int] | None | object:
    digest = sha256 or hashlib.sha256(data).hexdigest()
    key = (digest, len(data), _image_validation_limits_key())
    with _VALIDATED_IMAGE_CACHE_LOCK:
        return _VALIDATED_IMAGE_CACHE.pop(key, _CACHE_MISS)

_EXIF_ORIENTATION_TAG = 0x0112
_EXIF_SWAP_AXES_ORIENTATIONS: frozenset[int] = frozenset({5, 6, 7, 8})
_EXIF_TRANSPOSE_METHODS: dict[int, Image.Transpose] = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


class ImageDecompressionBombError(ValueError):
    """Raised when an image exceeds safe decoded dimension, pixel, metadata, or frame limits."""


def _check_single_frame_bounds(
    width: int,
    height: int,
    *,
    max_dimension: int = MAX_IMAGE_DIMENSION,
    max_pixels: int = MAX_IMAGE_PIXELS,
    context: str = "Image",
) -> int:
    if width <= 0 or height <= 0:
        raise ImageDecompressionBombError(
            f"{context} has invalid non-positive dimensions ({width}x{height})."
        )
    if width > max_dimension or height > max_dimension:
        raise ImageDecompressionBombError(
            f"{context} dimensions ({width}x{height}) exceed maximum allowed edge of {max_dimension} px."
        )
    pixels = width * height
    if pixels > max_pixels:
        raise ImageDecompressionBombError(
            f"{context} pixel count ({pixels:,}) exceeds maximum allowed budget of {max_pixels:,} pixels."
        )
    return pixels


def _validate_gif_frames(
    data: bytes,
    *,
    max_dimension: int = MAX_IMAGE_DIMENSION,
    max_pixels: int = MAX_IMAGE_PIXELS,
    max_frames: int = MAX_IMAGE_FRAMES,
    max_total_pixels: int = MAX_ANIMATED_TOTAL_PIXELS,
) -> None:
    """Scan GIF block headers without decoding pixels to enforce frame & sub-frame bounds."""
    n = len(data)
    if n < 13 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return

    ls_w, ls_h, packed = struct.unpack_from("<HHB", data, 6)
    _check_single_frame_bounds(
        ls_w, ls_h, max_dimension=max_dimension, max_pixels=max_pixels, context="GIF logical screen"
    )

    pos = 13
    if packed & 0x80:
        pos += 3 * (1 << ((packed & 0x07) + 1))

    def _skip_sub_blocks(offset: int) -> int:
        while offset < n:
            block_size = data[offset]
            offset += 1
            if block_size == 0:
                return offset
            offset += block_size
        return n

    frame_count = 0
    total_pixels = 0
    while pos < n:
        introducer = data[pos]
        pos += 1
        if introducer == 0x3B:  # Trailer
            break
        if introducer == 0x21:  # Extension block
            if pos >= n:
                break
            pos += 1  # Extension label
            pos = _skip_sub_blocks(pos)
            continue
        if introducer == 0x2C:  # Image descriptor
            if pos + 9 > n:
                break
            _left, _top, fw, fh, ipacked = struct.unpack_from("<HHHHB", data, pos)
            pos += 9
            frame_pixels = _check_single_frame_bounds(
                fw, fh, max_dimension=max_dimension, max_pixels=max_pixels, context="GIF frame"
            )
            frame_count += 1
            if frame_count > max_frames:
                raise ImageDecompressionBombError(
                    f"Animated GIF exceeds maximum allowed frame count ({max_frames})."
                )
            total_pixels += frame_pixels
            if total_pixels > max_total_pixels:
                raise ImageDecompressionBombError(
                    f"Animated GIF total decoded pixels ({total_pixels:,}) exceed maximum budget of {max_total_pixels:,}."
                )
            if ipacked & 0x80:
                pos += 3 * (1 << ((ipacked & 0x07) + 1))
            if pos >= n:
                break
            pos += 1  # LZW minimum code size
            pos = _skip_sub_blocks(pos)
            continue
        # Unknown/corrupt block byte; stop scanning safely.
        break


def _validate_opened_image(img: Image.Image, data: bytes) -> tuple[int, int]:
    """Validate an opened (lazy/undecoded) Pillow image against dimension, pixel, and frame caps."""
    width, height = img.size
    pixels = _check_single_frame_bounds(width, height)

    fmt = (img.format or "").upper()
    if fmt == "GIF":
        _validate_gif_frames(data)
    elif "n_frames" in img.__dict__:
        # O(1) header-derived frame count (APNG, WebP) — never decodes pixel data.
        n_frames = int(img.__dict__["n_frames"])
        if n_frames > MAX_IMAGE_FRAMES:
            raise ImageDecompressionBombError(
                f"Animated {fmt or 'image'} frame count ({n_frames}) exceeds maximum of {MAX_IMAGE_FRAMES}."
            )
        total_pixels = pixels * max(1, n_frames)
        if total_pixels > MAX_ANIMATED_TOTAL_PIXELS:
            raise ImageDecompressionBombError(
                f"Animated {fmt or 'image'} total pixels ({total_pixels:,}) exceed maximum budget of {MAX_ANIMATED_TOTAL_PIXELS:,}."
            )
    elif fmt == "TIFF":
        # TIFF seek() only parses IFD headers lazily without decoding strips.
        total_pixels = pixels
        try:
            for frame_idx in range(1, MAX_IMAGE_FRAMES + 1):
                try:
                    img.seek(frame_idx)
                except EOFError:
                    break
                if frame_idx >= MAX_IMAGE_FRAMES:
                    raise ImageDecompressionBombError(
                        f"Multi-page TIFF exceeds maximum allowed frame count ({MAX_IMAGE_FRAMES})."
                    )
                fw, fh = img.size
                total_pixels += _check_single_frame_bounds(fw, fh, context="TIFF page")
                if total_pixels > MAX_ANIMATED_TOTAL_PIXELS:
                    raise ImageDecompressionBombError(
                        f"Multi-page TIFF total pixels ({total_pixels:,}) exceed maximum budget of {MAX_ANIMATED_TOTAL_PIXELS:,}."
                    )
        finally:
            try:
                img.seek(0)
            except Exception:
                pass
    elif fmt == "ICO":
        sizes = img.info.get("sizes") or ()
        for sw, sh in sizes:
            _check_single_frame_bounds(int(sw), int(sh), context="ICO entry")

    return width, height


def _is_pillow_bomb_value_error(exc: ValueError) -> bool:
    msg = str(exc).lower()
    return "decompressed data too large" in msg or "decompression bomb" in msg


def _open_image_checked(data: bytes) -> Image.Image:
    """Open an image lazily while promoting Pillow DecompressionBombWarning to an error."""
    with _PIL_WARNING_LOCK:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            return Image.open(io.BytesIO(data))


def validate_image_dimensions(data: bytes) -> None:
    """Inspect image headers (without decoding pixels) and reject decompression bombs.

    Corrupted or non-image payloads that Pillow cannot identify are ignored here so
    downstream quality checks can handle them gracefully.
    """
    if not data:
        return
    try:
        with _open_image_checked(data) as img:
            dims = _validate_opened_image(img, data)
    except ImageDecompressionBombError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageDecompressionBombError(
            f"Image exceeds safe decoded pixel limit ({MAX_IMAGE_PIXELS:,} pixels): {exc}"
        ) from exc
    except ValueError as exc:
        if _is_pillow_bomb_value_error(exc):
            raise ImageDecompressionBombError(
                f"Image metadata exceeds safe decompression limit: {exc}"
            ) from exc
        _cache_validated_image(data, None)
        return
    except (UnidentifiedImageError, OSError):
        _cache_validated_image(data, None)
        return
    _cache_validated_image(data, dims)


def _read_exif_orientation(img: Image.Image) -> int:
    """Read EXIF orientation tag (1-8) safely without decoding pixels or oversized EXIF blobs."""
    raw_exif = img.info.get("exif")
    if isinstance(raw_exif, (bytes, bytearray)) and len(raw_exif) > MAX_EXIF_BYTES:
        return 1
    try:
        exif = img.getexif()
        orientation = int(exif.get(_EXIF_ORIENTATION_TAG, 1))
        return orientation if 1 <= orientation <= 8 else 1
    except Exception:
        return 1


def _has_known_binary_magic(data: bytes) -> bool:
    """Return True if bytes start with a recognized binary image/audio/PDF signature."""
    if len(data) < 4:
        return False
    # Never confuse UTF-16 / UTF-32 BOMs (\xff\xfe, \xfe\xff) with MP3/AAC frame sync.
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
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
        or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0 and data[1] != 0xFF)  # MP3 / AAC ADTS frame sync
    )


def _contains_active_web_markers(
    data: bytes,
    *,
    chunk_size: int = _ACTIVE_WEB_SCAN_CHUNK_BYTES,
    overlap: int = _ACTIVE_WEB_SCAN_OVERLAP_BYTES,
) -> bool:
    """Scan the entire payload in bounded overlapping chunks for active-web/polyglot markers."""
    total = len(data)
    if total == 0:
        return False
    mv = memoryview(data)
    step = max(1, chunk_size - overlap)
    offset = 0
    while offset < total:
        end = min(total, offset + chunk_size)
        chunk = mv[offset:end]
        match = _ACTIVE_WEB_MARKERS_RE.search(chunk)
        if match is not None:
            # If a non-final chunk only matched via end-of-slice (\Z), defer to the next
            # overlapping chunk so it can inspect the real following byte.
            if end == total or match.end() < len(chunk):
                return True
        if end >= total:
            break
        offset += step
    return False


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
    if _contains_active_web_markers(data):
        raise ValueError("Uploaded file contains disallowed HTML/SVG/script markup.")

    if resolved_mime.startswith("image/"):
        validate_image_dimensions(data)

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

        width: int | None = None
        height: int | None = None
        thumbnail_key: str | None = None
        duration_seconds: float | None = None

        # Reject image decompression bombs BEFORE writing anything to disk, reusing any
        # memoized validation from validate_upload_content so header checks run at most once.
        if kind == "image" and resolved_mime != "image/svg+xml":
            width, height, thumbnail_key = self._inspect_and_thumbnail(
                data, resolved_id, sha256=sha256
            )

        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(data)
        except Exception:
            if thumbnail_key:
                self.delete(thumbnail_key)
            raise

        if kind == "audio":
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
        self,
        data: bytes,
        media_id: str,
        *,
        sha256: str | None = None,
    ) -> tuple[int | None, int | None, str | None]:
        cached = _pop_validated_image(data, sha256=sha256)
        if cached is None:
            return None, None, None
        try:
            with _open_image_checked(data) as img:
                # 1. Enforce dimension, pixel, and frame limits BEFORE any pixel decode,
                #    skipping redundant header/frame re-validation when already memoized.
                if cached is _CACHE_MISS:
                    raw_width, raw_height = _validate_opened_image(img, data)
                else:
                    raw_width, raw_height = cached  # type: ignore[misc]
                orientation = _read_exif_orientation(img)

                if orientation in _EXIF_SWAP_AXES_ORIENTATIONS:
                    width, height = raw_height, raw_width
                else:
                    width, height = raw_width, raw_height

                # 2. Downscale during decode (JPEG DCT draft) and thumbnail in-place (frame 0 only)
                #    so we never duplicate full-resolution pixel buffers in RAM.
                if (img.format or "").upper() in ("JPEG", "MPO"):
                    img.draft("RGB", (THUMBNAIL_MAX_SIZE[0] * 2, THUMBNAIL_MAX_SIZE[1] * 2))

                img.thumbnail(THUMBNAIL_MAX_SIZE)
                thumb: Image.Image = img

                # 3. Apply EXIF orientation only to the already-small thumbnail (never full-res).
                transpose_method = _EXIF_TRANSPOSE_METHODS.get(orientation)
                if transpose_method is not None:
                    thumb = thumb.transpose(transpose_method)

                if thumb.mode not in ("RGB", "L"):
                    thumb = thumb.convert("RGB")

                thumb_key = f"thumbs/{media_id}.jpg"
                thumb_path = self.resolve_path(thumb_key)
                thumb_path.parent.mkdir(parents=True, exist_ok=True)
                thumb.save(thumb_path, format="JPEG", quality=82, optimize=True)
                return width, height, thumb_key
        except ImageDecompressionBombError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise ImageDecompressionBombError(
                f"Image exceeds safe decoded pixel limit ({MAX_IMAGE_PIXELS:,} pixels): {exc}"
            ) from exc
        except ValueError as exc:
            if _is_pillow_bomb_value_error(exc):
                raise ImageDecompressionBombError(
                    f"Image metadata exceeds safe decompression limit: {exc}"
                ) from exc
            return None, None, None
        except (UnidentifiedImageError, OSError):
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
