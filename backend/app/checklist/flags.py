"""Domain risk flag engine (rules.yaml + optional Tavily guidance enrichment)."""

from __future__ import annotations

import asyncio
import json
import os
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.checklist.crosscheck import _stated_neighbour_min_m, parse_desired_kwp
from app.models import Evidence, FilledItem, Flag, PhotoCheck, PointCheck, PropertyMetadata
from app.telemetry import get_tracer, record_span_exception, record_tavily_metrics

RULES_YAML_PATH = Path(__file__).resolve().parent / "rules.yaml"
TAVILY_CACHE_PATH = Path(__file__).resolve().parents[2] / "cache" / "tavily_guidance.json"


@lru_cache(maxsize=4)
def _load_flag_rules_cached(path: Path, mtime_ns: int) -> dict[str, dict[str, Any]]:
    del mtime_ns
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {r["flag_id"]: r for r in (raw.get("rules") or [])}


def load_flag_rules(path: Path = RULES_YAML_PATH) -> dict[str, dict[str, Any]]:
    return _load_flag_rules_cached(path, path.stat().st_mtime_ns)


def _load_tavily_cache() -> dict[str, str]:
    if TAVILY_CACHE_PATH.exists():
        try:
            return json.loads(TAVILY_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_tavily_cache(cache: dict[str, str]) -> None:
    try:
        TAVILY_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        TAVILY_CACHE_PATH.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception:
        pass


def resolve_guidance_url(rule: dict[str, Any], *, allow_live_tavily: bool = True) -> str | None:
    """Attach authoritative guidance URL via cached Tavily search or curated static fallback."""
    fallback = rule.get("fallback_guidance_url")
    if rule.get("level") != "high" or not allow_live_tavily:
        return fallback

    flag_id = rule["flag_id"]
    cache = _load_tavily_cache()
    if flag_id in cache:
        record_tavily_metrics(flag_id=flag_id, duration_ms=0.2, status="ok", cached=True)
        return cache[flag_id]

    api_key = os.environ.get("TAVILY_API_KEY", "").strip()
    query = rule.get("tavily_query")
    if not api_key or not query:
        return fallback

    tracer = get_tracer("app.checklist.flags")
    t0 = time.perf_counter()
    with tracer.start_as_current_span("guidance.tavily_search") as span:
        span.set_attribute("flag.id", flag_id)
        try:
            from tavily import TavilyClient  # type: ignore

            client = TavilyClient(api_key=api_key)
            res = client.search(query=query, max_results=2)
            results = res.get("results") or []
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            span.set_attribute("tavily.results_count", len(results))
            if results and results[0].get("url"):
                url = str(results[0]["url"])
                cache[flag_id] = url
                _save_tavily_cache(cache)
                record_tavily_metrics(flag_id=flag_id, duration_ms=elapsed_ms, status="ok", cached=False)
                return url
            record_tavily_metrics(flag_id=flag_id, duration_ms=elapsed_ms, status="empty", cached=False)
        except Exception as exc:
            record_span_exception(span, exc)
            record_tavily_metrics(
                flag_id=flag_id,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                status="error",
                cached=False,
            )

    return fallback


def _collect_all(
    points: dict[str, PointCheck],
) -> tuple[dict[str, FilledItem], list[PhotoCheck]]:
    items: dict[str, FilledItem] = {}
    photos: list[PhotoCheck] = []
    for pc in points.values():
        items.update(pc.items)
        photos.extend(pc.photo_checks)
    return items, photos


def _find_obs(
    photos: list[PhotoCheck], key: str
) -> list[tuple[PhotoCheck, Any, float]]:
    matches: list[tuple[PhotoCheck, Any, float]] = []
    for ph in photos:
        if not ph.clear:
            continue
        for obs in ph.observations:
            if obs.key == key:
                matches.append((ph, obs.value, obs.confidence))
    return matches


def evaluate_flags(
    points: dict[str, PointCheck],
    *,
    allow_live_tavily: bool = True,
    property_metadata: PropertyMetadata | None = None,
) -> list[Flag]:
    """Evaluate domain flag rules across checklist items, photo observations, and 3D roof intel."""
    rules = load_flag_rules()
    items, photos = _collect_all(points)
    flags: list[Flag] = []

    # 1. Possible asbestos (corrugated fibre cement roof)
    asbestos_hits = [
        (ph, val)
        for ph, val, _ in _find_obs(photos, "roof_covering")
        if str(val).lower() in ("corrugated_fibre_cement", "asbestos", "eternit", "fibre_cement")
    ]
    asbestos_bool_hits = [
        (ph, val)
        for ph, val, _ in _find_obs(photos, "possible_asbestos")
        if val is True
    ]
    if asbestos_hits or asbestos_bool_hits:
        rule = rules["flag_asbestos_roof"]
        ev_files = {ph.file for ph, _ in (asbestos_hits + asbestos_bool_hits)}
        flags.append(
            Flag(
                flag_id="flag_asbestos_roof",
                level=rule["level"],
                text=rule["text"],
                item_ids=list(rule["item_ids"]),
                evidence=[
                    Evidence(type="photo", file=f, quote="Corrugated fibre-cement panels observed")
                    for f in sorted(ev_files)
                ],
                needs_site_visit=bool(rule["needs_site_visit"]),
                guidance_url=resolve_guidance_url(rule, allow_live_tavily=allow_live_tavily),
            )
        )

    # 2. Outdated meter cabinet (screw fuses, wooden board, no free meter space, or replacement=yes)
    #    Distinguish definitive outdated triggers from uncertain mixed fuses so flag text matches
    #    derive_meter_cabinet_replacement ("yes" vs "not_sure").
    definitive_cab_reasons: list[str] = []
    uncertain_cab_reasons: list[str] = []
    old_cab_files: set[str] = set()
    for ph, val, _ in _find_obs(photos, "fuse_type"):
        low_val = str(val).lower()
        if low_val == "screw_in":
            definitive_cab_reasons.append(f"fuse_type={val}")
            old_cab_files.add(ph.file)
        elif low_val == "mixed":
            uncertain_cab_reasons.append(f"fuse_type={val}")
            old_cab_files.add(ph.file)
    for ph, val, _ in _find_obs(photos, "board_material"):
        if str(val).lower() == "wood":
            definitive_cab_reasons.append("wooden board")
            old_cab_files.add(ph.file)
    for ph, val, _ in _find_obs(photos, "free_meter_space"):
        if val is False:
            definitive_cab_reasons.append("no free meter space")
            old_cab_files.add(ph.file)

    repl_item = items.get("pv_meter_cabinet_replacement")
    repl_is_yes = bool(repl_item and str(repl_item.value).lower() == "yes")
    is_definitive_old_cab = bool(definitive_cab_reasons) or repl_is_yes
    old_cab_reasons = definitive_cab_reasons + uncertain_cab_reasons
    if is_definitive_old_cab or uncertain_cab_reasons:
        rule = rules["flag_old_meter_cabinet"]
        ev = [
            Evidence(type="photo", file=f, quote=", ".join(sorted(set(old_cab_reasons))) or None)
            for f in sorted(old_cab_files)
        ]
        if not ev and repl_item:
            ev = list(repl_item.evidence[:2])
        detail = f" ({', '.join(sorted(set(old_cab_reasons)))})" if old_cab_reasons else ""
        if is_definitive_old_cab:
            flag_level = rule["level"]
            flag_text = f"Meter cabinet replacement likely{detail}. Verify VDE-AR-N 4100 compliance."
        else:
            flag_level = "medium"
            flag_text = (
                f"Meter cabinet replacement uncertain{detail} — electrician review needed to verify "
                "VDE-AR-N 4100 compliance."
            )
        flags.append(
            Flag(
                flag_id="flag_old_meter_cabinet",
                level=flag_level,
                text=flag_text,
                item_ids=list(rule["item_ids"]),
                evidence=ev,
                needs_site_visit=bool(rule["needs_site_visit"]),
                guidance_url=resolve_guidance_url(rule, allow_live_tavily=allow_live_tavily),
            )
        )

    # 3. Heat pump relevant + no hot water tank
    hp_relevant = any(
        pid.startswith("hp_") and pc.verdict != "skipped"
        for pid, pc in points.items()
    ) or any(
        iid.startswith("hp_") and it.status not in ("not_applicable", "hidden")
        for iid, it in items.items()
    )
    hw_item = items.get("hp_hot_water_type")
    no_tank_from_answer = False
    if hw_item and hw_item.value is not None:
        vals = hw_item.value if isinstance(hw_item.value, list) else [hw_item.value]
        norm_vals = {str(v).lower() for v in vals}
        if "instantaneous_water_heater" in norm_vals and "hot_water_storage_tank" not in norm_vals:
            no_tank_from_answer = True

    no_tank_photos = [
        ph for ph, val, _ in _find_obs(photos, "hot_water_tank") if val is False
    ]
    combi_photos = [
        ph
        for ph, val, _ in _find_obs(photos, "boiler_type")
        if str(val).lower() in ("combi_boiler", "instantaneous_heater")
    ]
    if hp_relevant and (no_tank_from_answer or no_tank_photos or combi_photos):
        rule = rules["flag_no_hot_water_tank"]
        ev: list[Evidence] = []
        for ph in sorted({p.file: p for p in (no_tank_photos + combi_photos)}.values(), key=lambda x: x.file):
            ev.append(Evidence(type="photo", file=ph.file, quote="No hot water storage tank visible"))
        if hw_item and hw_item.evidence:
            ev.extend(hw_item.evidence[:1])
        flags.append(
            Flag(
                flag_id="flag_no_hot_water_tank",
                level=rule["level"],
                text=rule["text"],
                item_ids=list(rule["item_ids"]),
                evidence=ev,
                needs_site_visit=bool(rule["needs_site_visit"]),
                guidance_url=rule.get("fallback_guidance_url"),
            )
        )

    # 4. Main fuse rating unknown with heat pump or wallbox
    wallbox_present = any(val is True for _, val, _ in _find_obs(photos, "wallbox_present"))
    other_wishes = items.get("pv_other_wishes")
    if other_wishes and other_wishes.value and "wallbox" in str(other_wishes.value).lower():
        wallbox_present = True

    main_fuse_known = any(
        val not in (None, "", "unknown") for _, val, _ in _find_obs(photos, "main_fuse_rating")
    )
    conn_box_item = items.get("grid_connection_box_photo")
    conn_box_missing = (
        conn_box_item is not None
        and conn_box_item.status in ("needs_more", "installer_todo")
    ) or (
        "grid_connection_box" in points and points["grid_connection_box"].verdict == "skipped"
    )
    if (hp_relevant or wallbox_present) and not main_fuse_known and conn_box_missing:
        rule = rules["flag_main_fuse_unknown"]
        ev = list(conn_box_item.evidence[:1]) if conn_box_item else []
        flags.append(
            Flag(
                flag_id="flag_main_fuse_unknown",
                level=rule["level"],
                text=rule["text"],
                item_ids=list(rule["item_ids"]),
                evidence=ev,
                needs_site_visit=bool(rule["needs_site_visit"]),
                guidance_url=rule.get("fallback_guidance_url"),
            )
        )

    # 5. Half-timbered house + listed status unanswered
    half_timbered_photos = [
        ph for ph, val, _ in _find_obs(photos, "half_timbered") if val is True
    ]
    listed_item = items.get("pv_building_listed")
    listed_unanswered = (
        listed_item is None
        or listed_item.value in (None, "", "not_sure")
        or listed_item.status in ("needs_more", "installer_todo")
    )
    if half_timbered_photos and listed_unanswered:
        rule = rules["flag_possibly_listed_building"]
        flags.append(
            Flag(
                flag_id="flag_possibly_listed_building",
                level=rule["level"],
                text=rule["text"],
                item_ids=list(rule["item_ids"]),
                evidence=[
                    Evidence(type="photo", file=ph.file, quote="Half-timbered facade observed")
                    for ph in half_timbered_photos
                ],
                needs_site_visit=bool(rule["needs_site_visit"]),
                guidance_url=rule.get("fallback_guidance_url"),
            )
        )

    # 6. Roof obstacles / shading
    obstacle_hits = [
        (ph, val)
        for ph, val, _ in _find_obs(photos, "roof_obstacles")
        if val not in (None, False, "", [])
    ]
    if obstacle_hits:
        rule = rules["flag_roof_obstacles"]
        details: list[str] = []
        ev = []
        for ph, val in obstacle_hits:
            txt = ", ".join(str(v) for v in val) if isinstance(val, list) else str(val)
            details.append(txt)
            ev.append(Evidence(type="photo", file=ph.file, quote=f"Obstacles: {txt}"))
        flags.append(
            Flag(
                flag_id="flag_roof_obstacles",
                level=rule["level"],
                text=f"Roof obstacles or shading detected ({'; '.join(details)}). Verify usable roof layout.",
                item_ids=list(rule["item_ids"]),
                evidence=ev,
                needs_site_visit=bool(rule["needs_site_visit"]),
                guidance_url=None,
            )
        )

    # 7. Desired PV size exceeds 3D LoD2 / cadastre estimated roof capacity
    if property_metadata and property_metadata.roof:
        roof = property_metadata.roof
        size_item = items.get("pv_desired_size")
        if (
            size_item
            and size_item.status != "not_applicable"
            and roof.estimated_pv_capacity_kwp
            and "flag_pv_size_exceeds_roof" in rules
        ):
            desired_kwp = parse_desired_kwp(size_item.value)
            est_kwp = roof.estimated_pv_capacity_kwp
            if desired_kwp is not None and est_kwp > 0 and desired_kwp > est_kwp * 1.25:
                rule = rules["flag_pv_size_exceeds_roof"]
                pitch_part = (
                    f" at {roof.roof_pitch_deg:.1f}° pitch"
                    if roof.roof_pitch_deg is not None
                    else ""
                )
                area_part = (
                    f"{roof.true_roof_area_m2:.1f} m² sloped roof{pitch_part}"
                    if roof.true_roof_area_m2 is not None
                    else "aerial roof model"
                )
                ev = [
                    Evidence(
                        type="derived",
                        quote=f"Requested ~{desired_kwp:.1f} kWp vs. est. capacity ~{est_kwp:.1f} kWp ({area_part})",
                    )
                ]
                if size_item.evidence:
                    ev.extend(size_item.evidence[:1])
                flags.append(
                    Flag(
                        flag_id="flag_pv_size_exceeds_roof",
                        level=rule["level"],
                        text=(
                            f"Desired PV size (~{desired_kwp:.1f} kWp) exceeds estimated roof capacity "
                            f"(~{est_kwp:.1f} kWp from {area_part}). Review sizing before quoting."
                        ),
                        item_ids=list(rule["item_ids"]),
                        evidence=ev,
                        needs_site_visit=bool(rule["needs_site_visit"]),
                        guidance_url=rule.get("fallback_guidance_url"),
                    )
                )

        # 8. Heat pump neighbour distance discrepancy vs. ALKIS/LoD2 cadastre polygons
        nd_item = items.get("hp_neighbour_distance")
        if (
            hp_relevant
            and nd_item
            and nd_item.status != "not_applicable"
            and roof.nearest_neighbour_m is not None
            and "flag_neighbour_distance_mismatch" in rules
        ):
            stated_min = _stated_neighbour_min_m(nd_item.value)
            if stated_min is not None and stated_min >= 10.0 and roof.nearest_neighbour_m < 5.0:
                rule = rules["flag_neighbour_distance_mismatch"]
                ev = [
                    Evidence(
                        type="derived",
                        quote=f"Cadastre shows nearest neighbouring building ~{roof.nearest_neighbour_m:.1f} m away",
                    )
                ]
                if nd_item.evidence:
                    ev.extend(nd_item.evidence[:1])
                flags.append(
                    Flag(
                        flag_id="flag_neighbour_distance_mismatch",
                        level=rule["level"],
                        text=(
                            f"Cadastre footprints show a neighbouring building ~{roof.nearest_neighbour_m:.1f} m away "
                            f"(homeowner stated {nd_item.display_value or nd_item.value}). Verify TA Lärm noise clearance."
                        ),
                        item_ids=list(rule["item_ids"]),
                        evidence=ev,
                        needs_site_visit=bool(rule["needs_site_visit"]),
                        guidance_url=rule.get("fallback_guidance_url"),
                    )
                )

    return flags


async def evaluate_flags_async(
    points: dict[str, PointCheck],
    *,
    allow_live_tavily: bool = True,
    property_metadata: PropertyMetadata | None = None,
) -> list[Flag]:
    """Run `evaluate_flags` off the asyncio event loop (prevents blocking on Tavily HTTP search)."""
    return await asyncio.to_thread(
        evaluate_flags,
        points,
        allow_live_tavily=allow_live_tavily,
        property_metadata=property_metadata,
    )
