import json
from pathlib import Path

from app.models import (
    Check,
    ChecklistItem,
    ChecklistPart,
    Point,
    TruthSheet,
)

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def test_fixture_check_in_progress_validates() -> None:
    raw = json.loads((FIXTURES_DIR / "check_in_progress.json").read_text(encoding="utf-8"))
    check = Check.model_validate(raw)
    assert check.status == "in_progress"
    assert check.current_point_id == "pv_meter_cabinet"
    assert check.points["pv_meter_cabinet"].verdict == "needs_more"
    assert len(check.points["pv_meter_cabinet"].retake) == 1


def test_fixture_check_submitted_validates() -> None:
    raw = json.loads((FIXTURES_DIR / "check_submitted.json").read_text(encoding="utf-8"))
    check = Check.model_validate(raw)
    assert check.status == "submitted"
    assert check.mismatch.suggestion == "visit"
    assert any(flag.needs_site_visit for flag in check.flags)


def test_core_contract_models() -> None:
    item = ChecklistItem(
        id="pv_tile_type",
        path=[0, 2],
        block_title="PV",
        segment_title="Roof planning",
        type="Radio",
        title="Roof tile type",
        required=True,
        parts=[ChecklistPart(id="opt_frankfurt", text="Frankfurt pan tile")],
    )
    point = Point(
        point_id="pv_meter_cabinet",
        item_ids=["pv_meter_cabinet_photo", "pv_meter_cabinet_replacement"],
        audience="guided",
        script="Open the door of your meter cabinet only, don't touch anything inside.",
        criteria=["open", "fully visible"],
    )
    truth = TruthSheet(
        case_id="becker_sloppy",
        facts={"pv_tile_type": "Frankfurt pan tile"},
        photos={"slot_meter_cabinet_open": "22_hsizg1.jpeg"},
        persona="sloppy",
        quirks=["calls Frankfurt pan tiles beaver tails"],
        expected_decision="visit",
    )
    assert item.parts[0].id == "opt_frankfurt"
    assert point.audience == "guided"
    assert truth.persona == "sloppy"
