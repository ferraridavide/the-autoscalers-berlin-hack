"""Media upload and retrieval routes backed by local directory object storage."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app.deps import (
    ActorContext,
    AppContainer,
    assert_actor_can_access_installation,
    get_container,
    require_backoffice_or_homeowner,
)
from app.models import AttachmentRole, MediaUploadResponse, SenderRole
from app.routes.upload_limits import read_upload_file_bounded
from app.store.object_store import (
    SAFE_DOCUMENT_MIMES,
    SAFE_INLINE_MEDIA_MIMES,
    validate_upload_content,
)
from app.telemetry import record_media_upload_metrics

router = APIRouter(prefix="/api/v1/media", tags=["media"])

_MEDIA_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_attachment_filename(original_filename: str | None, fallback_id: str) -> str:
    base = Path(original_filename or "").name.strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned[:120] if cleaned else f"{fallback_id}.bin"


def _authorize_homeowner_scope(
    actor: ActorContext | None,
    container: AppContainer,
    *,
    audit_id: str | None,
    thread_id: str | None,
    require_binding: bool = False,
) -> None:
    """Verify a homeowner actor owns the target audit/thread (backoffice/no-auth passes)."""
    if actor is None or actor.is_backoffice:
        return
    if thread_id:
        audit = container.store.get_installation_by_thread(thread_id)
        if audit is None:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
        assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
        if audit_id and audit_id != audit.audit_id:
            raise HTTPException(
                status_code=403, detail="audit_id does not match the specified thread_id."
            )
        return
    if audit_id:
        audit = container.store.get_installation(audit_id)
        if audit is None:
            raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")
        assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
        return
    if require_binding:
        raise HTTPException(
            status_code=403,
            detail="Access denied for media not linked to your thread.",
        )


@router.post("/upload", response_model=MediaUploadResponse)
async def upload_media(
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
    _authorize_homeowner_scope(
        actor, container, audit_id=audit_id, thread_id=thread_id, require_binding=False
    )
    if actor is not None and not actor.is_backoffice:
        uploaded_by = "homeowner"

    data = await read_upload_file_bounded(
        file,
        container.settings.max_upload_bytes,
        label="File",
    )
    try:
        validated_mime = validate_upload_content(
            data,
            mime_type=file.content_type,
            original_filename=file.filename,
        )
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc

    stored = await asyncio.to_thread(
        container.object_store.put_bytes,
        data,
        mime_type=validated_mime,
        original_filename=file.filename,
    )
    resolved_role = role
    if resolved_role is None:
        if stored.kind == "image" and uploaded_by == "homeowner":
            resolved_role = "homeowner_photo"
        elif stored.kind == "audio":
            resolved_role = "homeowner_voice" if uploaded_by == "homeowner" else "agent_voice"

    record = container.store.save_media_record(
        media_id=stored.media_id,
        installation_id=audit_id,
        thread_id=thread_id,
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
    record_media_upload_metrics(
        kind=record.kind,
        size_bytes=record.size_bytes,
        audit_id=record.installation_id or "",
        uploaded_by=str(record.uploaded_by),
        role=str(record.role or ""),
    )
    record_media_upload_metrics(
        kind=record.kind,
        size_bytes=record.size_bytes,
        audit_id=audit_id or "",
        uploaded_by=uploaded_by,
        role=resolved_role or "",
    )
    if record.kind == "audio":
        container.voice_processor.register_audio_media(record, language=language)
        if transcribe:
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
        path = container.object_store.resolve_path(record.thumbnail_key)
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

    path = container.object_store.resolve_path(record.storage_key)
    headers = {
        **_MEDIA_SECURITY_HEADERS,
        "Cache-Control": "private, max-age=3600",
        "ETag": f'"{record.sha256}"',
    }
    if record.mime_type in SAFE_INLINE_MEDIA_MIMES:
        served_mime = record.mime_type
    else:
        served_mime = (
            record.mime_type
            if record.mime_type in SAFE_DOCUMENT_MIMES
            else "application/octet-stream"
        )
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
