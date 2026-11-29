"""Interface 2 routes: Auditor / Installer Platform REST & live WebSocket."""

from __future__ import annotations

from uuid import uuid4

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field

from app.deps import (
    AppContainer,
    extract_bearer_token,
    get_container,
    get_ws_container,
    require_backoffice_user,
    validate_backoffice_ws_user,
)
from app.models import (
    AuditDetail,
    AuditListResponse,
    AuditSessionState,
    AuditStatus,
    ChatAttachment,
    ChatMessage,
    CreateAuditRequest,
    Decision,
    DecisionRequest,
    MediaUploadResponse,
    MessageSender,
    NudgeRequest,
    PatchItemRequest,
    PatchPropertyRequest,
    PropertyLookupRequest,
    PropertyMetadata,
    QuickReply,
    RequestMoreRequest,
    SendInstallerMessageRequest,
    UpdateAuditRequest,
    WsErrorPayload,
    WsMessageReceivedPayload,
    WsThreadUpdatedPayload,
    normalize_phone_number,
    utc_now,
)
from app.store import UserRecord, to_thread_summary

router = APIRouter(tags=["audits"])


class EnrichPropertyRequest(BaseModel):
    latitude: float | None = None
    longitude: float | None = None
    roof_pitch_deg: float | None = Field(default=None, ge=0.0, le=75.0)
    flat_footprint_m2: float | None = Field(default=None, gt=0.0)
    fetch_imagery: bool = True


@router.get("/api/v1/audits", response_model=AuditListResponse)
def list_audits(
    status_filter: str = Query(default="open", alias="status"),
    sort: str = Query(default="updated_desc"),
    search: str | None = Query(default=None),
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditListResponse:
    """List installations/audits filtered by status/search and sorted by update time."""
    return container.store.list_installations(
        status=status_filter,
        sort=sort,
        search=search,
        online_phones=container.hub.online_phones(),
    )


@router.post(
    "/api/v1/audits",
    response_model=AuditDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_audit(
    req: CreateAuditRequest,
    request: Request,
    x_homeowner_token: str | None = Header(default=None, alias="X-Homeowner-Token"),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Create a new installation/audit and trigger the session agent to contact the homeowner."""
    if container.settings.auth_required:
        bearer = extract_bearer_token(request, allow_query=False)
        backoffice_ok = bool(bearer and container.store.validate_user_session(bearer))
        if not backoffice_ok:
            homeowner_ok = False
            if x_homeowner_token and x_homeowner_token.strip():
                normalized = normalize_phone_number(req.homeowner_phone)
                homeowner = container.store.get_homeowner_by_phone(normalized)
                if homeowner is not None and homeowner.session_token == x_homeowner_token.strip():
                    homeowner_ok = True
            if not homeowner_ok:
                raise HTTPException(
                    status_code=401,
                    detail="Authentication required. Sign in with your phone number via Vonage 2FA.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
    return await container.orchestrator.start_audit(req)


@router.get("/api/v1/audits/{audit_id}", response_model=AuditDetail)
def get_audit(
    audit_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Return full installation/audit detail including checklist, agent state, flags, and messages."""
    audit = container.store.get_installation(
        audit_id, online_phones=container.hub.online_phones()
    )
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")
    return audit


@router.get("/api/v1/audits/{audit_id}/state", response_model=AuditSessionState)
def get_audit_state(
    audit_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditSessionState:
    """Return lightweight pollable session & agent loop state for an installation."""
    audit = container.store.get_installation(
        audit_id, online_phones=container.hub.online_phones()
    )
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")
    return audit.session


@router.get("/api/v1/audits/{audit_id}/media", response_model=list[MediaUploadResponse])
def list_audit_media(
    audit_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> list[MediaUploadResponse]:
    """List all uploaded pictures and files associated with an installation."""
    audit = container.store.get_installation(audit_id)
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")
    records = container.store.list_media_for_installation(audit_id)
    return [r.to_upload_response() for r in records]


@router.post("/api/v1/property/lookup", response_model=PropertyMetadata)
async def lookup_property(
    req: PropertyLookupRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> PropertyMetadata:
    """Preview geospatial location, cadastre roof area, satellite imagery, and PVGIS solar yield."""
    return await container.orchestrator.lookup_property(req)


@router.get("/api/v1/audits/{audit_id}/property", response_model=PropertyMetadata)
def get_audit_property(
    audit_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> PropertyMetadata:
    """Return enriched property, satellite roof analysis, and solar potential for an installation."""
    audit = container.store.get_installation(audit_id)
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")
    return audit.property_metadata or PropertyMetadata(status="pending")


@router.post("/api/v1/audits/{audit_id}/property/enrich", response_model=AuditDetail)
async def enrich_audit_property(
    audit_id: str,
    req: EnrichPropertyRequest | None = Body(default=None),
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Run or refresh satellite/cadastre/solar enrichment for an installation."""
    opts = req or EnrichPropertyRequest()
    try:
        return await container.orchestrator.enrich_installation_property(
            audit_id,
            latitude=opts.latitude,
            longitude=opts.longitude,
            roof_pitch_deg=opts.roof_pitch_deg,
            flat_footprint_m2=opts.flat_footprint_m2,
            fetch_imagery=opts.fetch_imagery,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.patch("/api/v1/audits/{audit_id}/property", response_model=AuditDetail)
async def patch_audit_property(
    audit_id: str,
    req: PatchPropertyRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Override roof pitch, footprint area, coordinates, or roof shape and recompute roof/PV metrics."""
    try:
        return await container.orchestrator.patch_installation_property(audit_id, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/api/v1/audits/{audit_id}", response_model=AuditDetail)
async def update_audit(
    audit_id: str,
    req: UpdateAuditRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Update installer note or pause/resume the agent loop."""
    audit = container.store.get_installation(
        audit_id, online_phones=container.hub.online_phones()
    )
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")

    agent_state = audit.session.agent.model_copy(deep=True)
    agent_changed = False
    if req.agent_paused is True:
        agent_state.state = "paused"
        agent_state.status_detail = "Paused by auditor."
        agent_changed = True
    elif req.agent_paused is False and agent_state.state == "paused":
        agent_state.state = (
            "awaiting_followup" if audit.status == "more_requested" else "awaiting_homeowner"
        )
        agent_state.status_detail = "Resumed by auditor."
        agent_changed = True

    note_update = (
        req.installer_note if "installer_note" in req.model_fields_set else ...
    )
    updated = container.store.save_installation_state(
        audit_id=audit_id,
        installer_note=note_update,  # type: ignore[arg-type]
        agent_state=agent_state if agent_changed else None,
        online_phones=container.hub.online_phones(),
    )

    await container.hub.broadcast_platform(
        "audit.state_changed",
        {"state": updated.session.model_dump(mode="json")},
        audit_id=audit_id,
    )
    return updated


@router.patch("/api/v1/audits/{audit_id}/items/{item_id}", response_model=AuditDetail)
async def patch_audit_item(
    audit_id: str,
    item_id: str,
    req: PatchItemRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Manually edit or verify a checklist item as the installer."""
    try:
        updated, updated_point = container.store.patch_checklist_item(
            audit_id,
            item_id,
            req,
            online_phones=container.hub.online_phones(),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if updated_point is not None:
        await container.hub.broadcast_platform(
            "checklist.point_updated",
            {
                "audit_id": audit_id,
                "point_id": updated_point.point_id,
                "point_check": updated_point.model_dump(mode="json"),
                "checklist_summary": updated.session.checklist_summary.model_dump(mode="json"),
            },
            audit_id=audit_id,
        )
    await container.hub.broadcast_platform(
        "audit.state_changed",
        {"state": updated.session.model_dump(mode="json")},
        audit_id=audit_id,
    )
    thread = to_thread_summary(
        updated, installer_company=container.store.get_installer_name(audit_id)
    )
    await container.hub.send_to_phone(
        updated.homeowner_phone,
        "thread.updated",
        WsThreadUpdatedPayload(
            thread_id=updated.thread_id,
            status=thread.status,
            completed_points=updated.checklist.completed_points,
            total_points=updated.checklist.total_points,
        ),
    )
    return updated


@router.post("/api/v1/audits/{audit_id}/request-more", response_model=AuditDetail)
async def request_more(
    audit_id: str,
    req: RequestMoreRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Reopen specific checklist points so the session agent follows up with the homeowner."""
    try:
        return await container.orchestrator.handle_request_more(audit_id, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/v1/audits/{audit_id}/messages", response_model=ChatMessage)
async def send_installer_message(
    audit_id: str,
    req: SendInstallerMessageRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> ChatMessage:
    """Send a direct message (with optional attachments) from the installer to the homeowner."""
    audit = container.store.get_installation(
        audit_id, online_phones=container.hub.online_phones()
    )
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")
    if not (req.text and req.text.strip()) and not req.attachments:
        raise HTTPException(
            status_code=422, detail="Message must contain text or at least one attachment."
        )

    attachments: list[ChatAttachment] = []
    media_ids: list[str] = []
    for ref in req.attachments:
        record = container.store.get_media_record(ref.media_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Media not found: {ref.media_id}")
        attachments.append(
            record.to_chat_attachment(
                caption=ref.caption,
                role=record.role or ("reference_example" if record.kind == "image" else None),
            )
        )
        media_ids.append(record.media_id)

    if media_ids:
        container.store.attach_media_to_installation(media_ids, audit.audit_id, audit.thread_id)

    is_online = container.hub.is_online(audit.homeowner_phone)
    msg = ChatMessage(
        message_id=f"msg_{uuid4().hex[:12]}",
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        sender=MessageSender(role="installer", name=_resolve_installer_sender_name(req.by)),
        text=req.text,
        attachments=attachments,
        delivery_status="delivered" if is_online else "sent",
        created_at=utc_now(),
    )
    container.store.add_message(msg)
    updated = container.store.save_installation_state(
        audit_id=audit_id,
        unread_delta=1,
        online_phones=container.hub.online_phones(),
    )

    await container.hub.send_to_phone(
        updated.homeowner_phone,
        "message.received",
        WsMessageReceivedPayload(message=msg),
    )
    await container.hub.broadcast_platform(
        "audit.message_added",
        {"audit_id": audit_id, "message": msg.model_dump(mode="json")},
        audit_id=audit_id,
    )
    await container.hub.broadcast_platform(
        "audit.state_changed",
        {"state": updated.session.model_dump(mode="json")},
        audit_id=audit_id,
    )
    return msg


@router.post("/api/v1/audits/{audit_id}/nudge")
async def nudge_homeowner(
    audit_id: str,
    req: NudgeRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    """Send a gentle reminder into the homeowner's chat thread."""
    reminder_text = (
        req.custom_text.strip()
        if req.custom_text and req.custom_text.strip()
        else "Friendly reminder: could you finish the remaining site check items when you have a moment? Thank you!"
    )
    await send_installer_message(
        audit_id=audit_id,
        req=SendInstallerMessageRequest(by=req.by, text=reminder_text),
        _user=_user,
        container=container,
    )
    return {"ok": True}


DEFAULT_ENGINEER_SENDER_NAME = "Reonic Engineer"


def _resolve_installer_sender_name(raw_name: str | None) -> str:
    cleaned = (raw_name or "").strip()
    if not cleaned:
        return DEFAULT_ENGINEER_SENDER_NAME
    # Never display raw operator phone numbers to homeowners as the sender name.
    digits_only = cleaned.replace("+", "").replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if digits_only.isdigit():
        return DEFAULT_ENGINEER_SENDER_NAME
    return cleaned


def _build_schedule_call_message(homeowner_name: str | None) -> str:
    greeting = f"Hello {homeowner_name.strip()}," if homeowner_name and homeowner_name.strip() else "Hello,"
    return (
        f"{greeting} thank you for your pre-installation submission. "
        "One of our engineers will be calling you tomorrow between 9:00 AM and 12:00 PM "
        "to clarify a few remaining details regarding your installation. "
        "Please keep your phone nearby during this window so we can finalize your assessment smoothly."
    )


@router.post("/api/v1/audits/{audit_id}/decision", response_model=AuditDetail)
async def submit_decision(
    audit_id: str,
    req: DecisionRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Record the final installer decision (approve | call | visit) and complete the session."""
    audit = container.store.get_installation(
        audit_id, online_phones=container.hub.online_phones()
    )
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")

    call_msg: ChatMessage | None = None
    if req.choice == "call":
        is_online = container.hub.is_online(audit.homeowner_phone)
        call_msg = ChatMessage(
            message_id=f"msg_{uuid4().hex[:12]}",
            thread_id=audit.thread_id,
            audit_id=audit.audit_id,
            sender=MessageSender(role="installer", name=DEFAULT_ENGINEER_SENDER_NAME),
            text=_build_schedule_call_message(audit.homeowner_name),
            attachments=[],
            delivery_status="delivered" if is_online else "sent",
            quick_replies=[
                QuickReply(
                    id="qr_accept_scheduled_call",
                    label="Accept scheduled call",
                    value="Accept scheduled call",
                ),
                QuickReply(
                    id="qr_reject_scheduled_call",
                    label="Reject scheduled call",
                    value="Reject scheduled call",
                ),
            ],
            created_at=utc_now(),
        )
        container.store.add_message(call_msg)

    mapped_status: AuditStatus = "approved" if req.choice == "approve" else req.choice
    next_agent = audit.session.agent.model_copy(
        update={
            "state": "completed",
            "status_detail": f"Decision recorded: {req.choice} by {req.by}.",
            "current_point_id": None,
            "current_point_title": None,
        }
    )
    decision = Decision(by=req.by, at=utc_now(), choice=req.choice, note=req.note)
    updated = container.store.save_installation_state(
        audit_id=audit_id,
        status=mapped_status,
        agent_state=next_agent,
        decision=decision,
        unread_delta=1 if call_msg is not None else 0,
        online_phones=container.hub.online_phones(),
    )

    if call_msg is not None:
        await container.hub.send_to_phone(
            updated.homeowner_phone,
            "message.received",
            WsMessageReceivedPayload(message=call_msg),
        )
        await container.hub.broadcast_platform(
            "audit.message_added",
            {"audit_id": audit_id, "message": call_msg.model_dump(mode="json")},
            audit_id=audit_id,
        )

    await container.hub.broadcast_platform(
        "audit.state_changed",
        {"state": updated.session.model_dump(mode="json")},
        audit_id=audit_id,
    )
    thread = to_thread_summary(
        updated, installer_company=container.store.get_installer_name(audit_id)
    )
    await container.hub.send_to_phone(
        updated.homeowner_phone,
        "thread.updated",
        WsThreadUpdatedPayload(
            thread_id=updated.thread_id,
            status=thread.status,
            completed_points=updated.checklist.completed_points,
            total_points=updated.checklist.total_points,
        ),
    )
    return updated


@router.post("/api/v1/audits/{audit_id}/decision/revert", response_model=AuditDetail)
async def revert_decision(
    audit_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Revert an approved audit back to submitted or in_progress and clear the decision."""
    audit = container.store.get_installation(
        audit_id, online_phones=container.hub.online_phones()
    )
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")

    is_complete = (
        audit.checklist.total_points > 0
        and audit.checklist.completed_points >= audit.checklist.total_points
    )
    restored_status: AuditStatus = "submitted" if is_complete else "in_progress"
    next_agent = audit.session.agent.model_copy(
        update={
            "state": "completed" if is_complete else "awaiting_homeowner",
            "status_detail": "Approval reverted by planner.",
        }
    )
    updated = container.store.save_installation_state(
        audit_id=audit_id,
        status=restored_status,
        agent_state=next_agent,
        decision=None,
        online_phones=container.hub.online_phones(),
    )

    await container.hub.broadcast_platform(
        "audit.state_changed",
        {"state": updated.session.model_dump(mode="json")},
        audit_id=audit_id,
    )
    thread = to_thread_summary(
        updated, installer_company=container.store.get_installer_name(audit_id)
    )
    await container.hub.send_to_phone(
        updated.homeowner_phone,
        "thread.updated",
        WsThreadUpdatedPayload(
            thread_id=updated.thread_id,
            status=thread.status,
            completed_points=updated.checklist.completed_points,
            total_points=updated.checklist.total_points,
        ),
    )
    return updated


@router.websocket("/ws/platform")
async def platform_websocket(
    websocket: WebSocket,
    audit_id: str | None = Query(default=None),
    token: str | None = Query(default=None),
    container: AppContainer = Depends(get_ws_container),
) -> None:
    """Live server-push WebSocket for the Auditor / Installer Platform App."""
    authorized, _user = validate_backoffice_ws_user(websocket, container, token=token)
    await websocket.accept()
    if not authorized:
        await container.hub.send_frame(
            websocket,
            "error",
            WsErrorPayload(
                code="UNAUTHORIZED",
                message="Authentication required. Sign in with your phone number via Vonage 2FA.",
                retryable=False,
            ),
        )
        await websocket.close(code=4401)
        return

    await container.hub.connect_platform(websocket, audit_id=audit_id)
    try:
        while True:
            raw = await websocket.receive_json()
            if isinstance(raw, dict) and raw.get("type") == "ping":
                await container.hub.send_frame(
                    websocket,
                    "pong",
                    {"server_time": utc_now().isoformat().replace("+00:00", "Z")},
                )
    except WebSocketDisconnect:
        pass
    finally:
        await container.hub.disconnect_platform(websocket)
