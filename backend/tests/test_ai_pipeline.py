"""Comprehensive unit and end-to-end tests for Track 2: Session Agent & AI Pipeline."""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from app.agent import AgentResult, SessionAgent, SiteCheckSessionAgent, create_session_agent
from app.agent.extract import normalize_spoken_meter_number
from app.agent.llm import mask_pii
from app.checklist import (
    build_mirror_map,
    derive_meter_cabinet_replacement,
    evaluate_flags,
    evaluate_visibility,
    get_interactive_points,
    load_checklist_items,
    load_points,
    mirror_filled_items,
    run_cross_checks,
)
from app.models import (
    AuditConnectionState,
    AuditDetail,
    AuditSessionState,
    ChatMessage,
    FilledItem,
    MessageSender,
    Observation,
    PhotoCheck,
    PhotoQuality,
    PointCheck,
)
from app.vision import check_photo_quality, inspect_photo


def _make_audit(
    *,
    ordered_point_ids: list[str] | None = None,
    mode: str = "homeowner",
) -> AuditDetail:
    audit = AuditDetail(
        audit_id="aud_test_001",
        thread_id="thr_test_001",
        address="Birkenweg 14, 14195 Berlin",
        homeowner_name="Fam. Becker",
        homeowner_phone="+4915198234410",
        mode=mode,  # type: ignore[arg-type]
        session=AuditSessionState(
            audit_id="aud_test_001",
            thread_id="thr_test_001",
            connection=AuditConnectionState(homeowner_phone="+4915198234410", homeowner_online=True),
        ),
    )
    if ordered_point_ids:
        audit.checklist.ordered_point_ids = ordered_point_ids
    return audit


def _apply_result(audit: AuditDetail, res: AgentResult) -> None:
    audit.messages.extend(res.outbound_messages)
    for pid, pc in res.updated_points.items():
        audit.checklist.points[pid] = pc
    audit.session.agent.state = res.agent_state
    audit.session.agent.current_point_id = res.current_point_id
    audit.session.agent.current_point_title = res.current_point_title
    if res.audit_status is not None:
        audit.status = res.audit_status
        audit.session.status = res.audit_status
    if res.flags is not None:
        audit.flags = res.flags


def test_schema_mirror_map_and_visibility() -> None:
    items = load_checklist_items()
    blocks = {i.path[0] for i in items}
    assert len(blocks) == 4
    mirror_map = build_mirror_map(items)
    # At least 8 duplicate pairs across PV & HP grid registration blocks
    assert len(mirror_map) >= 12
    assert "grid_hp_meter_number" in mirror_map["grid_pv_meter_number"]

    # Conditional visibility: solar thermal photo hidden unless hp_solar_thermal == yes
    vis_no = evaluate_visibility(
        items,
        {"hp_solar_thermal": FilledItem(item_id="hp_solar_thermal", value="no", status="complete")},
    )
    assert vis_no["hp_solar_thermal_photo"] is False

    vis_yes = evaluate_visibility(
        items,
        {"hp_solar_thermal": FilledItem(item_id="hp_solar_thermal", value="yes", status="complete")},
    )
    assert vis_yes["hp_solar_thermal_photo"] is True

    # Mirroring copies answer without overwriting installer edits
    items_by_id = {i.id: i for i in items}
    mirrored = mirror_filled_items(
        {"grid_pv_meter_number": FilledItem(item_id="grid_pv_meter_number", value="1ESY1161204937", status="complete")},
        items_by_id,
        mirror_map,
    )
    assert mirrored["grid_hp_meter_number"].value == "1ESY1161204937"
    assert mirrored["grid_hp_meter_number"].source == "mirrored"


def test_points_audience_filters_installer_points() -> None:
    all_pts = load_points()
    homeowner_pts = get_interactive_points("homeowner")
    assert len(homeowner_pts) < len(all_pts)
    assert all(p.audience != "installer" for p in homeowner_pts)


def test_photo_quality_dark_blurry_and_sharp(tmp_path: Path) -> None:
    # Dark image
    dark_path = tmp_path / "dark.jpg"
    cv2.imwrite(str(dark_path), np.full((720, 960, 3), 20, dtype=np.uint8))
    q_dark, sha_dark = check_photo_quality(dark_path)
    assert "too_dark" in q_dark.issues
    assert q_dark.spoken_reasons
    assert len(sha_dark) == 64

    # Blurry image
    blur_path = tmp_path / "blur.jpg"
    base = np.full((720, 960, 3), 135, dtype=np.uint8)
    cv2.rectangle(base, (150, 150), (800, 600), (165, 165, 165), -1)
    cv2.imwrite(str(blur_path), cv2.GaussianBlur(base, (61, 61), 25))
    q_blur, _ = check_photo_quality(blur_path)
    assert "blurry" in q_blur.issues

    # Sharp well-lit image
    sharp_path = tmp_path / "sharp.jpg"
    sharp = np.full((720, 960, 3), 140, dtype=np.uint8)
    for x in range(40, 920, 32):
        cv2.line(sharp, (x, 40), (x, 680), (25, 25, 25), 2)
    for y in range(40, 680, 32):
        cv2.line(sharp, (40, y), (920, y), (25, 25, 25), 2)
    cv2.imwrite(str(sharp_path), sharp)
    q_sharp, _ = check_photo_quality(sharp_path)
    assert q_sharp.issues == []


def test_derive_flags_and_crosscheck() -> None:
    old_cab = PhotoCheck(
        file="22_hsizg1.jpeg",
        sha="sha22",
        slot_part_id="slot_meter_cabinet_open",
        slot_confidence=0.95,
        on_target=True,
        quality=PhotoQuality(blur=300.0, brightness=140.0),
        clear=True,
        observations=[
            Observation(key="fuse_type", value="screw_in", confidence=0.96),
            Observation(key="board_material", value="wood", confidence=0.92),
        ],
    )
    derived = derive_meter_cabinet_replacement([old_cab])
    assert derived is not None
    assert derived.value == "yes"

    asbestos_roof = PhotoCheck(
        file="23_j2dsl7.jpeg",
        sha="sha23",
        slot_part_id="slot_roof_surface",
        slot_confidence=0.95,
        on_target=True,
        quality=PhotoQuality(blur=400.0, brightness=150.0),
        clear=True,
        observations=[
            Observation(key="roof_covering", value="corrugated_fibre_cement", confidence=0.94),
            Observation(key="existing_pv_panels", value=True, confidence=0.9),
        ],
    )
    points = {
        "pv_meter_cabinet": PointCheck(
            point_id="pv_meter_cabinet",
            title="Meter cabinet",
            verdict="complete",
            items={"pv_meter_cabinet_replacement": derived},
            photo_checks=[old_cab],
        ),
        "pv_roof_surfaces": PointCheck(
            point_id="pv_roof_surfaces",
            title="Roof surfaces",
            verdict="complete",
            items={},
            photo_checks=[asbestos_roof],
        ),
        "pv_project_basics": PointCheck(
            point_id="pv_project_basics",
            title="Project basics",
            verdict="complete",
            items={
                "grid_existing_pv": FilledItem(
                    item_id="grid_existing_pv", value="no", display_value="No", status="complete"
                )
            },
        ),
    }

    checked = run_cross_checks(points)
    assert checked["pv_project_basics"].verdict == "conflict"

    flags = evaluate_flags(checked, allow_live_tavily=False)
    flag_ids = {f.flag_id for f in flags}
    assert "flag_asbestos_roof" in flag_ids
    assert "flag_old_meter_cabinet" in flag_ids
    assert any(f.needs_site_visit for f in flags)


def test_pii_masking_and_meter_number_normalization() -> None:
    raw = "DOB 17.03.1966, meter 1ESY1161204937, IBAN DE89370400440532013000, phone +49 151 98234410"
    masked = mask_pii(raw)
    assert "17.03.1966" not in masked
    assert "1ESY1161204937" not in masked
    assert "DE89370400440532013000" not in masked
    assert "98234410" not in masked

    assert normalize_spoken_meter_number("one E S Y 1 1 6 1 2 0 4 9 3 7") == "1ESY1161204937"


def test_session_agent_full_loop_retake_followup_and_request_more(tmp_path: Path) -> None:
    agent = create_session_agent(use_llm=False, use_vision_cache=False, allow_live_tavily=False)
    # Conforms to frozen SessionAgent protocol
    assert isinstance(agent, SiteCheckSessionAgent)

    audit = _make_audit(ordered_point_ids=["pv_meter_cabinet", "hp_indoor_passage"])

    # 1. Start session -> asks meter cabinet with reference image
    start_res = asyncio.run(agent.start_session(audit))
    _apply_result(audit, start_res)
    assert start_res.current_point_id == "pv_meter_cabinet"
    assert start_res.agent_state == "awaiting_homeowner"
    assert start_res.outbound_messages[0].attachments[0].role == "reference_example"

    # 2. Send dark photo -> instant retake requested
    dark_img = tmp_path / "dark_cab.jpg"
    cv2.imwrite(str(dark_img), np.full((720, 960, 3), 18, dtype=np.uint8))
    msg1 = ChatMessage(
        message_id="msg_ho_1",
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        sender=MessageSender(role="homeowner", name="Fam. Becker"),
        text="Here is the cabinet.",
        point_id="pv_meter_cabinet",
    )
    audit.messages.append(msg1)
    res1 = asyncio.run(agent.handle_homeowner_message(audit, msg1, [dark_img]))
    _apply_result(audit, res1)
    assert res1.agent_state == "waiting_retake"
    assert res1.current_point_id == "pv_meter_cabinet"
    assert "dark" in (res1.outbound_messages[0].text or "").lower()

    # 3. Send clear cabinet photo + claims brand new -> conflict detected, advances to hp_indoor_passage
    clear_pc = PhotoCheck(
        file="22_hsizg1.jpeg",
        sha="sha_22_clear",
        slot_part_id="slot_meter_cabinet_open",
        slot_confidence=0.96,
        on_target=True,
        quality=PhotoQuality(blur=310.0, brightness=140.0),
        clear=True,
        observations=[
            Observation(key="fuse_type", value="screw_in", confidence=0.96),
            Observation(key="board_material", value="wood", confidence=0.92),
        ],
    )
    sharp_img = tmp_path / "clear_cab.jpg"
    cv2.imwrite(str(sharp_img), np.full((720, 960, 3), 140, dtype=np.uint8))

    async def _fake_inspect(*args, **kwargs):
        return [clear_pc]

    msg2 = ChatMessage(
        message_id="msg_ho_2",
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        sender=MessageSender(role="homeowner", name="Fam. Becker"),
        text="Light is on now. Looks brand new to me!",
        point_id="pv_meter_cabinet",
    )
    audit.messages.append(msg2)
    with patch("app.agent.session_agent.inspect_photos_parallel", side_effect=_fake_inspect):
        res2 = asyncio.run(agent.handle_homeowner_message(audit, msg2, [sharp_img]))
    _apply_result(audit, res2)
    assert res2.updated_points["pv_meter_cabinet"].verdict == "conflict"
    assert res2.current_point_id == "hp_indoor_passage"

    # 4. Door width only -> asks for height
    msg3 = ChatMessage(
        message_id="msg_ho_3",
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        sender=MessageSender(role="homeowner", name="Fam. Becker"),
        text="The basement door is 72 cm wide.",
        point_id="hp_indoor_passage",
    )
    audit.messages.append(msg3)
    res3 = asyncio.run(agent.handle_homeowner_message(audit, msg3, []))
    _apply_result(audit, res3)
    assert res3.current_point_id == "hp_indoor_passage"
    assert "high" in (res3.outbound_messages[0].text or "").lower()

    # 5. Door height -> completes audit, submits with flags
    msg4 = ChatMessage(
        message_id="msg_ho_4",
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        sender=MessageSender(role="homeowner", name="Fam. Becker"),
        text="Height is 192 cm high.",
        point_id="hp_indoor_passage",
    )
    audit.messages.append(msg4)
    res4 = asyncio.run(agent.handle_homeowner_message(audit, msg4, []))
    _apply_result(audit, res4)
    assert res4.audit_status == "submitted"
    assert res4.agent_state == "ready_for_review"
    assert any(f.flag_id == "flag_old_meter_cabinet" for f in (res4.flags or []))

    # 6. Installer "Ask for more" loop
    req_res = asyncio.run(
        agent.handle_request_more(audit, ["hp_indoor_passage"], note="Please double-check stair beam height")
    )
    assert req_res.audit_status == "more_requested"
    assert req_res.agent_state == "awaiting_followup"
    assert req_res.current_point_id == "hp_indoor_passage"
    assert "stair beam" in (req_res.outbound_messages[0].text or "")


def test_pre_transcribed_voice_memo_skips_duplicate_stt_and_ignores_pdf(tmp_path: Path) -> None:
    from app.models import ChatAttachment

    agent = create_session_agent(use_llm=False, use_vision_cache=False, allow_live_tavily=False)
    audit = _make_audit(ordered_point_ids=["hp_indoor_passage"])
    start_res = asyncio.run(agent.start_session(audit))
    _apply_result(audit, start_res)

    fake_audio = tmp_path / "memo.wav"
    fake_audio.write_bytes(b"RIFF0000WAVE")
    fake_pdf = tmp_path / "floorplan.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n%test\n")

    # Case 1: Track 1 VoiceMemoProcessor already transcribed the audio -> must NOT call transcribe_audio
    msg_pre = ChatMessage(
        message_id="msg_voice_pre",
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        sender=MessageSender(role="homeowner", name="Fam. Becker"),
        text="The basement door is 72 cm wide and 192 cm high.",
        point_id="hp_indoor_passage",
        attachments=[
            ChatAttachment(
                media_id="med_voice_1",
                kind="audio",
                url="/api/v1/media/med_voice_1",
                mime_type="audio/wav",
                transcript="The basement door is 72 cm wide and 192 cm high.",
                transcription_status="completed",
            ),
            ChatAttachment(
                media_id="med_pdf_1",
                kind="document",
                url="/api/v1/media/med_pdf_1",
                mime_type="application/pdf",
            ),
        ],
    )
    audit.messages.append(msg_pre)

    with patch("app.agent.session_agent.transcribe_audio") as mock_stt:
        res = asyncio.run(agent.handle_homeowner_message(audit, msg_pre, [fake_audio, fake_pdf]))
        assert mock_stt.call_count == 0
    assert res.audit_status == "submitted"
    assert res.updated_points["hp_indoor_passage"].items["hp_narrowest_passage"].value == "72 cm wide x 192 cm high"

    # Case 2: Standalone untranscribed audio file -> fallback transcribe_audio DOES run
    audit2 = _make_audit(ordered_point_ids=["hp_indoor_passage"])
    _apply_result(audit2, asyncio.run(agent.start_session(audit2)))
    msg_raw = ChatMessage(
        message_id="msg_voice_raw",
        thread_id=audit2.thread_id,
        audit_id=audit2.audit_id,
        sender=MessageSender(role="homeowner", name="Fam. Becker"),
        text=None,
        point_id="hp_indoor_passage",
    )
    audit2.messages.append(msg_raw)

    async def _fake_stt(_path: Path) -> str:
        return "Door is 76 cm wide and 185 cm high."

    with patch("app.agent.session_agent.transcribe_audio", side_effect=_fake_stt) as mock_stt2:
        res2 = asyncio.run(agent.handle_homeowner_message(audit2, msg_raw, [fake_audio]))
        assert mock_stt2.call_count == 1
    assert res2.audit_status == "submitted"
    assert res2.updated_points["hp_indoor_passage"].items["hp_narrowest_passage"].value == "76 cm wide x 185 cm high"

    # Case 3: Multi-audio message with 1 already-transcribed clip + 1 untranscribed clip
    # must ONLY transcribe the untranscribed clip (no duplicate STT or duplicated text).
    audit3 = _make_audit(ordered_point_ids=["hp_indoor_passage"])
    _apply_result(audit3, asyncio.run(agent.start_session(audit3)))
    clip1 = tmp_path / "med_clip_1.wav"
    clip2 = tmp_path / "med_clip_2.wav"
    clip1.write_bytes(b"RIFF0000WAVE")
    clip2.write_bytes(b"RIFF0000WAVE")
    msg_multi = ChatMessage(
        message_id="msg_voice_multi",
        thread_id=audit3.thread_id,
        audit_id=audit3.audit_id,
        sender=MessageSender(role="homeowner", name="Fam. Becker"),
        text=None,
        point_id="hp_indoor_passage",
        attachments=[
            ChatAttachment(
                media_id="med_clip_1",
                kind="audio",
                url="/api/v1/media/med_clip_1",
                mime_type="audio/wav",
                transcript="The doorway is 74 cm wide.",
                transcription_status="completed",
            ),
            ChatAttachment(
                media_id="med_clip_2",
                kind="audio",
                url="/api/v1/media/med_clip_2",
                mime_type="audio/wav",
                transcript=None,
                transcription_status="failed",
            ),
        ],
    )
    audit3.messages.append(msg_multi)

    transcribed_paths: list[Path] = []

    async def _fake_stt_multi(path: Path) -> str:
        transcribed_paths.append(path)
        return "And the height is 190 cm."

    with patch("app.agent.session_agent.transcribe_audio", side_effect=_fake_stt_multi) as mock_stt3:
        res3 = asyncio.run(agent.handle_homeowner_message(audit3, msg_multi, [clip1, clip2]))
        assert mock_stt3.call_count == 1
        assert transcribed_paths == [clip2]
    assert res3.audit_status == "submitted"
    assert res3.updated_points["hp_indoor_passage"].items["hp_narrowest_passage"].value == "74 cm wide x 190 cm high"


def test_app_container_defaults_to_site_check_agent_with_dummy_toggle(tmp_path: Path, monkeypatch) -> None:
    from app.agent import DummySessionAgent
    from app.config import Settings
    from app.deps import AppContainer

    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
    )

    monkeypatch.delenv("RSC_AGENT_MODE", raising=False)
    c_live = AppContainer.build(settings=settings, property_service=None, voice_service=None)
    try:
        assert isinstance(c_live.orchestrator.agent, SiteCheckSessionAgent)
    finally:
        c_live.close()

    monkeypatch.setenv("RSC_AGENT_MODE", "dummy")
    c_dummy = AppContainer.build(settings=settings, property_service=None, voice_service=None)
    try:
        assert isinstance(c_dummy.orchestrator.agent, DummySessionAgent)
    finally:
        c_dummy.close()


def test_eval_suite_point_cases_and_simulations() -> None:
    eval_dir = Path(__file__).resolve().parents[2] / "eval"
    if str(eval_dir) not in sys.path:
        sys.path.insert(0, str(eval_dir))

    from simulate import run_all_evals

    report = asyncio.run(run_all_evals(use_llm=False, write_output=False))
    assert report["point_cases"]["total"] == 22
    assert report["point_cases"]["verdict_accuracy"] >= 0.95
    assert report["point_cases"]["retake_precision"] >= 0.95
    assert report["point_cases"]["flag_recall"] >= 0.95
    assert len(report["simulated_homeowners"]["runs"]) == 6
    assert report["simulated_homeowners"]["decision_accuracy"] >= 0.83


def test_extract_option_validation_and_ownership_word_boundaries() -> None:
    from app.agent.extract import _heuristic_extract, _validate_option_value
    from app.checklist.points import get_points_by_id
    from app.checklist.schema import default_checklist_items
    from app.models import ChecklistItem, ChecklistPart

    radio = ChecklistItem(
        id="test_radio",
        path=[0, 0],
        block_title="PV",
        segment_title="Test",
        type="Radio",
        title="Listed building?",
        required=True,
        parts=[
            ChecklistPart(id="yes", text="Yes"),
            ChecklistPart(id="not_sure", text="Not sure"),
            ChecklistPart(id="no", text="No"),
        ],
    )
    checkbox = ChecklistItem(
        id="test_cb",
        path=[0, 1],
        block_title="PV",
        segment_title="Test",
        type="Checkbox",
        title="Options",
        required=False,
        parts=[
            ChecklistPart(id="hot_water_storage_tank", text="Hot water storage tank"),
            ChecklistPart(id="instantaneous_water_heater", text="Instantaneous water heater"),
        ],
    )

    # Empty strings, empty lists, and loose 1-2 char substrings must NOT match options
    assert _validate_option_value(radio, "") == (None, None)
    assert _validate_option_value(radio, "   ") == (None, None)
    assert _validate_option_value(radio, []) == (None, None)
    assert _validate_option_value(radio, "o") == (None, None)
    assert _validate_option_value(radio, "no") == ("no", "No")
    assert _validate_option_value(checkbox, ["", "  "]) == (None, None)
    assert _validate_option_value(checkbox, ["storage tank"]) == (
        ["hot_water_storage_tank"],
        "Hot water storage tank",
    )

    # "own" inside words like "down", "town", "brown", "known" must NOT match pv_ownership
    pt = get_points_by_id()["pv_building_scaffolding"]
    items_by_id = {it.id: it for it in default_checklist_items()}
    pt_items = [items_by_id[iid] for iid in pt.item_ids if iid in items_by_id]

    false_pos = _heuristic_extract(
        pt,
        pt_items,
        "The brown house down in town is known locally.",
        [],
        turn_id="t1",
    )
    assert "pv_ownership" not in false_pos.filled_items

    negated = _heuristic_extract(
        pt,
        pt_items,
        "We do not own the building, we are renting.",
        [],
        turn_id="t2",
    )
    assert negated.filled_items["pv_ownership"].value == "tenant"

    true_pos = _heuristic_extract(
        pt,
        pt_items,
        "Yes, we own the house and live here.",
        [],
        turn_id="t3",
    )
    assert true_pos.filled_items["pv_ownership"].value == "owner_primary"


def test_gemini_client_singleton_timeout_and_fallback_logging(
    monkeypatch, caplog
) -> None:
    import logging

    from app.agent import extract as extract_mod
    from app.agent import llm as llm_mod
    from app.checklist.points import get_points_by_id
    from app.checklist.schema import default_checklist_items
    from app.config import DEFAULT_GEMINI_MODEL, DEFAULT_GEMINI_TIMEOUT_MS, Settings
    from app.vision import inspector as inspector_mod

    # Centralized defaults align across config, llm, and vision inspector
    assert llm_mod.DEFAULT_FAST_MODEL == inspector_mod.DEFAULT_VISION_MODEL or bool(
        os.environ.get("GEMINI_FAST_MODEL") or os.environ.get("GEMINI_VISION_MODEL")
    )
    s = Settings.from_env()
    assert s.gemini_timeout_ms >= 5_000
    assert DEFAULT_GEMINI_MODEL
    assert DEFAULT_GEMINI_TIMEOUT_MS == 45_000

    # Singleton genai.Client reuses client for identical (api_key, timeout_ms) and sets HttpOptions(timeout=...)
    created_clients: list[tuple[str, object]] = []

    class _FakeGenaiClient:
        def __init__(self, *, api_key: str, http_options: object = None) -> None:
            self.api_key = api_key
            self.http_options = http_options
            created_clients.append((api_key, http_options))

    monkeypatch.setenv("GEMINI_API_KEY", "test_key_singleton_1")
    monkeypatch.setenv("GEMINI_TIMEOUT_MS", "30000")
    monkeypatch.setattr(llm_mod, "_CACHED_CLIENT", None)
    monkeypatch.setattr(llm_mod, "_CACHED_CLIENT_KEY", None)
    import google.genai as _genai_mod

    monkeypatch.setattr(_genai_mod, "Client", _FakeGenaiClient)

    c1 = llm_mod.get_gemini_client()
    c2 = llm_mod.get_gemini_client()
    assert c1 is c2
    assert len(created_clients) == 1
    assert getattr(c1.http_options, "timeout", None) == 30_000

    # Fallback warning is emitted when structured extraction LLM fails
    pt = get_points_by_id()["pv_building_scaffolding"]
    items_by_id = {it.id: it for it in default_checklist_items()}
    pt_items = [items_by_id[iid] for iid in pt.item_ids if iid in items_by_id]

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("simulated gemini 404")

    monkeypatch.setattr(extract_mod, "generate_structured", _boom)
    with caplog.at_level(logging.WARNING, logger="app.agent.extract"):
        res = asyncio.run(
            extract_mod.extract_point_answers(
                pt,
                pt_items,
                "We own the house and live here.",
                [],
                turn_id="t_warn",
                use_llm=True,
            )
        )
    assert res.filled_items["pv_ownership"].value == "owner_primary"
    assert any("falling back to heuristic extractor" in rec.message for rec in caplog.records)


def test_multi_slot_photo_judge_preserves_missing_hak_and_triggers_main_fuse_flag() -> None:
    """Uploading only a meter 1.8.0 photo must not fill grid_connection_box_photo or suppress flag_main_fuse_unknown."""
    from app.agent.extract import PointExtractionResult
    from app.agent.judge import judge_point
    from app.checklist.flags import evaluate_flags
    from app.checklist.points import get_points_by_id
    from app.checklist.schema import default_checklist_items
    from app.models import FilledItem, PhotoCheck, PhotoQuality, PointCheck

    pts = get_points_by_id()
    items_by_id = {it.id: it for it in default_checklist_items()}
    grid_pt = pts["grid_connection_box"]
    grid_items_meta = [items_by_id[iid] for iid in grid_pt.item_ids if iid in items_by_id]

    meter_photo = PhotoCheck(
        file="meter_180.jpg",
        sha="b" * 64,
        slot_part_id="slot_meter_180",
        slot_confidence=0.95,
        on_target=True,
        clear=True,
        quality=PhotoQuality(blur=140.0, brightness=135.0, width=800, height=600),
        observations=[],
    )
    judged = judge_point(
        grid_pt,
        grid_items_meta,
        PointExtractionResult(),
        [meter_photo],
        combined_text="Meter number is 1ESY1161204937 in the hallway.",
        turn_id="t_grid",
    )

    # Only meter 1.8.0 slot gets the photo; HAK connection box stays needs_more
    assert judged.items["grid_pv_meter_180_photo"].status == "complete"
    assert judged.items["grid_pv_meter_180_photo"].value == ["meter_180.jpg"]
    assert judged.items["grid_connection_box_photo"].status == "needs_more"
    assert judged.items["grid_connection_box_photo"].value == []

    # With a heat pump point present, flag_main_fuse_unknown must NOT be suppressed
    flags = evaluate_flags(
        {
            "grid_connection_box": judged,
            "hp_hot_water": PointCheck(point_id="hp_hot_water", title="Hot water", verdict="complete"),
        },
        allow_live_tavily=False,
    )
    assert any(f.flag_id == "flag_main_fuse_unknown" for f in flags)

    # Installer-locked image slots must never be overwritten by subsequent judge_point calls
    locked_pc = judged.model_copy(deep=True)
    locked_pc.items["grid_pv_meter_180_photo"] = FilledItem(
        item_id="grid_pv_meter_180_photo",
        title="Meter 1.8.0",
        value=["installer_verified.jpg"],
        display_value="installer_verified.jpg",
        status="complete",
        source="installer",
    )
    rejudged = judge_point(
        grid_pt,
        grid_items_meta,
        PointExtractionResult(),
        [meter_photo],
        existing_point_check=locked_pc,
        turn_id="t_grid_2",
    )
    assert rejudged.items["grid_pv_meter_180_photo"].source == "installer"
    assert rejudged.items["grid_pv_meter_180_photo"].value == ["installer_verified.jpg"]
