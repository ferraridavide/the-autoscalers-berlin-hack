"""Bulk After-Visit Upload processor.

Ingests one bulk installer/client visit audio recording and a batch of site visit
photos in one shot:
1. Transcribes the visit audio recording (via Gradium STT / voice processor).
2. Classifies and inspects all uploaded visit photos in parallel across the entire
   checklist (Gemini Vision + OpenCV quality checks, with deterministic fallback).
3. Extracts and judges all checklist points (including installer-technical points)
   from the combined conversation transcript and matched photos.
4. Runs cross-checks, mirroring, derived photo quality, and risk flag evaluation,
   leaving the project ready for installer review (`submitted`).
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import re
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from app.agent.extract import extract_point_answers
from app.agent.judge import judge_point
from app.agent.voice import transcribe_audio
from app.checklist.crosscheck import run_cross_checks
from app.checklist.derive import apply_point_derive_rules, derive_photo_quality_checkbox
from app.checklist.flags import evaluate_flags, evaluate_flags_async
from app.checklist.points import load_points
from app.checklist.schema import (
    apply_mirrored_items_to_points,
    build_mirror_map,
    default_checklist_items,
    mirror_filled_items,
)
from app.models import (
    AuditAgentState,
    AuditDetail,
    ChatAttachment,
    ChatMessage,
    ChecklistItem,
    ChecklistPart,
    Evidence,
    FilledItem,
    Flag,
    MessageSender,
    Observation,
    PhotoCheck,
    PhotoQuality,
    Point,
    PointCheck,
    PropertyMetadata,
    RetakeRequest,
    utc_now,
)
from app.services.voice_memo import VoiceMemoProcessor
from app.store import MediaRecord, SQLiteStore
from app.telemetry import (
    emit_analytics_event,
    emit_security_event,
    get_tracer,
    record_llm_metrics,
    record_span_exception,
    record_vision_metrics,
)
from app.vision.inspector import DEFAULT_VISION_MODEL, inspect_photo
from app.vision.quality import SPOKEN_REASON_MAP, check_photo_quality, is_severely_unreadable
from app.vision.vocab import vocab_prompt_block

logger = logging.getLogger(__name__)

# Keyword routing hints for splitting long visit transcripts & filename fallback matching
_POINT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "pv_meter_cabinet": (
        "cabinet",
        "meter",
        "fuse",
        "breaker",
        "ferraris",
        "zähler",
        "zaehler",
        "schrank",
        "sls",
        "rcd",
        "panel",
    ),
    "pv_roof_surfaces": (
        "roof",
        "tile",
        "beaver",
        "frankfurt",
        "pantile",
        "asbestos",
        "chimney",
        "dach",
        "ziegel",
        "shading",
        "dormer",
        "velux",
    ),
    "hp_hot_water": (
        "hot water",
        "tank",
        "instantaneous",
        "solar thermal",
        "shower",
        "litre",
        "liter",
        "warmwasser",
        "speicher",
        "durchlauferhitzer",
    ),
    "hp_indoor_passage": (
        "door",
        "wide",
        "width",
        "height",
        "stairs",
        "passage",
        "centimetre",
        "cm",
        "beam",
        "tür",
        "flur",
        "treppe",
    ),
    "hp_heating_system": (
        "boiler",
        "oil",
        "gas",
        "vaillant",
        "viessmann",
        "buderus",
        "basement",
        "ceiling",
        "heating",
        "heizung",
        "kessel",
        "nameplate",
        "typenschild",
    ),
    "hp_outdoor_area": (
        "neighbour",
        "neighbor",
        "outdoor",
        "garden",
        "distance",
        "metres",
        "meters",
        "außen",
        "aussen",
        "garten",
        "nachbar",
        "facade",
        "fassade",
    ),
    "grid_connection_box": (
        "meter number",
        "1esy",
        "1ebz",
        "1emh",
        "1itr",
        "1.8.0",
        "2.8.0",
        "connection box",
        "hak",
        "hausanschluss",
        "grid",
        "reading",
        "hallway",
        "cupboard",
        "cellar",
        "utility",
    ),
    "pv_building_scaffolding": (
        "listed",
        "monument",
        "owner",
        "bought",
        "scaffold",
        "built",
        "insulated",
        "denkmal",
        "gerüst",
        "geruest",
        "eigentümer",
    ),
    "pv_project_basics": (
        "kwp",
        "kilowatt",
        "battery",
        "wallbox",
        "wall box",
        "month",
        "balcony",
        "existing pv",
        "existing solar",
        "solar",
        "energy manager",
        "energy management",
        "single-family",
        "timeline",
        "install",
        "competing",
        "quote",
        "offer",
        "backup",
        "tariff",
        "speicher",
    ),
    "pv_roof_pitch_installer": (
        "pitch",
        "degree",
        "degrees",
        "angle",
        "slope",
        "neigung",
        "grad",
    ),
    "hp_wall_penetrations_installer": (
        "penetration",
        "drill",
        "bore",
        "core",
        "wanddurchbruch",
        "durchbruch",
        "wall",
        "pipe",
    ),
    "grid_technical_installer": (
        "14a",
        "§14a",
        "eebus",
        "relay",
        "control box",
        "steuerbox",
        "meter change",
        "merging",
        "separate meter",
        "zählerwechsel",
    ),
}


class _BulkVisionObservationOut(BaseModel):
    key: str
    value: str | bool | int | float | list[str] | None = None
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)


class _BulkPhotoInspectionOut(BaseModel):
    point_id: str | None = Field(
        default=None,
        description="Best matching checklist point_id from the provided list, or null if unrelated.",
    )
    slot_part_id: str | None = Field(
        default=None,
        description="Best matching image slot_part_id for that point, or null.",
    )
    slot_confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    on_target: bool = True
    what_is_wrong: str | None = None
    visual_issues: list[str] = Field(default_factory=list)
    clear: bool = True
    observations: list[_BulkVisionObservationOut] = Field(default_factory=list)


def _candidate_slots_by_point(
    points: list[Point],
    items_by_id: dict[str, ChecklistItem],
) -> dict[str, list[ChecklistPart]]:
    slots_map: dict[str, list[ChecklistPart]] = {}
    for pt in points:
        slots: list[ChecklistPart] = []
        for iid in pt.item_ids:
            item = items_by_id.get(iid)
            if item and item.type == "Image":
                slots.extend(item.parts)
        slots_map[pt.point_id] = slots
    return slots_map


def _guess_point_from_filename(filename: str, valid_point_ids: set[str]) -> str:
    low = filename.lower()
    for pid, keywords in _POINT_KEYWORDS.items():
        if pid in valid_point_ids and any(kw in low for kw in keywords):
            return pid
    return "pv_roof_surfaces" if "pv_roof_surfaces" in valid_point_ids else next(iter(valid_point_ids))


def _build_bulk_vision_prompt(
    points: list[Point],
    slots_by_point: dict[str, list[ChecklistPart]],
    code_quality: PhotoQuality,
) -> str:
    catalog_lines: list[str] = []
    for pt in points:
        slots = slots_by_point.get(pt.point_id) or []
        slot_desc = (
            ", ".join(f"{s.id} ({s.title or s.text or s.id})" for s in slots)
            if slots
            else "general evidence"
        )
        catalog_lines.append(f"- {pt.point_id} ({pt.title}): slots = [{slot_desc}]")

    catalog_text = "\n".join(catalog_lines)
    return f"""You are a solar PV and heat pump site-audit vision inspector for Reonic.
An installer uploaded a batch of photos taken during an on-site customer visit.
Identify which checklist point and image slot this photo belongs to, evaluate photo quality,
and extract all visible technical observations.

Available checklist points and image slots:
{catalog_text}

Code-level image metrics already measured:
- blur_laplacian_variance: {code_quality.blur} (higher is sharper; < 55 is blurry)
- brightness_mean: {code_quality.brightness} (0-255; < 55 too dark, > 232 overexposed)
- resolution: {code_quality.width}x{code_quality.height}
- code_issues: {code_quality.issues}

{vocab_prompt_block()}

Rules:
1. Pick the single best matching `point_id` and `slot_part_id` from the list above.
2. Only mark `on_target=false` if the photo is completely unrelated to solar/heat-pump site inspection or unreadable.
3. Extract concrete technical observations using the exact vocabulary keys above whenever visible (e.g., meter cabinet type, free fields, roof tile type, shading obstacles, boiler brand/fuel, meter readings, etc.).
4. Return concise, practical `what_is_wrong` if there are quality or framing issues.
"""


def _call_gemini_bulk_vision_sync(
    image_path: Path,
    prompt: str,
    model_name: str,
) -> _BulkPhotoInspectionOut:
    from google.genai import types

    from app.agent.llm import get_gemini_client

    tracer = get_tracer("app.services.bulk_visit")
    t0 = time.perf_counter()
    with tracer.start_as_current_span("llm.gemini_bulk_vision") as span:
        span.set_attribute("gen_ai.system", "gemini")
        span.set_attribute("gen_ai.request.model", model_name)
        span.set_attribute("vision.file", image_path.name)
        try:
            client = get_gemini_client()
            mime_type, _ = mimetypes.guess_type(str(image_path))
            mime_type = mime_type or "image/jpeg"
            img_bytes = image_path.read_bytes()
            span.set_attribute("vision.bytes", len(img_bytes))
            span.set_attribute("vision.mime_type", mime_type)

            resp = client.models.generate_content(
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type=mime_type),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_BulkPhotoInspectionOut,
                    temperature=0.1,
                ),
            )
            usage = getattr(resp, "usage_metadata", None)
            in_tokens: int | None = None
            out_tokens: int | None = None
            if usage is not None:
                raw_in = getattr(usage, "prompt_token_count", None)
                raw_out = getattr(usage, "candidates_token_count", None)
                if raw_in is not None:
                    in_tokens = int(raw_in)
                    span.set_attribute("gen_ai.usage.input_tokens", in_tokens)
                if raw_out is not None:
                    out_tokens = int(raw_out)
                    span.set_attribute("gen_ai.usage.output_tokens", out_tokens)

            if not resp.text:
                raise RuntimeError("Empty Gemini bulk vision response")
            parsed = _BulkPhotoInspectionOut.model_validate_json(resp.text)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            record_llm_metrics(
                model=model_name,
                operation="gemini_bulk_vision",
                duration_ms=elapsed_ms,
                status="ok",
                input_tokens=in_tokens,
                output_tokens=out_tokens,
            )
            record_vision_metrics(
                point_id=parsed.point_id or "bulk_unknown",
                duration_ms=elapsed_ms,
                cached=False,
                clear=bool(parsed.clear),
                on_target=bool(parsed.on_target),
            )
            return parsed
        except Exception as exc:
            record_span_exception(span, exc)
            record_llm_metrics(
                model=model_name,
                operation="gemini_bulk_vision",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                status="error",
            )
            raise


async def _classify_and_inspect_photo(
    record: MediaRecord,
    image_path: Path,
    points: list[Point],
    slots_by_point: dict[str, list[ChecklistPart]],
    *,
    use_llm: bool,
    model_name: str = DEFAULT_VISION_MODEL,
) -> tuple[str, PhotoCheck]:
    """Classify one bulk-uploaded photo to its checklist point and return (point_id, PhotoCheck)."""
    filename = record.original_filename or record.media_id
    valid_point_ids = {p.point_id for p in points}
    code_quality, sha = await asyncio.to_thread(check_photo_quality, image_path)

    fallback_pid = _guess_point_from_filename(filename, valid_point_ids)
    fallback_slots = slots_by_point.get(fallback_pid) or []
    fallback_slot_id = fallback_slots[0].id if fallback_slots else None

    if is_severely_unreadable(code_quality):
        reason = (
            code_quality.spoken_reasons[0]
            if code_quality.spoken_reasons
            else "The photo is unreadable — please retake with better lighting."
        )
        return (
            fallback_pid,
            PhotoCheck(
                file=filename,
                sha=sha,
                slot_part_id=fallback_slot_id,
                slot_confidence=0.25,
                on_target=False,
                what_is_wrong=reason,
                quality=code_quality,
                clear=False,
                observations=[],
            ),
        )

    if not use_llm or not os.environ.get("GEMINI_API_KEY", "").strip():
        is_clear = len(code_quality.issues) == 0
        return (
            fallback_pid,
            PhotoCheck(
                file=filename,
                sha=sha,
                slot_part_id=fallback_slot_id,
                slot_confidence=0.8 if is_clear else 0.4,
                on_target=is_clear,
                what_is_wrong=code_quality.spoken_reasons[0] if not is_clear else None,
                quality=code_quality,
                clear=is_clear,
                observations=[],
            ),
        )

    prompt = _build_bulk_vision_prompt(points, slots_by_point, code_quality)
    try:
        vision = await asyncio.to_thread(
            _call_gemini_bulk_vision_sync, image_path, prompt, model_name
        )
        chosen_pid = vision.point_id if vision.point_id in valid_point_ids else fallback_pid
        chosen_slots = slots_by_point.get(chosen_pid) or []
        valid_slot_ids = {s.id for s in chosen_slots}
        chosen_slot = (
            vision.slot_part_id
            if vision.slot_part_id in valid_slot_ids
            else (chosen_slots[0].id if chosen_slots else None)
        )

        merged_issues = list(code_quality.issues)
        merged_reasons = list(code_quality.spoken_reasons)
        for issue in vision.visual_issues:
            norm = issue.strip().lower()
            if norm and norm not in merged_issues:
                merged_issues.append(norm)
                if norm in SPOKEN_REASON_MAP and SPOKEN_REASON_MAP[norm] not in merged_reasons:
                    merged_reasons.append(SPOKEN_REASON_MAP[norm])

        quality = PhotoQuality(
            blur=code_quality.blur,
            brightness=code_quality.brightness,
            width=code_quality.width,
            height=code_quality.height,
            issues=merged_issues,
            spoken_reasons=merged_reasons,
        )
        blocking = {
            "too_dark",
            "blurry",
            "too_small",
            "finger_in_frame",
            "glare",
            "glare_or_overexposed",
            "door_closed",
            "wrong_subject",
        }
        has_blocking = any(i in blocking for i in merged_issues)
        is_clear = bool(vision.clear) and not has_blocking
        on_target = bool(vision.on_target) and ("wrong_subject" not in merged_issues)
        what_is_wrong = vision.what_is_wrong
        if not what_is_wrong and (not is_clear or not on_target):
            what_is_wrong = (
                merged_reasons[0]
                if merged_reasons
                else "Photo quality or framing needs review."
            )
        observations = [
            Observation(key=o.key, value=o.value, confidence=o.confidence)
            for o in vision.observations
            if o.value is not None
        ]
        return (
            chosen_pid,
            PhotoCheck(
                file=filename,
                sha=sha,
                slot_part_id=chosen_slot,
                slot_confidence=vision.slot_confidence,
                on_target=on_target,
                what_is_wrong=what_is_wrong,
                quality=quality,
                clear=is_clear,
                observations=observations,
            ),
        )
    except Exception as exc:
        logger.warning("Bulk vision inspection failed for %s: %s", filename, exc)
        is_clear = len(code_quality.issues) == 0
        return (
            fallback_pid,
            PhotoCheck(
                file=filename,
                sha=sha,
                slot_part_id=fallback_slot_id,
                slot_confidence=0.6 if is_clear else 0.3,
                on_target=is_clear,
                what_is_wrong=code_quality.spoken_reasons[0] if not is_clear else None,
                quality=code_quality,
                clear=is_clear,
                observations=[],
            ),
        )


def _route_transcript_to_points(
    transcript_text: str,
    point_ids: list[str],
) -> dict[str, str]:
    """Route relevant transcript text to each checklist point without splitting Q&A pairs.

    For normal site-visit transcripts (<= 15,000 chars), pass the full transcript to every
    point so no question/answer context is dropped. For very long recordings, match sentences
    by topic keywords and include a [-1, +2] sentence context window around each match.
    """
    cleaned = transcript_text.strip()
    if not cleaned:
        return {pid: "" for pid in point_ids}

    if len(cleaned) <= 15_000:
        return {pid: cleaned for pid in point_ids}

    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+|\n+", cleaned)
        if s.strip()
    ]
    if not sentences:
        sentences = [cleaned]

    routed: dict[str, str] = {}
    n = len(sentences)
    for pid in point_ids:
        kws = _POINT_KEYWORDS.get(pid, ())
        keep_indices: set[int] = set()
        for idx, sent in enumerate(sentences):
            low = sent.lower()
            if any(kw in low for kw in kws):
                for win in range(max(0, idx - 1), min(n, idx + 3)):
                    keep_indices.add(win)
        if keep_indices:
            ordered = [sentences[i] for i in sorted(keep_indices)]
            routed[pid] = "\n".join(ordered[-45:])
        else:
            routed[pid] = ""
    return routed


def _missing_item_note(meta: ChecklistItem) -> str:
    if meta.type == "Image":
        return "Missing photo — take a clear photo on site and upload to complete this item."
    return "Missing information from visit upload — confirm on site or upload a supporting photo."


def _build_measured_roof_pitch_item(
    items_by_id: dict[str, ChecklistItem],
    property_metadata: PropertyMetadata | None,
) -> FilledItem | None:
    if not property_metadata or not property_metadata.roof:
        return None
    roof = property_metadata.roof
    if roof.roof_pitch_deg is None or roof.pitch_is_assumed:
        return None
    pitch_meta = items_by_id.get("pv_roof_pitch")
    area_bit = (
        f", sloped area ~{roof.true_roof_area_m2:.1f} m²"
        if roof.true_roof_area_m2 is not None
        else ""
    )
    shape_bit = f", shape: {roof.roof_shape}" if roof.roof_shape else ""
    sources_bit = ", ".join(property_metadata.data_sources) or "3D LoD2"
    return FilledItem(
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
        note="Pre-filled from 3D LoD2 / aerial roof geometry (verify on site).",
    )


def _compute_missing_labels(
    pt_items: list[ChecklistItem],
    filled_items: dict[str, FilledItem],
) -> list[str]:
    """Build concrete, actionable missing-item labels for a checklist point."""
    required_missing: list[str] = []
    optional_missing: list[str] = []
    for meta in pt_items:
        it = filled_items.get(meta.id)
        if it is None or it.status in ("needs_more", "installer_todo", "conflict"):
            label = f"Photo needed: {meta.title}" if meta.type == "Image" else meta.title
            if meta.required:
                required_missing.append(label)
            else:
                optional_missing.append(label)
    return required_missing or optional_missing


def _build_missing_point_check(
    pt: Point,
    pt_items: list[ChecklistItem],
    items_by_id: dict[str, ChecklistItem],
    property_metadata: PropertyMetadata | None,
) -> PointCheck:
    """Create full self-assessment-style item slots for a point with no visit evidence yet."""
    measured_pitch = (
        _build_measured_roof_pitch_item(items_by_id, property_metadata)
        if pt.point_id == "pv_roof_pitch_installer"
        else None
    )
    items_map: dict[str, FilledItem] = {}
    for meta in pt_items:
        if meta.id == "pv_roof_pitch" and measured_pitch is not None:
            items_map[meta.id] = measured_pitch
            continue
        items_map[meta.id] = FilledItem(
            item_id=meta.id,
            title=meta.title,
            value=[] if meta.type == "Image" else None,
            status="needs_more",
            source="ai",
            note=_missing_item_note(meta),
        )

    if items_map and all(it.status == "complete" for it in items_map.values()):
        return PointCheck(
            point_id=pt.point_id,
            title=pt.title,
            verdict="complete",
            missing=[],
            items=items_map,
            photo_checks=[],
            attempts=0,
        )

    missing_labels = _compute_missing_labels(pt_items, items_map)
    return PointCheck(
        point_id=pt.point_id,
        title=pt.title,
        verdict="needs_more",
        missing=missing_labels or [f"Missing evidence for {pt.title}"],
        items=items_map,
        photo_checks=[],
        attempts=0,
    )


class BulkVisitResult(BaseModel):
    outbound_messages: list[ChatMessage] = Field(default_factory=list)
    updated_points: dict[str, PointCheck] = Field(default_factory=dict)
    flags: list[Flag] = Field(default_factory=list)
    agent_state: AuditAgentState
    transcript_text: str = ""
    photos_processed: int = 0


class ItemPhotoCorrectionResult(BaseModel):
    updated_point: PointCheck
    updated_points: dict[str, PointCheck] = Field(default_factory=dict)
    flags: list[Flag] = Field(default_factory=list)
    photo_check: PhotoCheck
    message: ChatMessage


async def process_bulk_after_visit(
    *,
    audit: AuditDetail,
    audio_item: tuple[MediaRecord, Path] | None,
    photo_items: list[tuple[MediaRecord, Path]],
    voice_processor: VoiceMemoProcessor | None,
    store: SQLiteStore,
    use_llm: bool = True,
    allow_live_tavily: bool = False,
) -> BulkVisitResult:
    """Process a bulk after-visit audio recording + photo batch into a complete audit dossier."""
    t_bulk_start = time.perf_counter()
    tracer = get_tracer("app.services.bulk_visit")
    points = load_points()
    items = default_checklist_items()
    items_by_id = {it.id: it for it in items}
    mirror_map = build_mirror_map(items)
    slots_by_point = _candidate_slots_by_point(points, items_by_id)

    now = utc_now()
    homeowner_sender = MessageSender(
        role="homeowner",
        name=audit.homeowner_name or f"Homeowner {audit.homeowner_phone[-4:]}",
    )
    created_messages: list[ChatMessage] = []

    # 1. Transcribe bulk visit audio recording (if provided)
    transcript_text = ""
    if audio_item is not None:
        audio_rec, audio_path = audio_item
        trn_status: str | None = None
        if voice_processor is not None:
            try:
                trn = await voice_processor.transcribe_media(
                    audio_rec.media_id,
                    audit_id=audit.audit_id,
                    thread_id=audit.thread_id,
                )
                trn_status = trn.status
                if trn.status == "completed" and trn.text:
                    transcript_text = trn.text.strip()
            except Exception as exc:
                logger.warning("VoiceMemoProcessor failed on bulk audio %s: %s", audio_rec.media_id, exc)

        if not transcript_text and audio_path.exists():
            try:
                fallback_txt = await transcribe_audio(audio_path)
                if fallback_txt:
                    transcript_text = fallback_txt.strip()
                    trn_status = "completed"
            except Exception as exc:
                logger.warning("Fallback STT failed on bulk audio %s: %s", audio_rec.media_id, exc)

        audio_att = audio_rec.to_chat_attachment(
            caption=audio_rec.original_filename or "Visit conversation recording",
            role="homeowner_voice",
            transcript=transcript_text or None,
            transcription_status=(
                "completed"
                if transcript_text
                else (trn_status if trn_status in ("pending", "processing", "completed", "failed") else None)
            ),
        )
        audio_msg = ChatMessage(
            message_id=f"msg_{uuid4().hex[:12]}",
            thread_id=audit.thread_id,
            audit_id=audit.audit_id,
            sender=MessageSender(role="installer", name="SiteCheck Engineer"),
            text=(
                f"Uploaded after-visit conversation recording ({audio_rec.original_filename or 'audio'})."
                + (f"\n\nTranscript:\n{transcript_text}" if transcript_text else "")
            ),
            attachments=[audio_att],
            delivery_status="read",
            created_at=now,
        )
        store.add_message(audio_msg)
        created_messages.append(audio_msg)

    # 2. Classify and inspect all uploaded site visit photos with bounded concurrency & error isolation
    photos_by_point: dict[str, list[PhotoCheck]] = {p.point_id: [] for p in points}
    photo_attachments: list[ChatAttachment] = []
    default_photo_pid = points[0].point_id if points else "pv_meter_cabinet"

    if photo_items:
        vision_sem = asyncio.Semaphore(6)

        async def _safe_classify_and_inspect(
            rec: MediaRecord, path: Path
        ) -> tuple[str, PhotoCheck]:
            async with vision_sem:
                return await _classify_and_inspect_photo(
                    rec,
                    path,
                    points,
                    slots_by_point,
                    use_llm=use_llm,
                )

        raw_classified = await asyncio.gather(
            *[_safe_classify_and_inspect(rec, path) for rec, path in photo_items],
            return_exceptions=True,
        )

        for (rec, _path), item_res in zip(photo_items, raw_classified):
            if isinstance(item_res, BaseException):
                logger.warning(
                    "Bulk photo inspection failed for %s (%s): %s",
                    rec.media_id,
                    rec.original_filename,
                    item_res,
                )
                pid = default_photo_pid
                photo_check = PhotoCheck(
                    file=rec.original_filename or rec.media_id,
                    sha=rec.sha256,
                    on_target=False,
                    clear=False,
                    what_is_wrong="Automatic photo inspection failed — please review manually.",
                    quality=PhotoQuality(
                        blur=0.0,
                        brightness=0.0,
                        width=rec.width or 0,
                        height=rec.height or 0,
                        issues=["inspection_error"],
                        spoken_reasons=["Automatic photo inspection failed — please review manually."],
                    ),
                )
            else:
                pid, photo_check = item_res
            photos_by_point.setdefault(pid, []).append(photo_check)
            photo_attachments.append(
                rec.to_chat_attachment(
                    caption=rec.original_filename or rec.media_id,
                    role="homeowner_photo",
                )
            )

        # Store uploaded site visit photos as an installer message so the chat view
        # reflects that the installer uploaded them via the backoffice (and the Photo
        # Gallery aggregates both homeowner and installer site photos).
        photos_msg = ChatMessage(
            message_id=f"msg_{uuid4().hex[:12]}",
            thread_id=audit.thread_id,
            audit_id=audit.audit_id,
            sender=MessageSender(role="installer", name="SiteCheck Engineer"),
            text=f"Uploaded site visit photos ({len(photo_attachments)}).",
            attachments=photo_attachments,
            delivery_status="read",
            created_at=utc_now(),
        )
        store.add_message(photos_msg)
        created_messages.append(photos_msg)

    # 3. Extract & judge every checklist point in parallel from transcript + matched photos
    routed_text = _route_transcript_to_points(
        transcript_text, [p.point_id for p in points]
    )

    async def _evaluate_point(pt: Point) -> tuple[str, PointCheck, list[str]]:
        pt_items = [items_by_id[iid] for iid in pt.item_ids if iid in items_by_id]
        pt_photos = photos_by_point.get(pt.point_id, [])
        pt_text = routed_text.get(pt.point_id, "")

        if not pt_text and not pt_photos:
            return (
                pt.point_id,
                _build_missing_point_check(pt, pt_items, items_by_id, audit.property_metadata),
                [],
            )

        extraction = await extract_point_answers(
            pt,
            pt_items,
            pt_text,
            pt_photos,
            turn_id=f"bulk_{pt.point_id}",
            use_llm=use_llm,
        )
        judged = judge_point(
            pt,
            pt_items,
            extraction,
            pt_photos,
            combined_text=pt_text,
            turn_id=f"bulk_{pt.point_id}",
        )

        # Pre-fill measured 3D LoD2 roof pitch if not stated in transcript
        if pt.point_id == "pv_roof_pitch_installer":
            pitch_item = judged.items.get("pv_roof_pitch")
            if not pitch_item or pitch_item.value in (None, "", []):
                measured_pitch = _build_measured_roof_pitch_item(
                    items_by_id, audit.property_metadata
                )
                if measured_pitch is not None:
                    judged.items["pv_roof_pitch"] = measured_pitch
                    judged = judged.model_copy(update={"verdict": "complete", "missing": []})

        # Prevent optional-only points with zero extracted values and zero accepted photos
        # from being marked `complete`, and restore their empty items to `needs_more`
        # so the installer gets clear per-item action points on site.
        has_any_value = any(it.value not in (None, "", []) for it in judged.items.values())
        has_accepted_photo = any(pc.clear and pc.on_target for pc in judged.photo_checks)
        if judged.verdict == "complete" and not has_any_value and not has_accepted_photo:
            reopened_items: dict[str, FilledItem] = {}
            for iid, it in judged.items.items():
                meta = items_by_id.get(iid)
                if it.value in (None, "", []) and it.status == "not_applicable":
                    reopened_items[iid] = it.model_copy(
                        update={
                            "status": "needs_more",
                            "note": it.note or (_missing_item_note(meta) if meta else "Missing evidence — capture on site."),
                        }
                    )
                else:
                    reopened_items[iid] = it
            judged = judged.model_copy(
                update={
                    "verdict": "needs_more",
                    "items": reopened_items,
                    "missing": _compute_missing_labels(pt_items, reopened_items)
                    or [f"Missing evidence for {pt.title}"],
                }
            )
        else:
            # Ensure every missing item carries an actionable on-site instruction
            annotated_items: dict[str, FilledItem] = {}
            for iid, it in judged.items.items():
                meta = items_by_id.get(iid)
                if it.status == "needs_more" and not it.note and meta is not None:
                    annotated_items[iid] = it.model_copy(update={"note": _missing_item_note(meta)})
                else:
                    annotated_items[iid] = it
            missing_list = list(judged.missing)
            if judged.verdict in ("needs_more", "conflict") and not missing_list:
                missing_list = _compute_missing_labels(pt_items, annotated_items)
            judged = judged.model_copy(
                update={"items": annotated_items, "missing": missing_list}
            )
        return pt.point_id, judged, list(extraction.not_applicable_blocks)

    extract_sem = asyncio.Semaphore(6)

    async def _safe_evaluate_point(pt: Point) -> tuple[str, PointCheck, list[str]]:
        async with extract_sem:
            return await _evaluate_point(pt)

    raw_evaluated = await asyncio.gather(
        *[_safe_evaluate_point(pt) for pt in points],
        return_exceptions=True,
    )
    all_points: dict[str, PointCheck] = {}
    declined_blocks: set[str] = set()
    for pt, res in zip(points, raw_evaluated):
        if isinstance(res, BaseException):
            logger.warning("Bulk point evaluation failed for %s: %s", pt.point_id, res)
            pt_items = [items_by_id[iid] for iid in pt.item_ids if iid in items_by_id]
            all_points[pt.point_id] = _build_missing_point_check(
                pt, pt_items, items_by_id, audit.property_metadata
            )
            continue
        pid, pcheck, na_blocks = res
        all_points[pid] = pcheck
        for blk in na_blocks:
            norm = blk.strip().lower()
            if norm in ("hp", "heat pump", "heat_pump"):
                declined_blocks.add("heat pump")
            elif norm in ("pv", "solar", "solar pv"):
                declined_blocks.add("pv")
            elif norm:
                declined_blocks.add(norm)

    # Mark points belonging to explicitly declined blocks as skipped / not_applicable
    # while keeping any attached photo_checks so photo-quality checks still run.
    if declined_blocks:
        points_by_id = {pt.point_id: pt for pt in points}
        for pid, pcheck in list(all_points.items()):
            pt = points_by_id.get(pid)
            if not pt or pt.block.strip().lower() not in declined_blocks:
                continue
            updated_items = {}
            for iid, it in pcheck.items.items():
                if it.source == "installer":
                    updated_items[iid] = it.model_copy(deep=True)
                    continue
                meta = items_by_id.get(iid)
                empty_val: Any = [] if (meta and meta.type == "Image") else None
                updated_items[iid] = it.model_copy(
                    update={
                        "value": empty_val,
                        "display_value": None,
                        "status": "not_applicable",
                        "note": f"Not applicable ({pt.block} declined during visit).",
                    }
                )
            all_points[pid] = pcheck.model_copy(
                update={
                    "verdict": "skipped",
                    "missing": [],
                    "items": updated_items,
                }
            )

    # 4. Run cross-checks, mirroring, derived photo quality, and risk flags
    checked_points = run_cross_checks(all_points, property_metadata=audit.property_metadata)

    flat_items = {}
    all_photo_checks: list[PhotoCheck] = []
    for pc in checked_points.values():
        flat_items.update(pc.items)
        all_photo_checks.extend(pc.photo_checks)

    if "grid_technical_installer" in checked_points and all_photo_checks:
        pq_item = derive_photo_quality_checkbox(all_photo_checks)
        checked_points["grid_technical_installer"].items["grid_pv_photo_quality"] = pq_item
        flat_items["grid_pv_photo_quality"] = pq_item

    mirrored = mirror_filled_items(flat_items, items_by_id, mirror_map)
    points_by_id_map = {pt.point_id: pt for pt in points}
    apply_mirrored_items_to_points(checked_points, mirrored, points_by_id_map, mirror_map)

    flags = await evaluate_flags_async(
        checked_points,
        allow_live_tavily=allow_live_tavily,
        property_metadata=audit.property_metadata,
    )

    with tracer.start_as_current_span("bulk_visit.completed") as span:
        span.set_attribute("audit.id", audit.audit_id)
        span.set_attribute("bulk.photos_count", len(photo_items))
        span.set_attribute("bulk.has_audio", audio_item is not None)
        span.set_attribute("bulk.flags_count", len(flags))
        emit_analytics_event(
            "bulk_visit_processed",
            audit_id=audit.audit_id,
            latency_ms=(time.perf_counter() - t_bulk_start) * 1000.0,
            payload={
                "photos_processed": len(photo_items),
                "has_audio": audio_item is not None,
                "transcript_chars": len(transcript_text),
                "flags_count": len(flags),
                "high_flags": [f.flag_id for f in flags if f.level == "high"],
            },
        )
        for fl in flags:
            if fl.level == "high":
                emit_security_event(
                    "flag.high_severity",
                    outcome="flagged",
                    audit_id=audit.audit_id,
                    detail=fl.text,
                    metadata={"flag_id": fl.flag_id, "needs_site_visit": fl.needs_site_visit},
                )

    completed_count = sum(1 for pc in checked_points.values() if pc.verdict == "complete")
    total_count = len(checked_points)
    missing_items_count = sum(
        1
        for pc in checked_points.values()
        for it in pc.items.values()
        if it.status in ("needs_more", "conflict", "installer_todo")
    )

    summary_parts = [
        f"Bulk after-visit upload processed for {audit.address}.",
        f"Checklist: {completed_count}/{total_count} points verified.",
    ]
    if missing_items_count > 0:
        summary_parts.append(
            f"{missing_items_count} action item(s) still need photos or on-site confirmation."
        )
    if audio_item is not None:
        summary_parts.append(
            "Visit audio transcribed and extracted."
            if transcript_text
            else "Visit audio saved (no transcript extracted)."
        )
    if photo_items:
        summary_parts.append(f"{len(photo_items)} visit photo(s) classified and analyzed.")
    if flags:
        summary_parts.append(f"{len(flags)} technical/safety flag(s) raised for review.")

    summary_msg = ChatMessage(
        message_id=f"msg_{uuid4().hex[:12]}",
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        sender=MessageSender(role="agent", name="SiteCheck Assistant"),
        text=" ".join(summary_parts),
        attachments=[],
        delivery_status="read",
        created_at=utc_now(),
    )
    store.add_message(summary_msg)
    created_messages.append(summary_msg)

    agent_state = AuditAgentState(
        state="ready_for_review",
        status_detail=(
            f"Bulk upload processed ({completed_count}/{total_count} points verified, "
            f"{missing_items_count} action item(s) missing)."
            if missing_items_count > 0
            else f"Bulk after-visit upload processed ({completed_count}/{total_count} points, {len(photo_items)} photos)."
        ),
        current_point_id=None,
        current_point_title=None,
        step_index=total_count,
        total_steps=total_count,
        attempts_on_current_point=0,
        last_turn_at=utc_now(),
    )

    return BulkVisitResult(
        outbound_messages=created_messages,
        updated_points=checked_points,
        flags=flags,
        agent_state=agent_state,
        transcript_text=transcript_text,
        photos_processed=len(photo_items),
    )


async def apply_item_photo_correction(
    *,
    audit: AuditDetail,
    item_id: str,
    media_record: MediaRecord,
    image_path: Path,
    store: SQLiteStore,
    note: str | None = None,
    use_llm: bool = True,
    allow_live_tavily: bool = False,
) -> ItemPhotoCorrectionResult:
    """Inspect an individual correction photo for a checklist item and recompute point/audit state."""
    points = load_points()
    points_by_id = {pt.point_id: pt for pt in points}
    items = default_checklist_items()
    items_by_id = {it.id: it for it in items}
    mirror_map = build_mirror_map(items)

    # Locate target point (either already in checklist or via schema)
    target_point_id: str | None = None
    for pid, pcheck in audit.checklist.points.items():
        if item_id in pcheck.items:
            target_point_id = pid
            break
    if target_point_id is None:
        for pt in points:
            if item_id in pt.item_ids:
                target_point_id = pt.point_id
                break
    if target_point_id is None:
        raise LookupError(f"Checklist item not found: {item_id}")

    point_def = points_by_id.get(target_point_id)
    item_meta = items_by_id.get(item_id)
    if point_def is None:
        raise LookupError(f"Checklist point definition not found: {target_point_id}")

    pt_items = [items_by_id[iid] for iid in point_def.item_ids if iid in items_by_id]

    # Pick a collision-free display filename matching the stored attachment caption
    base_name = media_record.original_filename or f"{media_record.media_id}.jpg"
    existing_captions = {
        att.caption
        for msg in audit.messages
        for att in msg.attachments
        if att.caption and att.media_id != media_record.media_id
    }
    display_name = (
        f"{media_record.media_id[-6:]}_{base_name}" if base_name in existing_captions else base_name
    )

    # Candidate slots prioritize the target image item's slots
    candidate_slots: list[ChecklistPart] = []
    if item_meta and item_meta.type == "Image" and item_meta.parts:
        candidate_slots.extend(item_meta.parts)
    else:
        for m in pt_items:
            if m.type == "Image":
                candidate_slots.extend(m.parts)

    photo_check = await inspect_photo(
        image_path,
        point_def,
        candidate_slots=candidate_slots,
        display_name=display_name,
        use_llm=use_llm,
        use_cache=False,
    )
    if item_meta and item_meta.type == "Image" and item_meta.parts and not photo_check.slot_part_id:
        photo_check = photo_check.model_copy(update={"slot_part_id": item_meta.parts[0].id})

    # Persist photo as an attachment message so Photo Gallery & checklist thumbnails resolve it
    photo_att = media_record.to_chat_attachment(
        caption=display_name,
        role="homeowner_photo",
    )
    item_title = item_meta.title if item_meta else item_id
    correction_msg = ChatMessage(
        message_id=f"msg_{uuid4().hex[:12]}",
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        sender=MessageSender(role="installer", name="On-Site Installer"),
        text=f"Uploaded correction photo for {item_title} ({point_def.title}).",
        attachments=[photo_att],
        point_id=target_point_id,
        delivery_status="read",
        created_at=utc_now(),
    )
    store.add_message(correction_msg)

    # Clone checklist points and ensure target point & all item slots exist
    all_points: dict[str, PointCheck] = {
        pid: pc.model_copy(deep=True) for pid, pc in audit.checklist.points.items()
    }
    point_check = all_points.get(target_point_id)
    if point_check is None:
        point_check = _build_missing_point_check(
            point_def, pt_items, items_by_id, audit.property_metadata
        )
        all_points[target_point_id] = point_check

    for meta in pt_items:
        if meta.id not in point_check.items:
            point_check.items[meta.id] = FilledItem(
                item_id=meta.id,
                title=meta.title,
                value=[] if meta.type == "Image" else None,
                status="needs_more",
                source="ai",
                note=_missing_item_note(meta),
            )

    point_check.photo_checks.append(photo_check)
    point_check.attempts += 1
    target_item = point_check.items[item_id]

    is_accepted = bool(photo_check.clear and photo_check.on_target)
    if is_accepted:
        # Clear retakes that belonged to the same image slot (or all if single image slot)
        target_slot_ids = {p.id for p in item_meta.parts} if (item_meta and item_meta.parts) else set()
        if target_slot_ids:
            rejected_same_slot = {
                pc.file for pc in point_check.photo_checks
                if not (pc.clear and pc.on_target) and pc.slot_part_id in target_slot_ids
            }
            point_check.retake = [
                r for r in point_check.retake if r.file not in rejected_same_slot
            ]
        else:
            point_check.retake = []

        if item_meta and item_meta.type == "Image":
            existing_files = [
                f for f in (target_item.value if isinstance(target_item.value, list) else [])
                if isinstance(f, str)
            ]
            if display_name not in existing_files:
                existing_files.append(display_name)
            target_item.value = existing_files
            target_item.display_value = ", ".join(existing_files)
            target_item.status = "complete"
            target_item.source = "installer"
            target_item.confidence = round(max(0.85, photo_check.slot_confidence), 2)
            target_item.note = note
            if not any(ev.type == "photo" and ev.file == display_name for ev in target_item.evidence):
                target_item.evidence.append(
                    Evidence(type="photo", file=display_name, quote="On-site correction photo")
                )
        else:
            # Non-image item corrected via supporting photo: extract structured answer from observations if available
            extracted = await extract_point_answers(
                point_def,
                pt_items,
                note or "",
                [photo_check],
                turn_id=f"photo_fix_{item_id}",
                use_llm=use_llm,
            )
            extracted_item = extracted.filled_items.get(item_id)
            if extracted_item and extracted_item.value not in (None, "", []):
                target_item.value = extracted_item.value
                target_item.display_value = extracted_item.display_value
                target_item.confidence = extracted_item.confidence
                target_item.evidence.extend(extracted_item.evidence)
            else:
                if target_item.value in (None, "", []):
                    target_item.value = display_name
                if not target_item.display_value:
                    target_item.display_value = f"Verified via photo ({display_name})"
                target_item.confidence = round(max(0.85, photo_check.slot_confidence), 2)
            target_item.status = "complete"
            target_item.source = "installer"
            target_item.note = note or "Verified with on-site correction photo."
            if not any(ev.type == "photo" and ev.file == display_name for ev in target_item.evidence):
                target_item.evidence.append(
                    Evidence(type="photo", file=display_name, quote="On-site correction photo")
                )

        # Also run deterministic derive rules & observation extraction for sibling missing items on this point
        derived = apply_point_derive_rules(
            point_def.derive, point_check.photo_checks, turn_id=f"photo_fix_{item_id}"
        )
        for did, d_item in derived.items():
            if did == item_id:
                continue
            existing_sibling = point_check.items.get(did)
            if existing_sibling and existing_sibling.source == "installer":
                continue
            if d_item.value not in (None, "", []):
                point_check.items[did] = d_item

        if photo_check.observations:
            try:
                obs_extract = await extract_point_answers(
                    point_def,
                    pt_items,
                    "",
                    [photo_check],
                    turn_id=f"photo_fix_{item_id}",
                    use_llm=False,
                )
                for sid, s_item in obs_extract.filled_items.items():
                    if sid == item_id or s_item.value in (None, "", []):
                        continue
                    prev_sib = point_check.items.get(sid)
                    if prev_sib and (prev_sib.source == "installer" or prev_sib.status == "complete"):
                        continue
                    point_check.items[sid] = s_item
            except Exception as exc:
                logger.warning("Sibling observation extraction skipped for %s: %s", item_id, exc)
    else:
        reason = (
            photo_check.what_is_wrong
            or (photo_check.quality.spoken_reasons[0] if photo_check.quality.spoken_reasons else None)
            or "Photo is unclear or off-target — please upload a clearer photo."
        )
        point_check.retake.append(RetakeRequest(file=display_name, reason=reason))
        target_item.status = "needs_more"
        target_item.display_value = "Retake needed"
        target_item.note = reason
        target_item.confidence = 0.25
        if not any(ev.type == "photo" and ev.file == display_name for ev in target_item.evidence):
            target_item.evidence.append(Evidence(type="photo", file=display_name))

    # Recompute point missing list and verdict
    missing_labels = _compute_missing_labels(pt_items, point_check.items)
    if any(it.status == "conflict" for it in point_check.items.values()) or point_check.conflicts:
        point_check.verdict = "conflict"
        point_check.missing = missing_labels
    elif (
        any(it.status in ("needs_more", "installer_todo") for it in point_check.items.values())
        or point_check.retake
    ):
        point_check.verdict = "needs_more"
        point_check.missing = missing_labels
    else:
        point_check.verdict = "complete"
        point_check.missing = []
        point_check.retake = []

    # Re-run cross-checks, photo quality derivation, mirroring, and flags across entire audit
    checked_points = run_cross_checks(all_points, property_metadata=audit.property_metadata)
    flat_items: dict[str, FilledItem] = {}
    all_photo_checks: list[PhotoCheck] = []
    for pc in checked_points.values():
        flat_items.update(pc.items)
        all_photo_checks.extend(pc.photo_checks)

    if "grid_technical_installer" in checked_points and all_photo_checks:
        pq_item = derive_photo_quality_checkbox(all_photo_checks)
        checked_points["grid_technical_installer"].items["grid_pv_photo_quality"] = pq_item
        flat_items["grid_pv_photo_quality"] = pq_item

    mirrored = mirror_filled_items(flat_items, items_by_id, mirror_map)
    points_by_id_map = {pt.point_id: pt for pt in points}
    apply_mirrored_items_to_points(checked_points, mirrored, points_by_id_map, mirror_map)

    flags = await evaluate_flags_async(
        checked_points,
        allow_live_tavily=allow_live_tavily,
        property_metadata=audit.property_metadata,
    )

    with get_tracer("app.services.bulk_visit").start_as_current_span("bulk_visit.item_photo_corrected") as span:
        span.set_attribute("audit.id", audit.audit_id)
        span.set_attribute("point.id", target_point_id)
        span.set_attribute("vision.clear", bool(photo_check.clear))
        span.set_attribute("vision.on_target", bool(photo_check.on_target))
        emit_analytics_event(
            "item_photo_corrected",
            audit_id=audit.audit_id,
            point_id=target_point_id,
            payload={
                "clear": bool(photo_check.clear),
                "on_target": bool(photo_check.on_target),
                "flags_count": len(flags),
            },
        )

    return ItemPhotoCorrectionResult(
        updated_point=checked_points[target_point_id],
        updated_points=checked_points,
        flags=flags,
        photo_check=photo_check,
        message=correction_msg,
    )
