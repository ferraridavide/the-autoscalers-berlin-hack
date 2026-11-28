import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.agent import DummySessionAgent
from app.models import (
    AuditConnectionState,
    AuditDetail,
    AuditSessionState,
    ChatAttachment,
    ChatMessage,
    Check,
    ChecklistItem,
    ChecklistPart,
    CreateAuditRequest,
    MessageSender,
    Point,
    RegisterMessagingRequest,
    TruthSheet,
    WsFrame,
    WsSendMessagePayload,
    normalize_phone_number,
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


def test_messaging_and_platform_contracts() -> None:
    assert normalize_phone_number("+49 151-9823 4410") == "+4915198234410"
    assert normalize_phone_number("0049 170 123456") == "+49170123456"

    reg = RegisterMessagingRequest(phone_number="+49 151 9823 4410", display_name="Fam. Becker")
    assert reg.phone_number == "+49 151 9823 4410"

    ws_frame = WsFrame(
        id="evt_001",
        type="message.send",
        payload=WsSendMessagePayload(
            client_msg_id="tmp_1",
            thread_id="thr_001",
            text="Here is the meter cabinet",
        ).model_dump(mode="json"),
    )
    assert ws_frame.type == "message.send"

    deadline = datetime.now(timezone.utc) + timedelta(hours=24)
    create_req = CreateAuditRequest(
        homeowner_phone="+4915198234410",
        homeowner_name="Fam. Becker",
        address="Birkenweg 14, 14195 Berlin",
        deadline_at=deadline,
    )
    audit = AuditDetail(
        audit_id="aud_001",
        thread_id="thr_001",
        address=create_req.address,
        homeowner_name=create_req.homeowner_name,
        homeowner_phone=create_req.homeowner_phone,
        deadline_at=create_req.deadline_at,
        session=AuditSessionState(
            audit_id="aud_001",
            thread_id="thr_001",
            deadline_at=create_req.deadline_at,
            connection=AuditConnectionState(homeowner_phone=create_req.homeowner_phone),
        ),
    )

    agent = DummySessionAgent()
    start_res = asyncio.run(agent.start_session(audit))
    assert start_res.agent_state == "awaiting_homeowner"
    assert len(start_res.outbound_messages) == 1

    homeowner_msg = ChatMessage(
        message_id="msg_ho_1",
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        sender=MessageSender(role="homeowner", name="Fam. Becker"),
        text="Attached photo",
        attachments=[
            ChatAttachment(
                media_id="med_1",
                kind="image",
                url="/api/v1/media/med_1",
                mime_type="image/jpeg",
                role="homeowner_photo",
            )
        ],
    )
    reply_res = asyncio.run(agent.handle_homeowner_message(audit, homeowner_msg, []))
    assert reply_res.agent_state == "ready_for_review"
    assert reply_res.audit_status == "submitted"
