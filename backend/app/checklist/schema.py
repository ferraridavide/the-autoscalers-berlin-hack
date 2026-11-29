"""Checklist schema parser, built-in Reonic default schema, mirror map, and visibility engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.models import (
    ChecklistItem,
    ChecklistPart,
    ConditionalAction,
    ConditionalCondition,
    FilledItem,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = REPO_ROOT / "data"


def _parse_conditional(raw: dict[str, Any] | None) -> ConditionalAction | None:
    if not raw:
        return None
    cond = raw.get("condition")
    if not isinstance(cond, dict):
        return None
    item_id = cond.get("itemId") or cond.get("item_id")
    part_id = cond.get("partId") or cond.get("part_id")
    if not item_id or not part_id:
        return None
    action = raw.get("action", "show")
    if action not in ("show", "hide"):
        action = "show"
    return ConditionalAction(
        action=action,
        condition=ConditionalCondition(
            type="partFilled",
            filled=bool(cond.get("filled", True)),
            item_id=str(item_id),
            part_id=str(part_id),
        ),
    )


def parse_reonic_checklist(raw: dict[str, Any]) -> list[ChecklistItem]:
    """Parse Reonic's checklist.example.en.json into flat ChecklistItems preserving [block_idx, segment_idx]."""
    items: list[ChecklistItem] = []
    blocks = raw.get("blocks") or []
    for block_idx, block in enumerate(blocks):
        block_title = str(block.get("title") or block.get("name") or f"Block {block_idx + 1}")
        block_cond = _parse_conditional(block.get("conditionalAction"))
        segments = block.get("segments") or []
        for seg_idx, segment in enumerate(segments):
            seg_title = str(segment.get("title") or segment.get("name") or f"Segment {seg_idx + 1}")
            seg_cond = _parse_conditional(segment.get("conditionalAction")) or block_cond
            for raw_item in segment.get("items") or []:
                item_type = raw_item.get("type")
                if not item_type:
                    continue
                parts: list[ChecklistPart] = []
                for p in raw_item.get("parts") or []:
                    parts.append(
                        ChecklistPart(
                            id=str(p.get("id") or ""),
                            text=p.get("text"),
                            title=p.get("title"),
                            required=bool(p.get("required", False)),
                            max_attachments=p.get("maxAttachments") or p.get("max_attachments"),
                            allowed_attachment_type=(
                                p.get("allowedAttachmentType") or p.get("allowed_attachment_type")
                            ),
                        )
                    )
                item_cond = _parse_conditional(raw_item.get("conditionalAction")) or seg_cond
                items.append(
                    ChecklistItem(
                        id=str(raw_item.get("id") or f"item_{block_idx}_{seg_idx}_{len(items)}"),
                        path=[block_idx, seg_idx],
                        block_title=block_title,
                        segment_title=seg_title,
                        type=item_type,
                        title=str(raw_item.get("title") or ""),
                        description=raw_item.get("description"),
                        required=bool(raw_item.get("required", False)),
                        is_dropdown=raw_item.get("isDropdown"),
                        rows=raw_item.get("rows"),
                        is_single_line=raw_item.get("isSingleLine"),
                        parts=parts,
                        conditional_action=item_cond,
                    )
                )
    return items


def default_checklist_items() -> list[ChecklistItem]:
    """Built-in canonical Reonic PV + Heat Pump + Grid Registration checklist (4 blocks, 9 segments).

    Used when data/checklist.example.en.json is absent, and aligned with frozen fixtures and points.yaml.
    """
    return [
        # ---- Block 0: PV ----
        # Segment 0: Basic customer info
        ChecklistItem(
            id="pv_desired_size",
            path=[0, 0],
            block_title="PV",
            segment_title="Basic customer info",
            type="Radio",
            title="Desired system size in kWp",
            required=False,
            parts=[
                ChecklistPart(id="under_5", text="< 5 kWp"),
                ChecklistPart(id="5_10", text="5-10 kWp"),
                ChecklistPart(id="10_15", text="10-15 kWp"),
                ChecklistPart(id="15_20", text="15-20 kWp"),
                ChecklistPart(id="over_20", text="> 20 kWp"),
                ChecklistPart(id="as_much_as_possible", text="As much as possible"),
            ],
        ),
        ChecklistItem(
            id="pv_smart_energy",
            path=[0, 0],
            block_title="PV",
            segment_title="Basic customer info",
            type="Radio",
            title="Smart energy management?",
            required=False,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
                ChecklistPart(id="unsure", text="Not sure"),
            ],
        ),
        ChecklistItem(
            id="pv_timeline",
            path=[0, 0],
            block_title="PV",
            segment_title="Basic customer info",
            type="Radio",
            title="When should the project be carried out?",
            required=False,
            parts=[
                ChecklistPart(id="asap", text="As soon as possible"),
                ChecklistPart(id="2_3_months", text="In 2-3 months"),
                ChecklistPart(id="4_6_months", text="In 4-6 months"),
                ChecklistPart(id="over_6_months", text="In > 6 months"),
            ],
        ),
        ChecklistItem(
            id="pv_competing_offer",
            path=[0, 0],
            block_title="PV",
            segment_title="Basic customer info",
            type="Radio",
            title="Competing offer received?",
            required=False,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
            ],
        ),
        ChecklistItem(
            id="pv_other_wishes",
            path=[0, 0],
            block_title="PV",
            segment_title="Basic customer info",
            type="Freetext",
            title="Other customer wishes",
            required=False,
        ),
        # Segment 1: Building and scaffolding
        ChecklistItem(
            id="pv_building_listed",
            path=[0, 1],
            block_title="PV",
            segment_title="Building and scaffolding",
            type="Radio",
            title="Is the building listed?",
            required=True,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
                ChecklistPart(id="not_sure", text="Not sure"),
            ],
        ),
        ChecklistItem(
            id="pv_ownership",
            path=[0, 1],
            block_title="PV",
            segment_title="Building and scaffolding",
            type="Radio",
            title="Ownership",
            required=True,
            parts=[
                ChecklistPart(id="owner_primary", text="Owner and primary residence"),
                ChecklistPart(id="owner_rented", text="Owner (rented out)"),
                ChecklistPart(id="tenant", text="Tenant"),
            ],
        ),
        ChecklistItem(
            id="pv_scaffolding_possible",
            path=[0, 1],
            block_title="PV",
            segment_title="Building and scaffolding",
            type="Radio",
            title="Can scaffolding be put up?",
            required=False,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
                ChecklistPart(id="restricted", text="Restricted / needs check"),
            ],
        ),
        ChecklistItem(
            id="pv_scaffolding_photo",
            path=[0, 1],
            block_title="PV",
            segment_title="Building and scaffolding",
            type="Image",
            title="Scaffolding area photo",
            required=False,
            parts=[
                ChecklistPart(
                    id="slot_scaffolding_area",
                    title="Scaffolding area around exterior walls",
                    required=False,
                    max_attachments=5,
                )
            ],
        ),
        ChecklistItem(
            id="pv_building_info",
            path=[0, 1],
            block_title="PV",
            segment_title="Building and scaffolding",
            type="Freetext",
            title="More information about the building",
            required=False,
        ),
        # Segment 2: Roof planning
        ChecklistItem(
            id="pv_roof_photos",
            path=[0, 2],
            block_title="PV",
            segment_title="Roof planning",
            type="Image",
            title="Photos of roof surfaces to cover",
            required=True,
            parts=[
                ChecklistPart(
                    id="slot_roof_surface",
                    title="Roof surfaces to cover (from ground level)",
                    required=True,
                    max_attachments=10,
                ),
                ChecklistPart(
                    id="slot_roof_not_cover",
                    title="Roof surfaces not to cover",
                    required=False,
                    max_attachments=5,
                ),
            ],
        ),
        ChecklistItem(
            id="pv_roof_pitch",
            path=[0, 2],
            block_title="PV",
            segment_title="Roof planning",
            type="Freetext",
            title="Roof pitch",
            required=True,
            is_single_line=True,
        ),
        ChecklistItem(
            id="pv_tile_type",
            path=[0, 2],
            block_title="PV",
            segment_title="Roof planning",
            type="Radio",
            title="Roof tile type",
            required=True,
            parts=[
                ChecklistPart(id="beaver_tail", text="Beaver tail"),
                ChecklistPart(id="flat_tile", text="Flat tile"),
                ChecklistPart(id="pantile", text="Pantile"),
                ChecklistPart(id="frankfurt_pan_tile", text="Frankfurt pan tile"),
                ChecklistPart(id="other", text="Other"),
            ],
        ),
        ChecklistItem(
            id="pv_tile_photo",
            path=[0, 2],
            block_title="PV",
            segment_title="Roof planning",
            type="Image",
            title="Roof tile close-up photo",
            required=False,
            parts=[
                ChecklistPart(
                    id="slot_roof_tile",
                    title="Close-up of roof tiles",
                    required=False,
                    max_attachments=3,
                )
            ],
        ),
        # Segment 3: Meter cabinet
        ChecklistItem(
            id="pv_meter_cabinet_photo",
            path=[0, 3],
            block_title="PV",
            segment_title="Meter cabinet",
            type="Image",
            title="Photo of the open meter cabinet",
            required=True,
            parts=[
                ChecklistPart(
                    id="slot_meter_cabinet_open",
                    title="Open meter cabinet showing meters, fuses and free space",
                    required=True,
                    max_attachments=5,
                )
            ],
        ),
        ChecklistItem(
            id="pv_meter_cabinet_replacement",
            path=[0, 3],
            block_title="PV",
            segment_title="Meter cabinet",
            type="Radio",
            title="Meter cabinet replacement needed?",
            required=True,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
                ChecklistPart(id="not_sure", text="Not sure"),
            ],
        ),
        ChecklistItem(
            id="pv_meter_cabinet_number",
            path=[0, 3],
            block_title="PV",
            segment_title="Meter cabinet",
            type="Freetext",
            title="Meter cabinet number",
            required=False,
            is_single_line=True,
        ),
        # ---- Block 1: Heat pump ----
        # Segment 0: Basic planning info
        ChecklistItem(
            id="hp_hot_water_type",
            path=[1, 0],
            block_title="Heat pump",
            segment_title="Basic planning info",
            type="Checkbox",
            title="How is hot water supplied?",
            required=True,
            parts=[
                ChecklistPart(id="hot_water_storage_tank", text="Hot water storage tank"),
                ChecklistPart(id="instantaneous_water_heater", text="Instantaneous water heater"),
            ],
        ),
        ChecklistItem(
            id="hp_solar_thermal",
            path=[1, 0],
            block_title="Heat pump",
            segment_title="Basic planning info",
            type="Radio",
            title="Is there a solar thermal system?",
            required=True,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
            ],
        ),
        ChecklistItem(
            id="hp_solar_thermal_photo",
            path=[1, 0],
            block_title="Heat pump",
            segment_title="Basic planning info",
            type="Image",
            title="Solar thermal photo",
            required=False,
            conditional_action=ConditionalAction(
                action="show",
                condition=ConditionalCondition(
                    type="partFilled",
                    filled=True,
                    item_id="hp_solar_thermal",
                    part_id="yes",
                ),
            ),
            parts=[
                ChecklistPart(
                    id="slot_solar_thermal",
                    title="Solar thermal collectors / station",
                    required=False,
                    max_attachments=5,
                )
            ],
        ),
        ChecklistItem(
            id="hp_hot_water_info",
            path=[1, 0],
            block_title="Heat pump",
            segment_title="Basic planning info",
            type="Freetext",
            title="More information about the hot water",
            required=False,
        ),
        # Segment 1: Indoor feasibility
        ChecklistItem(
            id="hp_heating_photo",
            path=[1, 1],
            block_title="Heat pump",
            segment_title="Indoor feasibility",
            type="Image",
            title="Photos of current heating system and nameplate",
            required=True,
            parts=[
                ChecklistPart(
                    id="slot_heating_system",
                    title="Current heating system / boiler",
                    required=True,
                    max_attachments=5,
                ),
                ChecklistPart(
                    id="slot_heating_nameplate",
                    title="Heating nameplate",
                    required=False,
                    max_attachments=3,
                ),
            ],
        ),
        ChecklistItem(
            id="hp_narrowest_passage",
            path=[1, 1],
            block_title="Heat pump",
            segment_title="Indoor feasibility",
            type="Freetext",
            title="Narrowest/lowest passage",
            required=True,
        ),
        ChecklistItem(
            id="hp_indoor_location_photo",
            path=[1, 1],
            block_title="Heat pump",
            segment_title="Indoor feasibility",
            type="Image",
            title="Indoor unit location photo",
            required=False,
            parts=[
                ChecklistPart(
                    id="slot_indoor_location",
                    title="Planned indoor unit installation area",
                    required=False,
                    max_attachments=5,
                )
            ],
        ),
        ChecklistItem(
            id="hp_wall_penetration_inside",
            path=[1, 1],
            block_title="Heat pump",
            segment_title="Indoor feasibility",
            type="Image",
            title="Inside wall penetration photo",
            required=False,
            parts=[
                ChecklistPart(
                    id="slot_wall_penetration_inside",
                    title="Inside wall penetration location",
                    required=False,
                    max_attachments=3,
                )
            ],
        ),
        ChecklistItem(
            id="hp_boiler_room_notes",
            path=[1, 1],
            block_title="Heat pump",
            segment_title="Indoor feasibility",
            type="Freetext",
            title="Anything else noticeable (boiler room)",
            required=False,
        ),
        # Segment 2: Outdoor feasibility
        ChecklistItem(
            id="hp_outdoor_location_photo",
            path=[1, 2],
            block_title="Heat pump",
            segment_title="Outdoor feasibility",
            type="Image",
            title="Outdoor unit location photo",
            required=True,
            parts=[
                ChecklistPart(
                    id="slot_outdoor_location",
                    title="Planned outdoor unit location",
                    required=True,
                    max_attachments=5,
                )
            ],
        ),
        ChecklistItem(
            id="hp_wall_penetration_outside",
            path=[1, 2],
            block_title="Heat pump",
            segment_title="Outdoor feasibility",
            type="Image",
            title="Outside wall penetration photo",
            required=False,
            parts=[
                ChecklistPart(
                    id="slot_wall_penetration_outside",
                    title="Outside wall penetration location",
                    required=False,
                    max_attachments=3,
                )
            ],
        ),
        ChecklistItem(
            id="hp_neighbour_distance",
            path=[1, 2],
            block_title="Heat pump",
            segment_title="Outdoor feasibility",
            type="Radio",
            title="Distance to neighbouring buildings",
            required=True,
            parts=[
                ChecklistPart(id="over_50", text="> 50 m"),
                ChecklistPart(id="20_50", text="20-50 m"),
                ChecklistPart(id="10_20", text="10-20 m"),
                ChecklistPart(id="5_10", text="5-10 m"),
                ChecklistPart(id="under_5", text="< 5 m"),
            ],
        ),
        ChecklistItem(
            id="hp_outdoor_info",
            path=[1, 2],
            block_title="Heat pump",
            segment_title="Outdoor feasibility",
            type="Freetext",
            title="More information about the outdoor area",
            required=False,
        ),
        # ---- Block 2: Step 1 - Grid operator registration (PV) ----
        ChecklistItem(
            id="grid_pv_dob",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Freetext",
            title="Customer's date of birth",
            required=False,
            is_single_line=True,
        ),
        ChecklistItem(
            id="grid_pv_14a",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Radio",
            title="Reduced grid fees (§14a)",
            required=False,
            parts=[
                ChecklistPart(id="module_1", text="Module 1"),
                ChecklistPart(id="module_2", text="Module 2"),
            ],
        ),
        ChecklistItem(
            id="grid_pv_control_box",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Radio",
            title="Connection to the control box",
            required=False,
            parts=[
                ChecklistPart(id="eebus", text="EEBUS (digital)"),
                ChecklistPart(id="relay", text="Relay contacts"),
            ],
        ),
        ChecklistItem(
            id="grid_existing_pv",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Radio",
            title="Existing PV system",
            required=True,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
            ],
        ),
        ChecklistItem(
            id="grid_existing_pv_details",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Freetext",
            title="Details of the existing system",
            required=False,
            conditional_action=ConditionalAction(
                action="show",
                condition=ConditionalCondition(
                    type="partFilled",
                    filled=True,
                    item_id="grid_existing_pv",
                    part_id="yes",
                ),
            ),
        ),
        ChecklistItem(
            id="grid_pv_meter_number",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Freetext",
            title="Meter number",
            required=False,
            is_single_line=True,
        ),
        ChecklistItem(
            id="grid_pv_meter_location",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Freetext",
            title="Meter location",
            required=False,
            is_single_line=True,
        ),
        ChecklistItem(
            id="grid_property_type",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Radio",
            title="Property type",
            required=False,
            parts=[
                ChecklistPart(id="single_family", text="Single-family house"),
                ChecklistPart(id="two_family", text="Two-family house"),
                ChecklistPart(id="multi_family", text="Multi-family house"),
                ChecklistPart(id="commercial", text="Commercial"),
            ],
        ),
        ChecklistItem(
            id="grid_meters_merge",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Radio",
            title="Meters need merging?",
            required=False,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
            ],
        ),
        ChecklistItem(
            id="grid_meter_change",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Radio",
            title="Meter change needed?",
            required=False,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
            ],
        ),
        ChecklistItem(
            id="grid_pv_meter_180_photo",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Image",
            title="Photo of meter reading 1.8.0",
            required=True,
            parts=[
                ChecklistPart(
                    id="slot_meter_180",
                    title="Electricity meter showing reading 1.8.0 and meter number",
                    required=True,
                    max_attachments=3,
                )
            ],
        ),
        ChecklistItem(
            id="grid_pv_meter_280_photo",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Image",
            title="Photo of meter reading 2.8.0",
            required=False,
            parts=[
                ChecklistPart(
                    id="slot_meter_280",
                    title="Electricity meter showing feed-in reading 2.8.0",
                    required=False,
                    max_attachments=3,
                )
            ],
        ),
        ChecklistItem(
            id="grid_connection_box_photo",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Image",
            title="Service connection box (closed, sticker visible)",
            required=True,
            parts=[
                ChecklistPart(
                    id="slot_connection_box",
                    title="Service connection box (HAK) closed with rating sticker visible",
                    required=True,
                    max_attachments=3,
                )
            ],
        ),
        ChecklistItem(
            id="grid_pv_poa_photo",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Image",
            title="Power of attorney",
            required=False,
            parts=[
                ChecklistPart(
                    id="slot_poa_pv",
                    title="Signed power of attorney",
                    required=False,
                    max_attachments=3,
                )
            ],
        ),
        ChecklistItem(
            id="grid_pv_photo_quality",
            path=[2, 0],
            block_title="Step 1: Grid operator registration (PV)",
            segment_title="Grid registration PV",
            type="Checkbox",
            title="Photo quality check",
            required=False,
            parts=[
                ChecklistPart(id="sharp", text="All photos sharp and readable"),
                ChecklistPart(id="well_lit", text="Adequate lighting without glare"),
                ChecklistPart(id="unobstructed", text="No fingers or obstructions"),
                ChecklistPart(id="complete_subject", text="Full subject visible"),
            ],
        ),
        # ---- Block 3: Step 1 - Grid operator registration (Heat pump) ----
        ChecklistItem(
            id="grid_hp_dob",
            path=[3, 0],
            block_title="Step 1: Grid operator registration (HP)",
            segment_title="Grid registration HP",
            type="Freetext",
            title="Customer's date of birth",
            required=False,
            is_single_line=True,
        ),
        ChecklistItem(
            id="grid_hp_14a",
            path=[3, 0],
            block_title="Step 1: Grid operator registration (HP)",
            segment_title="Grid registration HP",
            type="Radio",
            title="Reduced grid fees (§14a)",
            required=False,
            parts=[
                ChecklistPart(id="module_1", text="Module 1"),
                ChecklistPart(id="module_2", text="Module 2"),
            ],
        ),
        ChecklistItem(
            id="grid_hp_control_box",
            path=[3, 0],
            block_title="Step 1: Grid operator registration (HP)",
            segment_title="Grid registration HP",
            type="Radio",
            title="Connection to the control box",
            required=False,
            parts=[
                ChecklistPart(id="eebus", text="EEBUS (digital)"),
                ChecklistPart(id="relay", text="Relay contacts"),
            ],
        ),
        ChecklistItem(
            id="grid_hp_meter_number",
            path=[3, 0],
            block_title="Step 1: Grid operator registration (HP)",
            segment_title="Grid registration HP",
            type="Freetext",
            title="Meter number",
            required=False,
            is_single_line=True,
        ),
        ChecklistItem(
            id="grid_hp_meter_location",
            path=[3, 0],
            block_title="Step 1: Grid operator registration (HP)",
            segment_title="Grid registration HP",
            type="Freetext",
            title="Meter location",
            required=False,
            is_single_line=True,
        ),
        ChecklistItem(
            id="grid_hp_meter_180_photo",
            path=[3, 0],
            block_title="Step 1: Grid operator registration (HP)",
            segment_title="Grid registration HP",
            type="Image",
            title="Photo of meter reading 1.8.0",
            required=False,
            parts=[
                ChecklistPart(
                    id="slot_meter_180_hp",
                    title="Electricity meter showing reading 1.8.0",
                    required=False,
                    max_attachments=3,
                )
            ],
        ),
        ChecklistItem(
            id="grid_hp_poa_photo",
            path=[3, 0],
            block_title="Step 1: Grid operator registration (HP)",
            segment_title="Grid registration HP",
            type="Image",
            title="Power of attorney",
            required=False,
            parts=[
                ChecklistPart(
                    id="slot_poa_hp",
                    title="Signed power of attorney",
                    required=False,
                    max_attachments=3,
                )
            ],
        ),
        ChecklistItem(
            id="grid_hp_photo_quality",
            path=[3, 0],
            block_title="Step 1: Grid operator registration (HP)",
            segment_title="Grid registration HP",
            type="Checkbox",
            title="Photo quality check",
            required=False,
            parts=[
                ChecklistPart(id="sharp", text="All photos sharp and readable"),
                ChecklistPart(id="well_lit", text="Adequate lighting without glare"),
                ChecklistPart(id="unobstructed", text="No fingers or obstructions"),
                ChecklistPart(id="complete_subject", text="Full subject visible"),
            ],
        ),
        ChecklistItem(
            id="grid_hp_apply_meter",
            path=[3, 0],
            block_title="Step 1: Grid operator registration (HP)",
            segment_title="Grid registration HP",
            type="Radio",
            title="Apply for a meter?",
            required=False,
            parts=[
                ChecklistPart(id="yes", text="Yes"),
                ChecklistPart(id="no", text="No"),
            ],
        ),
    ]


def load_checklist_items(data_dir: Path | None = None) -> list[ChecklistItem]:
    """Load Reonic checklist from data/checklist.example.en.json if present, else canonical default."""
    base = data_dir or DEFAULT_DATA_DIR
    candidate = base / "checklist.example.en.json"
    if candidate.exists():
        raw = json.loads(candidate.read_text(encoding="utf-8"))
        parsed = parse_reonic_checklist(raw)
        if parsed:
            return parsed
    return default_checklist_items()


def build_mirror_map(items: list[ChecklistItem]) -> dict[str, list[str]]:
    """Identify duplicate questions across blocks (normalized title + item type) to mirror answers."""
    buckets: dict[tuple[str, str], list[str]] = {}
    for item in items:
        if item.type in ("Title", "Description", "Signature"):
            continue
        key = (item.type, " ".join(item.title.lower().strip().split()))
        buckets.setdefault(key, []).append(item.id)

    mirror_map: dict[str, list[str]] = {}
    for ids in buckets.values():
        if len(ids) > 1:
            for item_id in ids:
                mirror_map[item_id] = [other for other in ids if other != item_id]
    return mirror_map


def _is_part_filled(filled_item: FilledItem | None, part_id: str) -> bool:
    if filled_item is None or filled_item.value is None:
        return False
    val = filled_item.value
    if isinstance(val, list):
        return part_id in val
    return str(val) == part_id


def evaluate_visibility(
    items: list[ChecklistItem],
    filled_by_id: dict[str, FilledItem],
    *,
    not_applicable_blocks: set[str] | None = None,
) -> dict[str, bool]:
    """Compute item_id -> visible bool using conditionalAction and block not_applicable flags."""
    na_blocks = {b.lower() for b in (not_applicable_blocks or set())}
    visibility: dict[str, bool] = {}

    for item in items:
        if item.block_title.lower() in na_blocks:
            visibility[item.id] = False
            continue
        cond_action = item.conditional_action
        if not cond_action:
            visibility[item.id] = True
            continue

        cond = cond_action.condition
        target = filled_by_id.get(cond.item_id)
        part_is_filled = _is_part_filled(target, cond.part_id)
        condition_met = part_is_filled == cond.filled

        if cond_action.action == "show":
            visibility[item.id] = condition_met
        else:  # hide
            visibility[item.id] = not condition_met

    return visibility


def mirror_filled_items(
    filled_by_id: dict[str, FilledItem],
    items_by_id: dict[str, ChecklistItem],
    mirror_map: dict[str, list[str]],
) -> dict[str, FilledItem]:
    """Copy answered items to their mirrored counterparts without overwriting installer-locked edits."""
    from app.models import Evidence

    updated = dict(filled_by_id)
    for src_id, targets in mirror_map.items():
        src = updated.get(src_id)
        if not src or src.status == "not_applicable" or src.value in (None, "", []):
            continue
        for dst_id in targets:
            existing = updated.get(dst_id)
            if existing and existing.source == "installer":
                continue
            if existing and existing.status == "not_applicable":
                continue
            if existing and existing.value not in (None, "", []) and existing.source == "ai":
                continue
            dst_meta = items_by_id.get(dst_id)
            updated[dst_id] = FilledItem(
                item_id=dst_id,
                title=dst_meta.title if dst_meta else src.title,
                value=src.value,
                display_value=src.display_value,
                confidence=src.confidence,
                evidence=[
                    Evidence(
                        type="mirrored",
                        quote=f"Mirrored from {src_id}",
                    ),
                    *src.evidence,
                ],
                superseded=[],
                status=src.status,
                source="mirrored",
                note=f"Automatically mirrored from {src_id}.",
            )
    return updated


def apply_mirrored_items_to_points(
    point_checks: dict[str, Any],
    mirrored: dict[str, FilledItem],
    points_by_id: dict[str, Any],
    mirror_map: dict[str, list[str]],
) -> set[str]:
    """Propagate mirrored items back onto PointCheck objects, even if target point started empty.

    Returns the set of point_ids whose ``items`` dict was modified.
    """
    owner_by_item: dict[str, str] = {
        iid: pid for pid, pt in points_by_id.items() for iid in getattr(pt, "item_ids", ())
    }
    mutated_pids: set[str] = set()

    # 1. Populate declared item_ids & existing items on every point (even when pc.items started empty)
    for pid, pc in point_checks.items():
        pt_def = points_by_id.get(pid)
        candidate_iids = list(
            dict.fromkeys([*(getattr(pt_def, "item_ids", ()) if pt_def else ()), *pc.items.keys()])
        )
        for iid in candidate_iids:
            if iid in mirrored and pc.items.get(iid) != mirrored[iid]:
                pc.items[iid] = mirrored[iid]
                mutated_pids.add(pid)

    # 2. Propagate mirror targets whose item_id is not explicitly listed in points.yaml
    for pid, pc in point_checks.items():
        for src_id in list(pc.items.keys()):
            for dst_id in mirror_map.get(src_id, ()):
                if dst_id not in mirrored:
                    continue
                target_pid = owner_by_item.get(dst_id, pid)
                target_pc = point_checks.get(target_pid)
                if target_pc is not None and target_pc.items.get(dst_id) != mirrored[dst_id]:
                    target_pc.items[dst_id] = mirrored[dst_id]
                    mutated_pids.add(target_pid)

    return mutated_pids
