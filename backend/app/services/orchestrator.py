"""Agent loop orchestrator bridging SQLiteStore, LocalObjectStore, WsHub, and SessionAgent."""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from pathlib import Path
from typing import Literal
from uuid import uuid4

from app.agent.interface import AgentResult, SessionAgent
from app.models import (
    AuditAgentState,
    AuditDetail,
    AuditStatus,
    ChatAttachment,
    ChatMessage,
    CreateAuditRequest,
    GeoLocation,
    MessageSender,
    PatchPropertyRequest,
    PropertyLookupRequest,
    PropertyMetadata,
    RequestMoreRequest,
    RoofAnalysis,
    UploadItemPhotoRequest,
    WsAgentTypingPayload,
    WsErrorPayload,
    WsIncomingAuditNotificationPayload,
    WsMessageAckPayload,
    WsMessageReceivedPayload,
    WsMessageStatusPayload,
    WsSendMessagePayload,
    WsThreadUpdatedPayload,
    normalize_phone_number,
    utc_now,
)
from app.services.bulk_visit import apply_item_photo_correction, process_bulk_after_visit
from app.services.home_tour import (
    HOME_TOUR_POINT_ID,
    HOME_TOUR_SKIP_ACK_TEXT,
    build_home_tour_prompt_text,
    has_home_tour_prompt,
    has_home_tour_upload,
    home_tour_quick_replies,
    is_home_tour_skip_reply,
    is_questionnaire_completed,
)
from app.services.property_intel import (
    PropertyEnrichmentResult,
    PropertyIntelProvider,
    recompute_roof_and_solar_metrics,
)
from app.services.voice_memo import VoiceMemoProcessor
from app.store import (
    LocalObjectStore,
    MediaRecord,
    SQLiteStore,
    compute_checklist_summary,
    to_audit_summary,
    to_thread_summary,
)
from app.ws import WsHub

logger = logging.getLogger(__name__)


def _assert_media_belongs_to_audit(record: MediaRecord, audit: AuditDetail) -> None:
    """Reject cross-audit/cross-thread media attachment (IDOR guard)."""
    if record.installation_id is not None and record.installation_id != audit.audit_id:
        raise PermissionError(
            f"Media {record.media_id} belongs to a different installation."
        )
    if record.thread_id is not None and record.thread_id != audit.thread_id:
        raise PermissionError(
            f"Media {record.media_id} belongs to a different thread."
        )


class AgentOrchestrator:
    """Coordinates installation lifecycle events with the pluggable SessionAgent loop."""

    def __init__(
        self,
        *,
        store: SQLiteStore,
        object_store: LocalObjectStore,
        hub: WsHub,
        agent: SessionAgent,
        property_service: PropertyIntelProvider | None = None,
        auto_enrich_property: bool = True,
        voice_processor: VoiceMemoProcessor | None = None,
        auto_transcribe_voice_memos: bool = True,
    ) -> None:
        self._store = store
        self._object_store = object_store
        self._hub = hub
        self._agent = agent
        self._property_service = property_service
        self._auto_enrich_property = auto_enrich_property
        self._voice_processor = voice_processor
        self._auto_transcribe_voice_memos = auto_transcribe_voice_memos
        self._max_audit_locks: int = 512
        self._audit_locks: OrderedDict[str, asyncio.Lock] = OrderedDict()

    @property
    def agent(self) -> SessionAgent:
        return self._agent

    @property
    def voice_processor(self) -> VoiceMemoProcessor | None:
        return self._voice_processor

    def set_agent(self, agent: SessionAgent) -> None:
        """Swap the active SessionAgent implementation at runtime (e.g. Track 2 integration)."""
        self._agent = agent

    def set_property_service(self, service: PropertyIntelProvider | None) -> None:
        """Swap the active PropertyIntelProvider implementation at runtime."""
        self._property_service = service

    def set_voice_processor(self, processor: VoiceMemoProcessor | None) -> None:
        """Swap the active VoiceMemoProcessor implementation at runtime."""
        self._voice_processor = processor

    def lock_for(self, audit_id: str) -> asyncio.Lock:
        """Public per-audit lock used by routes and orchestrator to serialize all state mutations."""
        return self._lock_for(audit_id)

    def _lock_for(self, audit_id: str) -> asyncio.Lock:
        lock = self._audit_locks.get(audit_id)
        if lock is not None:
            self._audit_locks.move_to_end(audit_id)
            return lock
        lock = asyncio.Lock()
        self._audit_locks[audit_id] = lock
        if len(self._audit_locks) > self._max_audit_locks:
            # Evict only oldest idle (unlocked) entries so active locks are never split across instances.
            for candidate_id in list(self._audit_locks.keys()):
                if len(self._audit_locks) <= self._max_audit_locks:
                    break
                if candidate_id == audit_id:
                    continue
                if not self._audit_locks[candidate_id].locked():
                    self._audit_locks.pop(candidate_id, None)
        return lock

    def _persist_enrichment_result(
        self,
        enrichment: PropertyEnrichmentResult,
        *,
        installation_id: str | None = None,
        thread_id: str | None = None,
    ) -> PropertyMetadata:
        meta = enrichment.metadata.model_copy(deep=True)
        if enrichment.imagery_fetch is not None and meta.imagery is not None:
            stored = self._object_store.put_bytes(
                enrichment.imagery_fetch.image_bytes,
                mime_type=enrichment.imagery_fetch.mime_type,
                original_filename=enrichment.imagery_fetch.filename,
            )
            record = self._store.save_media_record(
                media_id=stored.media_id,
                installation_id=installation_id,
                thread_id=thread_id,
                uploaded_by="agent",
                kind=stored.kind,
                role="reference_example",
                original_filename=stored.original_filename,
                mime_type=stored.mime_type,
                storage_key=stored.storage_key,
                thumbnail_key=stored.thumbnail_key,
                size_bytes=stored.size_bytes,
                width=stored.width,
                height=stored.height,
                sha256=stored.sha256,
            )
            upload_resp = record.to_upload_response()
            meta.imagery.media_id = upload_resp.media_id
            meta.imagery.image_url = upload_resp.url
            meta.imagery.thumbnail_url = upload_resp.thumbnail_url
        return recompute_roof_and_solar_metrics(meta)

    async def lookup_property(self, req: PropertyLookupRequest) -> PropertyMetadata:
        """Run standalone geospatial/satellite/solar lookup before creating an installation."""
        if self._property_service is None:
            return recompute_roof_and_solar_metrics(
                PropertyMetadata(
                    status="failed",
                    errors=["Property intelligence service is not configured."],
                    enriched_at=utc_now(),
                )
            )
        enrichment = await self._property_service.enrich(
            address=req.address,
            latitude=req.latitude,
            longitude=req.longitude,
            roof_pitch_deg=req.roof_pitch_deg,
            flat_footprint_m2=req.flat_footprint_m2,
            fetch_imagery=req.fetch_imagery,
        )
        return self._persist_enrichment_result(enrichment)

    async def enrich_installation_property(
        self,
        audit_id: str,
        *,
        latitude: float | None = None,
        longitude: float | None = None,
        roof_pitch_deg: float | None = None,
        flat_footprint_m2: float | None = None,
        fetch_imagery: bool = True,
    ) -> AuditDetail:
        """Enrich or refresh an installation's geospatial, cadastre, satellite, and solar metadata."""
        async with self._lock_for(audit_id):
            audit = self._store.get_installation(
                audit_id, online_phones=self._hub.online_phones()
            )
            if audit is None:
                raise KeyError(f"Installation not found: {audit_id}")
            if self._property_service is None:
                raise RuntimeError("Property intelligence service is not configured.")

            existing = audit.property_metadata
            resolved_lat = (
                latitude
                if latitude is not None
                else (existing.location.latitude if existing and existing.location else None)
            )
            resolved_lon = (
                longitude
                if longitude is not None
                else (existing.location.longitude if existing and existing.location else None)
            )
            resolved_pitch = (
                roof_pitch_deg
                if roof_pitch_deg is not None
                else (
                    existing.roof.roof_pitch_deg
                    if existing and not existing.roof.pitch_is_assumed
                    else None
                )
            )
            enrichment = await self._property_service.enrich(
                address=audit.address,
                latitude=resolved_lat,
                longitude=resolved_lon,
                roof_pitch_deg=resolved_pitch,
                flat_footprint_m2=flat_footprint_m2,
                fetch_imagery=fetch_imagery,
            )
            meta = self._persist_enrichment_result(
                enrichment,
                installation_id=audit.audit_id,
                thread_id=audit.thread_id,
            )
            audit = self._store.save_installation_state(
                audit_id=audit.audit_id,
                property_metadata=meta,
                online_phones=self._hub.online_phones(),
            )

        await self._hub.broadcast_platform(
            "audit.state_changed",
            {"state": audit.session.model_dump(mode="json")},
            audit_id=audit.audit_id,
        )
        return audit

    async def patch_installation_property(
        self, audit_id: str, req: PatchPropertyRequest
    ) -> AuditDetail:
        """Apply manual property/roof overrides and immediately recompute sloped roof & PV yield."""
        async with self._lock_for(audit_id):
            audit = self._store.get_installation(
                audit_id, online_phones=self._hub.online_phones()
            )
            if audit is None:
                raise KeyError(f"Installation not found: {audit_id}")

            meta = (
                audit.property_metadata.model_copy(deep=True)
                if audit.property_metadata
                else PropertyMetadata(status="partial")
            )
            if req.latitude is not None and req.longitude is not None:
                if meta.location is None:
                    meta.location = GeoLocation(
                        latitude=req.latitude,
                        longitude=req.longitude,
                        formatted_address=audit.address,
                        geocoder_source="installer_override",
                    )
                else:
                    meta.location.latitude = req.latitude
                    meta.location.longitude = req.longitude
            if req.flat_footprint_m2 is not None:
                meta.roof.flat_footprint_m2 = req.flat_footprint_m2
            if req.roof_pitch_deg is not None:
                meta.roof.roof_pitch_deg = req.roof_pitch_deg
                meta.roof.pitch_is_assumed = False
            if req.roof_shape is not None:
                meta.roof.roof_shape = req.roof_shape
            if meta.status == "pending":
                meta.status = "partial"
            meta.enriched_at = utc_now()
            manual_geometry_override = (
                req.flat_footprint_m2 is not None or req.roof_pitch_deg is not None
            )
            meta = recompute_roof_and_solar_metrics(
                meta, prefer_segments=not manual_geometry_override
            )

            audit = self._store.save_installation_state(
                audit_id=audit.audit_id,
                property_metadata=meta,
                online_phones=self._hub.online_phones(),
            )

        await self._hub.broadcast_platform(
            "audit.state_changed",
            {"state": audit.session.model_dump(mode="json")},
            audit_id=audit.audit_id,
        )
        return audit

    async def start_audit(self, req: CreateAuditRequest) -> AuditDetail:
        """Create a new installation, enrich property/roof intelligence, and start SessionAgent."""
        online = self._hub.online_phones()
        initial_property: PropertyMetadata | None = None
        if (
            req.latitude is not None and req.longitude is not None
        ) or req.roof_pitch_deg is not None:
            initial_property = recompute_roof_and_solar_metrics(
                PropertyMetadata(
                    status="pending",
                    location=(
                        GeoLocation(
                            latitude=req.latitude,
                            longitude=req.longitude,
                            formatted_address=req.address,
                            geocoder_source="provided",
                        )
                        if req.latitude is not None and req.longitude is not None
                        else None
                    ),
                    roof=RoofAnalysis(
                        roof_pitch_deg=req.roof_pitch_deg,
                        pitch_is_assumed=req.roof_pitch_deg is None,
                    ),
                )
            )

        if req.mode == "bulk_upload":
            candidate_media_ids: list[str] = []
            if req.bulk_audio_media_id:
                candidate_media_ids.append(req.bulk_audio_media_id)
            candidate_media_ids.extend(req.bulk_photo_media_ids)
            for mid in candidate_media_ids:
                rec = self._store.get_media_record(mid)
                if rec is not None and (
                    rec.installation_id is not None or rec.thread_id is not None
                ):
                    raise PermissionError(
                        f"Media {rec.media_id} already belongs to a different installation."
                    )

        audit = self._store.create_installation(
            homeowner_phone=req.homeowner_phone,
            homeowner_name=req.homeowner_name,
            address=req.address,
            checklist_template_id=req.checklist_template_id,
            mode=req.mode,
            installer_name=req.installer_name,
            initial_note=req.initial_note,
            property_metadata=initial_property,
            online_phones=online,
        )

        async with self._lock_for(audit.audit_id):
            if (
                req.enrich_property
                and self._auto_enrich_property
                and self._property_service is not None
            ):
                try:
                    enrichment = await self._property_service.enrich(
                        address=audit.address,
                        latitude=req.latitude,
                        longitude=req.longitude,
                        roof_pitch_deg=req.roof_pitch_deg,
                        fetch_imagery=True,
                    )
                    meta = self._persist_enrichment_result(
                        enrichment,
                        installation_id=audit.audit_id,
                        thread_id=audit.thread_id,
                    )
                    audit = self._store.save_installation_state(
                        audit_id=audit.audit_id,
                        property_metadata=meta,
                        bump_version=False,
                        online_phones=self._hub.online_phones(),
                    )
                except Exception as exc:
                    logger.warning(
                        "Property enrichment failed during start_audit %s: %s",
                        audit.audit_id,
                        exc,
                    )

            outbound_messages: list[ChatMessage] = []
            if req.mode == "bulk_upload":
                try:
                    attach_ids: list[str] = []
                    audio_item = None
                    if req.bulk_audio_media_id:
                        rec = self._store.get_media_record(req.bulk_audio_media_id)
                        if rec is not None and self._object_store.exists(rec.storage_key):
                            audio_item = (rec, self._object_store.resolve_path(rec.storage_key))
                            attach_ids.append(rec.media_id)

                    photo_items = []
                    for pid_media in req.bulk_photo_media_ids:
                        rec = self._store.get_media_record(pid_media)
                        if rec is not None and self._object_store.exists(rec.storage_key):
                            photo_items.append(
                                (rec, self._object_store.resolve_path(rec.storage_key))
                            )
                            attach_ids.append(rec.media_id)

                    if attach_ids:
                        self._store.attach_media_to_installation(
                            attach_ids, audit.audit_id, audit.thread_id
                        )

                    bulk_use_llm = bool(getattr(self._agent, "use_llm", False))
                    allow_tavily = bool(getattr(self._agent, "allow_live_tavily", False))
                    bulk_res = await process_bulk_after_visit(
                        audit=audit,
                        audio_item=audio_item,
                        photo_items=photo_items,
                        voice_processor=self._voice_processor,
                        store=self._store,
                        use_llm=bulk_use_llm,
                        allow_live_tavily=allow_tavily,
                    )

                    next_checklist = audit.checklist.model_copy(deep=True)
                    for pid, pcheck in bulk_res.updated_points.items():
                        next_checklist.points[pid] = pcheck
                        if pid not in next_checklist.ordered_point_ids:
                            next_checklist.ordered_point_ids.append(pid)
                    next_checklist.total_points = len(next_checklist.points)
                    next_checklist.completed_points = sum(
                        1 for p in next_checklist.points.values() if p.verdict == "complete"
                    )

                    audit = self._store.save_installation_state(
                        audit_id=audit.audit_id,
                        status="submitted",
                        checklist=next_checklist,
                        agent_state=bulk_res.agent_state,
                        flags=bulk_res.flags,
                        online_phones=self._hub.online_phones(),
                    )
                except Exception as exc:
                    logger.exception("Bulk after-visit upload processing failed for %s", audit.audit_id)
                    err_agent = audit.session.agent.model_copy(
                        update={
                            "state": "error",
                            "status_detail": "Failed to process bulk after-visit upload.",
                            "last_error": str(exc),
                        }
                    )
                    audit = self._store.save_installation_state(
                        audit_id=audit.audit_id,
                        agent_state=err_agent,
                        online_phones=self._hub.online_phones(),
                    )
            else:
                try:
                    result = await self._agent.start_session(audit)
                    result = await self._enrich_outbound_with_voice(audit, result)
                    audit, outbound_messages = self._apply_agent_result(
                        audit,
                        result,
                        default_status=None,
                    )
                except Exception as exc:  # pragma: no cover - defensive agent isolation
                    logger.exception("Agent start_session failed for %s", audit.audit_id)
                    err_agent = audit.session.agent.model_copy(
                        update={
                            "state": "error",
                            "status_detail": "Failed to start agent session.",
                            "last_error": str(exc),
                        }
                    )
                    audit = self._store.save_installation_state(
                        audit_id=audit.audit_id,
                        agent_state=err_agent,
                        online_phones=self._hub.online_phones(),
                    )

        if req.mode != "bulk_upload":
            installer_company = self._store.get_installer_name(audit.audit_id)
            thread = to_thread_summary(audit, installer_company=installer_company)
            await self._hub.send_to_phone(
                audit.homeowner_phone,
                "notification.incoming_audit",
                WsIncomingAuditNotificationPayload(
                    thread=thread,
                    title="New SiteCheck Request",
                    body=f"{thread.installer_company} started a site check for {audit.address}.",
                ),
            )
            for msg in outbound_messages:
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "message.received",
                    WsMessageReceivedPayload(message=msg),
                )
        elif is_questionnaire_completed(audit):
            prompted = await self.maybe_prompt_home_tour_video(
                audit.audit_id, send_incoming_notification=True
            )
            if prompted is not None:
                audit = prompted

        await self._hub.broadcast_platform(
            "audit.created",
            {"audit": to_audit_summary(audit).model_dump(mode="json")},
            audit_id=audit.audit_id,
        )
        return audit

    async def maybe_prompt_home_tour_video(
        self,
        audit_id: str,
        *,
        send_incoming_notification: bool = False,
    ) -> AuditDetail | None:
        """Ask the homeowner for an optional POV home tour video once all questionnaires are completed."""
        prompt_msg: ChatMessage | None = None
        async with self._lock_for(audit_id):
            audit = self._store.get_installation(
                audit_id, online_phones=self._hub.online_phones()
            )
            if audit is None:
                return None
            if not is_questionnaire_completed(audit):
                return None
            if has_home_tour_prompt(audit) or has_home_tour_upload(audit):
                return None

            prompt_text = build_home_tour_prompt_text(audit.homeowner_name, audit.address)
            attachments: list[ChatAttachment] = []
            if self._voice_processor is not None:
                try:
                    voice_att = await self._voice_processor.synthesize_agent_voice(
                        prompt_text,
                        audit_id=audit.audit_id,
                        thread_id=audit.thread_id,
                    )
                    if voice_att is not None:
                        attachments.append(voice_att)
                except Exception as exc:
                    logger.warning("TTS skipped for home tour prompt on %s: %s", audit_id, exc)

            is_online = self._hub.is_online(audit.homeowner_phone)
            prompt_msg = ChatMessage(
                message_id=f"msg_{uuid4().hex[:12]}",
                thread_id=audit.thread_id,
                audit_id=audit.audit_id,
                sender=MessageSender(role="agent", name="SiteCheck Assistant"),
                text=prompt_text,
                attachments=attachments,
                point_id=HOME_TOUR_POINT_ID,
                delivery_status="delivered" if is_online else "sent",
                quick_replies=home_tour_quick_replies(),
                created_at=utc_now(),
            )
            self._store.add_message(prompt_msg)
            audit = self._store.save_installation_state(
                audit_id=audit.audit_id,
                unread_delta=1,
                bump_version=False,
                online_phones=self._hub.online_phones(),
            )

        assert prompt_msg is not None
        installer_company = self._store.get_installer_name(audit.audit_id)
        thread = to_thread_summary(audit, installer_company=installer_company)
        if send_incoming_notification:
            await self._hub.send_to_phone(
                audit.homeowner_phone,
                "notification.incoming_audit",
                WsIncomingAuditNotificationPayload(
                    thread=thread,
                    title="Optional POV Home Tour Video",
                    body=(
                        f"All site-check questionnaires for {audit.address} are complete. "
                        "If possible, please upload a POV video of your installation room."
                    ),
                ),
            )
        await self._hub.send_to_phone(
            audit.homeowner_phone,
            "message.received",
            WsMessageReceivedPayload(message=prompt_msg),
        )
        await self._hub.send_to_phone(
            audit.homeowner_phone,
            "thread.updated",
            WsThreadUpdatedPayload(
                thread_id=audit.thread_id,
                status=thread.status,
                home_tour_status=thread.home_tour_status,
                completed_points=audit.checklist.completed_points,
                total_points=audit.checklist.total_points,
            ),
        )
        await self._hub.broadcast_platform(
            "audit.message_added",
            {"audit_id": audit.audit_id, "message": prompt_msg.model_dump(mode="json")},
            audit_id=audit.audit_id,
        )
        await self._hub.broadcast_platform(
            "audit.state_changed",
            {"state": audit.session.model_dump(mode="json")},
            audit_id=audit.audit_id,
        )
        return audit

    async def handle_homeowner_message(
        self,
        *,
        phone_number: str,
        payload: WsSendMessagePayload,
    ) -> ChatMessage:
        """Persist a homeowner message, ack it, and run one turn of the agent loop."""
        normalized_phone = normalize_phone_number(phone_number)
        audit = self._store.get_installation_by_thread(
            payload.thread_id, online_phones=self._hub.online_phones()
        )
        if audit is None:
            raise LookupError(f"Unknown thread: {payload.thread_id}")
        if audit.homeowner_phone != normalized_phone:
            raise PermissionError("Thread does not belong to this homeowner phone.")

        async with self._lock_for(audit.audit_id):
            # Re-read under lock to ensure latest state.
            audit = self._store.get_installation(
                audit.audit_id, online_phones=self._hub.online_phones()
            )
            assert audit is not None

            attachments: list[ChatAttachment] = []
            media_paths: list[Path] = []
            media_ids: list[str] = []
            audio_media_ids: list[str] = []
            for ref in payload.attachments:
                record = self._store.get_media_record(ref.media_id)
                if record is None:
                    raise LookupError(f"Unknown media_id: {ref.media_id}")
                _assert_media_belongs_to_audit(record, audit)
                resolved_role = record.role or (
                    "homeowner_photo"
                    if record.kind == "image"
                    else ("homeowner_voice" if record.kind == "audio" else None)
                )
                existing_trn = (
                    self._store.get_voice_transcription_by_media(record.media_id)
                    if record.kind == "audio"
                    else None
                )
                attachments.append(
                    record.to_chat_attachment(
                        caption=ref.caption,
                        role=resolved_role,
                        transcript=(
                            existing_trn.text
                            if existing_trn and existing_trn.status == "completed"
                            else None
                        ),
                        transcription_status=existing_trn.status if existing_trn else None,
                    )
                )
                media_ids.append(record.media_id)
                if record.kind == "audio":
                    audio_media_ids.append(record.media_id)
                if self._object_store.exists(record.storage_key):
                    media_paths.append(self._object_store.resolve_path(record.storage_key))

            if media_ids:
                self._store.attach_media_to_installation(
                    media_ids, audit.audit_id, audit.thread_id
                )

            has_audio = bool(audio_media_ids)
            has_image = any(a.kind == "image" for a in attachments)
            now = utc_now()
            delivery_status: Literal["sent", "processing"] = (
                "processing" if attachments else "sent"
            )
            homeowner = self._store.get_homeowner_by_phone(normalized_phone)
            sender_name = (
                audit.homeowner_name
                or (homeowner.display_name if homeowner and homeowner.display_name else None)
                or f"Homeowner {normalized_phone[-4:]}"
            )
            was_paused = audit.session.agent.state == "paused"
            is_home_tour_skip = (
                is_questionnaire_completed(audit)
                and is_home_tour_skip_reply(payload.text)
                and not attachments
                and not has_home_tour_upload(audit)
                and not was_paused
            )

            homeowner_msg = ChatMessage(
                message_id=f"msg_{uuid4().hex[:12]}",
                client_msg_id=payload.client_msg_id,
                thread_id=audit.thread_id,
                audit_id=audit.audit_id,
                sender=MessageSender(role="homeowner", name=sender_name),
                text=payload.text,
                attachments=attachments,
                point_id=(
                    HOME_TOUR_POINT_ID
                    if is_home_tour_skip
                    else audit.session.agent.current_point_id
                ),
                reply_to_message_id=payload.reply_to_message_id,
                delivery_status=delivery_status,
                created_at=now,
            )
            self._store.add_message(homeowner_msg)

            # Intercept optional home tour video skip once all questionnaires are complete.
            if is_home_tour_skip:
                ack_msg = ChatMessage(
                    message_id=f"msg_{uuid4().hex[:12]}",
                    thread_id=audit.thread_id,
                    audit_id=audit.audit_id,
                    sender=MessageSender(role="agent", name="SiteCheck Assistant"),
                    text=HOME_TOUR_SKIP_ACK_TEXT,
                    attachments=[],
                    point_id=HOME_TOUR_POINT_ID,
                    delivery_status="delivered" if self._hub.is_online(audit.homeowner_phone) else "sent",
                    created_at=utc_now(),
                )
                self._store.update_message_status(homeowner_msg.message_id, "read")
                self._store.add_message(ack_msg)
                audit = self._store.save_installation_state(
                    audit_id=audit.audit_id,
                    online_phones=self._hub.online_phones(),
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "message.ack",
                    WsMessageAckPayload(
                        client_msg_id=payload.client_msg_id,
                        message_id=homeowner_msg.message_id,
                        thread_id=audit.thread_id,
                        delivery_status="sent",
                    ),
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "message.status",
                    WsMessageStatusPayload(
                        thread_id=audit.thread_id,
                        message_id=homeowner_msg.message_id,
                        delivery_status="read",
                    ),
                )
                await self._hub.broadcast_platform(
                    "audit.message_added",
                    {"audit_id": audit.audit_id, "message": homeowner_msg.model_dump(mode="json")},
                    audit_id=audit.audit_id,
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "message.received",
                    WsMessageReceivedPayload(message=ack_msg),
                )
                await self._hub.broadcast_platform(
                    "audit.message_added",
                    {"audit_id": audit.audit_id, "message": ack_msg.model_dump(mode="json")},
                    audit_id=audit.audit_id,
                )
                await self._hub.broadcast_platform(
                    "audit.state_changed",
                    {"state": audit.session.model_dump(mode="json")},
                    audit_id=audit.audit_id,
                )
                thread = to_thread_summary(
                    audit, installer_company=self._store.get_installer_name(audit.audit_id)
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "thread.updated",
                    WsThreadUpdatedPayload(
                        thread_id=audit.thread_id,
                        status=thread.status,
                        home_tour_status=thread.home_tour_status,
                        completed_points=audit.checklist.completed_points,
                        total_points=audit.checklist.total_points,
                    ),
                )
                return homeowner_msg

            # Intercept homeowner Accept / Reject replies to a scheduled call before running the checklist AI agent
            # (unless the installer explicitly paused automation to handle the thread manually).
            normalized_reply = (payload.text or "").strip().lower()
            is_call_accept = normalized_reply in {
                "accept scheduled call",
                "accept call",
                "accept",
            } and audit.status in ("call", "call_rejected")
            is_call_reject = normalized_reply in {
                "reject scheduled call",
                "reject call",
                "decline scheduled call",
                "reject",
            } and audit.status in ("call", "call_confirmed")

            if (is_call_accept or is_call_reject) and not was_paused:
                call_next_status: AuditStatus = (
                    "call_confirmed" if is_call_accept else "call_rejected"
                )
                call_agent_state: AuditAgentState = audit.session.agent.model_copy(
                    update={
                        "state": "completed" if is_call_accept else "awaiting_followup",
                        "status_detail": (
                            "Homeowner accepted scheduled call (tomorrow 9:00 AM–12:00 PM)."
                            if is_call_accept
                            else "Homeowner rejected scheduled call — rescheduling needed."
                        ),
                        "last_turn_at": now,
                    }
                )
                reply_text = (
                    "Thank you for confirming. Our engineer will call you tomorrow between "
                    "9:00 AM and 12:00 PM as scheduled."
                    if is_call_accept
                    else "Understood — we have noted that tomorrow's 9:00 AM–12:00 PM window "
                    "does not work for you. Our team has been notified and will reach out to "
                    "arrange a more convenient time."
                )
                ack_msg = ChatMessage(
                    message_id=f"msg_{uuid4().hex[:12]}",
                    thread_id=audit.thread_id,
                    audit_id=audit.audit_id,
                    sender=MessageSender(role="installer", name="SiteCheck Engineer"),
                    text=reply_text,
                    attachments=[],
                    delivery_status="delivered" if self._hub.is_online(audit.homeowner_phone) else "sent",
                    created_at=utc_now(),
                )
                self._store.update_message_status(homeowner_msg.message_id, "read")
                self._store.add_message(ack_msg)
                audit = self._store.save_installation_state(
                    audit_id=audit.audit_id,
                    status=call_next_status,
                    agent_state=call_agent_state,
                    online_phones=self._hub.online_phones(),
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "message.ack",
                    WsMessageAckPayload(
                        client_msg_id=payload.client_msg_id,
                        message_id=homeowner_msg.message_id,
                        thread_id=audit.thread_id,
                        delivery_status="sent",
                    ),
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "message.status",
                    WsMessageStatusPayload(
                        thread_id=audit.thread_id,
                        message_id=homeowner_msg.message_id,
                        delivery_status="read",
                    ),
                )
                await self._hub.broadcast_platform(
                    "audit.message_added",
                    {"audit_id": audit.audit_id, "message": homeowner_msg.model_dump(mode="json")},
                    audit_id=audit.audit_id,
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "message.received",
                    WsMessageReceivedPayload(message=ack_msg),
                )
                await self._hub.broadcast_platform(
                    "audit.message_added",
                    {"audit_id": audit.audit_id, "message": ack_msg.model_dump(mode="json")},
                    audit_id=audit.audit_id,
                )
                await self._hub.broadcast_platform(
                    "audit.state_changed",
                    {"state": audit.session.model_dump(mode="json")},
                    audit_id=audit.audit_id,
                )
                thread = to_thread_summary(
                    audit, installer_company=self._store.get_installer_name(audit.audit_id)
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "thread.updated",
                    WsThreadUpdatedPayload(
                        thread_id=audit.thread_id,
                        status=thread.status,
                        home_tour_status=thread.home_tour_status,
                        completed_points=audit.checklist.completed_points,
                        total_points=audit.checklist.total_points,
                    ),
                )
                return homeowner_msg

            next_status: AuditStatus = (
                "in_progress"
                if audit.status in ("pending_contact", "more_requested")
                else audit.status
            )
            if has_audio and has_image:
                analyzing_detail = "Transcribing voice memo and analyzing photo..."
                typing_hint = "Transcribing voice memo..."
            elif has_audio:
                analyzing_detail = "Transcribing homeowner voice memo..."
                typing_hint = "Transcribing voice memo..."
            elif has_image:
                analyzing_detail = "Analyzing uploaded photo and message..."
                typing_hint = "Analyzing photo..."
            else:
                analyzing_detail = "Analyzing homeowner response..."
                typing_hint = "Updating checklist..."

            next_agent: AuditAgentState = audit.session.agent.model_copy(
                update={
                    "state": "paused" if was_paused else "analyzing_input",
                    "status_detail": (
                        audit.session.agent.status_detail if was_paused else analyzing_detail
                    ),
                    "last_turn_at": now,
                }
            )
            audit = self._store.save_installation_state(
                audit_id=audit.audit_id,
                status=next_status,
                agent_state=next_agent,
                online_phones=self._hub.online_phones(),
            )

            await self._hub.send_to_phone(
                audit.homeowner_phone,
                "message.ack",
                WsMessageAckPayload(
                    client_msg_id=payload.client_msg_id,
                    message_id=homeowner_msg.message_id,
                    thread_id=audit.thread_id,
                    delivery_status=delivery_status,
                ),
            )
            await self._hub.broadcast_platform(
                "audit.message_added",
                {"audit_id": audit.audit_id, "message": homeowner_msg.model_dump(mode="json")},
                audit_id=audit.audit_id,
            )
            await self._hub.broadcast_platform(
                "audit.state_changed",
                {"state": audit.session.model_dump(mode="json")},
                audit_id=audit.audit_id,
            )

            # Transcribe any homeowner voice memo attachments via Gradium and persist in SQLite.
            if (
                has_audio
                and self._voice_processor is not None
                and self._auto_transcribe_voice_memos
            ):
                if not was_paused:
                    await self._hub.send_to_phone(
                        audit.homeowner_phone,
                        "agent.typing",
                        WsAgentTypingPayload(
                            thread_id=audit.thread_id,
                            is_typing=True,
                            status_hint=typing_hint,
                        ),
                    )
                transcriptions = []
                for audio_media_id in audio_media_ids:
                    trn = await self._voice_processor.transcribe_media(
                        audio_media_id,
                        message_id=homeowner_msg.message_id,
                        audit_id=audit.audit_id,
                        thread_id=audit.thread_id,
                    )
                    transcriptions.append(trn)

                refreshed_msg = self._store.get_message(homeowner_msg.message_id)
                if refreshed_msg is not None:
                    homeowner_msg = refreshed_msg
                refreshed_audit = self._store.get_installation(
                    audit.audit_id, online_phones=self._hub.online_phones()
                )
                if refreshed_audit is not None:
                    audit = refreshed_audit

                if any(t.status == "completed" for t in transcriptions):
                    # Sync transcript onto the homeowner's chat bubble (merged in-place by message_id).
                    await self._hub.send_to_phone(
                        audit.homeowner_phone,
                        "message.received",
                        WsMessageReceivedPayload(message=homeowner_msg),
                    )
                for trn in transcriptions:
                    await self._hub.broadcast_platform(
                        "voice.transcription_updated",
                        {
                            "audit_id": audit.audit_id,
                            "thread_id": audit.thread_id,
                            "message_id": homeowner_msg.message_id,
                            "transcription": trn.model_dump(mode="json"),
                            "message": homeowner_msg.model_dump(mode="json"),
                        },
                        audit_id=audit.audit_id,
                    )

            if was_paused:
                self._store.update_message_status(homeowner_msg.message_id, "delivered")
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "message.status",
                    WsMessageStatusPayload(
                        thread_id=audit.thread_id,
                        message_id=homeowner_msg.message_id,
                        delivery_status="delivered",
                    ),
                )
                return homeowner_msg

            if not (has_audio and self._voice_processor is not None and self._auto_transcribe_voice_memos):
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "agent.typing",
                    WsAgentTypingPayload(
                        thread_id=audit.thread_id,
                        is_typing=True,
                        status_hint=typing_hint,
                    ),
                )

            try:
                result = await self._agent.handle_homeowner_message(
                    audit, homeowner_msg, media_paths
                )
                result = await self._enrich_outbound_with_voice(audit, result)
                prev_status = audit.status
                audit, outbound_messages = self._apply_agent_result(audit, result)

                flags_updated = result.flags is not None
                if (
                    audit.status == "submitted"
                    and prev_status != "submitted"
                    and not flags_updated
                ):
                    finalize_res = await self._agent.finalize(audit)
                    audit = self._store.save_installation_state(
                        audit_id=audit.audit_id,
                        flags=finalize_res.flags,
                        online_phones=self._hub.online_phones(),
                    )
                    flags_updated = True

                self._store.update_message_status(homeowner_msg.message_id, "read")

                photo_verdict: Literal["accepted", "retake_needed"] | None = None
                retake_reason: str | None = None
                if any(a.kind == "image" for a in attachments):
                    retake_requests = [
                        r
                        for pt in result.updated_points.values()
                        for r in pt.retake
                    ]
                    skipped_bad_photo = any(
                        pt.verdict == "skipped"
                        and pt.photo_checks
                        and not any(pc.clear and pc.on_target for pc in pt.photo_checks)
                        for pt in result.updated_points.values()
                    )
                    if result.agent_state == "waiting_retake" or retake_requests:
                        photo_verdict = "retake_needed"
                        retake_reason = (
                            retake_requests[0].reason
                            if retake_requests
                            else result.status_detail
                        )
                    elif skipped_bad_photo:
                        photo_verdict = None
                    else:
                        photo_verdict = "accepted"

                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "agent.typing",
                    WsAgentTypingPayload(thread_id=audit.thread_id, is_typing=False),
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "message.status",
                    WsMessageStatusPayload(
                        thread_id=audit.thread_id,
                        message_id=homeowner_msg.message_id,
                        delivery_status="read",
                        photo_verdict=photo_verdict,
                        reason=retake_reason,
                    ),
                )
                for msg in outbound_messages:
                    await self._hub.send_to_phone(
                        audit.homeowner_phone,
                        "message.received",
                        WsMessageReceivedPayload(message=msg),
                    )
                thread_summary = to_thread_summary(
                    audit, installer_company=self._store.get_installer_name(audit.audit_id)
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "thread.updated",
                    WsThreadUpdatedPayload(
                        thread_id=audit.thread_id,
                        status=thread_summary.status,
                        home_tour_status=thread_summary.home_tour_status,
                        completed_points=audit.checklist.completed_points,
                        total_points=audit.checklist.total_points,
                    ),
                )

                for point_id, point_check in result.updated_points.items():
                    await self._hub.broadcast_platform(
                        "checklist.point_updated",
                        {
                            "audit_id": audit.audit_id,
                            "point_id": point_id,
                            "point_check": point_check.model_dump(mode="json"),
                            "checklist_summary": audit.session.checklist_summary.model_dump(
                                mode="json"
                            ),
                        },
                        audit_id=audit.audit_id,
                    )
                for msg in outbound_messages:
                    await self._hub.broadcast_platform(
                        "audit.message_added",
                        {"audit_id": audit.audit_id, "message": msg.model_dump(mode="json")},
                        audit_id=audit.audit_id,
                    )
                if flags_updated:
                    await self._hub.broadcast_platform(
                        "audit.flags_updated",
                        {
                            "audit_id": audit.audit_id,
                            "flags": [f.model_dump(mode="json") for f in audit.flags],
                        },
                        audit_id=audit.audit_id,
                    )
                await self._hub.broadcast_platform(
                    "audit.state_changed",
                    {"state": audit.session.model_dump(mode="json")},
                    audit_id=audit.audit_id,
                )
            except Exception as exc:
                logger.exception("Agent loop failed on audit %s", audit.audit_id)
                err_agent = audit.session.agent.model_copy(
                    update={
                        "state": "error",
                        "status_detail": "Agent encountered an error processing the message.",
                        "last_error": str(exc),
                    }
                )
                audit = self._store.save_installation_state(
                    audit_id=audit.audit_id,
                    agent_state=err_agent,
                    online_phones=self._hub.online_phones(),
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "agent.typing",
                    WsAgentTypingPayload(thread_id=audit.thread_id, is_typing=False),
                )
                await self._hub.send_to_phone(
                    audit.homeowner_phone,
                    "error",
                    WsErrorPayload(
                        code="AGENT_PROCESSING_ERROR",
                        message="Unable to process your message right now. Please try again.",
                        retryable=True,
                    ),
                )
                await self._hub.broadcast_platform(
                    "audit.state_changed",
                    {"state": audit.session.model_dump(mode="json")},
                    audit_id=audit.audit_id,
                )

            return homeowner_msg

    async def submit_item_photo(
        self,
        audit_id: str,
        item_id: str,
        req: UploadItemPhotoRequest,
    ) -> AuditDetail:
        """Inspect and attach an individual correction photo to a checklist item, or attach installer documentation photos."""
        async with self._lock_for(audit_id):
            audit = self._store.get_installation(
                audit_id, online_phones=self._hub.online_phones()
            )
            if audit is None:
                raise KeyError(f"Installation not found: {audit_id}")

            # Locate item to see whether it belongs to an installer-only point or installer_todo item
            target_point_id: str | None = None
            target_item = None
            for pid, pcheck in audit.checklist.points.items():
                if item_id in pcheck.items:
                    target_point_id = pid
                    target_item = pcheck.items[item_id]
                    break

            is_installer_field = bool(
                (target_point_id and target_point_id.endswith("_installer"))
                or (target_item is not None and target_item.status == "installer_todo")
            )
            if audit.mode != "bulk_upload" and not is_installer_field:
                raise ValueError(
                    "Direct back-office photo upload is only available for bulk upload audits or installer-only fields."
                )

            record = self._store.get_media_record(req.media_id)
            if record is None or not self._object_store.exists(record.storage_key):
                raise LookupError(f"Media not found: {req.media_id}")
            _assert_media_belongs_to_audit(record, audit)
            if record.kind != "image":
                raise ValueError("Only image uploads are supported for item photo corrections.")

            self._store.attach_media_to_installation(
                [record.media_id], audit.audit_id, audit.thread_id
            )

            # Fast direct-attach path for installer-only fields (works in both self-guided and bulk_upload modes)
            if is_installer_field and target_point_id is not None and target_item is not None:
                from app.checklist.schema import default_checklist_items
                from app.models import Evidence

                items_by_id = {it.id: it for it in default_checklist_items()}
                item_meta = items_by_id.get(item_id)

                base_name = record.original_filename or f"{record.media_id}.jpg"
                existing_captions = {
                    att.caption
                    for msg in audit.messages
                    for att in msg.attachments
                    if att.caption and att.media_id != record.media_id
                }
                display_name = (
                    f"{record.media_id[-6:]}_{base_name}"
                    if base_name in existing_captions
                    else base_name
                )

                photo_att = record.to_chat_attachment(
                    caption=display_name,
                    role="homeowner_photo",
                )
                item_title = target_item.title or (item_meta.title if item_meta else item_id)
                point_title = audit.checklist.points[target_point_id].title or target_point_id
                installer_msg = ChatMessage(
                    message_id=f"msg_{uuid4().hex[:12]}",
                    thread_id=audit.thread_id,
                    audit_id=audit.audit_id,
                    sender=MessageSender(role="installer", name="SiteCheck Engineer"),
                    text=f"Uploaded installer photo for {item_title} ({point_title}).",
                    attachments=[photo_att],
                    point_id=target_point_id,
                    delivery_status="read",
                    created_at=utc_now(),
                )
                self._store.add_message(installer_msg)

                next_checklist = audit.checklist.model_copy(deep=True)
                pcheck = next_checklist.points[target_point_id]
                edited = pcheck.items[item_id]

                is_image_item = bool(
                    (item_meta and item_meta.type == "Image")
                    or isinstance(edited.value, list)
                    or "photo" in item_id.lower()
                    or "penetration" in item_id.lower()
                )
                if is_image_item:
                    existing_files = [
                        f for f in (edited.value if isinstance(edited.value, list) else [])
                        if isinstance(f, str)
                    ]
                    if display_name not in existing_files:
                        existing_files.append(display_name)
                    edited.value = existing_files
                    edited.display_value = ", ".join(existing_files)
                else:
                    if edited.value in (None, "", []):
                        edited.value = (req.note or "").strip() or display_name
                    if not edited.display_value:
                        edited.display_value = (req.note or "").strip() or f"Photo attached ({display_name})"

                if req.note is not None and req.note.strip():
                    edited.note = req.note.strip()
                elif edited.note and edited.note.startswith("Installer-only field"):
                    edited.note = None

                edited.status = "complete"
                edited.source = "installer"
                edited.confidence = 1.0
                if not any(ev.type == "photo" and ev.file == display_name for ev in edited.evidence):
                    edited.evidence.append(
                        Evidence(
                            type="photo",
                            file=display_name,
                            quote=(req.note or "").strip() or "Installer documentation photo",
                        )
                    )

                if pcheck.items and all(
                    it.status in ("complete", "not_applicable", "hidden")
                    for it in pcheck.items.values()
                ):
                    pcheck.verdict = "complete"
                    pcheck.missing = []
                    pcheck.retake = []

                summary = compute_checklist_summary(
                    next_checklist.points, max(next_checklist.total_points, len(next_checklist.points))
                )
                next_checklist.total_points = summary.total_points
                next_checklist.completed_points = summary.completed_points

                updated = self._store.save_installation_state(
                    audit_id=audit_id,
                    checklist=next_checklist,
                    online_phones=self._hub.online_phones(),
                )
                await self._hub.broadcast_platform(
                    "audit.message_added",
                    {"audit_id": audit_id, "message": installer_msg.model_dump(mode="json")},
                    audit_id=audit_id,
                )
                await self._hub.broadcast_platform(
                    "checklist.point_updated",
                    {
                        "audit_id": audit_id,
                        "point_id": pcheck.point_id,
                        "point_check": pcheck.model_dump(mode="json"),
                        "checklist_summary": updated.session.checklist_summary.model_dump(mode="json"),
                    },
                    audit_id=audit_id,
                )
                await self._hub.broadcast_platform(
                    "audit.state_changed",
                    {"state": updated.session.model_dump(mode="json")},
                    audit_id=audit_id,
                )
                return updated

            image_path = self._object_store.resolve_path(record.storage_key)

            use_llm = bool(getattr(self._agent, "use_llm", False))
            allow_tavily = bool(getattr(self._agent, "allow_live_tavily", False))
            corr = await apply_item_photo_correction(
                audit=audit,
                item_id=item_id,
                media_record=record,
                image_path=image_path,
                store=self._store,
                note=req.note,
                use_llm=use_llm,
                allow_live_tavily=allow_tavily,
            )

            next_checklist = audit.checklist.model_copy(deep=True)
            for pid, pcheck in corr.updated_points.items():
                next_checklist.points[pid] = pcheck
                if pid not in next_checklist.ordered_point_ids:
                    next_checklist.ordered_point_ids.append(pid)
            summary = compute_checklist_summary(
                next_checklist.points, len(next_checklist.points)
            )
            next_checklist.total_points = summary.total_points
            next_checklist.completed_points = summary.completed_points

            missing_items_count = sum(
                1
                for pc in next_checklist.points.values()
                for it in pc.items.values()
                if it.status in ("needs_more", "conflict", "installer_todo")
            )
            next_agent = audit.session.agent.model_copy(
                update={
                    "status_detail": (
                        f"Correction photo processed ({summary.completed_points}/{summary.total_points} points verified, "
                        f"{missing_items_count} action item(s) remaining)."
                        if missing_items_count > 0
                        else f"All checklist points verified ({summary.completed_points}/{summary.total_points})."
                    ),
                    "last_turn_at": utc_now(),
                }
            )

            updated = self._store.save_installation_state(
                audit_id=audit_id,
                checklist=next_checklist,
                agent_state=next_agent,
                flags=corr.flags,
                online_phones=self._hub.online_phones(),
            )

            await self._hub.broadcast_platform(
                "audit.message_added",
                {"audit_id": audit_id, "message": corr.message.model_dump(mode="json")},
                audit_id=audit_id,
            )
            await self._hub.broadcast_platform(
                "checklist.point_updated",
                {
                    "audit_id": audit_id,
                    "point_id": corr.updated_point.point_id,
                    "point_check": corr.updated_point.model_dump(mode="json"),
                    "checklist_summary": updated.session.checklist_summary.model_dump(
                        mode="json"
                    ),
                },
                audit_id=audit_id,
            )
            await self._hub.broadcast_platform(
                "audit.flags_updated",
                {
                    "audit_id": audit_id,
                    "flags": [f.model_dump(mode="json") for f in updated.flags],
                },
                audit_id=audit_id,
            )
            await self._hub.broadcast_platform(
                "audit.state_changed",
                {"state": updated.session.model_dump(mode="json")},
                audit_id=audit_id,
            )
            should_prompt_after_photo = (
                updated.mode == "bulk_upload" and is_questionnaire_completed(updated)
            )
        if should_prompt_after_photo:
            prompted = await self.maybe_prompt_home_tour_video(
                audit_id, send_incoming_notification=True
            )
            if prompted is not None:
                updated = prompted
        return updated

    async def handle_request_more(
        self, audit_id: str, req: RequestMoreRequest
    ) -> AuditDetail:
        """Reopen specific checklist points and ask the agent to follow up with the homeowner."""
        async with self._lock_for(audit_id):
            audit = self._store.get_installation(
                audit_id, online_phones=self._hub.online_phones()
            )
            if audit is None:
                raise KeyError(f"Installation not found: {audit_id}")

            audit = self._store.save_installation_state(
                audit_id=audit_id,
                status="more_requested",
                requested_point_ids=req.point_ids,
                installer_note=req.note if req.note is not None else audit.installer_note,
                bump_version=False,
                online_phones=self._hub.online_phones(),
            )
            result = await self._agent.handle_request_more(audit, req.point_ids, req.note)
            result = await self._enrich_outbound_with_voice(audit, result)
            audit, outbound_messages = self._apply_agent_result(
                audit, result, default_status="more_requested"
            )

        for msg in outbound_messages:
            await self._hub.send_to_phone(
                audit.homeowner_phone,
                "message.received",
                WsMessageReceivedPayload(message=msg),
            )
            await self._hub.broadcast_platform(
                "audit.message_added",
                {"audit_id": audit.audit_id, "message": msg.model_dump(mode="json")},
                audit_id=audit.audit_id,
            )

        thread_summary = to_thread_summary(
            audit, installer_company=self._store.get_installer_name(audit.audit_id)
        )
        await self._hub.send_to_phone(
            audit.homeowner_phone,
            "thread.updated",
            WsThreadUpdatedPayload(
                thread_id=audit.thread_id,
                status=thread_summary.status,
                home_tour_status=thread_summary.home_tour_status,
                completed_points=audit.checklist.completed_points,
                total_points=audit.checklist.total_points,
            ),
        )
        for point_id, point_check in result.updated_points.items():
            await self._hub.broadcast_platform(
                "checklist.point_updated",
                {
                    "audit_id": audit.audit_id,
                    "point_id": point_id,
                    "point_check": point_check.model_dump(mode="json"),
                    "checklist_summary": audit.session.checklist_summary.model_dump(mode="json"),
                },
                audit_id=audit.audit_id,
            )
        await self._hub.broadcast_platform(
            "audit.state_changed",
            {"state": audit.session.model_dump(mode="json")},
            audit_id=audit.audit_id,
        )
        return audit

    async def finalize_audit(self, audit_id: str) -> AuditDetail:
        """Explicitly run SessionAgent.finalize and persist flags."""
        async with self._lock_for(audit_id):
            audit = self._store.get_installation(
                audit_id, online_phones=self._hub.online_phones()
            )
            if audit is None:
                raise KeyError(f"Installation not found: {audit_id}")
            fin = await self._agent.finalize(audit)
            audit = self._store.save_installation_state(
                audit_id=audit_id,
                flags=fin.flags,
                online_phones=self._hub.online_phones(),
            )
        await self._hub.broadcast_platform(
            "audit.flags_updated",
            {
                "audit_id": audit.audit_id,
                "flags": [f.model_dump(mode="json") for f in audit.flags],
            },
            audit_id=audit.audit_id,
        )
        await self._hub.broadcast_platform(
            "audit.state_changed",
            {"state": audit.session.model_dump(mode="json")},
            audit_id=audit.audit_id,
        )
        return audit

    async def _enrich_outbound_with_voice(
        self,
        audit: AuditDetail,
        result: AgentResult,
    ) -> AgentResult:
        """Attach Gradium TTS voice instruction audio to outbound agent messages."""
        if self._voice_processor is None or not result.outbound_messages:
            return result
        enriched: list[ChatMessage] = []
        for msg in result.outbound_messages:
            has_audio = any(a.kind == "audio" for a in msg.attachments)
            if msg.sender.role == "agent" and msg.text and not has_audio:
                voice_att = await self._voice_processor.synthesize_agent_voice(
                    msg.text,
                    audit_id=audit.audit_id,
                    thread_id=audit.thread_id,
                )
                if voice_att is not None:
                    msg = msg.model_copy(
                        update={"attachments": [voice_att, *msg.attachments]}
                    )
            enriched.append(msg)
        return result.model_copy(update={"outbound_messages": enriched})

    def _apply_agent_result(
        self,
        audit: AuditDetail,
        result: AgentResult,
        *,
        default_status: AuditStatus | None = None,
    ) -> tuple[AuditDetail, list[ChatMessage]]:
        now = utc_now()
        # Re-read the freshest DB snapshot so concurrent installer edits/pauses are never clobbered.
        latest = (
            self._store.get_installation(
                audit.audit_id, online_phones=self._hub.online_phones()
            )
            or audit
        )
        checklist = latest.checklist.model_copy(deep=True)
        for point_id, point_check in result.updated_points.items():
            merged_point = point_check.model_copy(deep=True)
            existing_pt = checklist.points.get(point_id)
            if existing_pt is not None:
                for iid, existing_item in existing_pt.items.items():
                    if existing_item.source == "installer":
                        merged_point.items[iid] = existing_item.model_copy(deep=True)
            checklist.points[point_id] = merged_point
            if point_id not in checklist.ordered_point_ids:
                checklist.ordered_point_ids.append(point_id)

        total_override = result.total_steps if result.total_steps is not None else checklist.total_points
        summary = compute_checklist_summary(checklist.points, total_override)
        checklist.total_points = summary.total_points
        checklist.completed_points = summary.completed_points

        agent_state = latest.session.agent.model_copy(deep=True)
        concurrently_paused = (
            latest.session.agent.state == "paused" and audit.session.agent.state != "paused"
        )
        if not concurrently_paused:
            agent_state.state = result.agent_state
        if result.status_detail is not None and not concurrently_paused:
            agent_state.status_detail = result.status_detail
        if result.current_point_id is not None:
            agent_state.current_point_id = result.current_point_id
        elif result.agent_state in ("ready_for_review", "completed"):
            agent_state.current_point_id = None
        if result.current_point_title is not None:
            agent_state.current_point_title = result.current_point_title
        elif result.agent_state in ("ready_for_review", "completed"):
            agent_state.current_point_title = None
        if result.step_index is not None:
            agent_state.step_index = result.step_index
        if result.total_steps is not None:
            agent_state.total_steps = result.total_steps
        elif checklist.total_points > agent_state.total_steps:
            agent_state.total_steps = checklist.total_points
        if result.attempts_on_current_point is not None:
            agent_state.attempts_on_current_point = result.attempts_on_current_point
        agent_state.last_turn_at = now
        agent_state.last_error = None

        persisted_outbound: list[ChatMessage] = []
        is_online = self._hub.is_online(audit.homeowner_phone)
        for raw_msg in result.outbound_messages:
            msg_id = raw_msg.message_id
            if not msg_id or self._store.message_exists(msg_id):
                msg_id = f"msg_{uuid4().hex[:12]}"
            normalized_msg = raw_msg.model_copy(
                update={
                    "message_id": msg_id,
                    "thread_id": audit.thread_id,
                    "audit_id": audit.audit_id,
                    "delivery_status": "delivered" if is_online else "sent",
                }
            )
            self._store.add_message(normalized_msg)
            persisted_outbound.append(normalized_msg)

        next_status: AuditStatus | None = result.audit_status or default_status
        saved = self._store.save_installation_state(
            audit_id=audit.audit_id,
            status=next_status,
            checklist=checklist,
            agent_state=agent_state,
            flags=result.flags,
            unread_delta=len(persisted_outbound),
            online_phones=self._hub.online_phones(),
        )
        return saved, persisted_outbound
