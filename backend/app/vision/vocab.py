"""Standardized observation vocabulary shared between Vision Inspector, Derive, Flags, and Cross-Check."""

from __future__ import annotations

OBSERVATION_VOCAB: dict[str, str] = {
    "fuse_type": "One of: 'screw_in' (old porcelain/Diazed/Neozed screw fuses), 'breakers' (modern circuit breakers), 'mixed', 'unknown'",
    "board_material": "One of: 'wood' (old wooden mounting board), 'metal', 'plastic', 'unknown'",
    "meter_type": "One of: 'ferraris' (old black mechanical disc meter), 'digital', 'smart', 'unknown'",
    "free_meter_space": "Boolean (true if there is clearly free mounting space/slot for additional equipment, false if cramped/full)",
    "cabinet_door_open": "Boolean (true if meter cabinet door is open showing interior, false if door is closed)",
    "cabinet_condition": "One of: 'modern', 'old', 'tight', 'mixed', 'unknown'",
    "roof_covering": "One of: 'corrugated_fibre_cement' (possible asbestos/Eternit), 'clay_tiles', 'concrete_tiles', 'flat_gravel', 'metal', 'slate', 'unknown'",
    "possible_asbestos": "Boolean (true if corrugated fibre-cement / Eternit panels are visible)",
    "tile_type": "One of: 'beaver_tail', 'flat_tile', 'pantile', 'frankfurt_pan_tile', 'other'",
    "roof_obstacles": "List of strings such as ['chimney', 'skylight', 'dormer', 'satellite_dish', 'tree_shading'] or empty list",
    "existing_pv_panels": "Boolean (true if photovoltaic solar panels are already installed on the roof)",
    "solar_thermal_collectors": "Boolean (true if solar thermal hot-water collectors are installed on the roof)",
    "hot_water_tank": "Boolean (true if a hot water storage tank / cylinder is visible, false if combi boiler / no tank)",
    "boiler_type": "One of: 'gas_boiler', 'combi_boiler', 'oil_boiler', 'instantaneous_heater', 'heat_pump', 'unknown'",
    "main_fuse_rating": "String fuse rating if sticker is readable (e.g. '3 x 35 A', '3 x 63 A'), else null",
    "connection_box_closed": "Boolean (true if service connection box / HAK is closed, false if opened exposing NH fuses)",
    "sticker_visible": "Boolean (true if the rating/specification sticker on the box is readable)",
    "half_timbered": "Boolean (true if the house has a half-timbered / Fachwerk exterior)",
    "wallbox_present": "Boolean (true if an EV wallbox charger is visible)",
    "meter_reading_180": "String reading if 1.8.0 kWh digits are clearly readable (e.g. '48312.7'), else null",
    "meter_number": "String electricity meter serial number if clearly readable, else null",
    "meter_number_visible": "Boolean (true if meter serial number is readable in the frame)",
}


def vocab_prompt_block() -> str:
    lines = ["Allowed observation keys (ONLY use keys relevant to what is actually visible):"]
    for key, desc in OBSERVATION_VOCAB.items():
        lines.append(f"- {key}: {desc}")
    return "\n".join(lines)
