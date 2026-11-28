"""Point definitions loader and helpers for conversation ordering and lookup."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.models import CheckMode, Point, QuickReply

POINTS_YAML_PATH = Path(__file__).resolve().parent / "points.yaml"


class PointMeta:
    """Rich wrapper around frozen Point model with extra UI hints (quick replies, ref image)."""

    def __init__(
        self,
        point: Point,
        *,
        quick_replies: list[QuickReply] | None = None,
        reference_image: str | None = None,
    ) -> None:
        self.point = point
        self.quick_replies = quick_replies or []
        self.reference_image = reference_image


@lru_cache(maxsize=2)
def load_points_meta(yaml_path: Path = POINTS_YAML_PATH) -> list[PointMeta]:
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    result: list[PointMeta] = []
    for entry in raw.get("points") or []:
        qrs = [QuickReply.model_validate(q) for q in (entry.get("quick_replies") or [])]
        ref_img = entry.get("reference_image")
        point_fields: dict[str, Any] = {
            k: v
            for k, v in entry.items()
            if k not in ("quick_replies", "reference_image")
        }
        result.append(
            PointMeta(
                Point.model_validate(point_fields),
                quick_replies=qrs,
                reference_image=ref_img,
            )
        )
    return result


def load_points(yaml_path: Path = POINTS_YAML_PATH) -> list[Point]:
    return [pm.point for pm in load_points_meta(yaml_path)]


def get_points_by_id(yaml_path: Path = POINTS_YAML_PATH) -> dict[str, Point]:
    return {p.point_id: p for p in load_points(yaml_path)}


def get_points_meta_by_id(yaml_path: Path = POINTS_YAML_PATH) -> dict[str, PointMeta]:
    return {pm.point.point_id: pm for pm in load_points_meta(yaml_path)}


def get_interactive_points(
    mode: CheckMode = "homeowner",
    ordered_point_ids: list[str] | None = None,
    *,
    not_applicable_blocks: set[str] | None = None,
) -> list[Point]:
    """Return ordered list of points that the bot asks in the given mode.

    If `ordered_point_ids` is provided and non-empty (e.g., a custom/demo subset), preserve that order
    while still filtering out installer-only points in homeowner mode.
    """
    na_blocks = {b.lower() for b in (not_applicable_blocks or set())}
    all_by_id = get_points_by_id()

    if ordered_point_ids:
        candidates = [all_by_id[pid] for pid in ordered_point_ids if pid in all_by_id]
        has_interactive = any(
            (mode != "homeowner" or pt.audience != "installer") for pt in candidates
        )
        if not has_interactive:
            candidates = load_points()
    else:
        candidates = load_points()

    selected: list[Point] = []
    for pt in candidates:
        if pt.block.lower() in na_blocks:
            continue
        if mode == "homeowner" and pt.audience == "installer":
            continue
        selected.append(pt)
    return selected


def get_installer_points(ordered_point_ids: list[str] | None = None) -> list[Point]:
    """Return installer-only points (auto-marked installer_todo in homeowner mode)."""
    all_points = load_points()
    if ordered_point_ids:
        id_set = set(ordered_point_ids)
        installer_subset = [p for p in all_points if p.audience == "installer" and p.point_id in id_set]
        if installer_subset:
            return installer_subset
    return [p for p in all_points if p.audience == "installer"]
