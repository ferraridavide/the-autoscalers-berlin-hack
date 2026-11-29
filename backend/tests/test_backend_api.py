"""End-to-end tests for SQLite persistence, local object storage, dual frontends, and agent loop."""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.agent.interface import AgentResult, FinalizeResult
from app.config import Settings
from app.main import create_app
from app.models import (
    AuditDetail,
    ChatMessage,
    FilledItem,
    Flag,
    GeoLocation,
    MessageSender,
    PointCheck,
    PropertyMetadata,
    RetakeRequest,
    RoofAnalysis,
    SatelliteImagery,
    SolarPotential,
    utc_now,
)
from app.services.property_intel import (
    ImageryFetchResult,
    PropertyEnrichmentResult,
    compute_true_roof_area_m2,
    polygon_area_m2,
    recompute_roof_and_solar_metrics,
)


def _make_png_bytes(width: int = 320, height: int = 240, color: tuple[int, int, int] = (30, 120, 200)) -> bytes:
    img = Image.new("RGB", (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class RecordingAgent:
    """Stateful test SessionAgent verifying retake loop, checklist updates, media paths, and finalize."""

    def __init__(self, *, fail_next: bool = False) -> None:
        self.received_media_paths: list[list[Path]] = []
        self.finalize_calls: int = 0
        self.fail_next = fail_next
        self._photo_turns = 0
        self._sender = MessageSender(role="agent", name="Test Site Agent")

    def _msg(self, audit: AuditDetail, text: str, point_id: str | None = None) -> ChatMessage:
        return ChatMessage(
            message_id=f"msg_agent_{uuid4().hex[:10]}",
            thread_id=audit.thread_id,
            audit_id=audit.audit_id,
            sender=self._sender,
            text=text,
            point_id=point_id,
            delivery_status="delivered",
            created_at=utc_now(),
        )

    async def start_session(self, audit: AuditDetail) -> AgentResult:
        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    f"Welcome to your check for {audit.address}! Please send a meter cabinet photo.",
                    point_id="pv_meter_cabinet",
                )
            ],
            updated_points={
                "pv_meter_cabinet": PointCheck(
                    point_id="pv_meter_cabinet",
                    title="Meter cabinet",
                    verdict="needs_more",
                    missing=["Clear photo of open meter cabinet"],
                    items={
                        "pv_meter_cabinet_photo": FilledItem(
                            item_id="pv_meter_cabinet_photo",
                            title="Meter cabinet photo",
                            status="needs_more",
                        )
                    },
                )
            },
            agent_state="awaiting_homeowner",
            status_detail="Waiting for meter cabinet photo.",
            audit_status="in_progress",
            current_point_id="pv_meter_cabinet",
            current_point_title="Meter cabinet",
            step_index=1,
            total_steps=2,
            attempts_on_current_point=0,
        )

    async def handle_homeowner_message(
        self,
        audit: AuditDetail,
        message: ChatMessage,
        media_paths: list[Path],
    ) -> AgentResult:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("Simulated Gemini timeout")

        self.received_media_paths.append(list(media_paths))
        if not media_paths:
            return AgentResult(
                outbound_messages=[
                    self._msg(audit, "Thanks! Please attach a photo too.", point_id="pv_meter_cabinet")
                ],
                agent_state="awaiting_homeowner",
                status_detail="Still waiting for a photo.",
            )

        self._photo_turns += 1
        if self._photo_turns == 1:
            return AgentResult(
                outbound_messages=[
                    self._msg(
                        audit,
                        "That photo is too dark — please turn on the light and retake.",
                        point_id="pv_meter_cabinet",
                    )
                ],
                updated_points={
                    "pv_meter_cabinet": PointCheck(
                        point_id="pv_meter_cabinet",
                        title="Meter cabinet",
                        verdict="needs_more",
                        retake=[RetakeRequest(file=media_paths[0].name, reason="Too dark")],
                        attempts=1,
                        items={
                            "pv_meter_cabinet_photo": FilledItem(
                                item_id="pv_meter_cabinet_photo",
                                title="Meter cabinet photo",
                                status="needs_more",
                            )
                        },
                    )
                },
                agent_state="waiting_retake",
                status_detail="Too dark — requested retake.",
                attempts_on_current_point=1,
            )

        return AgentResult(
            outbound_messages=[
                self._msg(audit, "Crystal clear! Submitting to your installer now.")
            ],
            updated_points={
                "pv_meter_cabinet": PointCheck(
                    point_id="pv_meter_cabinet",
                    title="Meter cabinet",
                    verdict="complete",
                    attempts=2,
                    items={
                        "pv_meter_cabinet_photo": FilledItem(
                            item_id="pv_meter_cabinet_photo",
                            title="Meter cabinet photo",
                            value=[media_paths[0].name],
                            display_value=media_paths[0].name,
                            confidence=0.96,
                            status="complete",
                            source="ai",
                        )
                    },
                )
            },
            agent_state="ready_for_review",
            status_detail="Checklist complete and submitted.",
            audit_status="submitted",
            step_index=2,
            total_steps=2,
            attempts_on_current_point=2,
        )

    async def handle_request_more(
        self,
        audit: AuditDetail,
        point_ids: list[str],
        note: str | None = None,
    ) -> AgentResult:
        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    f"Installer requested more info on {', '.join(point_ids)}: {note or ''}".strip(),
                    point_id=point_ids[0] if point_ids else None,
                )
            ],
            agent_state="awaiting_followup",
            status_detail=f"Follow-up requested: {', '.join(point_ids)}",
            audit_status="more_requested",
            current_point_id=point_ids[0] if point_ids else None,
        )

    async def finalize(self, audit: AuditDetail) -> FinalizeResult:
        self.finalize_calls += 1
        return FinalizeResult(
            flags=[
                Flag(
                    flag_id="flag_old_cabinet",
                    level="high",
                    text="Older meter cabinet detected.",
                    item_ids=["pv_meter_cabinet_photo"],
                    needs_site_visit=True,
                )
            ],
        )


def _build_settings(tmp_path: Path, *, auto_enrich_property: bool = False) -> Settings:
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=auto_enrich_property,
        auth_required=False,
    )


def test_media_upload_images_and_future_file_types(tmp_path: Path) -> None:
    app = create_app(settings=_build_settings(tmp_path))
    with TestClient(app) as client:
        # 1. Image upload (extracts dimensions + creates thumbnail)
        png_bytes = _make_png_bytes(800, 600)
        res = client.post(
            "/api/v1/media/upload",
            files={"file": ("cabinet.png", png_bytes, "image/png")},
        )
        assert res.status_code == 200, res.text
        img_meta = res.json()
        assert img_meta["media_id"].startswith("med_")
        assert img_meta["kind"] == "image"
        assert img_meta["mime_type"] == "image/png"
        assert img_meta["width"] == 800
        assert img_meta["height"] == 600
        assert img_meta["size_bytes"] == len(png_bytes)
        assert img_meta["thumbnail_url"] == f"/api/v1/media/{img_meta['media_id']}/thumbnail"

        raw = client.get(img_meta["url"])
        assert raw.status_code == 200
        assert raw.content == png_bytes
        assert raw.headers["content-type"] == "image/png"

        thumb = client.get(img_meta["thumbnail_url"])
        assert thumb.status_code == 200
        assert thumb.headers["content-type"] == "image/jpeg"
        assert len(thumb.content) > 0

        # 2. PDF document upload (future file type support)
        pdf_bytes = b"%PDF-1.4\n%test-document\n"
        res_pdf = client.post(
            "/api/v1/media/upload",
            files={"file": ("floorplan.pdf", pdf_bytes, "application/pdf")},
        )
        assert res_pdf.status_code == 200
        pdf_meta = res_pdf.json()
        assert pdf_meta["kind"] == "document"
        assert pdf_meta["mime_type"] == "application/pdf"
        assert pdf_meta["thumbnail_url"] is None
        assert client.get(pdf_meta["url"]).content == pdf_bytes

        # 3. Audio upload (voice clip support)
        audio_bytes = b"OggS-fake-voice-clip"
        res_audio = client.post(
            "/api/v1/media/upload",
            files={"file": ("voice.ogg", audio_bytes, "audio/ogg")},
        )
        assert res_audio.status_code == 200
        audio_meta = res_audio.json()
        assert audio_meta["kind"] == "audio"
        assert client.get(audio_meta["url"]).content == audio_bytes

        # 4. Path traversal safety on LocalObjectStore
        with pytest.raises(ValueError):
            app.state.container.object_store.resolve_path("../../etc/passwd")


def test_full_dual_frontend_ws_and_agent_loop_with_sqlite_persistence(tmp_path: Path) -> None:
    settings = _build_settings(tmp_path)
    agent = RecordingAgent()
    app = create_app(settings=settings, agent=agent)

    with TestClient(app) as client:
        # 1. Homeowner registers random phone number
        reg_res = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+49 151-9823 4410", "display_name": "Fam. Becker"},
        )
        assert reg_res.status_code == 200
        reg = reg_res.json()
        assert reg["phone_number"] == "+4915198234410"
        assert reg["threads"] == []

        # 2. Both frontends open WebSockets (using ws_url returned by /register)
        with (
            client.websocket_connect("/ws/platform") as ws_platform,
            client.websocket_connect(reg["ws_url"]) as ws_homeowner,
        ):
            connected_evt = ws_homeowner.receive_json()
            assert connected_evt["type"] == "session.connected"
            assert connected_evt["payload"]["phone_number"] == "+4915198234410"

            presence_evt = ws_platform.receive_json()
            assert presence_evt["type"] == "homeowner.presence_changed"
            assert presence_evt["payload"]["online"] is True

            # Online phones endpoint lists connected demo phone
            online_res = client.get("/api/v1/messaging/online-phones")
            assert online_res.status_code == 200
            assert len(online_res.json()["phones"]) == 1
            assert online_res.json()["phones"][0]["phone_number"] == "+4915198234410"

            # 3. Installer creates an installation (audit)
            create_res = client.post(
                "/api/v1/audits",
                json={
                    "homeowner_phone": "+49 151 9823 4410",
                    "homeowner_name": "Fam. Becker",
                    "address": "Birkenweg 14, 14195 Berlin",
                    "installer_name": "Sonne & Wärme Berlin",
                },
            )
            assert create_res.status_code == 201, create_res.text
            audit = create_res.json()
            audit_id = audit["audit_id"]
            thread_id = audit["thread_id"]
            assert audit_id.startswith("aud_")
            assert audit["status"] == "in_progress"
            assert audit["session"]["agent"]["state"] == "awaiting_homeowner"
            assert len(audit["messages"]) == 1

            # Homeowner receives incoming audit notification + agent greeting
            notif_evt = ws_homeowner.receive_json()
            assert notif_evt["type"] == "notification.incoming_audit"
            assert notif_evt["payload"]["thread"]["thread_id"] == thread_id

            greeting_evt = ws_homeowner.receive_json()
            assert greeting_evt["type"] == "message.received"
            assert "Birkenweg 14" in greeting_evt["payload"]["message"]["text"]

            # Platform receives audit.created
            created_evt = ws_platform.receive_json()
            assert created_evt["type"] == "audit.created"
            assert created_evt["payload"]["audit"]["audit_id"] == audit_id

            # 4. Homeowner marks greeting read
            ws_homeowner.send_json(
                {
                    "id": "evt_read_1",
                    "type": "message.read",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "thread_id": thread_id,
                        "last_read_message_id": greeting_evt["payload"]["message"]["message_id"],
                    },
                }
            )
            read_state_evt = ws_platform.receive_json()
            assert read_state_evt["type"] == "audit.state_changed"
            assert read_state_evt["payload"]["state"]["connection"]["unread_by_homeowner_count"] == 0

            # 5. Homeowner uploads dark photo -> agent asks for retake
            dark_upload = client.post(
                "/api/v1/media/upload",
                files={"file": ("dark.png", _make_png_bytes(300, 200, (5, 5, 5)), "image/png")},
                data={"thread_id": thread_id},
            ).json()

            ws_homeowner.send_json(
                {
                    "id": "evt_send_1",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "tmp_dark_1",
                        "thread_id": thread_id,
                        "text": "Here is my cabinet",
                        "attachments": [{"media_id": dark_upload["media_id"], "caption": "Hallway"}],
                    },
                }
            )

            ho_events_1: list[dict[str, Any]] = [ws_homeowner.receive_json() for _ in range(6)]
            assert [e["type"] for e in ho_events_1] == [
                "message.ack",
                "agent.typing",
                "agent.typing",
                "message.status",
                "message.received",
                "thread.updated",
            ]
            assert ho_events_1[0]["payload"]["client_msg_id"] == "tmp_dark_1"
            assert ho_events_1[1]["payload"]["is_typing"] is True
            assert ho_events_1[2]["payload"]["is_typing"] is False
            assert ho_events_1[3]["payload"]["photo_verdict"] == "retake_needed"
            assert ho_events_1[3]["payload"]["reason"] == "Too dark"

            # Verify real filesystem Path was passed to SessionAgent
            assert len(agent.received_media_paths) == 1
            assert agent.received_media_paths[0][0].is_file()

            # Drain platform events for turn 1
            plat_events_1 = [ws_platform.receive_json() for _ in range(5)]
            assert [e["type"] for e in plat_events_1] == [
                "audit.message_added",
                "audit.state_changed",
                "checklist.point_updated",
                "audit.message_added",
                "audit.state_changed",
            ]
            assert plat_events_1[-1]["payload"]["state"]["agent"]["state"] == "waiting_retake"

            # 6. Homeowner sends clear photo -> agent accepts, submits & auto-finalizes flags
            clear_upload = client.post(
                "/api/v1/media/upload",
                files={"file": ("clear.png", _make_png_bytes(640, 480, (200, 200, 200)), "image/png")},
                data={"thread_id": thread_id},
            ).json()

            ws_homeowner.send_json(
                {
                    "id": "evt_send_2",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "tmp_clear_2",
                        "thread_id": thread_id,
                        "text": "Light is on now",
                        "attachments": [{"media_id": clear_upload["media_id"]}],
                    },
                }
            )

            ho_events_2 = [ws_homeowner.receive_json() for _ in range(6)]
            assert ho_events_2[3]["payload"]["photo_verdict"] == "accepted"
            assert ho_events_2[5]["payload"]["status"] == "waiting_review"

            plat_events_2 = [ws_platform.receive_json() for _ in range(6)]
            assert [e["type"] for e in plat_events_2] == [
                "audit.message_added",
                "audit.state_changed",
                "checklist.point_updated",
                "audit.message_added",
                "audit.flags_updated",
                "audit.state_changed",
            ]
            assert agent.finalize_calls == 1
            assert len(plat_events_2[4]["payload"]["flags"]) == 1

            # Verify /media listing for installation
            audit_media = client.get(f"/api/v1/audits/{audit_id}/media").json()
            assert len(audit_media) == 2

            # Verify message pagination
            page_latest = client.get(
                f"/api/v1/messaging/threads/{thread_id}/messages?limit=2"
            ).json()
            assert len(page_latest["messages"]) == 2
            assert page_latest["has_more"] is True
            first_id = page_latest["messages"][0]["message_id"]
            page_older = client.get(
                f"/api/v1/messaging/threads/{thread_id}/messages?before={first_id}&limit=10"
            ).json()
            assert len(page_older["messages"]) == 3
            assert page_older["has_more"] is False

    # 7. Restart app against same SQLite DB & media dir to prove full persistence
    restarted_app = create_app(settings=settings, agent=RecordingAgent())
    with TestClient(restarted_app) as client2:
        detail = client2.get(f"/api/v1/audits/{audit_id}").json()
        assert detail["status"] == "submitted"
        assert detail["session"]["agent"]["state"] == "ready_for_review"
        assert len(detail["flags"]) == 1
        assert len(detail["messages"]) == 5
        assert detail["checklist"]["points"]["pv_meter_cabinet"]["verdict"] == "complete"

        # Original uploaded media still streams from local object directory
        media_list = client2.get(f"/api/v1/audits/{audit_id}/media").json()
        assert len(media_list) == 2
        assert client2.get(media_list[0]["url"]).status_code == 200


def test_installer_platform_actions_pause_patch_request_more_and_decision(tmp_path: Path) -> None:
    settings = _build_settings(tmp_path)
    agent = RecordingAgent()
    app = create_app(settings=settings, agent=agent)

    with TestClient(app) as client:
        reg = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+491701112233", "display_name": "Herr Hoffmann"},
        ).json()

        a1 = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+491701112233",
                "homeowner_name": "Herr Hoffmann",
                "address": "Lindenstraße 8, Berlin",
            },
        ).json()
        a2 = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+491709998877",
                "homeowner_name": "Fam. Fischer",
                "address": "Kastanienallee 42, Berlin",
            },
        ).json()

        # List filtering and search
        open_list = client.get("/api/v1/audits?status=open&sort=updated_desc").json()
        assert open_list["total"] == 2
        assert {item["audit_id"] for item in open_list["items"]} == {a1["audit_id"], a2["audit_id"]}

        search_list = client.get("/api/v1/audits?status=all&search=Kastanienallee").json()
        assert search_list["total"] == 1
        assert search_list["items"][0]["audit_id"] == a2["audit_id"]

        # Lightweight state polling endpoint
        state = client.get(f"/api/v1/audits/{a1['audit_id']}/state").json()
        assert state["audit_id"] == a1["audit_id"]
        assert state["agent"]["state"] == "awaiting_homeowner"

        # Pause agent and verify homeowner message does NOT trigger agent loop
        paused = client.patch(
            f"/api/v1/audits/{a1['audit_id']}",
            json={"agent_paused": True, "installer_note": "Taking over manually"},
        ).json()
        assert paused["session"]["agent"]["state"] == "paused"
        assert paused["installer_note"] == "Taking over manually"

        with client.websocket_connect(
            f"/ws/messaging?phone={reg['phone_number']}&token={reg['session_token']}"
        ) as ws_ho:
            assert ws_ho.receive_json()["type"] == "session.connected"
            ws_ho.send_json(
                {
                    "id": "evt_paused_msg",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "tmp_paused",
                        "thread_id": a1["thread_id"],
                        "text": "Hello?",
                    },
                }
            )
            ack = ws_ho.receive_json()
            status_evt = ws_ho.receive_json()
            assert ack["type"] == "message.ack"
            assert status_evt["type"] == "message.status"
            assert status_evt["payload"]["delivery_status"] == "delivered"
            assert len(agent.received_media_paths) == 0

            # Installer direct message + nudge reach homeowner WS
            inst_msg = client.post(
                f"/api/v1/audits/{a1['audit_id']}/messages",
                json={"by": "Davide", "text": "Hi, I'll call you in 5 mins."},
            ).json()
            assert inst_msg["sender"]["role"] == "installer"
            recv_inst = ws_ho.receive_json()
            assert recv_inst["type"] == "message.received"
            assert recv_inst["payload"]["message"]["message_id"] == inst_msg["message_id"]

            nudge = client.post(
                f"/api/v1/audits/{a1['audit_id']}/nudge",
                json={"by": "Davide"},
            ).json()
            assert nudge == {"ok": True}
            recv_nudge = ws_ho.receive_json()
            assert recv_nudge["type"] == "message.received"
            assert "Friendly reminder" in recv_nudge["payload"]["message"]["text"]

            # Manual item patch marks point complete and updates checklist summary
            patched = client.patch(
                f"/api/v1/audits/{a1['audit_id']}/items/pv_meter_cabinet_photo",
                json={
                    "value": "verified_on_call",
                    "display_value": "Verified on call",
                    "status": "complete",
                    "note": "Checked manually",
                },
            ).json()
            assert patched["checklist"]["points"]["pv_meter_cabinet"]["verdict"] == "complete"
            assert (
                patched["checklist"]["points"]["pv_meter_cabinet"]["items"][
                    "pv_meter_cabinet_photo"
                ]["source"]
                == "installer"
            )
            assert patched["checklist"]["completed_points"] == 1
            assert ws_ho.receive_json()["type"] == "thread.updated"

            # Request more reopens point via SessionAgent.handle_request_more
            reopened = client.post(
                f"/api/v1/audits/{a1['audit_id']}/request-more",
                json={
                    "by": "Davide",
                    "point_ids": ["pv_roof_surfaces"],
                    "note": "Need south roof photo",
                },
            ).json()
            assert reopened["status"] == "more_requested"
            assert reopened["session"]["agent"]["state"] == "awaiting_followup"
            assert reopened["requested_point_ids"] == ["pv_roof_surfaces"]
            assert ws_ho.receive_json()["type"] == "message.received"
            assert ws_ho.receive_json()["type"] == "thread.updated"

            # Final decision completes audit and moves it to closed
            decided = client.post(
                f"/api/v1/audits/{a1['audit_id']}/decision",
                json={"by": "Davide", "choice": "approve", "note": "Looks great"},
            ).json()
            assert decided["status"] == "approved"
            assert decided["session"]["agent"]["state"] == "completed"
            assert decided["decision"]["choice"] == "approve"
            final_thread_evt = ws_ho.receive_json()
            assert final_thread_evt["type"] == "thread.updated"
            assert final_thread_evt["payload"]["status"] == "completed"

        closed_list = client.get("/api/v1/audits?status=closed").json()
        assert closed_list["total"] == 1
        assert closed_list["items"][0]["audit_id"] == a1["audit_id"]


def test_ws_unauthorized_and_agent_error_isolation(tmp_path: Path) -> None:
    settings = _build_settings(tmp_path)
    agent = RecordingAgent(fail_next=True)
    app = create_app(settings=settings, agent=agent)

    with TestClient(app) as client:
        # Invalid token receives structured error frame and closes cleanly
        with client.websocket_connect("/ws/messaging?phone=+4915100000000&token=bad") as ws_bad:
            err = ws_bad.receive_json()
            assert err["type"] == "error"
            assert err["payload"]["code"] == "UNAUTHORIZED"

        reg = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+491512223344"},
        ).json()
        audit = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+491512223344",
                "address": "Testweg 1, Berlin",
            },
        ).json()

        with client.websocket_connect(
            f"/ws/messaging?phone={reg['phone_number']}&token={reg['session_token']}"
        ) as ws_ho:
            assert ws_ho.receive_json()["type"] == "session.connected"
            ws_ho.send_json(
                {
                    "id": "evt_err_1",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "tmp_err",
                        "thread_id": audit["thread_id"],
                        "text": "Trigger error",
                    },
                }
            )
            evts = [ws_ho.receive_json() for _ in range(4)]
            assert [e["type"] for e in evts] == ["message.ack", "agent.typing", "agent.typing", "error"]
            assert evts[3]["payload"]["code"] == "AGENT_PROCESSING_ERROR"

            # Verify ping/pong still works after agent error (socket stayed alive!)
            ws_ho.send_json({"id": "evt_ping", "type": "ping", "ts": utc_now().isoformat(), "payload": {}})
            pong = ws_ho.receive_json()
            assert pong["type"] == "pong"

        # Agent state persisted error detail cleanly
        state = client.get(f"/api/v1/audits/{audit['audit_id']}/state").json()
        assert state["agent"]["state"] == "error"
        assert "Simulated Gemini timeout" in (state["agent"]["last_error"] or "")


class StubPropertyIntelService:
    """Deterministic PropertyIntelProvider returning Berlin-style cadastre + orthophoto + PVGIS."""

    async def enrich(
        self,
        *,
        address: str,
        latitude: float | None = None,
        longitude: float | None = None,
        roof_pitch_deg: float | None = None,
        flat_footprint_m2: float | None = None,
        fetch_imagery: bool = True,
    ) -> PropertyEnrichmentResult:
        lat = latitude if latitude is not None else 52.5361
        lon = longitude if longitude is not None else 13.4105
        footprint = flat_footprint_m2 if flat_footprint_m2 is not None else 100.0
        imagery_fetch = (
            ImageryFetchResult(
                image_bytes=_make_png_bytes(640, 640, (90, 110, 85)),
                mime_type="image/png",
                filename="berlin_truedop_2024.png",
                imagery=SatelliteImagery(
                    provider="berlin_gdi_truedop_2024",
                    license="dl-de/zero-2-0",
                    resolution_cm=20.0,
                    bbox=[lon - 0.0003, lat - 0.0002, lon + 0.0003, lat + 0.0002],
                ),
            )
            if fetch_imagery
            else None
        )
        meta = PropertyMetadata(
            status="ready",
            location=GeoLocation(
                latitude=lat,
                longitude=lon,
                formatted_address=address,
                city="Berlin",
                state="Berlin",
                country_code="DE",
                elevation_m=42.0,
                geocoder_source="osm_nominatim",
            ),
            roof=RoofAnalysis(
                flat_footprint_m2=footprint,
                roof_pitch_deg=roof_pitch_deg,
                pitch_is_assumed=roof_pitch_deg is None,
                dominant_azimuth_deg=182.0,
                building_function="Wohnhaus",
                floors_above_ground=2,
                cadastre_id="DEBE05YYQ0000TEST",
            ),
            solar=SolarPotential(
                annual_yield_kwh_per_kwp=1025.0,
                optimal_tilt_deg=36.0,
                optimal_azimuth_deg=180.0,
                radiation_db="PVGIS-SARAH3",
            ),
            imagery=imagery_fetch.imagery if imagery_fetch else None,
            data_sources=["berlin_gdi_alkis_wfs", "berlin_gdi_truedop_2024", "eu_jrc_pvgis_v5_3"],
            enriched_at=utc_now(),
        )
        return PropertyEnrichmentResult(
            metadata=recompute_roof_and_solar_metrics(meta),
            imagery_fetch=imagery_fetch,
        )


def test_property_roof_math_and_agent_enrichment_flow(tmp_path: Path) -> None:
    # 1. Verify exact cosine roof surface formula: 100 m^2 @ 45 deg ~= 141.42 m^2
    assert compute_true_roof_area_m2(100.0, 45.0) == pytest.approx(141.42, abs=0.02)
    assert compute_true_roof_area_m2(100.0, 0.0) == 100.0

    # Verify polygon area helper on a ~10m x 10m square in Berlin
    d_lat = 10.0 / 111_132.92
    d_lon = 10.0 / (111_412.84 * 0.6088)  # cos(52.5 deg)
    square = [
        [13.4, 52.5],
        [13.4 + d_lon, 52.5],
        [13.4 + d_lon, 52.5 + d_lat],
        [13.4, 52.5 + d_lat],
        [13.4, 52.5],
    ]
    assert polygon_area_m2(square) == pytest.approx(100.0, rel=0.03)

    # 2. Verify SessionAgent receives enriched property_metadata + stored satellite image on start_session
    seen_property_in_agent: list[PropertyMetadata | None] = []

    class InspectingAgent(RecordingAgent):
        async def start_session(self, audit: AuditDetail) -> AgentResult:
            seen_property_in_agent.append(audit.property_metadata)
            return await super().start_session(audit)

    settings = _build_settings(tmp_path, auto_enrich_property=True)
    app = create_app(
        settings=settings,
        agent=InspectingAgent(),
        property_service=StubPropertyIntelService(),
    )

    with TestClient(app) as client:
        # Standalone preview lookup before creating an installation
        preview = client.post(
            "/api/v1/property/lookup",
            json={"address": "Kastanienallee 42, 10435 Berlin", "roof_pitch_deg": 45.0},
        )
        assert preview.status_code == 200, preview.text
        preview_data = preview.json()
        assert preview_data["roof"]["true_roof_area_m2"] == pytest.approx(141.42, abs=0.02)
        assert preview_data["imagery"]["media_id"].startswith("med_")
        assert client.get(preview_data["imagery"]["image_url"]).status_code == 200

        # Creating an audit auto-enriches property metadata BEFORE SessionAgent.start_session runs
        created = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+4915188899900",
                "homeowner_name": "Fam. Fischer",
                "address": "Kastanienallee 42, 10435 Berlin",
            },
        )
        assert created.status_code == 201, created.text
        audit = created.json()
        audit_id = audit["audit_id"]

        assert len(seen_property_in_agent) == 1
        agent_prop = seen_property_in_agent[0]
        assert agent_prop is not None
        assert agent_prop.status == "ready"
        assert agent_prop.roof.flat_footprint_m2 == 100.0
        assert agent_prop.roof.roof_pitch_deg == 35.0
        assert agent_prop.roof.pitch_is_assumed is True
        assert agent_prop.imagery is not None and agent_prop.imagery.media_id is not None
        assert "true sloped roof area" in (agent_prop.agent_context_summary or "")

        # Satellite image is persisted in local object storage & attached to installation media list
        assert client.get(agent_prop.imagery.image_url).status_code == 200
        assert client.get(agent_prop.imagery.thumbnail_url).status_code == 200
        media_items = client.get(f"/api/v1/audits/{audit_id}/media").json()
        assert any(m["media_id"] == agent_prop.imagery.media_id for m in media_items)

        # Installer patches measured roof pitch (45 deg) -> true roof area & annual kWh recalculate
        patched = client.patch(
            f"/api/v1/audits/{audit_id}/property",
            json={"roof_pitch_deg": 45.0, "roof_shape": "gable"},
        )
        assert patched.status_code == 200, patched.text
        prop_after = patched.json()["property_metadata"]
        assert prop_after["roof"]["pitch_is_assumed"] is False
        assert prop_after["roof"]["roof_shape"] == "gable"
        assert prop_after["roof"]["true_roof_area_m2"] == pytest.approx(141.42, abs=0.02)
        assert prop_after["solar"]["estimated_annual_generation_kwh"] > 10_000

        # Explicit GET /property and POST /property/enrich endpoints work
        got_prop = client.get(f"/api/v1/audits/{audit_id}/property").json()
        assert got_prop["roof"]["true_roof_area_m2"] == pytest.approx(141.42, abs=0.02)

        refreshed = client.post(
            f"/api/v1/audits/{audit_id}/property/enrich",
            json={"roof_pitch_deg": 30.0},
        )
        assert refreshed.status_code == 200
        assert refreshed.json()["property_metadata"]["roof"]["true_roof_area_m2"] == pytest.approx(
            115.47, abs=0.05
        )

    # 3. Verify property metadata survives SQLite restart
    restarted = create_app(settings=settings, property_service=StubPropertyIntelService())
    with TestClient(restarted) as client2:
        persisted = client2.get(f"/api/v1/audits/{audit_id}/property").json()
        assert persisted["status"] == "ready"
        assert persisted["roof"]["roof_pitch_deg"] == 30.0
        assert persisted["imagery"]["media_id"].startswith("med_")


def test_schedule_call_decision_automatically_messages_homeowner(tmp_path: Path) -> None:
    settings = _build_settings(tmp_path)
    app = create_app(settings=settings, agent=RecordingAgent())

    with TestClient(app) as client:
        reg = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915177766655", "display_name": "Anna Weber"},
        ).json()
        audit = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+4915177766655",
                "homeowner_name": "Anna Weber",
                "address": "Torstraße 10, 10119 Berlin",
            },
        ).json()

        with client.websocket_connect(reg["ws_url"]) as ws_ho:
            assert ws_ho.receive_json()["type"] == "session.connected"

            res = client.post(
                f"/api/v1/audits/{audit['audit_id']}/decision",
                json={"by": "Davide", "choice": "call"},
            )
            assert res.status_code == 200, res.text
            decided = res.json()
            assert decided["status"] == "call"
            assert decided["decision"]["choice"] == "call"

            last_msg = decided["messages"][-1]
            assert last_msg["sender"]["role"] == "installer"
            assert last_msg["sender"]["name"] == "SiteCheck Engineer"
            assert "Anna Weber" in last_msg["text"]
            assert "tomorrow between 9:00 AM and 12:00 PM" in last_msg["text"]
            assert [qr["label"] for qr in last_msg["quick_replies"]] == [
                "Accept scheduled call",
                "Reject scheduled call",
            ]

            msg_evt = ws_ho.receive_json()
            assert msg_evt["type"] == "message.received"
            assert msg_evt["payload"]["message"]["message_id"] == last_msg["message_id"]
            assert len(msg_evt["payload"]["message"]["quick_replies"]) == 2

            thread_evt = ws_ho.receive_json()
            assert thread_evt["type"] == "thread.updated"
            assert thread_evt["payload"]["status"] == "completed"

            # Homeowner clicks "Accept scheduled call" -> status updates to call_confirmed
            ws_ho.send_json(
                {
                    "id": "evt_accept_call",
                    "type": "message.send",
                    "ts": "2026-11-29T01:30:00Z",
                    "payload": {
                        "client_msg_id": "cli_accept_1",
                        "thread_id": audit["thread_id"],
                        "text": "Accept scheduled call",
                        "attachments": [],
                    },
                }
            )
            assert ws_ho.receive_json()["type"] == "message.ack"
            assert ws_ho.receive_json()["type"] == "message.status"
            confirm_evt = ws_ho.receive_json()
            assert confirm_evt["type"] == "message.received"
            assert "confirming" in confirm_evt["payload"]["message"]["text"].lower()
            assert ws_ho.receive_json()["type"] == "thread.updated"

            after_accept = client.get(f"/api/v1/audits/{audit['audit_id']}").json()
            assert after_accept["status"] == "call_confirmed"

            # Homeowner clicks "Reject scheduled call" -> status updates to call_rejected
            ws_ho.send_json(
                {
                    "id": "evt_reject_call",
                    "type": "message.send",
                    "ts": "2026-11-29T01:31:00Z",
                    "payload": {
                        "client_msg_id": "cli_reject_1",
                        "thread_id": audit["thread_id"],
                        "text": "Reject scheduled call",
                        "attachments": [],
                    },
                }
            )
            assert ws_ho.receive_json()["type"] == "message.ack"
            assert ws_ho.receive_json()["type"] == "message.status"
            reject_evt = ws_ho.receive_json()
            assert reject_evt["type"] == "message.received"
            assert "does not work" in reject_evt["payload"]["message"]["text"].lower()
            reject_thread_evt = ws_ho.receive_json()
            assert reject_thread_evt["type"] == "thread.updated"
            assert reject_thread_evt["payload"]["status"] == "more_requested"

            after_reject = client.get(f"/api/v1/audits/{audit['audit_id']}").json()
            assert after_reject["status"] == "call_rejected"


def test_bulk_after_visit_upload_processes_audio_and_photos(tmp_path: Path) -> None:
    settings = _build_settings(tmp_path)
    app = create_app(settings=settings, agent=RecordingAgent())

    with TestClient(app) as client:
        # Upload a bulk visit audio file and two visit photos
        audio_res = client.post(
            "/api/v1/media/upload",
            files={"file": ("site_visit_conversation.wav", b"RIFF0000WAVEfmt ", "audio/wav")},
            data={"role": "homeowner_voice", "uploaded_by": "installer"},
        )
        assert audio_res.status_code == 200, audio_res.text
        audio_media_id = audio_res.json()["media_id"]

        img_bytes = _make_png_bytes()
        photo1_res = client.post(
            "/api/v1/media/upload",
            files={"file": ("meter_cabinet_open.png", img_bytes, "image/png")},
            data={"role": "homeowner_photo", "uploaded_by": "homeowner"},
        )
        assert photo1_res.status_code == 200, photo1_res.text
        photo2_res = client.post(
            "/api/v1/media/upload",
            files={"file": ("roof_tiles_south.png", img_bytes, "image/png")},
            data={"role": "homeowner_photo", "uploaded_by": "homeowner"},
        )
        assert photo2_res.status_code == 200, photo2_res.text

        created = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+4915112340000",
                "homeowner_name": "Fam. Weber",
                "address": "Schönhauser Allee 55, 10437 Berlin",
                "mode": "bulk_upload",
                "enrich_property": False,
                "bulk_audio_media_id": audio_media_id,
                "bulk_photo_media_ids": [
                    photo1_res.json()["media_id"],
                    photo2_res.json()["media_id"],
                ],
            },
        )
        assert created.status_code == 201, created.text
        audit = created.json()
        assert audit["mode"] == "bulk_upload"
        assert audit["status"] == "submitted"
        assert audit["session"]["agent"]["state"] == "ready_for_review"
        assert audit["checklist"]["total_points"] >= 9
        # Audio message + uploaded site photo batch message + summary message
        assert len(audit["messages"]) == 3
        assert any(
            att["media_id"] == audio_media_id
            for msg in audit["messages"]
            for att in msg["attachments"]
        )
        photo_msg = next(
            msg
            for msg in audit["messages"]
            if any(att["kind"] == "image" for att in msg["attachments"])
        )
        assert len(photo_msg["attachments"]) == 2
        # Attached media records are linked to this audit
        media_list = client.get(f"/api/v1/audits/{audit['audit_id']}/media").json()
        assert len(media_list) == 3

        # Every checklist point must have self-assessment-style item slots populated (never empty `{}`)
        points = audit["checklist"]["points"]
        assert len(points) >= 9
        for pid, pt in points.items():
            assert len(pt["items"]) > 0, f"Point {pid} had empty items after bulk upload"
            for iid, it in pt["items"].items():
                if it["status"] == "needs_more":
                    assert it["note"], f"Missing item {iid} should include an on-site action note"

        # Upload a sharp correction photo for a missing image item (grid_connection_box_photo)
        from io import BytesIO
        from PIL import Image, ImageDraw

        sharp_img = Image.new("RGB", (640, 480), color=(180, 185, 190))
        draw = ImageDraw.Draw(sharp_img)
        for x in range(20, 620, 40):
            draw.rectangle([x, 40, x + 20, 440], fill=(30, 35, 45))
        sharp_buf = BytesIO()
        sharp_img.save(sharp_buf, format="PNG")
        sharp_bytes = sharp_buf.getvalue()

        fix_media = client.post(
            "/api/v1/media/upload",
            files={"file": ("hak_box_closed.png", sharp_bytes, "image/png")},
            data={"role": "homeowner_photo", "uploaded_by": "installer"},
        )
        assert fix_media.status_code == 200, fix_media.text
        fix_media_id = fix_media.json()["media_id"]

        corr_res = client.post(
            f"/api/v1/audits/{audit['audit_id']}/items/grid_connection_box_photo/photo",
            json={"media_id": fix_media_id},
        )
        assert corr_res.status_code == 200, corr_res.text
        updated = corr_res.json()
        grid_pt = updated["checklist"]["points"]["grid_connection_box"]
        hak_item = grid_pt["items"]["grid_connection_box_photo"]
        assert hak_item["status"] == "complete"
        assert "hak_box_closed.png" in hak_item["value"]
        assert any(
            att["media_id"] == fix_media_id
            for msg in updated["messages"]
            for att in msg["attachments"]
        )

        # Uploading a pitch-black unreadable photo keeps the item flagged for retake with a clear reason
        dark_img = Image.new("RGB", (640, 480), color=(2, 2, 2))
        dark_buf = BytesIO()
        dark_img.save(dark_buf, format="PNG")
        dark_media = client.post(
            "/api/v1/media/upload",
            files={"file": ("too_dark_meter.png", dark_buf.getvalue(), "image/png")},
            data={"role": "homeowner_photo", "uploaded_by": "installer"},
        )
        assert dark_media.status_code == 200, dark_media.text

        dark_res = client.post(
            f"/api/v1/audits/{audit['audit_id']}/items/grid_pv_meter_180_photo/photo",
            json={"media_id": dark_media.json()["media_id"]},
        )
        assert dark_res.status_code == 200, dark_res.text
        after_dark = dark_res.json()
        meter_180_item = after_dark["checklist"]["points"]["grid_connection_box"]["items"][
            "grid_pv_meter_180_photo"
        ]
        assert meter_180_item["status"] == "needs_more"
        assert meter_180_item["note"]

        # Self-assessment (homeowner mode) audits must reject direct back-office photo uploads
        self_audit = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+4915112349999",
                "homeowner_name": "Fam. Self",
                "address": "Birkenweg 14, 14195 Berlin",
                "mode": "homeowner",
                "enrich_property": False,
            },
        )
        assert self_audit.status_code == 201, self_audit.text
        rejected_self = client.post(
            f"/api/v1/audits/{self_audit.json()['audit_id']}/items/pv_meter_cabinet_photo/photo",
            json={"media_id": fix_media_id},
        )
        assert rejected_self.status_code == 400


def test_sqlite_migrations_are_versioned_and_non_destructive(tmp_path: Path) -> None:
    """Opening a legacy DB runs versioned additive migrations without dropping legacy columns."""
    import sqlite3

    from app.store.database import SCHEMA_VERSION, SQLiteStore

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE installations (
            id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL UNIQUE,
            homeowner_id TEXT,
            homeowner_phone TEXT NOT NULL,
            homeowner_name TEXT,
            address TEXT NOT NULL,
            installer_name TEXT,
            status TEXT NOT NULL DEFAULT 'pending_contact',
            deadline_at TEXT NOT NULL,
            installer_note TEXT,
            requested_point_ids_json TEXT NOT NULL DEFAULT '[]',
            checklist_json TEXT NOT NULL,
            agent_state_json TEXT NOT NULL,
            flags_json TEXT NOT NULL DEFAULT '[]',
            mismatch_json TEXT NOT NULL,
            decision_json TEXT,
            session_version INTEGER NOT NULL DEFAULT 1,
            unread_by_homeowner_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX idx_installations_deadline ON installations(deadline_at);
        CREATE TABLE media_objects (
            media_id TEXT PRIMARY KEY,
            installation_id TEXT,
            thread_id TEXT,
            uploaded_by TEXT NOT NULL DEFAULT 'homeowner',
            kind TEXT NOT NULL DEFAULT 'image',
            role TEXT,
            original_filename TEXT,
            mime_type TEXT NOT NULL,
            storage_key TEXT NOT NULL,
            thumbnail_key TEXT,
            size_bytes INTEGER NOT NULL,
            width INTEGER,
            height INTEGER,
            sha256 TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        INSERT INTO installations (
            id, thread_id, homeowner_phone, address, status,
            deadline_at, checklist_json, agent_state_json, mismatch_json,
            created_at, updated_at
        ) VALUES (
            'aud_legacy_1', 'thr_legacy_1', '+4915111111111', 'Alte Str. 1, Berlin', 'in_progress',
            '2026-12-01T12:00:00Z', '{}', '{}', '{"score": 0.42}',
            '2026-11-01T10:00:00Z', '2026-11-01T10:00:00Z'
        );
        """
    )
    conn.commit()
    conn.close()

    store = SQLiteStore(db_path)
    try:
        assert store.schema_version == SCHEMA_VERSION

        # Verify additive columns were added and deprecated columns + their data were preserved
        verify_conn = sqlite3.connect(str(db_path))
        try:
            inst_cols = {
                row[1] for row in verify_conn.execute("PRAGMA table_info(installations)").fetchall()
            }
            media_cols = {
                row[1] for row in verify_conn.execute("PRAGMA table_info(media_objects)").fetchall()
            }
            assert "property_metadata_json" in inst_cols
            assert "mode" in inst_cols
            assert "duration_seconds" in media_cols
            # Legacy columns must NOT have been silently dropped
            assert "deadline_at" in inst_cols
            assert "mismatch_json" in inst_cols

            legacy_row = verify_conn.execute(
                "SELECT deadline_at, mismatch_json, mode FROM installations WHERE id = 'aud_legacy_1'"
            ).fetchone()
            assert legacy_row == ("2026-12-01T12:00:00Z", '{"score": 0.42}', "homeowner")
        finally:
            verify_conn.close()

        # Creating a brand-new installation on the legacy DB still succeeds without NOT NULL errors
        created = store.create_installation(
            homeowner_phone="+4915122222222",
            address="Neue Str. 2, Berlin",
            homeowner_name="Fam. Neu",
        )
        assert created.audit_id.startswith("aud_")
        assert created.mode == "homeowner"
    finally:
        store.close()


def test_list_installations_honors_sort_pagination_and_avoids_n_plus_one(tmp_path: Path) -> None:
    """list_installations filters/sorts/paginates in SQL with a constant number of queries."""
    from app.store.database import SQLiteStore

    store = SQLiteStore(tmp_path / "list_test.db")
    try:
        a1 = store.create_installation(
            homeowner_phone="+4915100000001",
            address="Zedernweg 9, Berlin",
            homeowner_name="Fam. Z",
        )
        a2 = store.create_installation(
            homeowner_phone="+4915100000002",
            address="Ahornstr. 1, Berlin",
            homeowner_name="Fam. A",
        )
        a3 = store.create_installation(
            homeowner_phone="+4915100000003",
            address="Birkenweg 5, Berlin",
            homeowner_name="Fam. B",
        )
        # Set deterministic timestamps & one closed status
        store._conn.execute(
            "UPDATE installations SET created_at = ?, updated_at = ? WHERE id = ?",
            ("2026-11-01T10:00:00Z", "2026-11-03T10:00:00Z", a1.audit_id),
        )
        store._conn.execute(
            "UPDATE installations SET created_at = ?, updated_at = ? WHERE id = ?",
            ("2026-11-02T10:00:00Z", "2026-11-01T10:00:00Z", a2.audit_id),
        )
        store._conn.execute(
            "UPDATE installations SET created_at = ?, updated_at = ?, status = 'approved' WHERE id = ?",
            ("2026-11-03T10:00:00Z", "2026-11-02T10:00:00Z", a3.audit_id),
        )

        # Trace SQL queries executed during list_installations to assert zero N+1 queries
        executed_sql: list[str] = []
        store._conn.set_trace_callback(executed_sql.append)
        try:
            all_updated_desc = store.list_installations(status="all", sort="updated_desc")
        finally:
            store._conn.set_trace_callback(None)

        # Exactly 2 queries: 1 status-counts aggregate + 1 LEFT JOIN installations/homeowners
        assert len(executed_sql) == 2
        assert [i.audit_id for i in all_updated_desc.items] == [a1.audit_id, a3.audit_id, a2.audit_id]
        assert all_updated_desc.counts_by_status == {"pending_contact": 2, "approved": 1}

        # Sort orders are honored explicitly
        updated_asc = store.list_installations(status="all", sort="updated_asc")
        assert [i.audit_id for i in updated_asc.items] == [a2.audit_id, a3.audit_id, a1.audit_id]

        addr_asc = store.list_installations(status="all", sort="address_asc")
        assert [i.audit_id for i in addr_asc.items] == [a2.audit_id, a3.audit_id, a1.audit_id]

        created_desc = store.list_installations(status="all", sort="created_desc")
        assert [i.audit_id for i in created_desc.items] == [a3.audit_id, a2.audit_id, a1.audit_id]

        # Pagination returns total matching count while slicing items
        page = store.list_installations(status="all", sort="address_asc", limit=1, offset=1)
        assert page.total == 3
        assert len(page.items) == 1
        assert page.items[0].audit_id == a3.audit_id

        # Search escapes SQL LIKE wildcards cleanly and matches case-insensitively
        found = store.list_installations(status="open", search="ahorn")
        assert [i.audit_id for i in found.items] == [a2.audit_id]
        assert store.list_installations(status="all", search="%").total == 0
    finally:
        store.close()


def test_patch_item_updates_verdict_mirrors_and_recomputes_flags(tmp_path: Path) -> None:
    """PATCH /items recomputes installer_todo verdicts, mirrors fields, and refreshes flags."""
    from app.config import Settings
    from app.models import FilledItem, Observation, PhotoCheck, PhotoQuality, PointCheck

    app = create_app(
        settings=Settings(
            data_dir=tmp_path,
            db_path=tmp_path / "app.db",
            media_dir=tmp_path / "media",
            auto_enrich_property=False,
            auth_required=False,
        ),
        property_service=None,
    )
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+4915199988776",
                "homeowner_name": "Fam. Patch",
                "address": "Lindenallee 10, Berlin",
                "enrich_property": False,
            },
        )
        assert created.status_code == 201, created.text
        audit_id = created.json()["audit_id"]

        # Seed a completed point (with half-timbered photo) + mirror source without target yet
        store = app.state.container.store
        detail = store.get_installation(audit_id)
        assert detail is not None
        checklist = detail.checklist.model_copy(deep=True)
        checklist.points["pv_building_scaffolding"] = PointCheck(
            point_id="pv_building_scaffolding",
            title="Building & Scaffolding",
            verdict="complete",
            photo_checks=[
                PhotoCheck(
                    file="facade.jpg",
                    sha="a" * 64,
                    on_target=True,
                    clear=True,
                    quality=PhotoQuality(blur=120.0, brightness=130.0, width=800, height=600),
                    observations=[Observation(key="half_timbered", value=True, confidence=0.95)],
                )
            ],
            items={
                "pv_building_listed": FilledItem(
                    item_id="pv_building_listed",
                    value="no",
                    display_value="No",
                    status="complete",
                    source="ai",
                ),
            },
        )
        checklist.points["grid_connection_box"] = PointCheck(
            point_id="grid_connection_box",
            title="Grid Connection Box",
            verdict="complete",
            items={
                "grid_pv_meter_number": FilledItem(
                    item_id="grid_pv_meter_number",
                    value="1ESY123456",
                    display_value="1ESY123456",
                    status="complete",
                    source="ai",
                ),
            },
        )
        store.save_installation_state(audit_id=audit_id, checklist=checklist)

        # 1. Patching an item on a complete point to `installer_todo` must downgrade point.verdict
        #    AND trigger flag_possibly_listed_building
        r1 = client.patch(
            f"/api/v1/audits/{audit_id}/items/pv_building_listed",
            json={"value": "not_sure", "display_value": "Not sure", "status": "installer_todo"},
        )
        assert r1.status_code == 200, r1.text
        body1 = r1.json()
        assert body1["checklist"]["points"]["pv_building_scaffolding"]["verdict"] == "needs_more"
        assert any(f["flag_id"] == "flag_possibly_listed_building" for f in body1["flags"])

        # 2. Resolving pv_building_listed back to "no" + complete must clear flag & restore verdict
        r2 = client.patch(
            f"/api/v1/audits/{audit_id}/items/pv_building_listed",
            json={"value": "no", "display_value": "No", "status": "complete"},
        )
        assert r2.status_code == 200, r2.text
        body2 = r2.json()
        assert body2["checklist"]["points"]["pv_building_scaffolding"]["verdict"] == "complete"
        assert not any(f["flag_id"] == "flag_possibly_listed_building" for f in body2["flags"])

        # 3. Updating a mirrored item populates the mirror target even when target was absent
        r3 = client.patch(
            f"/api/v1/audits/{audit_id}/items/grid_pv_meter_number",
            json={"value": "1EMH998877", "display_value": "1EMH998877", "status": "complete"},
        )
        assert r3.status_code == 200, r3.text
        grid_items = r3.json()["checklist"]["points"]["grid_connection_box"]["items"]
        assert "grid_hp_meter_number" in grid_items
        assert grid_items["grid_hp_meter_number"]["value"] == "1EMH998877"


def test_optimistic_version_check_and_agent_merge_preserve_installer_edits(tmp_path: Path) -> None:
    """save_installation_state enforces expected_version and _apply_agent_result preserves installer locks."""
    from app.agent.interface import AgentResult
    from app.models import FilledItem, PointCheck
    from app.services.orchestrator import AgentOrchestrator
    from app.store import LocalObjectStore, SQLiteStore
    from app.store.database import ConcurrencyConflictError
    from app.ws import WsHub

    store = SQLiteStore(tmp_path / "conc.db")
    obj_store = LocalObjectStore(tmp_path / "media")
    try:
        created = store.create_installation(
            homeowner_phone="+4915133334444",
            address="Eichenweg 3, Berlin",
            homeowner_name="Fam. Lock",
        )
        v1 = created.session.version

        # Matching expected_version succeeds and increments version
        updated = store.save_installation_state(
            audit_id=created.audit_id,
            installer_note="First edit",
            expected_version=v1,
        )
        assert updated.session.version == v1 + 1

        # Stale expected_version fails with ConcurrencyConflictError
        with pytest.raises(ConcurrencyConflictError):
            store.save_installation_state(
                audit_id=created.audit_id,
                installer_note="Stale overwrite",
                expected_version=v1,
            )

        # _apply_agent_result merges against latest DB state, preserving installer-locked items & pause state
        stale_snapshot = updated.model_copy(deep=True)
        checklist_locked = updated.checklist.model_copy(deep=True)
        checklist_locked.points["pv_building_scaffolding"] = PointCheck(
            point_id="pv_building_scaffolding",
            title="Building & Scaffolding",
            verdict="complete",
            items={
                "pv_building_listed": FilledItem(
                    item_id="pv_building_listed",
                    value="yes",
                    display_value="Yes (verified by installer)",
                    status="complete",
                    source="installer",
                )
            },
        )
        paused_agent = updated.session.agent.model_copy(update={"state": "paused"})
        store.save_installation_state(
            audit_id=created.audit_id,
            checklist=checklist_locked,
            agent_state=paused_agent,
        )

        orch = AgentOrchestrator(
            store=store,
            object_store=obj_store,
            hub=WsHub(),
            agent=None,  # type: ignore[arg-type]
        )
        agent_res = AgentResult(
            outbound_messages=[],
            updated_points={
                "pv_building_scaffolding": PointCheck(
                    point_id="pv_building_scaffolding",
                    title="Building & Scaffolding",
                    verdict="complete",
                    items={
                        "pv_building_listed": FilledItem(
                            item_id="pv_building_listed",
                            value="no",
                            display_value="No (stale AI)",
                            status="complete",
                            source="ai",
                        )
                    },
                )
            },
            agent_state="awaiting_homeowner",
            status_detail="AI turn done",
        )
        merged, _ = orch._apply_agent_result(stale_snapshot, agent_res)
        # Installer-locked item and paused state must survive
        assert merged.checklist.points["pv_building_scaffolding"].items["pv_building_listed"].value == "yes"
        assert merged.checklist.points["pv_building_scaffolding"].items["pv_building_listed"].source == "installer"
        assert merged.session.agent.state == "paused"
    finally:
        store.close()


def test_messaging_ownership_and_cross_audit_media_isolation(tmp_path: Path) -> None:
    """WS message.read enforces thread ownership and media cannot be attached cross-audit."""
    settings = _build_settings(tmp_path)
    app = create_app(settings=settings, agent=RecordingAgent())

    with TestClient(app) as client:
        reg_a = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100001111", "display_name": "Homeowner A"},
        ).json()
        reg_b = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100002222", "display_name": "Homeowner B"},
        ).json()
        audit_a = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+4915100001111",
                "homeowner_name": "Homeowner A",
                "address": "Allee 1, Berlin",
            },
        ).json()
        audit_b = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+4915100002222",
                "homeowner_name": "Homeowner B",
                "address": "Allee 2, Berlin",
            },
        ).json()

        # Upload a photo scoped to audit A
        up_a = client.post(
            "/api/v1/media/upload",
            data={"audit_id": audit_a["audit_id"], "thread_id": audit_a["thread_id"]},
            files={"file": ("meter.png", _make_png_bytes(), "image/png")},
        )
        assert up_a.status_code == 200, up_a.text
        media_a_id = up_a.json()["media_id"]

        # Homeowner B tries to mark A's thread read & attach A's media via WS
        with client.websocket_connect(reg_b["ws_url"]) as ws_b:
            assert ws_b.receive_json()["type"] == "session.connected"

            ws_b.send_json(
                {
                    "id": "evt_idor_read",
                    "type": "message.read",
                    "ts": "2026-11-29T09:00:00Z",
                    "payload": {
                        "thread_id": audit_a["thread_id"],
                        "last_read_message_id": audit_a["messages"][-1]["message_id"],
                    },
                }
            )
            err_read = ws_b.receive_json()
            assert err_read["type"] == "error"
            assert err_read["payload"]["code"] == "FORBIDDEN"

            ws_b.send_json(
                {
                    "id": "evt_idor_media",
                    "type": "message.send",
                    "ts": "2026-11-29T09:00:01Z",
                    "payload": {
                        "client_msg_id": "cli_idor_1",
                        "thread_id": audit_b["thread_id"],
                        "text": "Stealing A's photo",
                        "attachments": [{"media_id": media_a_id}],
                    },
                }
            )
            err_media = ws_b.receive_json()
            assert err_media["type"] == "error"
            assert err_media["payload"]["code"] == "FORBIDDEN"

        # Installer message on audit B cannot attach audit A's media
        inst_res = client.post(
            f"/api/v1/audits/{audit_b['audit_id']}/messages",
            json={
                "by": "Installer",
                "text": "Cross-audit attach",
                "attachments": [{"media_id": media_a_id}],
            },
        )
        assert inst_res.status_code == 403

        # Bulk upload audit cannot steal audit A's already-attached media
        bulk_res = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+4915100003333",
                "address": "Allee 3, Berlin",
                "mode": "bulk_upload",
                "bulk_photo_media_ids": [media_a_id],
            },
        )
        assert bulk_res.status_code == 403


def test_media_upload_blocks_xss_and_serves_safe_headers(tmp_path: Path) -> None:
    """F-01: Reject HTML/SVG/JS & spoofed markup uploads; serve strict CSP/nosniff/attachment headers."""
    settings = _build_settings(tmp_path)
    app = create_app(settings=settings, agent=RecordingAgent())

    with TestClient(app) as client:
        # 1. Active web content uploads are rejected with 415
        for fname, payload, ctype in [
            ("poc.html", b"<html><script>alert(1)</script></html>", "text/html"),
            ("icon.svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>", "image/svg+xml"),
            ("evil.js", b"alert(document.cookie)", "application/javascript"),
            ("spoof.png", b"<!doctype html><script>alert(1)</script>", "image/png"),
            ("spoof_svg.jpg", b"<svg onload=alert(1)>", "image/jpeg"),
            ("evil.html", _make_png_bytes(), "image/png"),
        ]:
            res = client.post(
                "/api/v1/media/upload",
                files={"file": (fname, payload, ctype)},
            )
            assert res.status_code == 415, f"Expected 415 for {fname} ({ctype}), got {res.status_code}"

        # 2. Safe raster image serves inline with nosniff + sandbox CSP + private cache
        up_img = client.post(
            "/api/v1/media/upload",
            files={"file": ("roof.png", _make_png_bytes(64, 64), "image/png")},
        )
        assert up_img.status_code == 200, up_img.text
        img_id = up_img.json()["media_id"]
        raw_img = client.get(f"/api/v1/media/{img_id}")
        assert raw_img.status_code == 200
        assert raw_img.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in raw_img.headers["content-security-policy"]
        assert "private" in raw_img.headers["cache-control"]
        assert "content-disposition" not in raw_img.headers

        thumb_img = client.get(f"/api/v1/media/{img_id}/thumbnail")
        assert thumb_img.status_code == 200
        assert thumb_img.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in thumb_img.headers["content-security-policy"]

        # 3. PDF document serves as attachment with nosniff + sandbox CSP
        up_pdf = client.post(
            "/api/v1/media/upload",
            files={"file": ("plan.pdf", b"%PDF-1.4\n%safe\n", "application/pdf")},
        )
        assert up_pdf.status_code == 200, up_pdf.text
        pdf_res = client.get(f"/api/v1/media/{up_pdf.json()['media_id']}")
        assert pdf_res.status_code == 200
        assert pdf_res.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in pdf_res.headers["content-security-policy"]
        assert pdf_res.headers.get("content-disposition", "").startswith("attachment;")

        # 4. Legacy pre-existing HTML record in SQLite is downgraded to octet-stream + attachment
        legacy_obj = app.state.container.object_store.put_bytes(
            b"<html><script>alert(1)</script></html>",
            mime_type="text/html",
            original_filename="legacy.html",
        )
        app.state.container.store.save_media_record(
            media_id=legacy_obj.media_id,
            installation_id=None,
            thread_id=None,
            uploaded_by="homeowner",
            kind="document",
            role=None,
            original_filename=legacy_obj.original_filename,
            mime_type="text/html",
            storage_key=legacy_obj.storage_key,
            thumbnail_key=None,
            size_bytes=legacy_obj.size_bytes,
            width=None,
            height=None,
            duration_seconds=None,
            sha256=legacy_obj.sha256,
        )
        legacy_res = client.get(f"/api/v1/media/{legacy_obj.media_id}")
        assert legacy_res.status_code == 200
        assert legacy_res.headers["content-type"].startswith("application/octet-stream")
        assert legacy_res.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in legacy_res.headers["content-security-policy"]
        assert legacy_res.headers.get("content-disposition", "").startswith("attachment;")







