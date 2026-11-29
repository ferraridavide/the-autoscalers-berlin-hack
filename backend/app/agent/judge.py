"""Completeness judge (C2/C3): code rules + criteria + derive + conflict detection + max-2-retake cap."""

from __future__ import annotations

import re

from app.agent.extract import PointExtractionResult, _extract_passage_dimensions
from app.checklist.derive import apply_point_derive_rules
from app.models import (
    ChecklistItem,
    Evidence,
    FilledItem,
    PhotoCheck,
    Point,
    PointCheck,
    RetakeRequest,
)

MAX_RETAKES = 2


def _has_both_dimensions(text: str, value: str | None) -> tuple[bool, list[str]]:
    """Verify narrowest passage includes both width AND height."""
    combined = f"{text or ''} {value or ''}"
    w, h, _ = _extract_passage_dimensions(combined)
    missing: list[str] = []
    if w is None:
        missing.append("Doorway width (in cm)")
    if h is None:
        missing.append("Doorway height (in cm)")
    return (len(missing) == 0), missing


def _merge_items(
    existing: dict[str, FilledItem],
    new_items: dict[str, FilledItem],
) -> dict[str, FilledItem]:
    merged = {k: v.model_copy(deep=True) for k, v in existing.items()}
    for iid, new_item in new_items.items():
        prev = merged.get(iid)
        if prev and prev.source == "installer":
            # Never overwrite installer-locked edits
            continue
        if prev and prev.value not in (None, "", []) and prev.value != new_item.value:
            # Keep previous evidence in superseded
            sup = list(prev.superseded) + list(prev.evidence)
            item_copy = new_item.model_copy(deep=True)
            item_copy.superseded = sup + list(item_copy.superseded)
            merged[iid] = item_copy
        else:
            merged[iid] = new_item.model_copy(deep=True)
    return merged


def judge_point(
    point: Point,
    items_meta: list[ChecklistItem],
    extraction: PointExtractionResult,
    new_photo_checks: list[PhotoCheck],
    *,
    existing_point_check: PointCheck | None = None,
    combined_text: str = "",
    turn_id: str | None = None,
) -> PointCheck:
    """Evaluate completeness, photo retakes, derive rules, and conflicts for a single checklist point."""
    prev_attempts = existing_point_check.attempts if existing_point_check else 0
    attempts = prev_attempts + 1

    prev_photos = list(existing_point_check.photo_checks) if existing_point_check else []
    all_photos = prev_photos + list(new_photo_checks)

    prev_items = dict(existing_point_check.items) if existing_point_check else {}
    items = _merge_items(prev_items, extraction.filled_items)

    # Ensure every item belonging to this point has a slot entry
    meta_by_id = {m.id: m for m in items_meta}
    for iid in point.item_ids:
        if iid not in items and iid in meta_by_id:
            items[iid] = FilledItem(
                item_id=iid,
                title=meta_by_id[iid].title,
                value=[] if meta_by_id[iid].type == "Image" else None,
                status="needs_more",
                source="ai",
            )

    # 1. Explicit skip handling
    if extraction.skip_requested:
        for iid, it in items.items():
            if it.status != "complete":
                it.status = "installer_todo"
                it.note = extraction.skip_reason or "Homeowner skipped — installer to check."
                if combined_text.strip() and not it.evidence:
                    it.evidence.append(Evidence(type="voice", turn_id=turn_id, quote=combined_text.strip()[:220]))
        return PointCheck(
            point_id=point.point_id,
            title=point.title,
            verdict="skipped",
            missing=[f"Skipped by homeowner ({point.title})"],
            retake=[],
            conflicts=[],
            attempts=attempts,
            items=items,
            photo_checks=all_photos,
            reply_text="",
        )

    # 2. Apply deterministic derive rules (e.g., meter cabinet replacement from photo observations)
    derived = apply_point_derive_rules(point.derive, all_photos, turn_id=turn_id)
    for iid, d_item in derived.items():
        if iid in items and items[iid].source == "installer":
            continue
        if d_item.value in (None, "", []) and iid in items and items[iid].value not in (None, "", []):
            continue
        items[iid] = d_item

    # 3. Check image items & photo retakes
    required_image_items = [m for m in items_meta if m.type == "Image" and m.required]
    accepted_photos = [pc for pc in all_photos if pc.clear and pc.on_target]
    rejected_new_photos = [pc for pc in new_photo_checks if not (pc.clear and pc.on_target)]

    retakes: list[RetakeRequest] = []
    for pc in rejected_new_photos:
        reason = (
            pc.what_is_wrong
            or (pc.quality.spoken_reasons[0] if pc.quality.spoken_reasons else None)
            or "The photo wasn't clear enough — please take one more."
        )
        retakes.append(RetakeRequest(file=pc.file, reason=reason))

    # Populate image items with accepted photos matched by slot_part_id when multiple
    # image items exist on the same point (and record rejected photos in superseded).
    image_items = [m for m in items_meta if m.type == "Image"]
    for img_meta in image_items:
        if img_meta.id in items and items[img_meta.id].source == "installer":
            continue
        slot_ids = {p.id for p in img_meta.parts}
        if len(image_items) > 1 and slot_ids:
            matched_accepted = [pc for pc in accepted_photos if pc.slot_part_id in slot_ids]
            matched_rejected_new = [pc for pc in rejected_new_photos if pc.slot_part_id in slot_ids]
            matched_rejected_all = [
                pc for pc in all_photos
                if not (pc.clear and pc.on_target) and pc.slot_part_id in slot_ids
            ]
            # Fallback for unassigned/unclassified photos on required primary image items
            if not matched_accepted and img_meta.required:
                other_slots = {
                    p.id
                    for other in image_items
                    if other.id != img_meta.id
                    for p in other.parts
                }
                matched_accepted = [
                    pc for pc in accepted_photos
                    if not pc.slot_part_id or pc.slot_part_id not in other_slots
                ]
        else:
            matched_accepted = accepted_photos
            matched_rejected_new = rejected_new_photos
            matched_rejected_all = [pc for pc in all_photos if not (pc.clear and pc.on_target)]

        if matched_accepted:
            files = [pc.file for pc in matched_accepted]
            items[img_meta.id] = FilledItem(
                item_id=img_meta.id,
                title=img_meta.title,
                value=files,
                display_value=", ".join(files),
                confidence=round(max(pc.slot_confidence for pc in matched_accepted), 2),
                evidence=[Evidence(type="photo", turn_id=turn_id, file=f) for f in files],
                superseded=[
                    Evidence(
                        type="photo",
                        file=r.file,
                        quote=f"Rejected: {r.what_is_wrong or 'quality check failed'}",
                    )
                    for r in matched_rejected_all
                ],
                status="complete",
                source="ai",
            )
        elif matched_rejected_new:
            bad = matched_rejected_new[-1]
            items[img_meta.id] = FilledItem(
                item_id=img_meta.id,
                title=img_meta.title,
                value=[],
                display_value="Retake requested",
                confidence=0.25,
                evidence=[Evidence(type="photo", turn_id=turn_id, file=bad.file)],
                status="needs_more",
                source="ai",
                note=bad.what_is_wrong,
            )

    # 4. Detect direct point-level conflicts (photos beat homeowner guesses!)
    conflicts: list[str] = list(existing_point_check.conflicts) if existing_point_check else []

    if point.point_id == "pv_meter_cabinet" and extraction.homeowner_claims_modern_cabinet:
        repl = items.get("pv_meter_cabinet_replacement")
        if repl and repl.value == "yes" and accepted_photos:
            photo_file = accepted_photos[-1].file
            conflict_msg = (
                f"Homeowner said the meter cabinet looks new/modern, but photo {photo_file} "
                "shows outdated equipment (screw-in fuses / wooden board / no free space)."
            )
            if conflict_msg not in conflicts:
                conflicts.append(conflict_msg)
            repl.status = "conflict"
            repl.note = "Photo observations override homeowner guess; planner review required."
            if combined_text.strip():
                repl.evidence.append(
                    Evidence(type="voice", turn_id=turn_id, quote=combined_text.strip()[:220])
                )

    if point.point_id == "pv_roof_surfaces" and accepted_photos:
        tile_item = items.get("pv_tile_type")
        for pc in accepted_photos:
            obs_dict = {o.key: o.value for o in pc.observations}
            if (
                tile_item
                and tile_item.value
                and obs_dict.get("tile_type")
                and str(obs_dict["tile_type"]).lower() != str(tile_item.value).lower()
            ):
                conflict_msg = (
                    f"Homeowner mentioned '{tile_item.display_value or tile_item.value}', "
                    f"but photo {pc.file} shows '{obs_dict['tile_type']}'."
                )
                if conflict_msg not in conflicts:
                    conflicts.append(conflict_msg)
                tile_item.status = "conflict"
                tile_item.note = conflict_msg

    # 5. Evaluate missing required items and criteria
    missing: list[str] = []

    # Cap rejected photos at 1 retry (2 total attempts) across ALL points (required or optional photos):
    # after the second bad photo, skip this question and flag missing items as installer_todo for inspector review.
    if rejected_new_photos and not accepted_photos and attempts >= MAX_RETAKES:
        for iid, it in items.items():
            if it.status != "complete":
                it.status = "installer_todo"
                it.note = f"Photo still unclear after {attempts} attempts — inspector to review."
        return PointCheck(
            point_id=point.point_id,
            title=point.title,
            verdict="skipped",
            missing=[f"Clear photo still needed after {attempts} attempts"],
            retake=[],
            conflicts=conflicts,
            attempts=attempts,
            items=items,
            photo_checks=all_photos,
            reply_text="",
        )

    # Check if required photo is still missing
    if required_image_items and not accepted_photos:
        missing.append(f"Clear photo: {required_image_items[0].title}")

    # Special criterion: narrowest passage needs BOTH width and height
    if point.point_id == "hp_indoor_passage":
        passage_item = items.get("hp_narrowest_passage")
        val_str = str(passage_item.value) if passage_item and passage_item.value else None
        ok_dims, missing_dims = _has_both_dimensions(combined_text, val_str)
        if not ok_dims:
            missing.extend(missing_dims)
            if passage_item:
                passage_item.status = "needs_more"
        elif passage_item:
            passage_item.status = "complete"

    # Check other required non-image items
    for meta in items_meta:
        if meta.type == "Image" or not meta.required:
            continue
        if meta.id == "hp_narrowest_passage":
            continue
        # Derived items only become required once photo exists
        if point.derive and meta.id in point.derive:
            continue
        filled_item = items.get(meta.id)
        if not filled_item or filled_item.value in (None, "", []):
            # For roof point, if we have a clear roof photo without tile_type, ask or let photo suffice if asbestos/other observed
            if meta.id == "pv_tile_type" and accepted_photos:
                obs_keys = {o.key for pc in accepted_photos for o in pc.observations}
                if "roof_covering" in obs_keys or "tile_type" in obs_keys:
                    continue
            missing.append(meta.title)

    # 6. Determine verdict
    if retakes and not accepted_photos:
        verdict = "needs_more"
    elif missing:
        # Don't loop forever on text follow-ups either (max 3 attempts -> move on as skipped/installer_todo)
        if attempts >= 3:
            for iid, it in items.items():
                if it.status == "needs_more":
                    it.status = "installer_todo"
                    it.note = "Incomplete after follow-ups — installer to confirm."
            verdict = "conflict" if conflicts else "skipped"
            missing = []
        else:
            verdict = "needs_more"
    elif conflicts:
        verdict = "conflict"
    else:
        verdict = "complete"

    # Normalize optional unanswered items on completed points so they don't linger as needs_more
    if verdict in ("complete", "conflict"):
        for meta in items_meta:
            it = items.get(meta.id)
            if it and not meta.required and it.status == "needs_more" and it.value in (None, "", []):
                it.status = "not_applicable"

    return PointCheck(
        point_id=point.point_id,
        title=point.title,
        verdict=verdict,
        missing=missing,
        retake=retakes if verdict == "needs_more" else [],
        conflicts=conflicts,
        attempts=attempts,
        items=items,
        photo_checks=all_photos,
        reply_text="",
    )
