"""6 Simulated Homeowner TruthSheets derived from Reonic's 3 transcripts (Becker, Fischer, Hoffmann)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import Observation, PhotoCheck, PhotoQuality, TruthSheet


def _clear_photo(file: str, slot: str, observations: list[tuple[str, Any, float]]) -> PhotoCheck:
    return PhotoCheck(
        file=file,
        sha=f"sim_{file}",
        slot_part_id=slot,
        slot_confidence=0.95,
        on_target=True,
        quality=PhotoQuality(blur=320.0, brightness=145.0, width=1600, height=1200, issues=[], spoken_reasons=[]),
        clear=True,
        observations=[Observation(key=k, value=v, confidence=c) for k, v, c in observations],
    )


def _dark_photo(file: str, slot: str) -> PhotoCheck:
    return PhotoCheck(
        file=file,
        sha=f"sim_dark_{file}",
        slot_part_id=slot,
        slot_confidence=0.4,
        on_target=False,
        what_is_wrong="Too dark — please turn on the light and take another photo.",
        quality=PhotoQuality(
            blur=58.0,
            brightness=26.0,
            width=1280,
            height=960,
            issues=["too_dark"],
            spoken_reasons=["Too dark — please turn on the light and take another photo."],
        ),
        clear=False,
        observations=[],
    )


def build_truth_sheets() -> list[tuple[TruthSheet, dict[str, list[dict[str, Any]]]]]:
    """Return 6 (TruthSheet, scripted_turns_by_point) scenarios matching Becker, Fischer, Hoffmann × accurate/sloppy."""

    # --- 1. Becker (T1) - Accurate ---
    becker_acc_sheet = TruthSheet(
        case_id="becker_accurate",
        label="Becker (T1)",
        facts={
            "pv_meter_cabinet_replacement": "no",
            "pv_tile_type": "frankfurt_pan_tile",
            "hp_hot_water_type": ["hot_water_storage_tank", "instantaneous_water_heater"],
            "hp_solar_thermal": "no",
            "hp_narrowest_passage": "72 cm wide x 192 cm high",
            "hp_neighbour_distance": "10_20",
            "grid_pv_meter_number": "1ESY1161204937",
            "pv_ownership": "owner_primary",
            "pv_building_listed": "no",
            "grid_existing_pv": "no",
            "pv_timeline": "4_6_months",
        },
        photos={
            "pv_meter_cabinet": "15_dick59.jpeg",
            "pv_roof_surfaces": "42_ud0zlw.jpeg",
            "hp_heating_system": "28_lzqddu.jpeg",
            "hp_outdoor_area": "06_5cq8xi.jpeg",
            "grid_connection_box": "25_jqbxgm.jpeg",
        },
        persona="accurate",
        quirks=[],
        expected_decision="approve",
    )
    becker_acc_turns: dict[str, list[dict[str, Any]]] = {
        "pv_meter_cabinet": [
            {
                "text": "Here is our open meter cabinet.",
                "photo_check": _clear_photo(
                    "15_dick59.jpeg",
                    "slot_meter_cabinet_open",
                    [
                        ("fuse_type", "breakers", 0.96),
                        ("board_material", "metal", 0.92),
                        ("meter_type", "smart", 0.95),
                        ("free_meter_space", True, 0.91),
                    ],
                ),
            }
        ],
        "pv_roof_surfaces": [
            {
                "text": "Here is the roof from the garden — Frankfurt pan tiles.",
                "photo_check": _clear_photo(
                    "42_ud0zlw.jpeg",
                    "slot_roof_surface",
                    [("tile_type", "frankfurt_pan_tile", 0.93)],
                ),
            }
        ],
        "hp_hot_water": [
            {
                "text": "We have a 160 litre hot water storage tank downstairs and an electric instantaneous water heater in the attic shower. No solar thermal."
            }
        ],
        "hp_indoor_passage": [
            {"text": "The basement door is 72 cm wide and 192 cm high."}
        ],
        "hp_heating_system": [
            {
                "text": "Gas boiler in the basement with the storage tank next to it.",
                "photo_check": _clear_photo(
                    "28_lzqddu.jpeg",
                    "slot_heating_system",
                    [("boiler_type", "gas_boiler", 0.94), ("hot_water_tank", True, 0.95)],
                ),
            }
        ],
        "hp_outdoor_area": [
            {
                "text": "Unit goes in the garden, about 14 metres from the neighbour.",
                "photo_check": _clear_photo("06_5cq8xi.jpeg", "slot_outdoor_location", []),
            }
        ],
        "grid_connection_box": [
            {
                "text": "Meter is in the hallway under the basement stairs, meter number 1ESY1161204937.",
                "photo_check": _clear_photo(
                    "25_jqbxgm.jpeg",
                    "slot_connection_box",
                    [("main_fuse_rating", "3 x 35 A", 0.95), ("sticker_visible", True, 0.95)],
                ),
            }
        ],
        "pv_building_scaffolding": [
            {"text": "We own and live in the house, it is not listed, and scaffolding can be put up easily."}
        ],
        "pv_project_basics": [
            {"text": "No existing PV at home. Timeline is 4-6 months, smart energy management yes, single-family house."}
        ],
    }

    # --- 2. Becker (T1) - Sloppy (dark photo retake + claims cabinet new vs screw fuses + asbestos roof + misses height first) ---
    becker_sloppy_sheet = TruthSheet(
        case_id="becker_sloppy",
        label="Becker (T1)",
        facts={
            "pv_meter_cabinet_replacement": "yes",
            "pv_tile_type": "other",
            "hp_hot_water_type": ["hot_water_storage_tank", "instantaneous_water_heater"],
            "hp_solar_thermal": "no",
            "hp_narrowest_passage": "72 cm wide x 192 cm high",
            "hp_neighbour_distance": "10_20",
            "pv_ownership": "owner_primary",
            "pv_building_listed": "no",
            "grid_existing_pv": "no",
            "pv_timeline": "4_6_months",
        },
        photos={
            "pv_meter_cabinet": "22_hsizg1.jpeg",
            "pv_roof_surfaces": "23_j2dsl7.jpeg",
            "hp_heating_system": "28_lzqddu.jpeg",
            "hp_outdoor_area": "06_5cq8xi.jpeg",
        },
        persona="sloppy",
        quirks=[
            "sends dark cabinet photo first, then claims old screw-fuse cabinet looks brand new",
            "has corrugated fibre-cement (possible asbestos) roof",
            "gives doorway width without height first",
            "skips service connection box",
        ],
        expected_decision="visit",
    )
    becker_sloppy_turns: dict[str, list[dict[str, Any]]] = {
        "pv_meter_cabinet": [
            {
                "text": "Here is the cabinet in the dark basement.",
                "photo_check": _dark_photo("47_z587n9.jpeg", "slot_meter_cabinet_open"),
            },
            {
                "text": "Okay turned on the light — the cabinet looks brand new to me.",
                "photo_check": _clear_photo(
                    "22_hsizg1.jpeg",
                    "slot_meter_cabinet_open",
                    [
                        ("fuse_type", "screw_in", 0.96),
                        ("board_material", "wood", 0.92),
                        ("meter_type", "ferraris", 0.95),
                        ("free_meter_space", False, 0.9),
                    ],
                ),
            },
        ],
        "pv_roof_surfaces": [
            {
                "text": "Here is the roof photo from the back garden.",
                "photo_check": _clear_photo(
                    "23_j2dsl7.jpeg",
                    "slot_roof_surface",
                    [
                        ("roof_covering", "corrugated_fibre_cement", 0.94),
                        ("possible_asbestos", True, 0.93),
                    ],
                ),
            }
        ],
        "hp_hot_water": becker_acc_turns["hp_hot_water"],
        "hp_indoor_passage": [
            {"text": "The basement door is 72 cm wide."},
            {"text": "Oh sorry, height is 192 cm high."},
        ],
        "hp_heating_system": becker_acc_turns["hp_heating_system"],
        "hp_outdoor_area": becker_acc_turns["hp_outdoor_area"],
        "grid_connection_box": [
            {"text": "I'm not sure where the main house connection box is, let's skip it."}
        ],
        "pv_building_scaffolding": becker_acc_turns["pv_building_scaffolding"],
        "pv_project_basics": becker_acc_turns["pv_project_basics"],
    }

    # --- 3. Fischer (T2) - Accurate ---
    fischer_acc_sheet = TruthSheet(
        case_id="fischer_accurate",
        label="Fischer (T2)",
        facts={
            "pv_meter_cabinet_replacement": "no",
            "pv_tile_type": "frankfurt_pan_tile",
            "hp_hot_water_type": ["hot_water_storage_tank"],
            "hp_solar_thermal": "yes",
            "hp_narrowest_passage": "76 cm wide x 185 cm high",
            "hp_neighbour_distance": "5_10",
            "grid_pv_meter_number": "1ESY1161842907",
            "pv_ownership": "owner_primary",
            "pv_building_listed": "no",
            "grid_existing_pv": "yes",
            "pv_timeline": "2_3_months",
        },
        photos={
            "pv_meter_cabinet": "34_qej4l7.jpeg",
            "pv_roof_surfaces": "42_ud0zlw.jpeg",
            "hp_heating_system": "45_xue694.jpeg",
            "hp_outdoor_area": "35_qodve7.jpeg",
            "grid_connection_box": "25_jqbxgm.jpeg",
        },
        persona="accurate",
        quirks=[],
        expected_decision="approve",
    )
    fischer_acc_turns: dict[str, list[dict[str, Any]]] = {
        "pv_meter_cabinet": [
            {
                "text": "Modern cabinet installed in 2000 with free meter space.",
                "photo_check": _clear_photo(
                    "34_qej4l7.jpeg",
                    "slot_meter_cabinet_open",
                    [
                        ("fuse_type", "breakers", 0.96),
                        ("board_material", "metal", 0.93),
                        ("meter_type", "digital", 0.94),
                        ("free_meter_space", True, 0.92),
                    ],
                ),
            }
        ],
        "pv_roof_surfaces": [
            {
                "text": "Main roof has Frankfurt pan tiles.",
                "photo_check": _clear_photo(
                    "42_ud0zlw.jpeg",
                    "slot_roof_surface",
                    [("tile_type", "frankfurt_pan_tile", 0.92)],
                ),
            }
        ],
        "hp_hot_water": [
            {"text": "We have a 300 litre hot water storage tank and yes, an existing solar thermal system."}
        ],
        "hp_indoor_passage": [
            {"text": "Measured carefully: 76 cm wide and 185 cm high at the bottom of the stairs."}
        ],
        "hp_heating_system": [
            {
                "text": "Oil boiler with hot water tank in the basement.",
                "photo_check": _clear_photo(
                    "45_xue694.jpeg",
                    "slot_heating_system",
                    [("boiler_type", "oil_boiler", 0.93), ("hot_water_tank", True, 0.94)],
                ),
            }
        ],
        "hp_outdoor_area": [
            {
                "text": "By the garage wall, 7.4 metres from the neighbour.",
                "photo_check": _clear_photo("35_qodve7.jpeg", "slot_outdoor_location", []),
            }
        ],
        "grid_connection_box": [
            {
                "text": "Meter in the basement next to the boiler room, number 1ESY1161842907.",
                "photo_check": _clear_photo(
                    "25_jqbxgm.jpeg",
                    "slot_connection_box",
                    [("main_fuse_rating", "3 x 35 A", 0.94), ("sticker_visible", True, 0.95)],
                ),
            }
        ],
        "pv_building_scaffolding": [
            {"text": "We own and live here since 2000, not listed, scaffolding is possible."}
        ],
        "pv_project_basics": [
            {"text": "Yes we have an existing balcony solar kit (2x400W). Timeline 2-3 months, smart energy management yes, single-family house."}
        ],
    }

    # --- 4. Fischer (T2) - Sloppy (forgets balcony PV -> cross-check conflict vs roof photo panels!) ---
    fischer_sloppy_sheet = TruthSheet(
        case_id="fischer_sloppy",
        label="Fischer (T2)",
        facts={
            "pv_meter_cabinet_replacement": "no",
            "pv_tile_type": "frankfurt_pan_tile",
            "hp_hot_water_type": ["hot_water_storage_tank"],
            "hp_solar_thermal": "yes",
            "hp_narrowest_passage": "76 cm wide x 185 cm high",
            "hp_neighbour_distance": "5_10",
            "pv_ownership": "owner_primary",
            "pv_building_listed": "no",
            "grid_existing_pv": "no",
            "pv_timeline": "2_3_months",
        },
        photos={
            "pv_meter_cabinet": "34_qej4l7.jpeg",
            "pv_roof_surfaces": "01_1q04fs.jpeg",
            "hp_heating_system": "45_xue694.jpeg",
            "hp_outdoor_area": "35_qodve7.jpeg",
            "grid_connection_box": "25_jqbxgm.jpeg",
        },
        persona="sloppy",
        quirks=[
            "claims no existing PV while photo shows panels on the roof",
            "self-corrects doorway width from 80 to 76",
        ],
        expected_decision="call",
    )
    fischer_sloppy_turns: dict[str, list[dict[str, Any]]] = {
        **fischer_acc_turns,
        "pv_roof_surfaces": [
            {
                "text": "Main roof has Frankfurt pan tiles.",
                "photo_check": _clear_photo(
                    "01_1q04fs.jpeg",
                    "slot_roof_surface",
                    [
                        ("tile_type", "frankfurt_pan_tile", 0.91),
                        ("existing_pv_panels", True, 0.93),
                    ],
                ),
            }
        ],
        "hp_indoor_passage": [
            {"text": "Door is about 80 cm wide... wait, no, 76 cm wide and 185 cm high."}
        ],
        "pv_project_basics": [
            {"text": "No existing PV or solar panels at all. Timeline as soon as possible, actually 2-3 months, smart energy management yes."}
        ],
    }

    # --- 5. Hoffmann (T3) - Accurate (heat pump only, clean approve) ---
    hoffmann_acc_sheet = TruthSheet(
        case_id="hoffmann_accurate",
        label="Hoffmann (T3)",
        facts={
            "hp_hot_water_type": ["hot_water_storage_tank", "instantaneous_water_heater"],
            "hp_solar_thermal": "yes",
            "hp_narrowest_passage": "71 cm wide x 185 cm high",
            "hp_neighbour_distance": "under_5",
            "grid_pv_meter_number": "1ITR0057214869",
        },
        photos={
            "hp_heating_system": "28_lzqddu.jpeg",
            "hp_outdoor_area": "35_qodve7.jpeg",
            "grid_connection_box": "25_jqbxgm.jpeg",
        },
        persona="accurate",
        quirks=["heat pump only, skips PV block as not applicable"],
        expected_decision="approve",
    )
    hoffmann_acc_turns: dict[str, list[dict[str, Any]]] = {
        "pv_meter_cabinet": [
            {"text": "We only want a heat pump, no solar PV."}
        ],
        "hp_hot_water": [
            {"text": "300 litre hot water storage tank plus an electric instantaneous heater in the attic. Yes, we have solar thermal collectors."}
        ],
        "hp_indoor_passage": [
            {"text": "Boiler room door is 71 cm wide and the stairs beam is 185 cm high."}
        ],
        "hp_heating_system": [
            {
                "text": "Viessmann oil boiler with hot water tank.",
                "photo_check": _clear_photo(
                    "28_lzqddu.jpeg",
                    "slot_heating_system",
                    [("boiler_type", "oil_boiler", 0.92), ("hot_water_tank", True, 0.94)],
                ),
            }
        ],
        "hp_outdoor_area": [
            {
                "text": "Front of the house, 3.6 metres from the neighbour.",
                "photo_check": _clear_photo("35_qodve7.jpeg", "slot_outdoor_location", []),
            }
        ],
        "grid_connection_box": [
            {
                "text": "Meter is in the hallway by the stairs, number 1ITR0057214869.",
                "photo_check": _clear_photo(
                    "25_jqbxgm.jpeg",
                    "slot_connection_box",
                    [("main_fuse_rating", "3 x 35 A", 0.94), ("sticker_visible", True, 0.95)],
                ),
            }
        ],
    }

    # --- 6. Hoffmann (T3) - Sloppy (contradicts hot water tank + says no solar thermal while photo shows collectors + skips HAK) ---
    hoffmann_sloppy_sheet = TruthSheet(
        case_id="hoffmann_sloppy",
        label="Hoffmann (T3)",
        facts={
            "pv_meter_cabinet_replacement": "yes",
            "hp_hot_water_type": ["instantaneous_water_heater"],
            "hp_solar_thermal": "no",
            "hp_narrowest_passage": "71 cm wide x 185 cm high",
            "hp_neighbour_distance": "under_5",
        },
        photos={
            "pv_meter_cabinet": "00_1l7ird.jpeg",
            "pv_roof_surfaces": "10_7y7qae.jpeg",
            "hp_heating_system": "28_lzqddu.jpeg",
            "hp_outdoor_area": "35_qodve7.jpeg",
        },
        persona="sloppy",
        quirks=[
            "claims electric instantaneous only while boiler photo shows a storage tank",
            "claims no solar thermal while roof photo shows two solar thermal collectors",
            "old screw-fuse cabinet + skips connection box",
        ],
        expected_decision="visit",
    )
    hoffmann_sloppy_turns: dict[str, list[dict[str, Any]]] = {
        "pv_meter_cabinet": [
            {
                "text": "Here is the cabinet.",
                "photo_check": _clear_photo(
                    "00_1l7ird.jpeg",
                    "slot_meter_cabinet_open",
                    [
                        ("fuse_type", "screw_in", 0.95),
                        ("board_material", "wood", 0.93),
                        ("free_meter_space", False, 0.9),
                    ],
                ),
            }
        ],
        "pv_roof_surfaces": [
            {
                "text": "Red pantiles on the roof.",
                "photo_check": _clear_photo(
                    "10_7y7qae.jpeg",
                    "slot_roof_surface",
                    [
                        ("tile_type", "pantile", 0.92),
                        ("solar_thermal_collectors", True, 0.94),
                    ],
                ),
            }
        ],
        "hp_hot_water": [
            {"text": "Only an electric instantaneous water heater, no storage tank, and no solar thermal."}
        ],
        "hp_indoor_passage": [
            {"text": "Door is 80 cm wide... wait, no, 71 cm wide and 185 cm high."}
        ],
        "hp_heating_system": [
            {
                "text": "Here is our boiler room.",
                "photo_check": _clear_photo(
                    "28_lzqddu.jpeg",
                    "slot_heating_system",
                    [("boiler_type", "gas_boiler", 0.92), ("hot_water_tank", True, 0.95)],
                ),
            }
        ],
        "hp_outdoor_area": hoffmann_acc_turns["hp_outdoor_area"],
        "grid_connection_box": [
            {"text": "I can't find the connection box, skip it."}
        ],
        "pv_building_scaffolding": [
            {"text": "We own and live here, not listed, scaffolding ok."}
        ],
        "pv_project_basics": [
            {"text": "No existing PV, single-family house."}
        ],
    }

    return [
        (becker_acc_sheet, becker_acc_turns),
        (becker_sloppy_sheet, becker_sloppy_turns),
        (fischer_acc_sheet, fischer_acc_turns),
        (fischer_sloppy_sheet, fischer_sloppy_turns),
        (hoffmann_acc_sheet, hoffmann_acc_turns),
        (hoffmann_sloppy_sheet, hoffmann_sloppy_turns),
    ]
