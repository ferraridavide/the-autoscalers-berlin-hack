"""Cross-point consistency checks (C5): compare homeowner statements against photo evidence across points."""

from __future__ import annotations

import re
from typing import Any

from app.models import Evidence, FilledItem, PhotoCheck, PointCheck, PropertyMetadata


def parse_desired_kwp(raw: Any) -> float | None:
    """Extract desired PV system size in kWp from free-text values like '15 kWp' or '12-15 kW'."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if 0.5 <= val <= 500.0 else None
    text = str(raw).strip().replace(",", ".")
    if not text:
        return None
    # Prefer numbers explicitly tagged with kWp / kW, otherwise fall back to first standalone number.
    tagged = re.findall(r"(\d+(?:\.\d+)?)\s*(?:-\s*(\d+(?:\.\d+)?))?\s*kwp?", text, flags=re.I)
    if tagged:
        val = float(tagged[0][0])
        return val if 0.5 <= val <= 500.0 else None
    nums = re.findall(r"\b(\d+(?:\.\d+)?)\b", text)
    if nums:
        val = float(nums[0])
        return val if 0.5 <= val <= 500.0 else None
    return None


def _stated_neighbour_min_m(raw: Any) -> float | None:
    """Return the lower bound (m) of a stated hp_neighbour_distance selection."""
    if raw is None:
        return None
    s = str(raw).lower().replace("–", "-").replace(" ", "")
    if "50" in s and (">" in s or "over" in s or "more" in s):
        return 50.0
    if "20-50" in s or "20_50" in s:
        return 20.0
    if "10-20" in s or "10_20" in s:
        return 10.0
    if "5-10" in s or "5_10" in s:
        return 5.0
    if "<5" in s or "under5" in s or "below5" in s:
        return 0.0
    return None


def _all_observations(points: dict[str, PointCheck]) -> list[tuple[str, PhotoCheck, str, Any]]:
    hits: list[tuple[str, PhotoCheck, str, Any]] = []
    for pid, pc in points.items():
        for ph in pc.photo_checks:
            if not ph.clear:
                continue
            for obs in ph.observations:
                hits.append((pid, ph, obs.key, obs.value))
    return hits


def _record_conflict(
    points: dict[str, PointCheck],
    point_id: str,
    item_id: str | None,
    conflict_text: str,
    photo_evidence: Evidence | None = None,
) -> None:
    pc = points.get(point_id)
    if not pc:
        return
    if conflict_text not in pc.conflicts:
        pc.conflicts.append(conflict_text)
    pc.verdict = "conflict"
    if item_id and item_id in pc.items:
        item = pc.items[item_id]
        if item.source != "installer":
            item.status = "conflict"
            if photo_evidence and photo_evidence not in item.evidence:
                item.evidence.append(photo_evidence)
            item.note = (item.note + " | " if item.note else "") + conflict_text


def run_cross_checks(
    points: dict[str, PointCheck],
    *,
    property_metadata: PropertyMetadata | None = None,
) -> dict[str, PointCheck]:
    """Run cross-point and aerial/cadastre contradiction checks and return updated points dict."""
    updated: dict[str, PointCheck] = {
        pid: pc.model_copy(deep=True) for pid, pc in points.items()
    }
    obs_list = _all_observations(updated)

    items_by_id: dict[str, tuple[str, FilledItem]] = {}
    for pid, pc in updated.items():
        for iid, item in pc.items.items():
            items_by_id[iid] = (pid, item)

    # 1. Hot water "instantaneous only" vs hot_water_tank=True in heating photo
    if "hp_hot_water_type" in items_by_id:
        hw_pid, hw_item = items_by_id["hp_hot_water_type"]
        hw_vals = (
            {str(v).lower() for v in hw_item.value}
            if isinstance(hw_item.value, list)
            else ({str(hw_item.value).lower()} if hw_item.value else set())
        )
        tank_true = [(pid, ph) for pid, ph, k, v in obs_list if k == "hot_water_tank" and v is True]
        tank_false = [(pid, ph) for pid, ph, k, v in obs_list if k == "hot_water_tank" and v is False]

        if "instantaneous_water_heater" in hw_vals and "hot_water_storage_tank" not in hw_vals and tank_true:
            src_pid, ph = tank_true[0]
            msg = (
                f"Hot water stated as instantaneous/electric only, but photo {ph.file} "
                "shows a hot water storage tank in the boiler room."
            )
            ev = Evidence(type="photo", file=ph.file, quote="Hot water storage tank visible in photo")
            _record_conflict(updated, hw_pid, "hp_hot_water_type", msg, ev)
            _record_conflict(updated, src_pid, "hp_heating_photo", msg, ev)

        elif "hot_water_storage_tank" in hw_vals and tank_false and not tank_true:
            src_pid, ph = tank_false[0]
            msg = (
                f"Homeowner reported a hot water storage tank, but photo {ph.file} "
                "shows a boiler with no hot water tank."
            )
            ev = Evidence(type="photo", file=ph.file, quote="No hot water storage tank visible")
            _record_conflict(updated, hw_pid, "hp_hot_water_type", msg, ev)
            _record_conflict(updated, src_pid, "hp_heating_photo", msg, ev)

    # 2. Existing PV "no" vs existing_pv_panels=True in roof photo
    if "grid_existing_pv" in items_by_id:
        pv_pid, pv_item = items_by_id["grid_existing_pv"]
        if str(pv_item.value).lower() == "no":
            pv_photos = [
                (pid, ph) for pid, ph, k, v in obs_list if k == "existing_pv_panels" and v is True
            ]
            if pv_photos:
                src_pid, ph = pv_photos[0]
                msg = (
                    f"Homeowner stated no existing PV system, but photo {ph.file} "
                    "shows panels already installed on the roof."
                )
                ev = Evidence(type="photo", file=ph.file, quote="Existing PV panels visible on roof")
                _record_conflict(updated, pv_pid, "grid_existing_pv", msg, ev)
                _record_conflict(updated, src_pid, "pv_roof_photos", msg, ev)

    # 3. Solar thermal "no" vs solar_thermal_collectors=True in photo
    if "hp_solar_thermal" in items_by_id:
        st_pid, st_item = items_by_id["hp_solar_thermal"]
        if str(st_item.value).lower() == "no":
            st_photos = [
                (pid, ph)
                for pid, ph, k, v in obs_list
                if k == "solar_thermal_collectors" and v is True
            ]
            if st_photos:
                src_pid, ph = st_photos[0]
                msg = (
                    f"Homeowner stated no solar thermal system, but photo {ph.file} "
                    "shows solar thermal collectors on the roof."
                )
                ev = Evidence(type="photo", file=ph.file, quote="Solar thermal collectors visible")
                _record_conflict(updated, st_pid, "hp_solar_thermal", msg, ev)
                _record_conflict(updated, src_pid, "pv_roof_photos", msg, ev)

    # 4. Tile type stated vs photo observation (e.g. beaver_tail stated vs frankfurt_pan_tile or asbestos observed)
    if "pv_tile_type" in items_by_id:
        tile_pid, tile_item = items_by_id["pv_tile_type"]
        stated_tile = str(tile_item.value or "").lower()
        observed_tiles = [
            (pid, ph, str(v).lower())
            for pid, ph, k, v in obs_list
            if k == "tile_type" and v not in (None, "", "unknown")
        ]
        if stated_tile and observed_tiles:
            src_pid, ph, obs_tile = observed_tiles[0]
            if obs_tile != stated_tile and tile_item.source != "installer":
                msg = (
                    f"Homeowner stated roof tile type '{stated_tile}', but photo {ph.file} "
                    f"shows '{obs_tile}'."
                )
                ev = Evidence(type="photo", file=ph.file, quote=f"Photo shows tile type: {obs_tile}")
                _record_conflict(updated, tile_pid, "pv_tile_type", msg, ev)

    # 5. Desired PV size vs. 3D LoD2 / cadastre estimated roof PV capacity
    if property_metadata and property_metadata.roof:
        roof = property_metadata.roof
        if "pv_desired_size" in items_by_id and roof.estimated_pv_capacity_kwp:
            size_pid, size_item = items_by_id["pv_desired_size"]
            desired_kwp = parse_desired_kwp(size_item.value)
            est_kwp = roof.estimated_pv_capacity_kwp
            if desired_kwp is not None and est_kwp > 0 and desired_kwp > est_kwp * 1.25:
                pitch_txt = (
                    f"{roof.roof_pitch_deg:.1f}°"
                    if roof.roof_pitch_deg is not None
                    else "estimated"
                )
                area_txt = (
                    f"{roof.true_roof_area_m2:.1f} m²"
                    if roof.true_roof_area_m2 is not None
                    else "unknown area"
                )
                msg = (
                    f"Homeowner requested ~{desired_kwp:.1f} kWp, but 3D roof analysis "
                    f"({area_txt} sloped roof at {pitch_txt}) estimates max ~{est_kwp:.1f} kWp."
                )
                ev = Evidence(
                    type="derived",
                    quote=(
                        f"3D roof estimate: {area_txt} sloped, usable "
                        f"{roof.usable_pv_area_m2 or 0:.1f} m² (~{est_kwp:.1f} kWp)"
                    ),
                )
                _record_conflict(updated, size_pid, "pv_desired_size", msg, ev)

        # 6. Stated heat pump neighbour distance vs. ALKIS/LoD2 nearest building distance
        if "hp_neighbour_distance" in items_by_id and roof.nearest_neighbour_m is not None:
            nd_pid, nd_item = items_by_id["hp_neighbour_distance"]
            stated_min = _stated_neighbour_min_m(nd_item.value)
            if stated_min is not None and stated_min >= 10.0 and roof.nearest_neighbour_m < 5.0:
                msg = (
                    f"Homeowner stated neighbour distance '{nd_item.display_value or nd_item.value}', "
                    f"but cadastre building footprints show an adjacent building ~{roof.nearest_neighbour_m:.1f} m away."
                )
                ev = Evidence(
                    type="derived",
                    quote=f"Cadastre nearest neighbour building: ~{roof.nearest_neighbour_m:.1f} m",
                )
                _record_conflict(updated, nd_pid, "hp_neighbour_distance", msg, ev)

    return updated
