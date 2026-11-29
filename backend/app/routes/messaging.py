"""Interface 1 routes: Homeowner Messaging App REST & WebSocket."""

from __future__ import annotations

import asyncio
import hmac
import threading
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from pydantic import ValidationError

from app.config import DEMO_HOMEOWNER_PHONES, DEMO_HOMEOWNER_TEST_CASES
from app.deps import (
    HOMEOWNER_COOKIE_NAME,
    ActorContext,
    AppContainer,
    assert_actor_can_access_installation,
    extract_bearer_token,
    extract_homeowner_token,
    get_container,
    get_ws_container,
    require_backoffice_or_homeowner,
    require_backoffice_user,
    validate_backoffice_session,
)
from app.routes.scenes3d import get_scene3d_service
from app.routes.upload_limits import (
    enforce_upload_rate_limit,
    stream_upload_file_to_tempfile,
)
from app.services.home_tour import (
    HOME_TOUR_POINT_ID,
    HOME_TOUR_UPLOAD_MARKER,
    is_questionnaire_completed,
)
from app.services.scene3d import (
    MAX_VIDEO_UPLOAD_BYTES,
    Scene3DConflictError,
    Scene3DNotFoundError,
    Scene3DUnavailableError,
    Scene3DValidationError,
)
from app.store import UserRecord, to_thread_summary
from app.store.object_store import DISALLOWED_UPLOAD_EXTENSIONS
from app.telemetry import emit_security_event
from app.models import (
    ChatMessage,
    DemoHomeownerCase,
    DemoHomeownerCasesResponse,
    DemoHomeownerLoginRequest,
    HomeTourVideoUploadResponse,
    MessageListResponse,
    MessageSender,
    OnlinePhonesResponse,
    RegisterMessagingRequest,
    RegisterMessagingResponse,
    WsErrorPayload,
    WsFrame,
    WsMarkReadPayload,
    WsMessageReceivedPayload,
    WsSendMessagePayload,
    WsSessionConnectedPayload,
    WsThreadUpdatedPayload,
    WsTypingUpdatePayload,
    normalize_phone_number,
    utc_now,
)

router = APIRouter(tags=["messaging"])

_ALLOWED_HOME_TOUR_VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mov", ".webm", ".m4v", ".mkv", ".avi", ".3gp", ".mpeg", ".mpg", ".ogv"}
)
_VIDEO_EXT_TO_MIME: dict[str, str] = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".3gp": "video/3gpp",
    ".mpeg": "video/mpeg",
    ".mpg": "video/mpeg",
    ".ogv": "video/ogg",
}

# Serializes check-and-register in register_messaging to prevent concurrent TOCTOU races
# where two unauthenticated callers register the same brand-new phone simultaneously.
_REGISTER_LOCK = threading.Lock()


@router.post("/api/v1/messaging/register", response_model=RegisterMessagingResponse)
def register_messaging(
    req: RegisterMessagingRequest,
    request: Request,
    response: Response,
    container: AppContainer = Depends(get_container),
) -> RegisterMessagingResponse:
    """Register a new homeowner phone or resume an authenticated homeowner session."""
    normalized = normalize_phone_number(req.phone_number)
    digit_count = sum(ch.isdigit() for ch in normalized)
    if not normalized or len(normalized) < 4 or digit_count < 4:
        raise HTTPException(
            status_code=422, detail="Phone number must contain at least 4 digits."
        )

    with _REGISTER_LOCK:
        existing_homeowner = container.store.get_homeowner_by_phone(normalized)
        existing_threads = container.store.list_threads_for_phone(
            normalized, online_phones=container.hub.online_phones()
        )

        if existing_homeowner is not None:
            # Existing homeowner: NEVER return/disclose the existing session_token, cookie, or
            # threads (and never mutate display_name) unless the caller already holds this
            # homeowner's valid session token via X-Homeowner-Token or rsc_homeowner_session cookie.
            provided_token = extract_homeowner_token(request)
            if not provided_token:
                emit_security_event(
                    "messaging.register_existing_denied",
                    outcome="denied",
                    actor="anonymous",
                    detail="Unauthenticated attempt to register/claim an existing homeowner phone",
                    metadata={"target_phone": normalized},
                )
                raise HTTPException(
                    status_code=401,
                    detail="Phone number is already registered. Provide a valid homeowner session token to resume.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            if not hmac.compare_digest(existing_homeowner.session_token, provided_token):
                caller_homeowner = container.store.get_homeowner_by_token(provided_token)
                emit_security_event(
                    "messaging.register_existing_denied",
                    outcome="denied",
                    actor=caller_homeowner.phone_number if caller_homeowner else "invalid_token",
                    detail="Mismatched homeowner token attempted to claim an existing phone",
                    metadata={"target_phone": normalized},
                )
                if caller_homeowner is not None:
                    raise HTTPException(
                        status_code=403,
                        detail="Access denied for this phone number.",
                    )
                raise HTTPException(
                    status_code=401,
                    detail="Invalid homeowner session token.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            homeowner = container.store.upsert_homeowner(normalized, req.display_name)
        elif existing_threads:
            # Installations/threads already exist for this phone before any homeowner registered.
            # Block unauthenticated and cross-homeowner callers from claiming pre-existing threads;
            # only an authorized backoffice user may provision the homeowner session for it.
            backoffice_session = validate_backoffice_session(
                request, container, allow_query=False
            )
            if backoffice_session is None:
                provided_token = extract_homeowner_token(request)
                caller_homeowner = (
                    container.store.get_homeowner_by_token(provided_token)
                    if provided_token
                    else None
                )
                raw_bearer = extract_bearer_token(request, allow_query=False)
                non_backoffice_user = (
                    container.store.validate_user_session(raw_bearer)
                    if raw_bearer
                    else None
                )
                emit_security_event(
                    "messaging.register_preexisting_threads_denied",
                    outcome="denied",
                    actor=(
                        caller_homeowner.phone_number
                        if caller_homeowner
                        else (non_backoffice_user[0].phone_number if non_backoffice_user else "anonymous")
                    ),
                    detail="Unauthorized attempt to claim a phone number with existing threads",
                    metadata={"target_phone": normalized, "thread_count": len(existing_threads)},
                )
                if caller_homeowner is not None or non_backoffice_user is not None:
                    raise HTTPException(
                        status_code=403,
                        detail="Access denied for this phone number.",
                    )
                raise HTTPException(
                    status_code=401,
                    detail="This phone number already has active installations. Authentication required.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            homeowner = container.store.upsert_homeowner(normalized, req.display_name)
        else:
            # Brand-new phone number with no existing homeowner and no pre-existing threads.
            homeowner = container.store.upsert_homeowner(normalized, req.display_name)

        threads = container.store.list_threads_for_phone(
            homeowner.phone_number, online_phones=container.hub.online_phones()
        )

    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
    )
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        key=HOMEOWNER_COOKIE_NAME,
        value=homeowner.session_token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    ws_url = (
        f"/ws/messaging?phone={quote(homeowner.phone_number, safe='')}"
        f"&token={quote(homeowner.session_token, safe='')}"
    )
    return RegisterMessagingResponse(
        homeowner_id=homeowner.homeowner_id,
        phone_number=homeowner.phone_number,
        display_name=homeowner.display_name,
        session_token=homeowner.session_token,
        ws_url=ws_url,
        threads=threads,
    )


def _format_demo_case_tag(mode: str, status: str | None, fallback: str) -> str:
    mode_label = "Bulk upload" if mode == "bulk_upload" else "Self-audit"
    if not status:
        return fallback
    status_labels = {
        "pending_contact": "Pending",
        "in_progress": "In progress",
        "submitted": "Submitted",
        "more_requested": "Follow-up",
        "approved": "Approved",
        "call": "Call scheduled",
        "call_confirmed": "Call confirmed",
        "call_rejected": "Call declined",
        "visit": "Site visit",
    }
    return f"{mode_label} · {status_labels.get(status, status)}"


@router.get("/api/v1/messaging/demo-cases", response_model=DemoHomeownerCasesResponse)
def list_demo_homeowner_cases(
    response: Response,
    container: AppContainer = Depends(get_container),
) -> DemoHomeownerCasesResponse:
    """List allowlisted seeded test-case accounts for 1-click demo login in client chat."""
    response.headers["Cache-Control"] = "no-store"
    if not container.settings.demo_auth_skip_enabled:
        return DemoHomeownerCasesResponse(enabled=False, cases=[])

    online = container.hub.online_phones()
    cases: list[DemoHomeownerCase] = []
    for preset in DEMO_HOMEOWNER_TEST_CASES:
        phone = preset["phone_number"]
        threads = container.store.list_threads_for_phone(phone, online_phones=online)
        latest_audit = (
            container.store.get_installation(threads[0].audit_id, online_phones=online)
            if threads
            else None
        )
        mode = latest_audit.mode if latest_audit is not None else preset["mode"]
        status = latest_audit.status if latest_audit is not None else None
        cases.append(
            DemoHomeownerCase(
                phone_number=phone,
                display_name=(
                    (latest_audit.homeowner_name if latest_audit else None)
                    or preset["display_name"]
                ),
                address=(
                    (latest_audit.address if latest_audit else None)
                    or preset["address"]
                ),
                mode=mode,  # type: ignore[arg-type]
                tag=_format_demo_case_tag(mode, status, preset["tag"]),
                status=status,
                home_tour_status=threads[0].home_tour_status if threads else "locked",
                thread_count=len(threads),
            )
        )
    return DemoHomeownerCasesResponse(enabled=True, cases=cases)


@router.post("/api/v1/messaging/demo-login", response_model=RegisterMessagingResponse)
def demo_homeowner_login(
    req: DemoHomeownerLoginRequest,
    request: Request,
    response: Response,
    container: AppContainer = Depends(get_container),
) -> RegisterMessagingResponse:
    """Sign directly into an allowlisted seeded test-case homeowner inbox when demo mode is enabled."""
    normalized = normalize_phone_number(req.phone_number)
    if not container.settings.demo_auth_skip_enabled:
        emit_security_event(
            "messaging.demo_login_disabled",
            outcome="denied",
            actor=normalized or "anonymous",
            detail="Homeowner demo login attempted while RSC_DEMO_AUTH_SKIP is disabled",
        )
        raise HTTPException(
            status_code=403,
            detail="Demo login is disabled.",
        )

    preset = next(
        (tc for tc in DEMO_HOMEOWNER_TEST_CASES if tc["phone_number"] == normalized),
        None,
    )
    if preset is None or normalized not in DEMO_HOMEOWNER_PHONES:
        emit_security_event(
            "messaging.demo_login_denied",
            outcome="denied",
            actor=normalized or "anonymous",
            detail="Homeowner demo login attempted for non-allowlisted phone number",
            metadata={"target_phone": normalized},
        )
        raise HTTPException(
            status_code=403,
            detail="Phone number is not an enabled demo test case.",
        )

    with _REGISTER_LOCK:
        existing = container.store.get_homeowner_by_phone(normalized)
        resolved_name = (
            existing.display_name
            if existing is not None and existing.display_name
            else preset["display_name"]
        )
        homeowner = container.store.upsert_homeowner(normalized, resolved_name)
        threads = container.store.list_threads_for_phone(
            homeowner.phone_number, online_phones=container.hub.online_phones()
        )

    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
    )
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        key=HOMEOWNER_COOKIE_NAME,
        value=homeowner.session_token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    emit_security_event(
        "messaging.demo_login_success",
        outcome="ok",
        actor=homeowner.phone_number,
        metadata={"homeowner_id": homeowner.homeowner_id, "thread_count": len(threads)},
    )
    ws_url = (
        f"/ws/messaging?phone={quote(homeowner.phone_number, safe='')}"
        f"&token={quote(homeowner.session_token, safe='')}"
    )
    return RegisterMessagingResponse(
        homeowner_id=homeowner.homeowner_id,
        phone_number=homeowner.phone_number,
        display_name=homeowner.display_name,
        session_token=homeowner.session_token,
        ws_url=ws_url,
        threads=threads,
    )


@router.get("/api/v1/messaging/online-phones", response_model=OnlinePhonesResponse)
def list_online_phones(
    response: Response,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> OnlinePhonesResponse:
    """List currently connected homeowner phone numbers for 1-click installer demo selection."""
    response.headers["Cache-Control"] = "private, no-store"
    return OnlinePhonesResponse(phones=container.hub.list_online_phones())


@router.get(
    "/api/v1/messaging/threads/{thread_id}/messages",
    response_model=MessageListResponse,
)
def get_thread_messages(
    thread_id: str,
    response: Response,
    before: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> MessageListResponse:
    """Return paginated messages for a homeowner thread in chronological order."""
    audit = container.store.get_installation_by_thread(thread_id)
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
    assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
    response.headers["Cache-Control"] = "private, no-store"
    return container.store.get_thread_messages(thread_id, before=before, limit=limit)


def _format_video_size(size_bytes: int) -> str:
    if size_bytes < 1024 * 1024:
        return f"{max(1, round(size_bytes / 1024))} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


@router.post(
    "/api/v1/messaging/threads/{thread_id}/home-tour-video",
    response_model=HomeTourVideoUploadResponse,
)
async def upload_home_tour_video(
    thread_id: str,
    request: Request,
    file: UploadFile = File(...),
    zone_name: str = Form(default="Solar Installation Room"),
    note: str | None = Form(default=None),
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> HomeTourVideoUploadResponse:
    """Upload a homeowner POV home tour video once all questionnaires are completed.

    Streams the video safely to disk (up to 500 MiB), starts 3D room reconstruction
    for the installer backoffice (`Scene3DService`), and records chat confirmations.
    """
    audit = container.store.get_installation_by_thread(
        thread_id, online_phones=container.hub.online_phones()
    )
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
    assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)

    if not is_questionnaire_completed(audit):
        raise HTTPException(
            status_code=409,
            detail="Please complete all questionnaire steps before uploading a home tour video.",
        )

    client_ip = request.client.host if request.client and request.client.host else "unknown"
    rate_keys = [f"ip:{client_ip}"]
    if actor is not None:
        if actor.is_backoffice and actor.user is not None:
            rate_keys.append(f"user:{actor.user.user_id}")
        elif actor.homeowner is not None:
            rate_keys.append(f"ho:{actor.homeowner.phone_number}")
    for key in rate_keys:
        enforce_upload_rate_limit(
            request,
            actor_key=key,
            max_requests=12,
            window_seconds=60.0,
            bucket_attr="_home_tour_upload_rate_buckets",
            label="home tour video upload",
        )

    raw_name = (file.filename or "home_tour_pov.mp4").strip()
    if any(bad in raw_name for bad in ("\x00", "\r", "\n")) or "%00" in raw_name.lower():
        raise HTTPException(status_code=415, detail="Uploaded filename contains invalid characters.")
    suffix = Path(raw_name).suffix.lower()
    if suffix and suffix in DISALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"File extension '{suffix}' is not allowed for home tour videos.",
        )
    raw_ct = (file.content_type or "").split(";")[0].strip().lower()
    if suffix not in _ALLOWED_HOME_TOUR_VIDEO_EXTENSIONS and not raw_ct.startswith("video/"):
        raise HTTPException(
            status_code=415,
            detail="Please upload a supported video file (.mp4, .mov, .webm, .m4v).",
        )
    resolved_ct = (
        raw_ct
        if raw_ct.startswith("video/")
        else _VIDEO_EXT_TO_MIME.get(suffix, "video/mp4")
    )
    resolved_zone = (zone_name or "").strip()[:120] or "Solar Installation Room"

    tmp_path, size_bytes = await stream_upload_file_to_tempfile(
        file,
        MAX_VIDEO_UPLOAD_BYTES,
        suffix=suffix if suffix in _ALLOWED_HOME_TOUR_VIDEO_EXTENSIONS else ".mp4",
        label="Home tour video",
    )

    scene_service = get_scene3d_service(request)
    try:
        upload_session = await asyncio.to_thread(
            scene_service.create_upload_session,
            audit_id=audit.audit_id,
            zone_name=resolved_zone,
            filename=raw_name,
            content_type=resolved_ct,
            preset="fast",
        )
        saved_job = await asyncio.to_thread(
            scene_service.save_uploaded_video_file,
            upload_session.job_id,
            tmp_path,
            size_bytes,
            filename=raw_name,
            content_type=resolved_ct,
        )
        scene_job = await scene_service.start_reconstruction(saved_job.job_id)
    except Scene3DValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Scene3DNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Scene3DConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Scene3DUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)

    safe_filename = scene_job.video_filename or raw_name
    note_clean = (note or "").strip()
    size_label = _format_video_size(size_bytes)

    async with container.orchestrator.lock_for(audit.audit_id):
        fresh = container.store.get_installation(
            audit.audit_id, online_phones=container.hub.online_phones()
        )
        if fresh is None:
            raise HTTPException(status_code=404, detail=f"Audit not found: {audit.audit_id}")
        homeowner_rec = container.store.get_homeowner_by_phone(fresh.homeowner_phone)
        sender_name = (
            fresh.homeowner_name
            or (homeowner_rec.display_name if homeowner_rec and homeowner_rec.display_name else None)
            or f"Homeowner {fresh.homeowner_phone[-4:]}"
        )
        now = utc_now()
        ho_text = (
            f"{HOME_TOUR_UPLOAD_MARKER}: {safe_filename} ({size_label}) — {resolved_zone}."
            + (f"\nNote: {note_clean}" if note_clean else "")
        )
        homeowner_msg = ChatMessage(
            message_id=f"msg_{uuid4().hex[:12]}",
            thread_id=fresh.thread_id,
            audit_id=fresh.audit_id,
            sender=MessageSender(role="homeowner", name=sender_name),
            text=ho_text,
            attachments=[],
            point_id=HOME_TOUR_POINT_ID,
            delivery_status="read",
            created_at=now,
        )
        assistant_msg = ChatMessage(
            message_id=f"msg_{uuid4().hex[:12]}",
            thread_id=fresh.thread_id,
            audit_id=fresh.audit_id,
            sender=MessageSender(role="agent", name="SiteCheck Assistant"),
            text=(
                f"Thank you! We received your POV home tour video ({safe_filename}) for "
                f"{resolved_zone}. We've attached it to your site check and started generating "
                "a 3D room view so your installer can inspect the installation space."
            ),
            attachments=[],
            point_id=HOME_TOUR_POINT_ID,
            delivery_status=(
                "delivered" if container.hub.is_online(fresh.homeowner_phone) else "sent"
            ),
            created_at=utc_now(),
        )
        container.store.add_message(homeowner_msg)
        container.store.add_message(assistant_msg)
        updated = container.store.save_installation_state(
            audit_id=fresh.audit_id,
            online_phones=container.hub.online_phones(),
        )

    thread = to_thread_summary(
        updated, installer_company=container.store.get_installer_name(updated.audit_id)
    )
    for msg in (homeowner_msg, assistant_msg):
        await container.hub.send_to_phone(
            updated.homeowner_phone,
            "message.received",
            WsMessageReceivedPayload(message=msg),
        )
        await container.hub.broadcast_platform(
            "audit.message_added",
            {"audit_id": updated.audit_id, "message": msg.model_dump(mode="json")},
            audit_id=updated.audit_id,
        )
    await container.hub.send_to_phone(
        updated.homeowner_phone,
        "thread.updated",
        WsThreadUpdatedPayload(
            thread_id=updated.thread_id,
            status=thread.status,
            home_tour_status=thread.home_tour_status,
            completed_points=updated.checklist.completed_points,
            total_points=updated.checklist.total_points,
        ),
    )
    await container.hub.broadcast_platform(
        "audit.state_changed",
        {"state": updated.session.model_dump(mode="json")},
        audit_id=updated.audit_id,
    )

    return HomeTourVideoUploadResponse(
        thread_id=updated.thread_id,
        audit_id=updated.audit_id,
        home_tour_status=thread.home_tour_status,
        scene3d_job_id=scene_job.job_id,
        scene3d_status=scene_job.status,
        zone_name=resolved_zone,
        filename=safe_filename,
        size_bytes=size_bytes,
        homeowner_message=homeowner_msg,
        assistant_message=assistant_msg,
    )


@router.websocket("/ws/messaging")
async def messaging_websocket(
    websocket: WebSocket,
    phone: str = Query(...),
    token: str | None = Query(default=None),
    container: AppContainer = Depends(get_ws_container),
) -> None:
    """Bidirectional WebSocket channel for the Homeowner Messaging App."""
    normalized = normalize_phone_number(phone)
    homeowner = container.store.get_homeowner_by_phone(normalized)
    if homeowner is None and normalized and not normalized.startswith("+"):
        # Handle callers that passed an unencoded '+' in the query string (decoded as space).
        homeowner = container.store.get_homeowner_by_phone(f"+{normalized}")
    resolved_token = (
        (token or "").strip()
        or (websocket.headers.get("x-homeowner-token") or "").strip()
        or (websocket.cookies.get(HOMEOWNER_COOKIE_NAME) or "").strip()
    )
    await websocket.accept()

    if (
        homeowner is None
        or not resolved_token
        or not hmac.compare_digest(homeowner.session_token, resolved_token)
    ):
        emit_security_event(
            "messaging.ws_auth_denied",
            outcome="denied",
            actor=normalized or "unknown",
            detail="WebSocket messaging connection rejected due to invalid phone or session token",
        )
        await container.hub.send_frame(
            websocket,
            "error",
            WsErrorPayload(
                code="UNAUTHORIZED",
                message="Invalid phone number or session token. Please register again.",
                retryable=False,
            ),
        )
        await websocket.close(code=4401)
        return

    was_offline, connected_at = await container.hub.connect_homeowner(
        websocket, homeowner.phone_number, homeowner.display_name
    )
    container.store.touch_homeowner_seen(homeowner.phone_number, connected_at)

    if was_offline:
        await container.hub.broadcast_platform(
            "homeowner.presence_changed",
            {
                "phone_number": homeowner.phone_number,
                "online": True,
                "last_seen_at": connected_at.isoformat().replace("+00:00", "Z"),
            },
        )

    threads = container.store.list_threads_for_phone(
        homeowner.phone_number, online_phones=container.hub.online_phones()
    )
    await container.hub.send_frame(
        websocket,
        "session.connected",
        WsSessionConnectedPayload(
            homeowner_id=homeowner.homeowner_id,
            phone_number=homeowner.phone_number,
            threads=threads,
            server_time=utc_now(),
        ),
    )

    try:
        while True:
            raw = await websocket.receive_json()
            try:
                frame = WsFrame.model_validate(raw)
            except ValidationError as exc:
                await container.hub.send_frame(
                    websocket,
                    "error",
                    WsErrorPayload(
                        code="INVALID_FRAME",
                        message=f"Malformed WebSocket frame: {exc.error_count()} validation error(s).",
                        retryable=False,
                    ),
                )
                continue

            if frame.type == "ping":
                await container.hub.send_frame(
                    websocket,
                    "pong",
                    {"server_time": utc_now().isoformat().replace("+00:00", "Z")},
                )
            elif frame.type == "message.send":
                try:
                    payload = WsSendMessagePayload.model_validate(frame.payload)
                except ValidationError as exc:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="INVALID_PAYLOAD",
                            message=str(exc),
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                if not (payload.text and payload.text.strip()) and not payload.attachments:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="EMPTY_MESSAGE",
                            message="Message must contain text or at least one attachment.",
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                target_audit = container.store.get_installation_by_thread(payload.thread_id)
                if target_audit is None:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="NOT_FOUND",
                            message=f"Unknown thread: {payload.thread_id}",
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue
                if target_audit.homeowner_phone != homeowner.phone_number:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="FORBIDDEN",
                            message="Thread does not belong to this homeowner phone.",
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                attachment_error: tuple[str, str] | None = None
                for ref in payload.attachments:
                    media_rec = container.store.get_media_record(ref.media_id)
                    if media_rec is None:
                        attachment_error = ("NOT_FOUND", f"Unknown media_id: {ref.media_id}")
                        break
                    if media_rec.thread_id is None and media_rec.installation_id is None:
                        attachment_error = (
                            "FORBIDDEN",
                            f"Media {ref.media_id} is not bound to this thread.",
                        )
                        break
                    if (
                        media_rec.thread_id is not None
                        and media_rec.thread_id != target_audit.thread_id
                    ) or (
                        media_rec.installation_id is not None
                        and media_rec.installation_id != target_audit.audit_id
                    ):
                        attachment_error = (
                            "FORBIDDEN",
                            f"Media {ref.media_id} belongs to a different thread or installation.",
                        )
                        break
                if attachment_error is not None:
                    err_code, err_msg = attachment_error
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code=err_code,
                            message=err_msg,
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                try:
                    await container.orchestrator.handle_homeowner_message(
                        phone_number=homeowner.phone_number,
                        payload=payload,
                    )
                except LookupError as exc:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="NOT_FOUND",
                            message=str(exc),
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                except PermissionError as exc:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="FORBIDDEN",
                            message=str(exc),
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
            elif frame.type == "message.read":
                try:
                    payload = WsMarkReadPayload.model_validate(frame.payload)
                except ValidationError as exc:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="INVALID_PAYLOAD",
                            message=str(exc),
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                target_audit = container.store.get_installation_by_thread(payload.thread_id)
                if target_audit is None:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="NOT_FOUND",
                            message=f"Unknown thread: {payload.thread_id}",
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue
                if target_audit.homeowner_phone != homeowner.phone_number:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="FORBIDDEN",
                            message="Thread does not belong to this homeowner phone.",
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                updated = container.store.mark_thread_read(
                    payload.thread_id, payload.last_read_message_id
                )
                if updated is not None:
                    # Enrich live presence before broadcasting
                    updated = container.store.get_installation(
                        updated.audit_id, online_phones=container.hub.online_phones()
                    )
                    if updated is not None:
                        await container.hub.broadcast_platform(
                            "audit.state_changed",
                            {"state": updated.session.model_dump(mode="json")},
                            audit_id=updated.audit_id,
                        )
            elif frame.type == "typing.update":
                try:
                    WsTypingUpdatePayload.model_validate(frame.payload)
                except ValidationError:
                    pass
            else:
                await container.hub.send_frame(
                    websocket,
                    "error",
                    WsErrorPayload(
                        code="UNKNOWN_EVENT",
                        message=f"Unsupported event type: {frame.type}",
                        ref_event_id=frame.id,
                        retryable=False,
                    ),
                )
    except WebSocketDisconnect:
        pass
    finally:
        went_offline, disconnected_at = await container.hub.disconnect_homeowner(
            websocket, homeowner.phone_number
        )
        container.store.touch_homeowner_seen(homeowner.phone_number, disconnected_at)
        if went_offline:
            await container.hub.broadcast_platform(
                "homeowner.presence_changed",
                {
                    "phone_number": homeowner.phone_number,
                    "online": False,
                    "last_seen_at": disconnected_at.isoformat().replace("+00:00", "Z"),
                },
            )
