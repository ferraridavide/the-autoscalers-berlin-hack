"""Voice memo upload, Gradium STT transcription, and SQLite transcription query routes."""

from __future__ import annotations

import asyncio
import os
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile

from app.deps import (
    ActorContext,
    AppContainer,
    assert_actor_can_access_installation,
    get_container,
    require_backoffice_or_homeowner,
    require_backoffice_user,
)
from app.routes.upload_limits import (
    enforce_upload_byte_quota,
    enforce_upload_rate_limit,
    get_upload_processing_semaphore,
    read_upload_file_bounded,
)
from app.models import (
    AttachmentRef,
    AuditDetail,
    ChatMessage,
    SenderRole,
    TranscribeVoiceMemoRequest,
    TranscriptionStatus,
    VoiceMemoUploadResponse,
    VoiceTranscription,
    VoiceTranscriptionListResponse,
    WsSendMessagePayload,
    normalize_phone_number,
)
from app.store import UserRecord
from app.store.object_store import SAFE_INLINE_AUDIO_MIMES, validate_upload_content
from app.telemetry import record_media_upload_metrics

router = APIRouter(tags=["voice"])

_DEFAULT_UPLOAD_WINDOW_SECONDS = 60.0
_DEFAULT_UPLOAD_MAX_PER_WINDOW = 60
_DEFAULT_TRANSCRIBE_MAX_PER_WINDOW = 15
_DEFAULT_UPLOAD_CONCURRENCY = 4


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


def _resolve_upload_concurrency(request: Request) -> int:
    return int(
        getattr(
            request.app.state,
            "media_upload_max_concurrent",
            os.getenv("RSC_MEDIA_UPLOAD_MAX_CONCURRENT", str(_DEFAULT_UPLOAD_CONCURRENCY)),
        )
    )


def _resolve_actor_rate_keys(request: Request, actor: ActorContext | None) -> list[str]:
    client_ip = _resolve_client_ip(request)
    keys = [f"ip:{client_ip}"]
    if actor is not None:
        if actor.is_backoffice and actor.user is not None:
            keys.append(f"user:{actor.user.user_id}")
        elif actor.homeowner is not None:
            keys.append(f"ho:{actor.homeowner.phone_number}")
    return keys


def _clean_optional_str(value: str | None) -> str | None:
    cleaned = (value or "").strip()
    return cleaned or None


def _authorize_homeowner_voice_scope(
    actor: ActorContext | None,
    container: AppContainer,
    *,
    audit_id: str | None,
    thread_id: str | None,
    require_binding: bool = False,
) -> None:
    if actor is None or actor.is_backoffice:
        return
    if actor.homeowner is None:
        raise HTTPException(status_code=403, detail="Homeowner authentication context is missing.")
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
            detail="Access denied for voice resource not linked to your thread.",
        )


def _resolve_and_authorize_upload_target(
    actor: ActorContext | None,
    container: AppContainer,
    *,
    audit_id: str | None,
    thread_id: str | None,
    uploaded_by: SenderRole,
    send_message: bool,
    phone_number: str | None,
) -> tuple[str | None, str | None, AuditDetail | None, SenderRole]:
    """Validate actor permissions, sender identity, and audit/thread binding before storing audio."""
    is_homeowner = actor is not None and not actor.is_backoffice
    if is_homeowner:
        assert actor is not None
        if actor.homeowner is None:
            raise HTTPException(
                status_code=403, detail="Homeowner authentication context is missing."
            )
        if uploaded_by != "homeowner":
            raise HTTPException(
                status_code=403,
                detail="Homeowners cannot spoof uploaded_by role.",
            )
        if phone_number:
            if normalize_phone_number(phone_number) != actor.homeowner.phone_number:
                raise HTTPException(
                    status_code=403,
                    detail="phone_number does not match the authenticated homeowner.",
                )

    if send_message and not thread_id:
        raise HTTPException(
            status_code=422,
            detail="thread_id is required when send_message=true.",
        )

    audit: AuditDetail | None = None
    if thread_id:
        audit = container.store.get_installation_by_thread(thread_id)
        if audit is None:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
        assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
        if audit_id and audit_id != audit.audit_id:
            raise HTTPException(
                status_code=403 if is_homeowner else 422,
                detail="audit_id does not match the specified thread_id.",
            )
    elif audit_id:
        audit = container.store.get_installation(audit_id)
        if audit is None:
            raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")
        assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
    elif is_homeowner:
        raise HTTPException(
            status_code=403,
            detail="Homeowner voice uploads must specify an owned thread_id or audit_id.",
        )

    if send_message and audit is not None and phone_number:
        if normalize_phone_number(phone_number) != audit.homeowner_phone:
            raise HTTPException(
                status_code=403,
                detail="phone_number does not match the thread homeowner.",
            )

    resolved_audit_id = audit.audit_id if audit is not None else None
    resolved_thread_id = audit.thread_id if audit is not None else None
    resolved_uploaded_by: SenderRole = "homeowner" if is_homeowner else uploaded_by
    return resolved_audit_id, resolved_thread_id, audit, resolved_uploaded_by


@router.post("/api/v1/voice/memos", response_model=VoiceMemoUploadResponse)
async def upload_voice_memo(
    request: Request,
    file: UploadFile = File(...),
    thread_id: str | None = Form(default=None),
    audit_id: str | None = Form(default=None),
    uploaded_by: SenderRole = Form(default="homeowner"),
    language: str | None = Form(default=None),
    auto_transcribe: bool = Form(default=True),
    send_message: bool = Form(default=False),
    phone_number: str | None = Form(default=None),
    client_msg_id: str | None = Form(default=None),
    caption: str | None = Form(default=None),
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> VoiceMemoUploadResponse:
    """Upload a voice memo to file storage, transcribe with Gradium, and store transcription in SQLite.

    When `send_message=true` and `thread_id` is provided, the voice memo is also dispatched
    through the homeowner chat orchestrator (mirroring the WhatsApp WebSocket flow over REST).
    """
    clean_thread_id = _clean_optional_str(thread_id)
    clean_audit_id = _clean_optional_str(audit_id)
    clean_phone = _clean_optional_str(phone_number)

    resolved_audit_id, resolved_thread_id, target_audit, resolved_uploaded_by = (
        _resolve_and_authorize_upload_target(
            actor,
            container,
            audit_id=clean_audit_id,
            thread_id=clean_thread_id,
            uploaded_by=uploaded_by,
            send_message=send_message,
            phone_number=clean_phone,
        )
    )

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
            label="voice memo upload",
        )
        if auto_transcribe:
            enforce_upload_rate_limit(
                request,
                actor_key=key,
                max_requests=max_transcribe_per_window,
                window_seconds=window_seconds,
                bucket_attr="_media_transcribe_rate_buckets",
                label="voice transcription",
            )

    data = await read_upload_file_bounded(
        file,
        container.settings.max_upload_bytes,
        request=request,
        label="Voice memo",
    )
    for key in rate_keys:
        enforce_upload_byte_quota(
            request,
            actor_key=key,
            size_bytes=len(data),
            max_bytes_per_window=max_bytes_per_window,
            window_seconds=window_seconds,
            bucket_attr="_media_upload_byte_buckets",
            label="voice memo upload",
        )

    try:
        validated_mime = validate_upload_content(
            data,
            mime_type=file.content_type,
            original_filename=file.filename,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if validated_mime not in SAFE_INLINE_AUDIO_MIMES:
        raise HTTPException(
            status_code=422,
            detail=f"Expected an audio file for voice memo upload, got '{validated_mime}'.",
        )

    sem = get_upload_processing_semaphore(
        request,
        max_concurrent=_resolve_upload_concurrency(request),
    )
    async with sem:
        try:
            record, transcription = await asyncio.to_thread(
                container.voice_processor.store_voice_memo,
                data,
                mime_type=validated_mime,
                original_filename=file.filename,
                thread_id=resolved_thread_id,
                audit_id=resolved_audit_id,
                uploaded_by=resolved_uploaded_by,
                language=language,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    record_media_upload_metrics(
        kind=record.kind,
        size_bytes=record.size_bytes,
        audit_id=record.installation_id or "",
        uploaded_by=str(record.uploaded_by),
        role=str(record.role or "homeowner_voice"),
    )

    if auto_transcribe:
        async with sem:
            transcription = await container.voice_processor.transcribe_media(
                record.media_id,
                audit_id=record.installation_id,
                thread_id=record.thread_id,
                language=language,
            )
        refreshed = container.store.get_media_record(record.media_id)
        if refreshed is not None:
            record = refreshed

    sent_message: ChatMessage | None = None
    if send_message:
        assert clean_thread_id is not None and target_audit is not None
        if actor is not None and not actor.is_backoffice and actor.homeowner is not None:
            resolved_phone = actor.homeowner.phone_number
        else:
            resolved_phone = clean_phone or target_audit.homeowner_phone
        try:
            sent_message = await container.orchestrator.handle_homeowner_message(
                phone_number=resolved_phone,
                payload=WsSendMessagePayload(
                    client_msg_id=client_msg_id or f"voice_{uuid4().hex[:10]}",
                    thread_id=clean_thread_id,
                    attachments=[AttachmentRef(media_id=record.media_id, caption=caption)],
                ),
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        latest_trn = container.store.get_voice_transcription_by_media(record.media_id)
        if latest_trn is not None:
            transcription = latest_trn

    return VoiceMemoUploadResponse(
        media=record.to_upload_response(),
        transcription=transcription,
        message=sent_message,
    )


@router.get("/api/v1/voice/transcriptions", response_model=VoiceTranscriptionListResponse)
def list_voice_transcriptions(
    audit_id: str | None = Query(default=None),
    thread_id: str | None = Query(default=None),
    status: TranscriptionStatus | None = Query(default=None),
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> VoiceTranscriptionListResponse:
    """List voice memo transcriptions persisted in SQLite."""
    items = container.store.list_voice_transcriptions(
        installation_id=audit_id,
        thread_id=thread_id,
        status=status,
    )
    return VoiceTranscriptionListResponse(items=items, total=len(items))


@router.get(
    "/api/v1/voice/transcriptions/{transcription_id}",
    response_model=VoiceTranscription,
)
def get_voice_transcription(
    transcription_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> VoiceTranscription:
    """Retrieve a single SQLite voice memo transcription by transcription_id."""
    trn = container.store.get_voice_transcription(transcription_id)
    if trn is None:
        raise HTTPException(
            status_code=404, detail=f"Voice transcription not found: {transcription_id}"
        )
    return trn


@router.get(
    "/api/v1/voice/memos/{media_id}/transcription",
    response_model=VoiceTranscription,
)
def get_media_transcription(
    media_id: str,
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> VoiceTranscription:
    """Retrieve the SQLite transcription associated with an uploaded audio media_id."""
    trn = container.store.get_voice_transcription_by_media(media_id)
    if trn is None:
        raise HTTPException(
            status_code=404, detail=f"No voice transcription found for media: {media_id}"
        )
    _authorize_homeowner_voice_scope(
        actor,
        container,
        audit_id=trn.audit_id,
        thread_id=trn.thread_id,
        require_binding=True,
    )
    record = container.store.get_media_record(media_id)
    if record is not None:
        _authorize_homeowner_voice_scope(
            actor,
            container,
            audit_id=record.installation_id,
            thread_id=record.thread_id,
            require_binding=True,
        )
    return trn


@router.post(
    "/api/v1/voice/memos/{media_id}/transcribe",
    response_model=VoiceTranscription,
)
async def transcribe_voice_memo(
    media_id: str,
    request: Request,
    req: TranscribeVoiceMemoRequest | None = Body(default=None),
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> VoiceTranscription:
    """Trigger (or retry with force=true) Gradium STT transcription for a stored voice memo."""
    record = container.store.get_media_record(media_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Media not found: {media_id}")
    _authorize_homeowner_voice_scope(
        actor,
        container,
        audit_id=record.installation_id,
        thread_id=record.thread_id,
        require_binding=True,
    )
    existing_trn = container.store.get_voice_transcription_by_media(media_id)
    if existing_trn is not None:
        _authorize_homeowner_voice_scope(
            actor,
            container,
            audit_id=existing_trn.audit_id,
            thread_id=existing_trn.thread_id,
            require_binding=True,
        )
    window_seconds, _max_per_window, max_transcribe_per_window, _max_bytes_per_window = (
        _resolve_upload_limits(request, max_upload_bytes=container.settings.max_upload_bytes)
    )
    for key in _resolve_actor_rate_keys(request, actor):
        enforce_upload_rate_limit(
            request,
            actor_key=key,
            max_requests=max_transcribe_per_window,
            window_seconds=window_seconds,
            bucket_attr="_media_transcribe_rate_buckets",
            label="voice transcription",
        )
    opts = req or TranscribeVoiceMemoRequest()
    sem = get_upload_processing_semaphore(
        request,
        max_concurrent=_resolve_upload_concurrency(request),
    )
    try:
        async with sem:
            return await container.voice_processor.transcribe_media(
                media_id,
                language=opts.language,
                force=opts.force,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/api/v1/audits/{audit_id}/transcriptions",
    response_model=VoiceTranscriptionListResponse,
)
def list_audit_transcriptions(
    audit_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> VoiceTranscriptionListResponse:
    """List all voice memo transcriptions linked to an audit/installation."""
    audit = container.store.get_installation(audit_id)
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")
    items = container.store.list_voice_transcriptions(installation_id=audit_id)
    return VoiceTranscriptionListResponse(items=items, total=len(items))


@router.get(
    "/api/v1/messaging/threads/{thread_id}/transcriptions",
    response_model=VoiceTranscriptionListResponse,
)
def list_thread_transcriptions(
    thread_id: str,
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> VoiceTranscriptionListResponse:
    """List all voice memo transcriptions in a homeowner WhatsApp thread."""
    audit = container.store.get_installation_by_thread(thread_id)
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
    assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
    items = container.store.list_voice_transcriptions(
        installation_id=audit.audit_id, thread_id=thread_id
    )
    return VoiceTranscriptionListResponse(items=items, total=len(items))
