"""Media upload and retrieval routes backed by local directory object storage."""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from app.deps import (
    ActorContext,
    AppContainer,
    assert_actor_can_access_installation,
    get_container,
    require_backoffice_or_homeowner,
)
from app.models import AttachmentRole, MediaUploadResponse, SenderRole
from app.routes.upload_limits import (
    enforce_upload_byte_quota,
    enforce_upload_rate_limit,
    get_upload_processing_semaphore,
    read_upload_file_bounded,
)
from app.store.object_store import (
    DISALLOWED_UPLOAD_EXTENSIONS,
    SAFE_INLINE_MEDIA_MIMES,
    ImageDecompressionBombError,
    validate_upload_content,
)
from app.telemetry import record_media_upload_metrics

router = APIRouter(prefix="/api/v1/media", tags=["media"])

_MEDIA_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; sandbox",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Vary": "Authorization, Cookie, X-Homeowner-Token",
}
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_DISALLOWED_MEDIA_EXTENSIONS: frozenset[str] = DISALLOWED_UPLOAD_EXTENSIONS | frozenset(
    {
        ".shtml",
        ".shtm",
        ".xht",
        ".mht",
        ".mhtml",
        ".phtml",
        ".hta",
        ".htc",
        ".xsl",
        ".xslt",
        ".vml",
        ".wml",
        ".rdf",
        ".rss",
        ".atom",
        ".wasm",
    }
)
_HOMEOWNER_ALLOWED_ROLES: frozenset[str] = frozenset({"homeowner_photo", "homeowner_voice"})
_SNIFF_SCAN_BYTES = 64 * 1024

_HIGH_CONFIDENCE_POLYGLOT_RE = re.compile(
    rb"(?:<\s*(?:script|svg|html|iframe|object|embed)\b|<!doctype\s+(?:html|svg)\b)",
    re.IGNORECASE,
)
_LEADING_COMMENTS_RE = re.compile(rb"^(?:\s|<!--[\s\S]*?-->)+")
_EXTENDED_ACTIVE_WEB_PREFIXES: tuple[bytes, ...] = (
    b"<!doctype",
    b"<html",
    b"<script",
    b"<svg",
    b"<?xml",
    b"<iframe",
    b"<object",
    b"<embed",
    b"<body",
    b"<head",
    b"<style",
    b"<link",
    b"<meta",
    b"<form",
    b"<math",
    b"<title",
    b"<img",
    b"<a ",
    b"<frameset",
    b"<applet",
    b"<base",
    b"<template",
    b"<details",
)
_EXTENDED_ACTIVE_WEB_MARKERS_RE = re.compile(
    rb"(?:"
    rb"<\s*(?:script|svg|html|iframe|object|embed|style|link|meta|form|math|body|head|title|img|frameset|applet|base|template|details|marquee|noscript|video|audio|source)\b"
    rb"|<!doctype\s+(?:html|svg)\b"
    rb"|<\?xml(?:-stylesheet)?\b"
    rb"|<\s*[a-z][^>]{0,256}\bon[a-z]{2,20}\s*="
    rb"|javascript\s*:"
    rb"|vbscript\s*:"
    rb"|xmlns\s*=\s*['\"]http://www\.w3\.org/(?:2000/svg|1999/xhtml)['\"]"
    rb")",
    re.IGNORECASE,
)

_DEFAULT_UPLOAD_WINDOW_SECONDS = 60.0
_DEFAULT_UPLOAD_MAX_PER_WINDOW = 60
_DEFAULT_TRANSCRIBE_MAX_PER_WINDOW = 15
_DEFAULT_UPLOAD_CONCURRENCY = 4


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
        or data.startswith(b"\x1a\x45\xdf\xa3")
        or (len(data) >= 12 and data[4:8] == b"ftyp")
        or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0 and data[1] != 0xFF)
    )


def _decode_sniff_views(sample: bytes) -> list[bytes]:
    """Build byte views covering UTF-8/ASCII as well as UTF-16/UTF-32/NUL-padded smuggling."""
    views: list[bytes] = [sample]
    if sample.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        encoding = "utf-32-le" if sample.startswith(b"\xff\xfe") else "utf-32-be"
        try:
            views.append(sample[4:].decode(encoding, errors="ignore").encode("utf-8", errors="ignore"))
        except Exception:
            pass
    elif sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16-le" if sample.startswith(b"\xff\xfe") else "utf-16-be"
        try:
            views.append(sample[2:].decode(encoding, errors="ignore").encode("utf-8", errors="ignore"))
        except Exception:
            pass
    if b"\x00" in sample:
        views.append(sample.replace(b"\x00", b""))
    return views


def _has_active_web_payload(data: bytes) -> bool:
    """Sniff raw bytes for HTML/SVG/XML/JS active content (including UTF-16 & GIF polyglots)."""
    if not data:
        return False
    sample = data[:_SNIFF_SCAN_BYTES]
    if _has_known_binary_magic(sample):
        return bool(_HIGH_CONFIDENCE_POLYGLOT_RE.search(sample[:4096]))

    for view in _decode_sniff_views(sample):
        trimmed = view.lstrip(b"\xef\xbb\xbf \t\r\n")
        trimmed = _LEADING_COMMENTS_RE.sub(b"", trimmed)
        lowered = trimmed.lower()
        if any(lowered.startswith(prefix) for prefix in _EXTENDED_ACTIVE_WEB_PREFIXES):
            return True
        if _EXTENDED_ACTIVE_WEB_MARKERS_RE.search(trimmed):
            return True
    return False


def _validate_media_filename(original_filename: str | None) -> None:
    """Reject filenames with control characters, NUL smuggling, or active/scriptable extensions."""
    if not original_filename:
        return
    if (
        "\x00" in original_filename
        or "%00" in original_filename.lower()
        or "\r" in original_filename
        or "\n" in original_filename
    ):
        raise ValueError("Uploaded filename contains invalid control characters.")
    raw_name = Path(original_filename).name
    normalized_name = raw_name.strip().rstrip(". ")
    candidate_suffixes = {
        Path(raw_name).suffix.strip().rstrip(".").lower(),
        Path(normalized_name).suffix.strip().rstrip(".").lower(),
    }
    for suffix in candidate_suffixes:
        if suffix and suffix in _DISALLOWED_MEDIA_EXTENSIONS:
            raise ValueError(f"File extension '{suffix}' is not allowed for media uploads.")


def _safe_attachment_filename(original_filename: str | None, fallback_id: str) -> str:
    base = Path(original_filename or "").name.strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        return f"{fallback_id}.bin"
    cleaned = cleaned[:120]
    suffix = Path(cleaned.rstrip(".")).suffix.lower()
    if suffix in _DISALLOWED_MEDIA_EXTENSIONS:
        cleaned = f"{cleaned[:116]}.bin"
    return cleaned


def _resolve_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _resolve_upload_limits(
    request: Request, *, max_upload_bytes: int
) -> tuple[float, int, int, int]:
    """Resolve sliding-window upload limits from app.state overrides or environment."""
    window_seconds = float(
        getattr(
            request.app.state,
            "media_upload_window_seconds",
            os.getenv("RSC_MEDIA_UPLOAD_WINDOW_SECONDS", str(_DEFAULT_UPLOAD_WINDOW_SECONDS)),
        )
    )
    max_per_window = int(
        getattr(
            request.app.state,
            "media_upload_max_per_window",
            os.getenv("RSC_MEDIA_UPLOAD_MAX_PER_WINDOW", str(_DEFAULT_UPLOAD_MAX_PER_WINDOW)),
        )
    )
    max_transcribe_per_window = int(
        getattr(
            request.app.state,
            "media_transcribe_max_per_window",
            os.getenv(
                "RSC_MEDIA_TRANSCRIBE_MAX_PER_WINDOW", str(_DEFAULT_TRANSCRIBE_MAX_PER_WINDOW)
            ),
        )
    )
    default_byte_quota = max(max_upload_bytes * 5, 100 * 1024 * 1024)
    max_bytes_per_window = int(
        getattr(
            request.app.state,
            "media_upload_max_bytes_per_window",
            os.getenv("RSC_MEDIA_UPLOAD_MAX_BYTES_PER_WINDOW", str(default_byte_quota)),
        )
    )
    return window_seconds, max_per_window, max_transcribe_per_window, max_bytes_per_window


def _resolve_actor_rate_keys(request: Request, actor: ActorContext | None) -> list[str]:
    client_ip = _resolve_client_ip(request)
    keys = [f"ip:{client_ip}"]
    if actor is not None:
        if actor.is_backoffice and actor.user is not None:
            keys.append(f"user:{actor.user.user_id}")
        elif actor.homeowner is not None:
            keys.append(f"ho:{actor.homeowner.phone_number}")
    return keys


def _authorize_homeowner_scope(
    actor: ActorContext | None,
    container: AppContainer,
    *,
    audit_id: str | None,
    thread_id: str | None,
    require_binding: bool = False,
) -> tuple[str | None, str | None]:
    """Verify a homeowner actor owns the target audit/thread and return resolved (audit_id, thread_id)."""
    if actor is None or actor.is_backoffice:
        return audit_id, thread_id
    if thread_id:
        audit = container.store.get_installation_by_thread(thread_id)
        if audit is None:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
        assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
        if audit_id and audit_id != audit.audit_id:
            raise HTTPException(
                status_code=403, detail="audit_id does not match the specified thread_id."
            )
        return audit.audit_id, audit.thread_id
    if audit_id:
        audit = container.store.get_installation(audit_id)
        if audit is None:
            raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")
        assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
        return audit.audit_id, audit.thread_id
    if require_binding:
        raise HTTPException(
            status_code=403,
            detail="Access denied for media not linked to your thread or audit.",
        )
    return audit_id, thread_id


@router.post("/upload", response_model=MediaUploadResponse)
async def upload_media(
    request: Request,
    file: UploadFile = File(...),
    thread_id: str | None = Form(default=None),
    audit_id: str | None = Form(default=None),
    role: AttachmentRole | None = Form(default=None),
    uploaded_by: SenderRole = Form(default="homeowner"),
    transcribe: bool = Form(default=False),
    language: str | None = Form(default=None),
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> MediaUploadResponse:
    """Store an uploaded photo, voice memo, or file in local object storage and record metadata in SQLite."""
    if (
        actor is not None
        and not actor.is_backoffice
        and not thread_id
        and not audit_id
        and file.size == 0
    ):
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    resolved_audit_id, resolved_thread_id = _authorize_homeowner_scope(
        actor, container, audit_id=audit_id, thread_id=thread_id, require_binding=True
    )
    if actor is not None and not actor.is_backoffice:
        uploaded_by = "homeowner"
        if role is not None and role not in _HOMEOWNER_ALLOWED_ROLES:
            role = None

    window_seconds, max_per_window, max_transcribe_per_window, max_bytes_per_window = (
        _resolve_upload_limits(request, max_upload_bytes=container.settings.max_upload_bytes)
    )
    rate_keys = _resolve_actor_rate_keys(request, actor)
    for key in rate_keys:
        enforce_upload_rate_limit(
            request,
            actor_key=key,
            max_requests=max_per_window,
            window_seconds=window_seconds,
            bucket_attr="_media_upload_rate_buckets",
            label="media upload",
        )
        if transcribe:
            enforce_upload_rate_limit(
                request,
                actor_key=key,
                max_requests=max_transcribe_per_window,
                window_seconds=window_seconds,
                bucket_attr="_media_transcribe_rate_buckets",
                label="media transcription",
            )

    data = await read_upload_file_bounded(
        file,
        container.settings.max_upload_bytes,
        request=request,
        label="File",
    )
    for key in rate_keys:
        enforce_upload_byte_quota(
            request,
            actor_key=key,
            size_bytes=len(data),
            max_bytes_per_window=max_bytes_per_window,
            window_seconds=window_seconds,
            bucket_attr="_media_upload_byte_buckets",
            label="media upload",
        )

    try:
        _validate_media_filename(file.filename)
        if _has_active_web_payload(data):
            raise ValueError("Uploaded file appears to contain active HTML/SVG/XML/script content.")
        validated_mime = validate_upload_content(
            data,
            mime_type=file.content_type,
            original_filename=file.filename,
        )
    except ImageDecompressionBombError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc

    sem = get_upload_processing_semaphore(request, max_concurrent=_DEFAULT_UPLOAD_CONCURRENCY)
    async with sem:
        try:
            stored = await asyncio.to_thread(
                container.object_store.put_bytes,
                data,
                mime_type=validated_mime,
                original_filename=file.filename,
            )
        except ImageDecompressionBombError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc

    resolved_role = role
    if resolved_role is None:
        if stored.kind == "image" and uploaded_by == "homeowner":
            resolved_role = "homeowner_photo"
        elif stored.kind == "audio":
            resolved_role = "homeowner_voice" if uploaded_by == "homeowner" else "agent_voice"

    try:
        record = container.store.save_media_record(
            media_id=stored.media_id,
            installation_id=resolved_audit_id,
            thread_id=resolved_thread_id,
            uploaded_by=uploaded_by,
            kind=stored.kind,
            role=resolved_role,
            original_filename=stored.original_filename,
            mime_type=stored.mime_type,
            storage_key=stored.storage_key,
            thumbnail_key=stored.thumbnail_key,
            size_bytes=stored.size_bytes,
            width=stored.width,
            height=stored.height,
            duration_seconds=stored.duration_seconds,
            sha256=stored.sha256,
        )
    except Exception:
        container.object_store.delete(stored.storage_key)
        if stored.thumbnail_key:
            container.object_store.delete(stored.thumbnail_key)
        raise

    record_media_upload_metrics(
        kind=record.kind,
        size_bytes=record.size_bytes,
        audit_id=record.installation_id or "",
        uploaded_by=str(record.uploaded_by),
        role=str(record.role or ""),
    )
    if record.kind == "audio":
        container.voice_processor.register_audio_media(record, language=language)
        if transcribe:
            async with sem:
                await container.voice_processor.transcribe_media(
                    record.media_id,
                    audit_id=record.installation_id,
                    thread_id=record.thread_id,
                    language=language,
                )
            refreshed = container.store.get_media_record(record.media_id)
            if refreshed is not None:
                record = refreshed
    return record.to_upload_response()


def _read_head_bytes(path: Path, max_bytes: int = _SNIFF_SCAN_BYTES) -> bytes:
    with path.open("rb") as fh:
        return fh.read(max_bytes)


@router.get("/{media_id}")
def get_media(
    media_id: str,
    thumb: bool = Query(default=False),
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> FileResponse:
    """Stream raw bytes (or thumbnail if requested) for a stored media object."""
    record = container.store.get_media_record(media_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Media not found: {media_id}")
    _authorize_homeowner_scope(
        actor,
        container,
        audit_id=record.installation_id,
        thread_id=record.thread_id,
        require_binding=True,
    )

    if thumb and record.thumbnail_key and container.object_store.exists(record.thumbnail_key):
        try:
            path = container.object_store.resolve_path(record.thumbnail_key)
        except ValueError as exc:
            raise HTTPException(
                status_code=404, detail=f"Stored thumbnail invalid for media: {media_id}"
            ) from exc
        return FileResponse(
            path=path,
            media_type="image/jpeg",
            headers={
                **_MEDIA_SECURITY_HEADERS,
                "Cache-Control": "private, max-age=3600",
                "ETag": f'"{record.sha256}-thumb"',
            },
        )

    if not container.object_store.exists(record.storage_key):
        raise HTTPException(status_code=404, detail=f"Stored file missing for media: {media_id}")

    try:
        path = container.object_store.resolve_path(record.storage_key)
    except ValueError as exc:
        raise HTTPException(
            status_code=404, detail=f"Stored file invalid for media: {media_id}"
        ) from exc

    headers = {
        **_MEDIA_SECURITY_HEADERS,
        "Cache-Control": "private, max-age=3600",
        "ETag": f'"{record.sha256}"',
    }
    serve_inline = record.mime_type in SAFE_INLINE_MEDIA_MIMES
    if serve_inline:
        try:
            if _has_active_web_payload(_read_head_bytes(path)):
                serve_inline = False
        except OSError:
            serve_inline = False

    if serve_inline:
        served_mime = record.mime_type
    else:
        served_mime = "application/octet-stream"
        safe_name = _safe_attachment_filename(record.original_filename, record.media_id)
        headers["Content-Disposition"] = f'attachment; filename="{safe_name}"'

    return FileResponse(
        path=path,
        media_type=served_mime,
        headers=headers,
    )


@router.get("/{media_id}/thumbnail")
def get_media_thumbnail(
    media_id: str,
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> FileResponse:
    """Stream generated thumbnail (falling back to original file if no thumbnail exists)."""
    return get_media(media_id=media_id, thumb=True, actor=actor, container=container)
