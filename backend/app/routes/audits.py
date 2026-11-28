"""Interface 2 routes: Auditor / Installer Platform REST & live WebSocket."""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, Body, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field

from app.deps import AppContainer, get_container, get_ws_container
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
    RequestMoreRequest,
    SendInstallerMessageRequest,
    UpdateAuditRequest,
    WsMessageReceivedPayload,
    WsThreadUpdatedPayload,
    utc_now,
)
from app.store import to_thread_summary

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
    sort: str = Query(default="deadline_asc"),
    search: str | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> AuditListResponse:
    """List installations/audits filtered by status/search and sorted by deadline, update, or mismatch."""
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
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Create a new installation/audit and trigger the session agent to contact the homeowner."""
    return await container.orchestrator.start_audit(req)


@router.get("/api/v1/audits/{audit_id}", response_model=AuditDetail)
def get_audit(
    audit_id: str,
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
    container: AppContainer = Depends(get_container),
) -> PropertyMetadata:
    """Preview geospatial location, cadastre roof area, satellite imagery, and PVGIS solar yield."""
    return await container.orchestrator.lookup_property(req)


@router.get("/api/v1/audits/{audit_id}/property", response_model=PropertyMetadata)
def get_audit_property(
    audit_id: str,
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
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Update installation deadline, installer note, or pause/resume the agent loop."""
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
        deadline_at=req.deadline_at,
        installer_note=note_update,  # type: ignore[arg-type]
        agent_state=agent_state if agent_changed else None,
        online_phones=container.hub.online_phones(),
    )

    await container.hub.broadcast_platform(
        "audit.state_changed",
        {"state": updated.session.model_dump(mode="json")},
        audit_id=audit_id,
    )
    if req.deadline_at is not None:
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
                deadline_at=updated.deadline_at,
            ),
        )
    return updated


@router.patch("/api/v1/audits/{audit_id}/items/{item_id}", response_model=AuditDetail)
async def patch_audit_item(
    audit_id: str,
    item_id: str,
    req: PatchItemRequest,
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
            deadline_at=updated.deadline_at,
        ),
    )
    return updated


@router.post("/api/v1/audits/{audit_id}/request-more", response_model=AuditDetail)
async def request_more(
    audit_id: str,
    req: RequestMoreRequest,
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
        sender=MessageSender(role="installer", name=req.by),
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
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    """Send a deadline reminder into the homeowner's chat thread."""
    reminder_text = (
        req.custom_text.strip()
        if req.custom_text and req.custom_text.strip()
        else "Friendly reminder: could you finish the remaining site check items before the deadline? Thank you!"
    )
    await send_installer_message(
        audit_id=audit_id,
        req=SendInstallerMessageRequest(by=req.by, text=reminder_text),
        container=container,
    )
    return {"ok": True}


@router.post("/api/v1/audits/{audit_id}/decision", response_model=AuditDetail)
async def submit_decision(
    audit_id: str,
    req: DecisionRequest,
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Record the final installer decision (approve | call | visit) and complete the session."""
    audit = container.store.get_installation(
        audit_id, online_phones=container.hub.online_phones()
    )
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")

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
            deadline_at=updated.deadline_at,
        ),
    )
    return updated


@router.post("/api/v1/audits/{audit_id}/decision/revert", response_model=AuditDetail)
async def revert_decision(
    audit_id: str,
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
            deadline_at=updated.deadline_at,
        ),
    )
    return updated


@router.websocket("/ws/platform")
async def platform_websocket(
    websocket: WebSocket,
    audit_id: str | None = Query(default=None),
    container: AppContainer = Depends(get_ws_container),
) -> None:
    """Live server-push WebSocket for the Auditor / Installer Platform App."""
    await websocket.accept()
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
