"""Explainable mismatch score calculator and decision suggestion engine (A6)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.checklist.points import get_points_by_id
from app.models import DecisionSuggestion, Flag, Mismatch, MismatchReason, PointCheck

DECISION_YAML_PATH = Path(__file__).resolve().parent / "decision.yaml"


@lru_cache(maxsize=2)
def load_decision_config(path: Path = DECISION_YAML_PATH) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def compute_mismatch(
    points: dict[str, PointCheck],
    flags: list[Flag],
    *,
    config_path: Path = DECISION_YAML_PATH,
) -> Mismatch:
    """Compute weighted mismatch score with every contributing reason and decision suggestion."""
    cfg = load_decision_config(config_path)
    weights = cfg.get("weights") or {}
    thresholds = cfg.get("thresholds") or {}
    low_conf_thresh = float(cfg.get("low_confidence_threshold", 0.65))
    max_retakes = int(cfg.get("max_retakes", 2))

    points_meta = get_points_by_id()
    reasons: list[MismatchReason] = []
    has_site_visit_flag = False
    has_critical_conflict = False

    # 1. Flags
    for flag in flags:
        if flag.needs_site_visit:
            has_site_visit_flag = True
            reasons.append(
                MismatchReason(
                    text=f"On-site safety flag: {flag.text}",
                    weight=float(weights.get("site_visit_flag", 5.0)),
                    item_ids=list(flag.item_ids),
                )
            )
        elif flag.level == "high":
            reasons.append(
                MismatchReason(
                    text=f"High-priority flag: {flag.text}",
                    weight=float(weights.get("high_flag", 1.0)),
                    item_ids=list(flag.item_ids),
                )
            )
        elif flag.level == "medium":
            reasons.append(
                MismatchReason(
                    text=f"Medium flag: {flag.text}",
                    weight=float(weights.get("medium_flag", 0.5)),
                    item_ids=list(flag.item_ids),
                )
            )

    # 2. Per-point conflicts, failed photos, skipped guided points, low-confidence answers
    seen_conflicts: dict[str, tuple[float, bool, str, list[str]]] = {}

    for pid, pc in points.items():
        pt = points_meta.get(pid)
        is_critical = bool(pt.critical) if pt else False
        is_guided = bool(pt and pt.audience == "guided")
        is_installer_only = bool(pt and pt.audience == "installer")

        if is_installer_only:
            continue

        # Skip points marked completely not_applicable (e.g. PV block skipped for heat-pump-only home)
        if pc.items and all(it.status == "not_applicable" for it in pc.items.values()):
            continue

        # Unresolved conflicts (deduplicate cross-point conflict recorded on both endpoints)
        for conflict in pc.conflicts:
            w = float(
                weights.get("critical_conflict", 3.0)
                if is_critical
                else weights.get("minor_conflict", 1.5)
            )
            item_ids = list(pc.items.keys()) or [pid]
            if conflict in seen_conflicts:
                prev_w, prev_crit, prev_title, prev_ids = seen_conflicts[conflict]
                merged_ids = list(dict.fromkeys(prev_ids + item_ids))
                seen_conflicts[conflict] = (
                    max(prev_w, w),
                    prev_crit or is_critical,
                    prev_title if prev_w >= w else (pc.title or pid),
                    merged_ids,
                )
            else:
                seen_conflicts[conflict] = (w, is_critical, pc.title or pid, item_ids)

        # Photos failed after max retakes
        photo_failed_after_retakes = False
        if pc.attempts >= max_retakes and pc.photo_checks:
            any_accepted = any(ph.clear and ph.on_target for ph in pc.photo_checks)
            if not any_accepted:
                photo_failed_after_retakes = True
                reasons.append(
                    MismatchReason(
                        text=f"Photo still unclear after {pc.attempts} attempts on {pc.title or pid}",
                        weight=float(weights.get("failed_photo_after_retakes", 2.0)),
                        item_ids=list(pc.items.keys()) or [pid],
                    )
                )

        # Required guided point skipped by homeowner (don't double-count retake-capped points)
        if pc.verdict == "skipped" and is_guided and pc.attempts > 0 and not photo_failed_after_retakes:
            reasons.append(
                MismatchReason(
                    text=f"Required guided point skipped: {pc.title or pid}",
                    weight=float(weights.get("skipped_required_guided", 1.5)),
                    item_ids=list(pc.items.keys()) or [pid],
                )
            )

        # Low-confidence AI answers
        for iid, item in pc.items.items():
            if (
                item.source == "ai"
                and item.status == "complete"
                and item.value not in (None, "", [])
                and 0.0 < item.confidence < low_conf_thresh
            ):
                reasons.append(
                    MismatchReason(
                        text=f"Low-confidence answer on {item.title or iid} ({int(item.confidence * 100)}%)",
                        weight=float(weights.get("low_confidence_answer", 0.75)),
                        item_ids=[iid],
                    )
                )

    for conflict_text, (w, is_crit, title, item_ids) in seen_conflicts.items():
        if is_crit:
            has_critical_conflict = True
        label = "Critical conflict" if is_crit else "Conflict"
        reasons.append(
            MismatchReason(
                text=f"{label} on {title}: {conflict_text}",
                weight=w,
                item_ids=item_ids,
            )
        )

    score = round(sum(r.weight for r in reasons), 2)
    visit_min = float(thresholds.get("visit_min_score", 5.0))
    call_min = float(thresholds.get("call_min_score", 1.5))

    suggestion: DecisionSuggestion
    if has_site_visit_flag or score >= visit_min or (has_critical_conflict and score >= 4.0):
        suggestion = "visit"
    elif score >= call_min or has_critical_conflict:
        suggestion = "call"
    else:
        suggestion = "approve"

    return Mismatch(score=score, reasons=reasons, suggestion=suggestion)
