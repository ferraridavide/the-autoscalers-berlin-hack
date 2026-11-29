"""Deterministic derive rules that compute checklist values directly from photo observations."""

from __future__ import annotations

from typing import Any

from app.models import Evidence, FilledItem, PhotoCheck


def _obs_map(photo_checks: list[PhotoCheck]) -> list[tuple[PhotoCheck, dict[str, tuple[Any, float]]]]:
    result: list[tuple[PhotoCheck, dict[str, tuple[Any, float]]]] = []
    for pc in photo_checks:
        if not pc.clear or not pc.on_target:
            continue
        mapping: dict[str, tuple[Any, float]] = {}
        for obs in pc.observations:
            mapping[obs.key] = (obs.value, obs.confidence)
        result.append((pc, mapping))
    return result


def derive_meter_cabinet_replacement(
    photo_checks: list[PhotoCheck],
    *,
    turn_id: str | None = None,
) -> FilledItem | None:
    """Derive pv_meter_cabinet_replacement (yes | no | not_sure) from meter cabinet photo observations."""
    usable = _obs_map(photo_checks)
    if not usable:
        return None

    for pc, obs in reversed(usable):
        reasons: list[str] = []
        confidences: list[float] = []

        fuse_type, fuse_conf = obs.get("fuse_type", (None, 0.0))
        board_mat, board_conf = obs.get("board_material", (None, 0.0))
        meter_type, meter_conf = obs.get("meter_type", (None, 0.0))
        free_space, space_conf = obs.get("free_meter_space", (None, 0.0))
        cabinet_cond, cond_conf = obs.get("cabinet_condition", (None, 0.0))

        if fuse_type == "screw_in":
            reasons.append("screw_in_fuses")
            confidences.append(fuse_conf)
        if board_mat == "wood":
            reasons.append("wooden_board")
            confidences.append(board_conf)
        if meter_type == "ferraris":
            reasons.append("ferraris_meter")
            confidences.append(meter_conf)
        if free_space is False:
            reasons.append("no_free_meter_space")
            confidences.append(space_conf)

        # Definitive replacement needed: screw-in fuses OR wooden board OR (ferraris + no free space)
        if fuse_type == "screw_in" or board_mat == "wood" or (
            meter_type == "ferraris" and free_space is False
        ):
            avg_conf = round(sum(confidences) / max(len(confidences), 1), 2)
            return FilledItem(
                item_id="pv_meter_cabinet_replacement",
                title="Meter cabinet replacement needed?",
                value="yes",
                display_value="Yes",
                confidence=max(0.75, avg_conf),
                evidence=[
                    Evidence(
                        type="derived",
                        turn_id=turn_id,
                        file=pc.file,
                        quote=f"Derived from observations: {', '.join(reasons)}",
                    )
                ],
                status="complete",
                source="ai",
                note="Derived automatically from meter cabinet photo observations.",
            )

        # Mixed / ambiguous / tight plastic cabinet -> not_sure
        if fuse_type == "mixed" or cabinet_cond in ("tight", "mixed", "unclear"):
            mixed_reasons = reasons or [f"fuse_type={fuse_type}", f"condition={cabinet_cond}"]
            avg_conf = round(max(fuse_conf, cond_conf, 0.72), 2)
            return FilledItem(
                item_id="pv_meter_cabinet_replacement",
                title="Meter cabinet replacement needed?",
                value="not_sure",
                display_value="Not sure",
                confidence=avg_conf,
                evidence=[
                    Evidence(
                        type="derived",
                        turn_id=turn_id,
                        file=pc.file,
                        quote=f"Derived as uncertain from observations: {', '.join(mixed_reasons)}",
                    )
                ],
                status="complete",
                source="ai",
                note="Mixed or tight cabinet — electrician should confirm replacement.",
            )

        # Modern cabinet: circuit breakers, non-wood board, modern/digital meter
        if fuse_type in ("breakers", "modern") and board_mat != "wood" and free_space is not False:
            modern_reasons = ["modern_breakers"]
            modern_confs = [fuse_conf or 0.85]
            if meter_type in ("digital", "smart"):
                modern_reasons.append(f"{meter_type}_meter")
                modern_confs.append(meter_conf or 0.85)
            if free_space is True:
                modern_reasons.append("free_meter_space")
                modern_confs.append(space_conf or 0.85)
            return FilledItem(
                item_id="pv_meter_cabinet_replacement",
                title="Meter cabinet replacement needed?",
                value="no",
                display_value="No",
                confidence=round(sum(modern_confs) / len(modern_confs), 2),
                evidence=[
                    Evidence(
                        type="derived",
                        turn_id=turn_id,
                        file=pc.file,
                        quote=f"Derived from observations: {', '.join(modern_reasons)}",
                    )
                ],
                status="complete",
                source="ai",
                note="Modern cabinet detected — replacement likely not needed.",
            )

    return None


def derive_photo_quality_checkbox(all_photo_checks: list[PhotoCheck]) -> FilledItem:
    """Derive the 4-part photo quality checklist item across accepted and unresolved rejected photos."""
    accepted = [pc for pc in all_photo_checks if pc.clear and pc.on_target]
    accepted_slots = {pc.slot_part_id for pc in accepted if pc.slot_part_id}
    unresolved_rejected = [
        pc
        for pc in all_photo_checks
        if not (pc.clear and pc.on_target)
        and (not pc.slot_part_id or pc.slot_part_id not in accepted_slots)
    ]

    if not accepted and not unresolved_rejected:
        return FilledItem(
            item_id="grid_pv_photo_quality",
            title="Photo quality check",
            value=[],
            display_value="No verified photos yet",
            confidence=0.5,
            evidence=[],
            status="installer_todo",
            source="ai",
        )

    evaluated = accepted + unresolved_rejected
    all_issues = {issue.strip().lower() for pc in evaluated for issue in pc.quality.issues}
    checked: list[str] = []
    labels: list[str] = []

    if "blurry" not in all_issues:
        checked.append("sharp")
        labels.append("All photos sharp and readable")
    if "too_dark" not in all_issues and "glare" not in all_issues and "glare_or_overexposed" not in all_issues:
        checked.append("well_lit")
        labels.append("Adequate lighting without glare")
    if "finger_in_frame" not in all_issues and "obstructed" not in all_issues:
        checked.append("unobstructed")
        labels.append("No fingers or obstructions")
    if (
        all(pc.on_target for pc in evaluated)
        and "wrong_subject" not in all_issues
        and "door_closed" not in all_issues
    ):
        checked.append("complete_subject")
        labels.append("Full subject visible")

    quote = (
        f"Evaluated across {len(accepted)} verified photo(s) and "
        f"{len(unresolved_rejected)} photo(s) with unresolved quality issues."
        if unresolved_rejected
        else f"Evaluated across {len(accepted)} verified photo(s)."
    )
    return FilledItem(
        item_id="grid_pv_photo_quality",
        title="Photo quality check",
        value=checked,
        display_value=", ".join(labels) if labels else "Needs review",
        confidence=0.9,
        evidence=[Evidence(type="derived", quote=quote)],
        status="complete" if len(checked) == 4 and not unresolved_rejected else "installer_todo",
        source="ai",
        note=(
            f"Unresolved photo issue(s): {', '.join(sorted(all_issues))}."
            if unresolved_rejected and all_issues
            else None
        ),
    )


def apply_point_derive_rules(
    derive_spec: dict[str, Any] | None,
    photo_checks: list[PhotoCheck],
    *,
    turn_id: str | None = None,
) -> dict[str, FilledItem]:
    """Execute derive rules configured on a Point."""
    if not derive_spec:
        return {}
    derived: dict[str, FilledItem] = {}
    for item_id, rule_name in derive_spec.items():
        if rule_name == "meter_cabinet_replacement_from_photo":
            res = derive_meter_cabinet_replacement(photo_checks, turn_id=turn_id)
            if res is not None:
                derived[item_id] = res
        elif rule_name == "photo_quality_summary":
            derived[item_id] = derive_photo_quality_checkbox(photo_checks)
    return derived
