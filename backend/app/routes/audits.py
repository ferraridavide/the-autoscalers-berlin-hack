"""Interface 2 routes: Auditor / Installer Platform REST & live WebSocket."""

from __future__ import annotations

import hmac
import re
from typing import Any, Literal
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
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.deps import (
    AppContainer,
    extract_bearer_token,
    get_container,
    get_ws_container,
    is_backoffice_user,
    require_backoffice_user,
    validate_backoffice_ws_user,
)
from app.models import (
    AuditDetail,
    AuditExportPayload,
    AuditExportSummary,
    AuditListResponse,
    AuditSessionState,
    AuditStatus,
    ChatAttachment,
    ChatMessage,
    CreateAuditRequest,
    CreateServiceApiKeyRequest,
    CreateServiceApiKeyResponse,
    Decision,
    DecisionRequest,
    ExportMediaItem,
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
    ServiceApiKeyInfo,
    ServiceApiKeyListResponse,
    UpdateAuditRequest,
    UploadItemPhotoRequest,
    WsErrorPayload,
    WsMessageReceivedPayload,
    WsThreadUpdatedPayload,
    normalize_phone_number,
    utc_now,
)
from app.routes.scenes3d import get_scene3d_service
from app.services.home_tour import is_questionnaire_completed
from app.store import ServiceApiKeyRecord, UserRecord, to_thread_summary
from app.telemetry import emit_security_event, record_audit_lifecycle_event

router = APIRouter(tags=["audits"])


class EnrichPropertyRequest(BaseModel):
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    roof_pitch_deg: float | None = Field(default=None, ge=0.0, le=75.0)
    flat_footprint_m2: float | None = Field(default=None, gt=0.0)
    fetch_imagery: bool = True


@router.get("/api/v1/audits", response_model=AuditListResponse)
def list_audits(
    status_filter: str = Query(default="open", alias="status"),
    sort: str = Query(default="updated_desc"),
    search: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditListResponse:
    """List installations/audits filtered by status/search, sorted, and optionally paginated."""
    return container.store.list_installations(
        status=status_filter,
        sort=sort,
        search=search,
        limit=limit,
        offset=offset,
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
        validated_user = container.store.validate_user_session(bearer) if bearer else None
        backoffice_ok = bool(
            validated_user is not None
            and is_backoffice_user(validated_user[0], container.settings)
        )
        if not backoffice_ok:
            homeowner_ok = False
            if x_homeowner_token and x_homeowner_token.strip():
                normalized = normalize_phone_number(req.homeowner_phone)
                homeowner = container.store.get_homeowner_by_phone(normalized)
                if homeowner is not None and hmac.compare_digest(
                    homeowner.session_token, x_homeowner_token.strip()
                ):
                    homeowner_ok = True
            if not homeowner_ok:
                if validated_user is not None:
                    raise HTTPException(
                        status_code=403,
                        detail="Backoffice authorization required.",
                    )
                raise HTTPException(
                    status_code=401,
                    detail="Authentication required. Sign in with your phone number via Vonage 2FA.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
    try:
        created = await container.orchestrator.start_audit(req)
        record_audit_lifecycle_event(
            "audit_created",
            audit_id=created.audit_id,
            payload={"mode": created.mode},
        )
        return created
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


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


def are_all_audit_steps_complete(audit: AuditDetail) -> bool:
    """Return True only when every checklist question — including installer-only fields — is answered."""
    points = list(audit.checklist.points.values())
    if not points:
        return False
    if audit.checklist.total_points > 0 and len(points) < audit.checklist.total_points:
        return False

    for pt in points:
        if pt.verdict in ("needs_more", "conflict"):
            return False
        if pt.verdict != "complete" and pt.retake:
            return False
        for item in pt.items.values():
            if item.status in ("needs_more", "conflict", "installer_todo"):
                return False
    return True


def _build_checklist_output(audit: AuditDetail) -> dict[str, Any]:
    def _map_status(raw: str) -> str:
        if raw == "needs_more":
            return "missing"
        if raw == "conflict":
            return "conflict"
        if raw == "installer_todo":
            return "needs human"
        if raw == "not_applicable":
            return "not_applicable"
        return "filled"

    items_out: dict[str, Any] = {}
    ordered_ids = list(audit.checklist.ordered_point_ids)
    for pid in audit.checklist.points:
        if pid not in ordered_ids:
            ordered_ids.append(pid)

    for pid in ordered_ids:
        point = audit.checklist.points.get(pid)
        if point is None:
            continue
        for item in point.items.values():
            if item.status == "hidden":
                continue
            entry: dict[str, Any] = {
                "title": item.title,
                "point_id": point.point_id,
                "value": item.value,
                "status": _map_status(item.status),
                "raw_status": item.status,
                "source": item.source,
            }
            if item.display_value is not None:
                entry["display_value"] = item.display_value
            if item.confidence > 0:
                entry["confidence"] = round(item.confidence, 2)
            if item.evidence:
                entry["evidence"] = [
                    {
                        "type": "transcript" if ev.type == "voice" else ev.type,
                        **({"file": ev.file} if ev.file else {}),
                        **({"quote": ev.quote} if ev.quote else {}),
                        **({"turn_id": ev.turn_id} if ev.turn_id else {}),
                    }
                    for ev in item.evidence
                ]
            if item.note:
                entry["note"] = item.note
            items_out[item.item_id] = entry

    flags_out = [
        {
            "flag_id": f.flag_id,
            "level": f.level,
            "text": f.text,
            "needs_site_visit": f.needs_site_visit,
            **({"item_ids": f.item_ids} if f.item_ids else {}),
            **({"guidance_url": f.guidance_url} if f.guidance_url else {}),
        }
        for f in audit.flags
    ]
    return {"items": items_out, "flags": flags_out}


def _slugify_export_filename(address: str, audit_id: str, suffix: str = "") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", address.lower()).strip("-")[:48]
    safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "", audit_id)[:32] or "audit"
    prefix = f"{slug}_{safe_id}" if slug else safe_id
    return f"site_audit_{prefix}_{suffix}.json" if suffix else f"site_audit_{prefix}.json"


def _extract_export_api_key(request: Request, api_key_query: str | None = None) -> str | None:
    """Extract an export API key from X-API-Key, Authorization: Bearer, or ?api_key=."""
    header_key = (request.headers.get("x-api-key") or "").strip()
    if header_key:
        return header_key
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        bearer = auth_header[7:].strip()
        if bearer:
            return bearer
    query_key = (api_key_query or request.query_params.get("api_key") or "").strip()
    if query_key:
        return query_key
    return None


def _validate_service_api_key(raw_key: str | None, container: AppContainer) -> bool:
    """Validate a service API key (from SQLite `service_api_keys` or `RSC_EXPORT_API_KEY`)."""
    cleaned = (raw_key or "").strip()
    if not cleaned:
        return False
    global_key = container.settings.export_api_key
    if global_key and hmac.compare_digest(global_key, cleaned):
        return True
    return container.store.validate_service_api_key(cleaned) is not None


def _to_service_api_key_info(record: ServiceApiKeyRecord) -> ServiceApiKeyInfo:
    return ServiceApiKeyInfo(
        key_id=record.key_id,
        service_name=record.service_name,
        key_prefix=record.key_prefix,
        created_at=record.created_at,
        last_used_at=record.last_used_at,
        access_count=record.access_count,
        revoked_at=record.revoked_at,
    )


def _build_audit_export_payload(
    audit_id: str,
    request: Request,
    container: AppContainer,
) -> AuditExportPayload:
    audit = container.store.get_installation(
        audit_id, online_phones=container.hub.online_phones()
    )
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")

    media_records = container.store.list_media_for_installation(audit_id)
    export_media: list[ExportMediaItem] = []
    for rec in media_records:
        upload_resp = rec.to_upload_response()
        export_media.append(
            ExportMediaItem(
                media_id=rec.media_id,
                kind=rec.kind,
                role=rec.role,
                uploaded_by=rec.uploaded_by,
                original_filename=rec.original_filename,
                mime_type=rec.mime_type,
                url=upload_resp.url,
                thumbnail_url=upload_resp.thumbnail_url,
                size_bytes=rec.size_bytes,
                width=rec.width,
                height=rec.height,
                duration_seconds=rec.duration_seconds,
                sha256=rec.sha256,
                created_at=rec.created_at,
            )
        )

    voice_transcriptions = container.store.list_voice_transcriptions(installation_id=audit_id)

    scenes3d_data: list[dict[str, Any]] = []
    try:
        scene_service = get_scene3d_service(request)
        scenes = scene_service.list_scenes(audit_id, include_demo=False)
        scenes3d_data = [scene.model_dump(mode="json") for scene in scenes]
    except Exception:
        scenes3d_data = []

    checklist_summary = audit.session.checklist_summary
    return AuditExportPayload(
        export_version="1.0",
        exported_at=utc_now(),
        audit_id=audit.audit_id,
        mode=audit.mode,
        status=audit.status,
        all_steps_complete=are_all_audit_steps_complete(audit),
        summary=AuditExportSummary(
            address=audit.address,
            homeowner_name=audit.homeowner_name,
            homeowner_phone=audit.homeowner_phone,
            total_points=checklist_summary.total_points,
            completed_points=checklist_summary.completed_points,
            skipped_points=checklist_summary.skipped_points,
            needs_more_points=checklist_summary.needs_more_points,
            conflict_points=checklist_summary.conflict_points,
            pending_retakes=checklist_summary.pending_retakes,
            flags_count=len(audit.flags),
            high_flags_count=sum(1 for f in audit.flags if f.level == "high"),
            messages_count=len(audit.messages),
            media_count=len(export_media),
            voice_transcriptions_count=len(voice_transcriptions),
            scenes3d_count=len(scenes3d_data),
        ),
        audit=audit,
        checklist_output=_build_checklist_output(audit),
        media=export_media,
        voice_transcriptions=voice_transcriptions,
        scenes3d=scenes3d_data,
    )


def _render_audit_export_response(
    payload: AuditExportPayload,
    *,
    download: bool = False,
    export_format: Literal["complete", "checklist"] = "complete",
    require_complete: bool = False,
) -> JSONResponse:
    if require_complete and not payload.all_steps_complete:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Audit {payload.audit_id} is not complete yet "
                "(unanswered or unresolved checklist items remain)."
            ),
        )

    headers: dict[str, str] = {
        "Cache-Control": "no-store",
        "X-Audit-Id": payload.audit_id,
        "X-Audit-Status": payload.status,
        "X-Audit-All-Steps-Complete": "true" if payload.all_steps_complete else "false",
    }
    if export_format == "checklist":
        content: Any = payload.checklist_output
        suffix = "checklist"
    else:
        content = payload.model_dump(mode="json")
        suffix = ""

    if download:
        filename = _slugify_export_filename(payload.summary.address, payload.audit_id, suffix=suffix)
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'

    return JSONResponse(content=content, headers=headers)


@router.get("/api/v1/audits/{audit_id}/export", response_model=AuditExportPayload)
def export_audit_json(
    audit_id: str,
    request: Request,
    download: bool = Query(default=False),
    export_format: Literal["complete", "checklist"] = Query(default="complete", alias="format"),
    require_complete: bool = Query(default=False),
    api_key: str | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> Any:
    """Export the complete audit dataset as JSON (accepts backoffice session or a service API key)."""
    export_channel = "backoffice"
    if container.settings.auth_required:
        bearer = extract_bearer_token(request, allow_query=False)
        validated_user = container.store.validate_user_session(bearer) if bearer else None
        backoffice_ok = bool(
            validated_user is not None
            and is_backoffice_user(validated_user[0], container.settings)
        )
        if not backoffice_ok:
            raw_export_key = _extract_export_api_key(request, api_key)
            if not _validate_service_api_key(raw_export_key, container):
                emit_security_event(
                    "export_api.auth_failed",
                    outcome="denied",
                    audit_id=audit_id,
                    detail="Unauthorized audit export attempt",
                )
                if validated_user is not None:
                    raise HTTPException(
                        status_code=403,
                        detail="Backoffice authorization required.",
                    )
                raise HTTPException(
                    status_code=401,
                    detail="Authentication required. Sign in via Vonage 2FA or supply a valid service API key.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            export_channel = "service_api_key"
    payload = _build_audit_export_payload(audit_id, request, container)
    resp = _render_audit_export_response(
        payload,
        download=download,
        export_format=export_format,
        require_complete=require_complete,
    )
    record_audit_lifecycle_event(
        "audit_exported",
        audit_id=audit_id,
        channel=export_channel,
        payload={
            "format": export_format,
            "download": download,
            "all_steps_complete": payload.all_steps_complete,
        },
    )
    return resp


@router.get(
    "/api/v1/public/audits/{audit_id}/export",
    response_model=AuditExportPayload,
    tags=["public-export"],
)
def public_export_audit_json(
    audit_id: str,
    request: Request,
    download: bool = Query(default=False),
    export_format: Literal["complete", "checklist"] = Query(default="complete", alias="format"),
    require_complete: bool = Query(default=False),
    api_key: str | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> Any:
    """Externally exposable audit JSON export endpoint for automatic service-to-service retrieval.

    Authenticates via a service API key (created via `POST /api/v1/export-api/keys`) or the
    optional `RSC_EXPORT_API_KEY` env var, passed via `X-API-Key`, `Authorization: Bearer`,
    or `?api_key=`. One service key retrieves any audit on demand by `{audit_id}`.
    """
    raw_key = _extract_export_api_key(request, api_key)
    if not _validate_service_api_key(raw_key, container):
        emit_security_event(
            "export_api.auth_failed",
            outcome="denied",
            audit_id=audit_id,
            detail="Invalid or missing service API key on public export endpoint",
        )
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing service API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = _build_audit_export_payload(audit_id, request, container)
    resp = _render_audit_export_response(
        payload,
        download=download,
        export_format=export_format,
        require_complete=require_complete,
    )
    record_audit_lifecycle_event(
        "audit_exported",
        audit_id=audit_id,
        channel="public_api",
        payload={
            "format": export_format,
            "download": download,
            "all_steps_complete": payload.all_steps_complete,
        },
    )
    return resp


@router.get("/api/v1/export-api/keys", response_model=ServiceApiKeyListResponse)
def list_export_api_keys(
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> ServiceApiKeyListResponse:
    """List active service API keys (one key per consuming service)."""
    records = container.store.list_service_api_keys(include_revoked=False)
    return ServiceApiKeyListResponse(keys=[_to_service_api_key_info(r) for r in records])


@router.post(
    "/api/v1/export-api/keys",
    response_model=CreateServiceApiKeyResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_export_api_key(
    req: CreateServiceApiKeyRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> CreateServiceApiKeyResponse:
    """Create a new API key for an external service (returns the raw key once)."""
    try:
        raw_key, record = container.store.create_service_api_key(req.service_name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    emit_security_event(
        "export_api.key_created",
        outcome="ok",
        metadata={"key_id": record.key_id, "service_name": record.service_name},
    )
    return CreateServiceApiKeyResponse(
        key=_to_service_api_key_info(record),
        api_key=raw_key,
    )


@router.post(
    "/api/v1/export-api/keys/{key_id}/rotate",
    response_model=CreateServiceApiKeyResponse,
)
def rotate_export_api_key(
    key_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> CreateServiceApiKeyResponse:
    """Rotate a service API key in place, immediately invalidating the previous secret."""
    try:
        raw_key, record = container.store.rotate_service_api_key(key_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    emit_security_event(
        "export_api.key_rotated",
        outcome="ok",
        metadata={"key_id": record.key_id, "service_name": record.service_name},
    )
    return CreateServiceApiKeyResponse(
        key=_to_service_api_key_info(record),
        api_key=raw_key,
    )


@router.delete("/api/v1/export-api/keys/{key_id}")
def revoke_export_api_key(
    key_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Revoke an active service API key immediately."""
    revoked = container.store.revoke_service_api_key(key_id)
    if not revoked:
        raise HTTPException(status_code=404, detail=f"Service API key not found: {key_id}")
    emit_security_event(
        "export_api.key_revoked",
        outcome="ok",
        metadata={"key_id": key_id},
    )
    return {"ok": True, "key_id": key_id}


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
    async with container.orchestrator.lock_for(audit_id):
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
            expected_version=audit.session.version,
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
    async with container.orchestrator.lock_for(audit_id):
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

        # Propagate mirrored checklist fields and re-evaluate domain risk flags after manual edits.
        from app.checklist.flags import evaluate_flags_async, load_flag_rules
        from app.checklist.points import get_points_by_id
        from app.checklist.schema import (
            apply_mirrored_items_to_points,
            build_mirror_map,
            default_checklist_items,
            mirror_filled_items,
        )
        from app.store.database import compute_checklist_summary, recompute_point_verdict

        items_list = default_checklist_items()
        items_by_id = {it.id: it for it in items_list}
        mirror_map = build_mirror_map(items_list)
        points_meta = get_points_by_id()
        checklist = updated.checklist.model_copy(deep=True)
        flat_items = {}
        for pc in checklist.points.values():
            flat_items.update(pc.items)
        mirrored = mirror_filled_items(flat_items, items_by_id, mirror_map)

        touched_points: dict[str, Any] = {}
        if updated_point is not None:
            touched_points[updated_point.point_id] = checklist.points.get(
                updated_point.point_id, updated_point
            )

        mutated_pids = apply_mirrored_items_to_points(
            checklist.points, mirrored, points_meta, mirror_map
        )
        checklist_changed = bool(mutated_pids)
        for pid in mutated_pids:
            pc = checklist.points[pid]
            recompute_point_verdict(pc)
            touched_points[pid] = pc

        if checklist_changed:
            summary = compute_checklist_summary(checklist.points, checklist.total_points)
            checklist.total_points = summary.total_points
            checklist.completed_points = summary.completed_points

        allow_live_tavily = bool(getattr(container.orchestrator.agent, "allow_live_tavily", False))
        recomputed_rule_flags = await evaluate_flags_async(
            checklist.points,
            allow_live_tavily=allow_live_tavily,
            property_metadata=updated.property_metadata,
        )
        known_rule_ids = set(load_flag_rules().keys())
        preserved_custom_flags = [
            f for f in updated.flags if f.flag_id not in known_rule_ids
        ]
        recomputed_flags = [*recomputed_rule_flags, *preserved_custom_flags]
        flags_changed = [f.model_dump(mode="json") for f in recomputed_flags] != [
            f.model_dump(mode="json") for f in updated.flags
        ]

        if checklist_changed or flags_changed:
            updated = container.store.save_installation_state(
                audit_id=audit_id,
                checklist=checklist if checklist_changed else None,
                flags=recomputed_flags if flags_changed else None,
                bump_version=False,
                expected_version=updated.session.version,
                online_phones=container.hub.online_phones(),
            )

    for pt in touched_points.values():
        latest_pt = updated.checklist.points.get(pt.point_id, pt)
        await container.hub.broadcast_platform(
            "checklist.point_updated",
            {
                "audit_id": audit_id,
                "point_id": latest_pt.point_id,
                "point_check": latest_pt.model_dump(mode="json"),
                "checklist_summary": updated.session.checklist_summary.model_dump(mode="json"),
            },
            audit_id=audit_id,
        )
    if flags_changed:
        await container.hub.broadcast_platform(
            "audit.flags_updated",
            {
                "audit_id": audit_id,
                "flags": [f.model_dump(mode="json") for f in updated.flags],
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
            home_tour_status=thread.home_tour_status,
            completed_points=updated.checklist.completed_points,
            total_points=updated.checklist.total_points,
        ),
    )
    if updated.mode == "bulk_upload" and is_questionnaire_completed(updated):
        prompted = await container.orchestrator.maybe_prompt_home_tour_video(
            audit_id, send_incoming_notification=True
        )
        if prompted is not None:
            updated = prompted
    record_audit_lifecycle_event(
        "checklist_item_edited",
        audit_id=audit_id,
        point_id=updated_point.point_id if updated_point is not None else None,
        payload={
            "item_id": item_id,
            "flags_changed": flags_changed,
            "touched_points_count": len(touched_points),
        },
    )
    return updated


@router.post("/api/v1/audits/{audit_id}/flags/{flag_id}/dismiss", response_model=AuditDetail)
async def dismiss_audit_flag(
    audit_id: str,
    flag_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Dismiss a flag and mark its linked checklist items as complete."""
    dismissed_level = "low"
    async with container.orchestrator.lock_for(audit_id):
        existing_before = container.store.get_installation(audit_id)
        if existing_before is not None:
            matched_fl = next((f for f in existing_before.flags if f.flag_id == flag_id), None)
            if matched_fl is not None:
                dismissed_level = str(matched_fl.level)
        try:
            updated, updated_points = container.store.dismiss_flag(
                audit_id,
                flag_id,
                online_phones=container.hub.online_phones(),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    container.clickhouse_olap.sync_flag_dismissed(
        audit_id=audit_id,
        flag_id=flag_id,
        level=dismissed_level,
        address=updated.address,
    )
    record_audit_lifecycle_event(
        "flag_dismissed",
        audit_id=audit_id,
        flag_id=flag_id,
        payload={
            "flag_id": flag_id,
            "level": dismissed_level,
            "linked_points_updated": len(updated_points),
            "remaining_flags": len(updated.flags),
        },
    )

    for point in updated_points:
        await container.hub.broadcast_platform(
            "checklist.point_updated",
            {
                "audit_id": audit_id,
                "point_id": point.point_id,
                "point_check": point.model_dump(mode="json"),
                "checklist_summary": updated.session.checklist_summary.model_dump(mode="json"),
            },
            audit_id=audit_id,
        )
    await container.hub.broadcast_platform(
        "audit.flags_updated",
        {
            "audit_id": audit_id,
            "flags": [f.model_dump(mode="json") for f in updated.flags],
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
            home_tour_status=thread.home_tour_status,
            completed_points=updated.checklist.completed_points,
            total_points=updated.checklist.total_points,
        ),
    )
    if updated.mode == "bulk_upload" and is_questionnaire_completed(updated):
        prompted = await container.orchestrator.maybe_prompt_home_tour_video(
            audit_id, send_incoming_notification=True
        )
        if prompted is not None:
            updated = prompted
    return updated


@router.post("/api/v1/audits/{audit_id}/items/{item_id}/photo", response_model=AuditDetail)
async def upload_audit_item_photo(
    audit_id: str,
    item_id: str,
    req: UploadItemPhotoRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Upload and inspect an individual correction photo for a missing/flagged checklist item."""
    try:
        return await container.orchestrator.submit_item_photo(audit_id, item_id, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/v1/audits/{audit_id}/request-more", response_model=AuditDetail)
async def request_more(
    audit_id: str,
    req: RequestMoreRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> AuditDetail:
    """Reopen specific checklist points so the session agent follows up with the homeowner."""
    try:
        updated = await container.orchestrator.handle_request_more(audit_id, req)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    record_audit_lifecycle_event(
        "audit_more_requested",
        audit_id=audit_id,
        payload={"point_ids": req.point_ids, "point_count": len(req.point_ids)},
    )
    return updated


@router.post("/api/v1/audits/{audit_id}/messages", response_model=ChatMessage)
async def send_installer_message(
    audit_id: str,
    req: SendInstallerMessageRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> ChatMessage:
    """Send a direct message (with optional attachments) from the installer to the homeowner."""
    if not (req.text and req.text.strip()) and not req.attachments:
        raise HTTPException(
            status_code=422, detail="Message must contain text or at least one attachment."
        )

    async with container.orchestrator.lock_for(audit_id):
        audit = container.store.get_installation(
            audit_id, online_phones=container.hub.online_phones()
        )
        if audit is None:
            raise HTTPException(status_code=404, detail=f"Audit not found: {audit_id}")

        attachments: list[ChatAttachment] = []
        media_ids: list[str] = []
        for ref in req.attachments:
            record = container.store.get_media_record(ref.media_id)
            if record is None:
                raise HTTPException(status_code=404, detail=f"Media not found: {ref.media_id}")
            if (
                record.installation_id is not None and record.installation_id != audit.audit_id
            ) or (record.thread_id is not None and record.thread_id != audit.thread_id):
                raise HTTPException(
                    status_code=403,
                    detail=f"Media {ref.media_id} belongs to a different installation.",
                )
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
            expected_version=audit.session.version,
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
    record_audit_lifecycle_event(
        "homeowner_nudged",
        audit_id=audit_id,
        payload={"custom": bool(req.custom_text and req.custom_text.strip())},
    )
    return {"ok": True}


DEFAULT_ENGINEER_SENDER_NAME = "SiteCheck Engineer"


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
    async with container.orchestrator.lock_for(audit_id):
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
            expected_version=audit.session.version,
            online_phones=container.hub.online_phones(),
        )
        decision_age_s = max(0.0, (decision.at - audit.created_at).total_seconds())

    record_audit_lifecycle_event(
        "audit_decision_submitted",
        audit_id=audit_id,
        choice=req.choice,
        decision_age_s=decision_age_s,
        payload={
            "choice": req.choice,
            "flags_count": len(updated.flags),
            "high_flags_count": sum(1 for f in updated.flags if f.level == "high"),
            "completed_points": updated.checklist.completed_points,
            "total_points": updated.checklist.total_points,
        },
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
            home_tour_status=thread.home_tour_status,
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
    async with container.orchestrator.lock_for(audit_id):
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
            expected_version=audit.session.version,
            online_phones=container.hub.online_phones(),
        )

    record_audit_lifecycle_event(
        "audit_decision_reverted",
        audit_id=audit_id,
        payload={"restored_status": restored_status},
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
            home_tour_status=thread.home_tour_status,
            completed_points=updated.checklist.completed_points,
            total_points=updated.checklist.total_points,
        ),
    )
    return updated


PLATFORM_WS_SESSION_CHECK_INTERVAL_SECONDS = 15.0


def _extract_ws_session_token(websocket: WebSocket, token: str | None = None) -> str | None:
    """Extract the backoffice session token using the same precedence as validate_backoffice_ws_user."""
    from app.deps import AUTH_COOKIE_NAME

    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        raw = auth_header[7:].strip()
        if raw:
            return raw
    cookie_token = (websocket.cookies.get(AUTH_COOKIE_NAME) or "").strip()
    if cookie_token:
        return cookie_token
    query_token = (token or "").strip()
    if query_token:
        return query_token
    return None


@router.websocket("/ws/platform")
async def platform_websocket(
    websocket: WebSocket,
    audit_id: str | None = Query(default=None),
    token: str | None = Query(default=None),
    container: AppContainer = Depends(get_ws_container),
) -> None:
    """Live server-push WebSocket for the Auditor / Installer Platform App."""
    import asyncio

    from app.ws.hub import WS_CLOSE_SESSION_INVALID

    authorized, _user = validate_backoffice_ws_user(websocket, container, token=token)
    session_id: str | None = None
    user_id: str | None = None
    session_expires_at = None
    session_validator = None

    if authorized and container.settings.auth_required:
        raw_token = _extract_ws_session_token(websocket, token=token)
        validated = container.store.validate_user_session(raw_token) if raw_token else None
        if validated is None:
            authorized = False
        else:
            session_user, session_record = validated
            session_id = session_record.session_id
            user_id = session_user.user_id
            session_expires_at = session_record.expires_at

            def _validate_ws_session() -> bool:
                if not container.settings.auth_required:
                    return True
                still_ok, _ = validate_backoffice_ws_user(websocket, container, token=token)
                return still_ok

            session_validator = _validate_ws_session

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
        await websocket.close(code=WS_CLOSE_SESSION_INVALID)
        return

    await container.hub.connect_platform(
        websocket,
        audit_id=audit_id,
        session_id=session_id,
        user_id=user_id,
        expires_at=session_expires_at,
        session_validator=session_validator,
    )
    try:
        while True:
            if container.settings.auth_required:
                check_interval = max(0.05, float(PLATFORM_WS_SESSION_CHECK_INTERVAL_SECONDS))
                wait_timeout = check_interval
                if session_expires_at is not None:
                    remaining = (session_expires_at - utc_now()).total_seconds()
                    if remaining <= 0:
                        await container.hub.validate_platform_socket(
                            websocket,
                            reason="Session expired. Please sign in again.",
                        )
                        break
                    wait_timeout = min(check_interval, max(0.05, remaining))
                try:
                    raw = await asyncio.wait_for(websocket.receive_json(), timeout=wait_timeout)
                except TimeoutError:
                    if not await container.hub.validate_platform_socket(websocket):
                        break
                    continue
                if not await container.hub.validate_platform_socket(websocket):
                    break
            else:
                raw = await websocket.receive_json()

            if isinstance(raw, dict) and raw.get("type") == "ping":
                await container.hub.send_frame(
                    websocket,
                    "pong",
                    {"server_time": utc_now().isoformat().replace("+00:00", "Z")},
                )
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        await container.hub.disconnect_platform(websocket)
