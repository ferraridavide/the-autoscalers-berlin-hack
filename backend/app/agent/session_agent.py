"""Production SessionAgent implementation (Track 2): deterministic state machine + AI pipeline."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.agent.extract import extract_point_answers
from app.agent.interface import AgentResult, FinalizeResult
from app.agent.judge import judge_point
from app.agent.llm import log_analytics_event
from app.agent.reply import (
    build_advance_reply,
    build_followup_reply,
    build_greeting,
    build_retake_reply,
)
from app.agent.voice import is_audio_file, transcribe_audio
from app.checklist.crosscheck import run_cross_checks
from app.checklist.derive import derive_photo_quality_checkbox
from app.checklist.flags import evaluate_flags, evaluate_flags_async
from app.checklist.points import (
    get_installer_points,
    get_interactive_points,
    get_points_by_id,
    get_points_meta_by_id,
)
from app.checklist.schema import (
    build_mirror_map,
    load_checklist_items,
    mirror_filled_items,
)
from app.models import (
    AuditDetail,
    ChatAttachment,
    ChatMessage,
    ChecklistItem,
    ChecklistPart,
    Evidence,
    FilledItem,
    MessageSender,
    PhotoCheck,
    Point,
    PointCheck,
    QuickReply,
    utc_now,
)
from app.vision.inspector import inspect_photos_parallel
from app.vision.references import build_reference_attachment
from app.telemetry import get_tracer, record_span_exception


class SiteCheckSessionAgent:
    """Checklist-driven SessionAgent implementing the frozen Track 1 <-> Track 2 protocol.

    Design principle: a deterministic state machine always chooses the next point;
    Gemini only inspects photos, extracts structured answers, and assists completeness checks.
    """

    def __init__(
        self,
        *,
        agent_name: str = "SiteCheck Assistant",
        use_llm: bool = True,
        use_vision_cache: bool = True,
        allow_live_tavily: bool = True,
        data_dir: Path | None = None,
    ) -> None:
        self._sender = MessageSender(role="agent", name=agent_name)
        self.use_llm = use_llm
        self.use_vision_cache = use_vision_cache
        self.allow_live_tavily = allow_live_tavily
        self._items: list[ChecklistItem] = load_checklist_items(data_dir)
        self._items_by_id: dict[str, ChecklistItem] = {i.id: i for i in self._items}
        self._mirror_map: dict[str, list[str]] = build_mirror_map(self._items)
        self._points_by_id: dict[str, Point] = get_points_by_id()
        self._points_meta_by_id = get_points_meta_by_id()

    def _msg(
        self,
        audit: AuditDetail,
        text: str,
        *,
        point_id: str | None = None,
        attachments: list[ChatAttachment] | None = None,
        quick_replies: list[QuickReply] | None = None,
    ) -> ChatMessage:
        return ChatMessage(
            message_id=f"msg_{uuid4().hex[:10]}",
            thread_id=audit.thread_id,
            audit_id=audit.audit_id,
            sender=self._sender,
            text=text,
            attachments=attachments or [],
            point_id=point_id,
            delivery_status="delivered",
            quick_replies=quick_replies or [],
            created_at=utc_now(),
        )

    def _point_attachments(self, point_id: str) -> list[ChatAttachment]:
        meta = self._points_meta_by_id.get(point_id)
        if not meta or not meta.reference_image:
            return []
        att = build_reference_attachment(meta.reference_image)
        return [att] if att else []

    def _point_quick_replies(self, point_id: str) -> list[QuickReply]:
        meta = self._points_meta_by_id.get(point_id)
        return list(meta.quick_replies) if meta else []

    def _followup_quick_replies(
        self,
        point: Point,
        point_check: PointCheck,
        point_items: list[ChecklistItem],
    ) -> list[QuickReply]:
        """Choose quick replies that actually answer the remaining missing field(s) on a follow-up turn."""
        # If we're asking for a photo retake or missing photo only, offer a skip option rather than stale text pills.
        if point_check.retake:
            return [QuickReply(id=f"qr_skip_{point.point_id}", label="Skip for now", value="skip")]

        # If a specific Radio/Checkbox item is still missing, generate options directly from that item.
        missing_choice_items = [
            meta
            for meta in point_items
            if meta.required
            and meta.type in ("Radio", "Checkbox")
            and meta.parts
            and (
                meta.id not in point_check.items
                or point_check.items[meta.id].value in (None, "", [])
            )
        ]
        if len(missing_choice_items) == 1:
            target = missing_choice_items[0]
            if target.id == "hp_solar_thermal":
                return [
                    QuickReply(
                        id="qr_st_yes",
                        label="Yes, solar thermal on roof",
                        value="Yes, we have a solar thermal system on the roof.",
                    ),
                    QuickReply(
                        id="qr_st_no",
                        label="No solar thermal",
                        value="No, we do not have a solar thermal system.",
                    ),
                ]
            replies = [
                QuickReply(
                    id=f"qr_{target.id}_{idx}",
                    label=part.text or part.title or part.id,
                    value=part.text or part.title or part.id,
                )
                for idx, part in enumerate(target.parts[:4])
            ]
            if replies:
                return replies

        if any(m.lower().startswith("clear photo") for m in point_check.missing):
            return [QuickReply(id=f"qr_skip_{point.point_id}", label="Skip photo for now", value="skip")]

        return self._point_quick_replies(point.point_id)

    def _items_for_point(self, point: Point) -> list[ChecklistItem]:
        return [self._items_by_id[iid] for iid in point.item_ids if iid in self._items_by_id]

    def _candidate_slots_for_point(self, point: Point) -> list[ChecklistPart]:
        slots: list[ChecklistPart] = []
        for item in self._items_for_point(point):
            if item.type == "Image":
                slots.extend(item.parts)
        return slots

    def _ordered_interactive_points(
        self,
        audit: AuditDetail,
        *,
        not_applicable_blocks: set[str] | None = None,
    ) -> list[Point]:
        ordered_ids = audit.checklist.ordered_point_ids or None
        return get_interactive_points(
            mode=audit.mode,
            ordered_point_ids=ordered_ids,
            not_applicable_blocks=not_applicable_blocks,
        )

    def _collect_point_text(
        self,
        audit: AuditDetail,
        point_id: str,
        current_message: ChatMessage,
        extra_transcript: str = "",
    ) -> str:
        """Gather chronological homeowner messages for this point so multi-turn details combine."""
        parts: list[str] = []
        seen_ids: set[str] = set()
        for m in audit.messages:
            if m.sender.role == "homeowner" and m.point_id == point_id and m.text:
                parts.append(m.text.strip())
                seen_ids.add(m.message_id)
        if current_message.message_id not in seen_ids and current_message.text:
            parts.append(current_message.text.strip())
        if extra_transcript.strip():
            parts.append(extra_transcript.strip())
        return "\n".join(p for p in parts if p)

    def _build_installer_todo_points(self, audit: AuditDetail) -> dict[str, PointCheck]:
        """Pre-populate installer-only points as installer_todo in homeowner mode.

        If 3D LoD2 / LiDAR property enrichment already measured a non-assumed roof pitch,
        pre-fill pv_roof_pitch with derived evidence so planners immediately see the angle.
        """
        if audit.mode != "homeowner":
            return {}
        # If caller explicitly scoped ordered_point_ids without installer points, don't inject extras
        if audit.checklist.ordered_point_ids:
            ordered_set = set(audit.checklist.ordered_point_ids)
            installer_pts = [p for p in get_installer_points() if p.point_id in ordered_set]
        else:
            installer_pts = get_installer_points()

        measured_pitch_item: FilledItem | None = None
        if audit.property_metadata and audit.property_metadata.roof:
            roof = audit.property_metadata.roof
            if roof.roof_pitch_deg is not None and not roof.pitch_is_assumed:
                pitch_meta = self._items_by_id.get("pv_roof_pitch")
                area_bit = (
                    f", sloped area ~{roof.true_roof_area_m2:.1f} m²"
                    if roof.true_roof_area_m2 is not None
                    else ""
                )
                shape_bit = f", shape: {roof.roof_shape}" if roof.roof_shape else ""
                sources_bit = ", ".join(audit.property_metadata.data_sources) or "3D LoD2"
                measured_pitch_item = FilledItem(
                    item_id="pv_roof_pitch",
                    title=pitch_meta.title if pitch_meta else "Roof pitch",
                    value=f"{roof.roof_pitch_deg:.1f}°",
                    display_value=f"{roof.roof_pitch_deg:.1f}° (3D aerial estimate)",
                    confidence=0.85,
                    evidence=[
                        Evidence(
                            type="derived",
                            quote=(
                                f"Measured roof pitch {roof.roof_pitch_deg:.1f}°{area_bit}"
                                f"{shape_bit} ({sources_bit})"
                            ),
                        )
                    ],
                    status="complete",
                    source="ai",
                    note="Pre-filled from 3D LoD2 / aerial roof geometry (planning estimate; verify on site).",
                )

        result: dict[str, PointCheck] = {}
        for pt in installer_pts:
            if pt.point_id in audit.checklist.points:
                continue
            items_map: dict[str, FilledItem] = {}
            for iid in pt.item_ids:
                if iid == "pv_roof_pitch" and measured_pitch_item is not None:
                    items_map[iid] = measured_pitch_item
                    continue
                meta = self._items_by_id.get(iid)
                items_map[iid] = FilledItem(
                    item_id=iid,
                    title=meta.title if meta else iid,
                    value=None,
                    status="installer_todo",
                    source="ai",
                    note="Installer-only field — never asked of homeowner for safety.",
                )
            all_prefilled = bool(items_map) and all(
                it.status == "complete" for it in items_map.values()
            )
            result[pt.point_id] = PointCheck(
                point_id=pt.point_id,
                title=pt.title,
                verdict="complete" if all_prefilled else "skipped",
                missing=[] if all_prefilled else ["Installer technical verification needed"],
                items=items_map,
                attempts=0,
            )
        return result

    def _apply_mirroring_and_photo_quality(
        self,
        all_points: dict[str, PointCheck],
    ) -> dict[str, PointCheck]:
        """Mirror duplicate items across blocks and update derived photo-quality summary."""
        updated = {pid: pc.model_copy(deep=True) for pid, pc in all_points.items()}
        flat_items: dict[str, FilledItem] = {}
        all_photos: list[PhotoCheck] = []

        for pc in updated.values():
            flat_items.update(pc.items)
            all_photos.extend(pc.photo_checks)

        # Derive overall photo quality checkbox if grid_technical_installer exists
        if "grid_technical_installer" in updated and all_photos:
            pq_item = derive_photo_quality_checkbox(all_photos)
            updated["grid_technical_installer"].items["grid_pv_photo_quality"] = pq_item
            flat_items["grid_pv_photo_quality"] = pq_item

        from app.checklist.schema import apply_mirrored_items_to_points

        mirrored = mirror_filled_items(flat_items, self._items_by_id, self._mirror_map)
        apply_mirrored_items_to_points(updated, mirrored, self._points_by_id, self._mirror_map)
        return updated

    def _find_next_point(
        self,
        audit: AuditDetail,
        all_points: dict[str, PointCheck],
        current_point_id: str,
        *,
        na_blocks: set[str],
    ) -> tuple[Point | None, int, int]:
        """Deterministically pick the next unfinished interactive point."""
        # If in follow-up mode (more_requested), walk requested_point_ids first
        if audit.status == "more_requested" and audit.requested_point_ids:
            req_points = [
                self._points_by_id[pid]
                for pid in audit.requested_point_ids
                if pid in self._points_by_id
            ]
            total = len(req_points)
            for idx, pt in enumerate(req_points, start=1):
                if pt.point_id == current_point_id:
                    continue
                pc = all_points.get(pt.point_id)
                if pc is None or pc.verdict == "needs_more":
                    return pt, idx, total
            return None, total, total

        interactive = self._ordered_interactive_points(audit, not_applicable_blocks=na_blocks)
        total = len(interactive)
        done_verdicts = {"complete", "conflict", "skipped"}

        # First look after current_point_id, then wrap around for any earlier unfinished points
        ids = [p.point_id for p in interactive]
        start_pos = ids.index(current_point_id) + 1 if current_point_id in ids else 0
        search_order = list(range(start_pos, total)) + list(range(0, start_pos))

        for pos in search_order:
            pt = interactive[pos]
            pc = all_points.get(pt.point_id)
            if pc is None or pc.verdict not in done_verdicts:
                return pt, pos + 1, total

        return None, total, total

    async def start_session(self, audit: AuditDetail) -> AgentResult:
        """Start an audit session: send greeting + first point prompt + optional reference image."""
        tracer = get_tracer("app.agent.session_agent")
        with tracer.start_as_current_span("agent.start_session") as span:
            span.set_attribute("audit.id", audit.audit_id)
            span.set_attribute("audit.mode", audit.mode)
            try:
                result = await self._start_session_inner(audit)
                if result.current_point_id:
                    span.set_attribute("point.id", result.current_point_id)
                span.set_attribute("steps.total", result.total_steps)
                span.set_attribute("audit.status", result.audit_status)
                return result
            except Exception as exc:
                record_span_exception(span, exc)
                raise

    async def _start_session_inner(self, audit: AuditDetail) -> AgentResult:
        interactive = self._ordered_interactive_points(audit)
        if not interactive:
            return AgentResult(
                outbound_messages=[
                    self._msg(
                        audit,
                        f"Hi {audit.homeowner_name or 'there'}! Your checklist has no homeowner steps remaining.",
                    )
                ],
                agent_state="ready_for_review",
                status_detail="No interactive points configured.",
                audit_status="submitted",
            )

        first = interactive[0]
        greeting = build_greeting(
            audit.homeowner_name,
            audit.address,
            first,
            mode=audit.mode,
            initial_note=audit.installer_note,
        )
        # Pre-populate interactive points (needs_more) + installer-only points (installer_todo)
        # in exact walkthrough order so Track 1's store & Track 4's Auditor UI show full progress from step 1.
        updated_points: dict[str, PointCheck] = {}
        for pt in interactive:
            if pt.point_id in audit.checklist.points:
                continue
            pt_items = {
                iid: FilledItem(
                    item_id=iid,
                    title=self._items_by_id[iid].title if iid in self._items_by_id else iid,
                    value=[] if (iid in self._items_by_id and self._items_by_id[iid].type == "Image") else None,
                    status="needs_more",
                    source="ai",
                )
                for iid in pt.item_ids
            }
            updated_points[pt.point_id] = PointCheck(
                point_id=pt.point_id,
                title=pt.title,
                verdict="needs_more",
                items=pt_items,
                attempts=0,
            )
        updated_points.update(self._build_installer_todo_points(audit))

        msg = self._msg(
            audit,
            greeting,
            point_id=first.point_id,
            attachments=self._point_attachments(first.point_id),
            quick_replies=self._point_quick_replies(first.point_id),
        )
        log_analytics_event(
            "session_started",
            audit_id=audit.audit_id,
            point_id=first.point_id,
            payload={"mode": audit.mode, "total_steps": len(interactive)},
        )
        return AgentResult(
            outbound_messages=[msg],
            updated_points=updated_points,
            agent_state="awaiting_homeowner",
            status_detail=f"Waiting for homeowner response on {first.title}.",
            audit_status="in_progress",
            current_point_id=first.point_id,
            current_point_title=first.title,
            step_index=1,
            total_steps=len(interactive),
            attempts_on_current_point=0,
        )

    async def handle_homeowner_message(
        self,
        audit: AuditDetail,
        message: ChatMessage,
        media_paths: list[Path],
    ) -> AgentResult:
        """Run full per-point AI pipeline: STT -> photo quality + Gemini vision -> extract -> judge -> reply."""
        tracer = get_tracer("app.agent.session_agent")
        with tracer.start_as_current_span("agent.handle_turn") as span:
            span.set_attribute("audit.id", audit.audit_id)
            span.set_attribute("audit.mode", audit.mode)
            span.set_attribute("message.id", message.message_id)
            span.set_attribute("media.count", len(media_paths))
            try:
                result = await self._handle_homeowner_message_inner(audit, message, media_paths, span)
                span.set_attribute("audit.status", result.audit_status)
                span.set_attribute("agent.state", result.agent_state)
                if result.current_point_id:
                    span.set_attribute("point.next_id", result.current_point_id)
                return result
            except Exception as exc:
                record_span_exception(span, exc)
                raise

    async def _handle_homeowner_message_inner(
        self,
        audit: AuditDetail,
        message: ChatMessage,
        media_paths: list[Path],
        turn_span: Any,
    ) -> AgentResult:
        t0 = time.perf_counter()
        tracer = get_tracer("app.agent.session_agent")

        interactive = self._ordered_interactive_points(audit)
        current_pid = audit.session.agent.current_point_id or message.point_id
        if not current_pid or current_pid not in self._points_by_id:
            # Recover gracefully to first unfinished point
            for pt in interactive:
                pc = audit.checklist.points.get(pt.point_id)
                if pc is None or pc.verdict == "needs_more":
                    current_pid = pt.point_id
                    break
            if not current_pid and interactive:
                current_pid = interactive[0].point_id

        if not current_pid or current_pid not in self._points_by_id:
            fin = await self.finalize(audit)
            return AgentResult(
                outbound_messages=[
                    self._msg(
                        audit,
                        "Thanks! Your site check is already complete and with your installer for review.",
                    )
                ],
                agent_state="ready_for_review",
                status_detail="Checklist already complete.",
                audit_status="submitted",
                flags=fin.flags,
            )

        point = self._points_by_id[current_pid]
        turn_span.set_attribute("point.id", current_pid)
        point_items = self._items_for_point(point)
        candidate_slots = self._candidate_slots_for_point(point)

        # 1. Separate audio vs image media paths; avoid double-transcribing memos already
        # transcribed by Track 1's VoiceMemoProcessor.
        image_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
        audio_paths = [p for p in media_paths if p.exists() and is_audio_file(p)]
        image_paths = [
            p for p in media_paths if p.exists() and p.suffix.lower() in image_exts
        ]
        turn_span.set_attribute("media.audio_count", len(audio_paths))
        turn_span.set_attribute("media.image_count", len(image_paths))

        audio_attachments = [a for a in message.attachments if a.kind == "audio"]

        def _is_pre_transcribed(att: ChatAttachment) -> bool:
            return getattr(att, "transcription_status", None) == "completed" or bool(
                (getattr(att, "transcript", None) or "").strip()
            )

        pre_transcribed_ids: set[str] = set()
        transcript_parts: list[str] = []
        existing_msg_text = (message.text or "").strip()

        def _append_transcript(text: str) -> None:
            cleaned = text.strip()
            if not cleaned:
                return
            if cleaned in existing_msg_text or any(cleaned in part for part in transcript_parts):
                return
            transcript_parts.append(cleaned)

        for att in audio_attachments:
            if _is_pre_transcribed(att):
                pre_transcribed_ids.add(att.media_id)
                _append_transcript(getattr(att, "transcript", None) or "")

        # Resolve untranscribed audio paths per attachment so already-transcribed clips
        # in multi-audio messages are never re-transcribed or duplicated.
        att_by_id = {att.media_id: att for att in audio_attachments}
        untranscribed_audio_paths: list[Path] = []
        for idx, ap in enumerate(audio_paths):
            matched_att: ChatAttachment | None = att_by_id.get(ap.stem)
            if matched_att is None:
                for att in audio_attachments:
                    if att.media_id and att.media_id in ap.name:
                        matched_att = att
                        break
            if matched_att is None and len(audio_paths) == len(audio_attachments):
                matched_att = audio_attachments[idx]
            if matched_att is not None and matched_att.media_id in pre_transcribed_ids:
                continue
            untranscribed_audio_paths.append(ap)

        if untranscribed_audio_paths:
            with tracer.start_as_current_span("agent.stt") as stt_span:
                stt_span.set_attribute("audio.files_count", len(untranscribed_audio_paths))
                for ap in untranscribed_audio_paths:
                    txt = await transcribe_audio(ap)
                    if txt:
                        _append_transcript(txt)
        extra_transcript = " ".join(transcript_parts)

        # 2. Inspect uploaded photos concurrently (code quality + cached Gemini Vision)
        photo_checks: list[PhotoCheck] = []
        if image_paths:
            with tracer.start_as_current_span("agent.vision_inspect") as vis_span:
                vis_span.set_attribute("point.id", current_pid)
                vis_span.set_attribute("image.files_count", len(image_paths))
                photo_checks = await inspect_photos_parallel(
                    image_paths,
                    point,
                    candidate_slots,
                    use_llm=self.use_llm,
                    use_cache=self.use_vision_cache,
                )
                vis_span.set_attribute("vision.results_count", len(photo_checks))

        # 3. Extract structured answers from chronological text + photo observations
        combined_text = self._collect_point_text(audit, current_pid, message, extra_transcript)
        with tracer.start_as_current_span("agent.extract") as ext_span:
            ext_span.set_attribute("point.id", current_pid)
            ext_span.set_attribute("extract.use_llm", self.use_llm)
            extraction = await extract_point_answers(
                point,
                point_items,
                combined_text,
                photo_checks,
                turn_id=message.message_id,
                use_llm=self.use_llm,
            )
            ext_span.set_attribute("extract.items_count", len(extraction.filled_items))
            ext_span.set_attribute("extract.skip_requested", extraction.skip_requested)

        # 4. Handle block-level "not applicable" (e.g., "heat pump only, no PV")
        na_blocks = {b.lower() for b in extraction.not_applicable_blocks}
        updated_points: dict[str, PointCheck] = {}
        all_points: dict[str, PointCheck] = {
            pid: pc.model_copy(deep=True) for pid, pc in audit.checklist.points.items()
        }

        if na_blocks:
            for pt in self._points_by_id.values():
                existing_na = all_points.get(pt.point_id)
                if pt.block.lower() in na_blocks and (
                    existing_na is None
                    or (existing_na.verdict == "needs_more" and existing_na.attempts == 0)
                ):
                    prev_na_items = existing_na.items if existing_na else {}
                    na_items: dict[str, FilledItem] = {}
                    for iid in pt.item_ids:
                        prev_item = prev_na_items.get(iid)
                        if prev_item and prev_item.source == "installer":
                            na_items[iid] = prev_item.model_copy(deep=True)
                            continue
                        na_items[iid] = FilledItem(
                            item_id=iid,
                            title=self._items_by_id[iid].title if iid in self._items_by_id else iid,
                            value=None,
                            display_value="Not applicable",
                            confidence=0.95,
                            status="not_applicable",
                            source="ai",
                            note=f"Block '{pt.block}' marked not applicable by homeowner.",
                        )
                    na_pc = PointCheck(
                        point_id=pt.point_id,
                        title=pt.title,
                        verdict="skipped",
                        items=na_items,
                        attempts=0,
                    )
                    updated_points[pt.point_id] = na_pc
                    all_points[pt.point_id] = na_pc

        # If current point itself became not applicable, mark it skipped and advance immediately
        if point.block.lower() in na_blocks:
            existing_curr = all_points.get(current_pid)
            prev_curr_items = existing_curr.items if existing_curr else {}
            na_items = {}
            for iid in point.item_ids:
                prev_item = prev_curr_items.get(iid)
                if prev_item and prev_item.source == "installer":
                    na_items[iid] = prev_item.model_copy(deep=True)
                    continue
                na_items[iid] = FilledItem(
                    item_id=iid,
                    title=self._items_by_id[iid].title if iid in self._items_by_id else iid,
                    value=None,
                    display_value="Not applicable",
                    confidence=0.95,
                    status="not_applicable",
                    source="ai",
                    note=f"Block '{point.block}' marked not applicable by homeowner.",
                )
            point_check = PointCheck(
                point_id=point.point_id,
                title=point.title,
                verdict="skipped",
                items=na_items,
                attempts=1,
            )
        else:
            # 5. Completeness judge (code rules + criteria + derive + conflicts + max-2-retake cap)
            existing_pc = all_points.get(current_pid)
            with tracer.start_as_current_span("agent.judge") as judge_span:
                judge_span.set_attribute("point.id", current_pid)
                point_check = judge_point(
                    point,
                    point_items,
                    extraction,
                    photo_checks,
                    existing_point_check=existing_pc,
                    combined_text=combined_text,
                    turn_id=message.message_id,
                )
                judge_span.set_attribute("point.verdict", point_check.verdict)
                judge_span.set_attribute("point.retakes_count", len(point_check.retake))
                judge_span.set_attribute("point.missing_count", len(point_check.missing))
        turn_span.set_attribute("point.verdict", point_check.verdict)

        updated_points[current_pid] = point_check
        all_points[current_pid] = point_check

        # 6. Branch: stay on point (retake / follow-up) OR advance / finalize
        if point_check.verdict == "needs_more":
            reply_text = build_retake_reply(point, point_check, mode=audit.mode)
            point_check.reply_text = reply_text
            is_retake = len(point_check.retake) > 0
            idx_list = [p.point_id for p in interactive]
            step_idx = (idx_list.index(current_pid) + 1) if current_pid in idx_list else 1

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            log_analytics_event(
                "turn_needs_more",
                audit_id=audit.audit_id,
                point_id=current_pid,
                latency_ms=elapsed_ms,
                payload={"retakes": len(point_check.retake), "missing": point_check.missing},
            )
            return AgentResult(
                outbound_messages=[
                    self._msg(
                        audit,
                        reply_text,
                        point_id=current_pid,
                        quick_replies=self._followup_quick_replies(point, point_check, point_items),
                    )
                ],
                updated_points=updated_points,
                agent_state="waiting_retake" if is_retake else "awaiting_homeowner",
                status_detail=(
                    point_check.retake[-1].reason
                    if is_retake
                    else f"Waiting for missing details on {point.title}."
                ),
                audit_status="more_requested" if audit.status == "more_requested" else "in_progress",
                current_point_id=current_pid,
                current_point_title=point.title,
                step_index=step_idx,
                total_steps=len(interactive),
                attempts_on_current_point=point_check.attempts,
            )

        # Advance to next unfinished point
        next_point, next_idx, total_steps = self._find_next_point(
            audit, all_points, current_pid, na_blocks=na_blocks
        )
        if next_point is not None:
            reply_text = build_advance_reply(
                point,
                point_check,
                next_point,
                mode=audit.mode,
                na_blocks=extraction.not_applicable_blocks or None,
            )
            point_check.reply_text = reply_text
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            log_analytics_event(
                "turn_advanced",
                audit_id=audit.audit_id,
                point_id=current_pid,
                latency_ms=elapsed_ms,
                payload={"verdict": point_check.verdict, "next_point_id": next_point.point_id},
            )
            return AgentResult(
                outbound_messages=[
                    self._msg(
                        audit,
                        reply_text,
                        point_id=next_point.point_id,
                        attachments=self._point_attachments(next_point.point_id),
                        quick_replies=self._point_quick_replies(next_point.point_id),
                    )
                ],
                updated_points=updated_points,
                agent_state="awaiting_homeowner",
                status_detail=f"Waiting for homeowner response on {next_point.title}.",
                audit_status="more_requested" if audit.status == "more_requested" else "in_progress",
                current_point_id=next_point.point_id,
                current_point_title=next_point.title,
                step_index=next_idx,
                total_steps=total_steps,
                attempts_on_current_point=0,
            )

        # All interactive points finished -> run mirroring, cross-check, flags!
        with tracer.start_as_current_span("agent.finalize_checks") as fin_span:
            checked_points = run_cross_checks(
                all_points, property_metadata=audit.property_metadata
            )
            checked_points = self._apply_mirroring_and_photo_quality(checked_points)
            flags = await evaluate_flags_async(
                checked_points,
                allow_live_tavily=self.allow_live_tavily,
                property_metadata=audit.property_metadata,
            )
            fin_span.set_attribute("flags.count", len(flags))

        from app.services.home_tour import (
            has_home_tour_prompt,
            has_home_tour_upload,
            home_tour_quick_replies,
        )

        questionnaire_points = [
            pc for pid, pc in checked_points.items() if not pid.endswith("_installer")
        ]
        all_questionnaires_done = bool(questionnaire_points) and all(
            pc.verdict != "needs_more"
            and all(it.status != "needs_more" for it in pc.items.values())
            for pc in questionnaire_points
        )
        should_prompt_home_tour = (
            all_questionnaires_done
            and not has_home_tour_upload(audit)
            and not has_home_tour_prompt(audit)
        )
        reply_text = build_advance_reply(
            point,
            point_check,
            None,
            mode=audit.mode,
            na_blocks=extraction.not_applicable_blocks or None,
            include_home_tour_prompt=should_prompt_home_tour,
        )
        point_check.reply_text = reply_text
        if current_pid in checked_points:
            checked_points[current_pid].reply_text = reply_text

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        log_analytics_event(
            "audit_submitted",
            audit_id=audit.audit_id,
            point_id=current_pid,
            latency_ms=elapsed_ms,
            payload={
                "flags": len(flags),
            },
        )
        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    reply_text,
                    point_id=current_pid,
                    quick_replies=home_tour_quick_replies() if should_prompt_home_tour else None,
                )
            ],
            updated_points=checked_points,
            agent_state="ready_for_review",
            status_detail="Submitted for installer review.",
            audit_status="submitted",
            current_point_id=None,
            current_point_title=None,
            step_index=total_steps,
            total_steps=total_steps,
            attempts_on_current_point=0,
            flags=flags,
        )

    async def handle_request_more(
        self,
        audit: AuditDetail,
        point_ids: list[str],
        note: str | None = None,
    ) -> AgentResult:
        """Reopen selected points and ask the homeowner for a targeted follow-up."""
        valid_ids = [pid for pid in point_ids if pid in self._points_by_id]
        if not valid_ids:
            valid_ids = [next(iter(self._points_by_id.keys()))]

        updated_points: dict[str, PointCheck] = {}
        for pid in valid_ids:
            pt = self._points_by_id[pid]
            existing = audit.checklist.points.get(pid)
            if existing:
                reopened = existing.model_copy(deep=True)
                reopened.verdict = "needs_more"
                reopened.attempts = 0
                reopened.missing = [note] if note else [f"Installer requested follow-up on {pt.title}"]
                updated_points[pid] = reopened
            else:
                updated_points[pid] = PointCheck(
                    point_id=pid,
                    title=pt.title,
                    verdict="needs_more",
                    missing=[note] if note else [f"Installer requested follow-up on {pt.title}"],
                    attempts=0,
                )

        target = self._points_by_id[valid_ids[0]]
        followup_text = build_followup_reply(target, note=note, mode=audit.mode)

        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    followup_text,
                    point_id=target.point_id,
                    attachments=self._point_attachments(target.point_id),
                    quick_replies=self._point_quick_replies(target.point_id),
                )
            ],
            updated_points=updated_points,
            agent_state="awaiting_followup",
            status_detail=f"Follow-up requested for {', '.join(valid_ids)}.",
            audit_status="more_requested",
            current_point_id=target.point_id,
            current_point_title=target.title,
            step_index=1,
            total_steps=len(valid_ids),
            attempts_on_current_point=0,
        )

    async def finalize(self, audit: AuditDetail) -> FinalizeResult:
        """Compute cross-point contradictions and domain risk flags."""
        checked = run_cross_checks(
            audit.checklist.points, property_metadata=audit.property_metadata
        )
        checked = self._apply_mirroring_and_photo_quality(checked)
        flags = await evaluate_flags_async(
            checked,
            allow_live_tavily=self.allow_live_tavily,
            property_metadata=audit.property_metadata,
        )
        return FinalizeResult(flags=flags)

    async def import_transcript(
        self,
        audit: AuditDetail,
        segments: list[dict[str, Any]],
    ) -> AgentResult:
        """Consultant-mode helper (C6): route Reonic transcript segments to points and evaluate."""
        topic_keywords: dict[str, tuple[str, ...]] = {
            "pv_meter_cabinet": ("cabinet", "meter", "fuse", "breaker", "ferraris", "zähler"),
            "pv_roof_surfaces": ("roof", "tile", "beaver", "frankfurt", "pantile", "asbestos", "pitch", "chimney"),
            "hp_hot_water": ("hot water", "tank", "instantaneous", "solar thermal", "shower", "litre"),
            "hp_indoor_passage": ("door", "wide", "height", "stairs", "passage", "centimetre", "cm", "beam"),
            "hp_heating_system": ("boiler", "oil", "gas", "vaillant", "viessmann", "basement", "ceiling"),
            "hp_outdoor_area": ("neighbour", "neighbor", "outdoor", "garden", "distance", "metres", "meters"),
            "grid_connection_box": ("meter number", "1esy", "1ebz", "1itr", "1.8.0", "connection box", "hallway"),
            "pv_building_scaffolding": ("listed", "owner", "bought", "scaffold", "built", "insulated"),
            "pv_project_basics": ("kwp", "battery", "wallbox", "month", "balcony", "existing pv", "energy manager", "single-family"),
        }

        cleaned_segments = [str(seg.get("text") or "").strip() for seg in segments]
        routed_indices: dict[str, set[int]] = {pid: set() for pid in topic_keywords}
        n_segs = len(cleaned_segments)
        for idx, text in enumerate(cleaned_segments):
            if not text:
                continue
            low = text.lower()
            for pid, kws in topic_keywords.items():
                if any(kw in low for kw in kws):
                    for win in range(max(0, idx - 1), min(n_segs, idx + 3)):
                        if cleaned_segments[win]:
                            routed_indices[pid].add(win)

        routed: dict[str, list[str]] = {
            pid: [cleaned_segments[i] for i in sorted(idxs)]
            for pid, idxs in routed_indices.items()
        }

        all_points: dict[str, PointCheck] = {}
        for pid, lines in routed.items():
            if not lines or pid not in self._points_by_id:
                continue
            point = self._points_by_id[pid]
            combined = "\n".join(lines[-25:])
            extraction = await extract_point_answers(
                point,
                self._items_for_point(point),
                combined,
                [],
                turn_id=f"transcript_{pid}",
                use_llm=self.use_llm,
            )
            all_points[pid] = judge_point(
                point,
                self._items_for_point(point),
                extraction,
                [],
                combined_text=combined,
                turn_id=f"transcript_{pid}",
            )

        checked = run_cross_checks(all_points, property_metadata=audit.property_metadata)
        checked = self._apply_mirroring_and_photo_quality(checked)
        flags = await evaluate_flags_async(
            checked,
            allow_live_tavily=self.allow_live_tavily,
            property_metadata=audit.property_metadata,
        )
        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    f"Imported transcript ({len(segments)} segments) into {len(checked)} checklist points.",
                )
            ],
            updated_points=checked,
            agent_state="ready_for_review",
            status_detail="Transcript imported and evaluated.",
            audit_status="submitted",
            flags=flags,
        )


def create_session_agent(
    *,
    use_llm: bool = True,
    use_vision_cache: bool = True,
    allow_live_tavily: bool = True,
) -> SiteCheckSessionAgent:
    """Factory for Track 1 (Backend Core) to instantiate the production SessionAgent."""
    return SiteCheckSessionAgent(
        use_llm=use_llm,
        use_vision_cache=use_vision_cache,
        allow_live_tavily=allow_live_tavily,
    )
