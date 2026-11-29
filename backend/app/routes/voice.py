"""Voice memo upload, Gradium STT transcription, and SQLite transcription query routes."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, UploadFile

from app.deps import (
    ActorContext,
    AppContainer,
    assert_actor_can_access_installation,
    get_container,
    require_backoffice_or_homeowner,
    require_backoffice_user,
)
from app.routes.upload_limits import read_upload_file_bounded
from app.models import (
    AttachmentRef,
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
from app.telemetry import record_media_upload_metrics

router = APIRouter(tags=["voice"])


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


@router.post("/api/v1/voice/memos", response_model=VoiceMemoUploadResponse)
async def upload_voice_memo(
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
    _authorize_homeowner_voice_scope(
        actor, container, audit_id=audit_id, thread_id=thread_id, require_binding=False
    )
    if actor is not None and not actor.is_backoffice:
        uploaded_by = "homeowner"
        if phone_number and actor.homeowner is not None:
            if normalize_phone_number(phone_number) != actor.homeowner.phone_number:
                raise HTTPException(
                    status_code=403,
                    detail="phone_number does not match the authenticated homeowner.",
                )

    data = await read_upload_file_bounded(
        file,
        container.settings.max_upload_bytes,
        label="Voice memo",
    )

    try:
        record, transcription = await asyncio.to_thread(
            container.voice_processor.store_voice_memo,
            data,
            mime_type=file.content_type,
            original_filename=file.filename,
            thread_id=thread_id,
            audit_id=audit_id,
            uploaded_by=uploaded_by,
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
        if not thread_id:
            raise HTTPException(
                status_code=422,
                detail="thread_id is required when send_message=true.",
            )
        audit = container.store.get_installation_by_thread(thread_id)
        if audit is None:
            raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
        assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
        if actor is not None and not actor.is_backoffice and actor.homeowner is not None:
            resolved_phone = actor.homeowner.phone_number
        else:
            resolved_phone = phone_number or audit.homeowner_phone
        try:
            sent_message = await container.orchestrator.handle_homeowner_message(
                phone_number=resolved_phone,
                payload=WsSendMessagePayload(
                    client_msg_id=client_msg_id or f"voice_{uuid4().hex[:10]}",
                    thread_id=thread_id,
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
    return trn


@router.post(
    "/api/v1/voice/memos/{media_id}/transcribe",
    response_model=VoiceTranscription,
)
async def transcribe_voice_memo(
    media_id: str,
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
    opts = req or TranscribeVoiceMemoRequest()
    try:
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
    items = container.store.list_voice_transcriptions(thread_id=thread_id)
    return VoiceTranscriptionListResponse(items=items, total=len(items))
