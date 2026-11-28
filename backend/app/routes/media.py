"""Media upload and retrieval routes backed by local directory object storage."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app.deps import AppContainer, get_container
from app.models import AttachmentRole, MediaUploadResponse, SenderRole

router = APIRouter(prefix="/api/v1/media", tags=["media"])


@router.post("/upload", response_model=MediaUploadResponse)
async def upload_media(
    file: UploadFile = File(...),
    thread_id: str | None = Form(default=None),
    audit_id: str | None = Form(default=None),
    role: AttachmentRole | None = Form(default=None),
    uploaded_by: SenderRole = Form(default="homeowner"),
    transcribe: bool = Form(default=False),
    language: str | None = Form(default=None),
    container: AppContainer = Depends(get_container),
) -> MediaUploadResponse:
    """Store an uploaded photo, voice memo, or file in local object storage and record metadata in SQLite."""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(data) > container.settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds maximum size of {container.settings.max_upload_bytes} bytes.",
        )

    stored = container.object_store.put_bytes(
        data,
        mime_type=file.content_type,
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
    container: AppContainer = Depends(get_container),
) -> FileResponse:
    """Stream raw bytes (or thumbnail if requested) for a stored media object."""
    record = container.store.get_media_record(media_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Media not found: {media_id}")

    if thumb and record.thumbnail_key and container.object_store.exists(record.thumbnail_key):
        path = container.object_store.resolve_path(record.thumbnail_key)
        return FileResponse(
            path=path,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=3600", "ETag": f'"{record.sha256}-thumb"'},
        )

    if not container.object_store.exists(record.storage_key):
        raise HTTPException(status_code=404, detail=f"Stored file missing for media: {media_id}")

    path = container.object_store.resolve_path(record.storage_key)
    return FileResponse(
        path=path,
        media_type=record.mime_type,
        headers={"Cache-Control": "public, max-age=3600", "ETag": f'"{record.sha256}"'},
    )


@router.get("/{media_id}/thumbnail")
def get_media_thumbnail(
    media_id: str,
    container: AppContainer = Depends(get_container),
) -> FileResponse:
    """Stream generated thumbnail (falling back to original file if no thumbnail exists)."""
    return get_media(media_id=media_id, thumb=True, container=container)
