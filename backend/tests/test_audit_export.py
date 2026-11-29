"""Tests for complete audit JSON export (self-guided & bulk upload modes)."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any
from uuid import uuid4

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
    MessageSender,
    PointCheck,
    utc_now,
)
from app.services.vonage_verify import VerifyExpiredError, VerifyInvalidCodeError


def _make_png_bytes(width: int = 320, height: int = 240) -> bytes:
    img = Image.new("RGB", (width, height), color=(32, 140, 96))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _StubVerify:
    def __init__(self) -> None:
        self._active: dict[str, str] = {}

    async def start_verification(self, phone_e164: str) -> str:
        req_id = f"req_{uuid4().hex[:8]}"
        self._active[req_id] = phone_e164
        return req_id

    async def check_verification(self, request_id: str, code: str) -> bool:
        if request_id not in self._active:
            raise VerifyExpiredError("expired")
        if code != "123456":
            raise VerifyInvalidCodeError("invalid")
        del self._active[request_id]
        return True

    async def cancel_verification(self, request_id: str) -> None:
        self._active.pop(request_id, None)


class _StubAgent:
    use_llm = False
    allow_live_tavily = False

    def __init__(self) -> None:
        self._sender = MessageSender(role="agent", name="Reonic Site Assistant")

    def _msg(self, audit: AuditDetail, text: str, point_id: str | None = None) -> ChatMessage:
        return ChatMessage(
            message_id=f"msg_{uuid4().hex[:10]}",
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
            outbound_messages=[self._msg(audit, "Please photograph your meter cabinet.", "pv_meter_cabinet")],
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
            total_steps=1,
            attempts_on_current_point=0,
        )

    async def handle_homeowner_message(
        self, audit: AuditDetail, message: ChatMessage, media_paths: list[Path]
    ) -> AgentResult:
        return AgentResult(
            outbound_messages=[self._msg(audit, "All done! Submitted for review.", "pv_meter_cabinet")],
            updated_points={
                "pv_meter_cabinet": PointCheck(
                    point_id="pv_meter_cabinet",
                    title="Meter cabinet",
                    verdict="complete",
                    attempts=1,
                    items={
                        "pv_meter_cabinet_photo": FilledItem(
                            item_id="pv_meter_cabinet_photo",
                            title="Meter cabinet photo",
                            value=[p.name for p in media_paths] or ["meter.png"],
                            display_value="Meter cabinet verified",
                            confidence=0.95,
                            status="complete",
                            source="ai",
                        )
                    },
                )
            },
            agent_state="ready_for_review",
            status_detail="Checklist complete.",
            audit_status="submitted",
            step_index=1,
            total_steps=1,
            attempts_on_current_point=1,
        )

    async def handle_request_more(
        self, audit: AuditDetail, point_ids: list[str], note: str | None = None
    ) -> AgentResult:
        return AgentResult(
            outbound_messages=[self._msg(audit, f"Please resend {point_ids[0]}", point_ids[0])],
            agent_state="awaiting_followup",
            status_detail="Waiting follow-up",
            audit_status="more_requested",
            current_point_id=point_ids[0],
        )

    async def finalize(self, audit: AuditDetail) -> FinalizeResult:
        return FinalizeResult(
            flags=[
                Flag(
                    flag_id="flag_test_high",
                    level="high",
                    text="Main breaker panel requires review.",
                    item_ids=["pv_meter_cabinet_photo"],
                    needs_site_visit=True,
                )
            ]
        )


def _build_app(tmp_path: Path, *, auth_required: bool = True):
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=auth_required,
        auth_otp_cooldown_seconds=0,
    )
    return create_app(
        settings=settings,
        agent=_StubAgent(),
        verify_service=_StubVerify(),
    )


def _login_headers(client: TestClient) -> dict[str, str]:
    start = client.post("/api/v1/auth/otp/start", json={"phone_number": "+4915123456789"}).json()
    verify = client.post(
        "/api/v1/auth/otp/verify",
        json={
            "challenge_id": start["challenge_id"],
            "phone_number": "+4915123456789",
            "code": "123456",
        },
    ).json()
    return {"Authorization": f"Bearer {verify['access_token']}"}


def test_export_audit_self_guided_lifecycle_and_download(tmp_path: Path) -> None:
    app = _build_app(tmp_path, auth_required=True)
    with TestClient(app) as client:
        # Unauthenticated request is rejected
        assert client.get("/api/v1/audits/aud_missing/export").status_code == 401

        headers = _login_headers(client)

        # Missing audit returns 404
        assert client.get("/api/v1/audits/aud_missing/export", headers=headers).status_code == 404

        # Register homeowner and create self-guided audit
        reg = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+491701234567", "display_name": "Fam. Weber"},
        ).json()

        created = client.post(
            "/api/v1/audits",
            headers=headers,
            json={
                "homeowner_phone": reg["phone_number"],
                "homeowner_name": "Fam. Weber",
                "address": "Kastanienallee 14, 10435 Berlin",
                "mode": "homeowner",
                "enrich_property": False,
            },
        )
        assert created.status_code == 201, created.text
        audit = created.json()
        audit_id = audit["audit_id"]
        thread_id = audit["thread_id"]

        # While in_progress, export reports all_steps_complete=False
        in_prog_export = client.get(f"/api/v1/audits/{audit_id}/export", headers=headers)
        assert in_prog_export.status_code == 200
        body: dict[str, Any] = in_prog_export.json()
        assert body["export_version"] == "1.0"
        assert body["audit_id"] == audit_id
        assert body["mode"] == "homeowner"
        assert body["all_steps_complete"] is False
        assert body["audit"]["audit_id"] == audit_id

        # Upload a photo and complete the self-guided step via homeowner WS
        up = client.post(
            "/api/v1/media/upload",
            data={"thread_id": thread_id},
            files={"file": ("meter_open.png", _make_png_bytes(), "image/png")},
        )
        assert up.status_code == 200
        media_id = up.json()["media_id"]

        with client.websocket_connect(reg["ws_url"]) as ws:
            assert ws.receive_json()["type"] == "session.connected"
            ws.send_json(
                {
                    "id": "evt_1",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "c_1",
                        "thread_id": thread_id,
                        "text": "Here is the open meter cabinet",
                        "attachments": [{"media_id": media_id, "caption": "Meter"}],
                    },
                }
            )
            for _ in range(8):
                frame = ws.receive_json()
                if frame["type"] == "thread.updated":
                    break

        # Now all self-guided steps are complete -> all_steps_complete=True
        done_export = client.get(f"/api/v1/audits/{audit_id}/export", headers=headers)
        assert done_export.status_code == 200
        done_body = done_export.json()
        assert done_body["all_steps_complete"] is True
        assert done_body["status"] == "submitted"
        assert done_body["summary"]["address"] == "Kastanienallee 14, 10435 Berlin"
        assert done_body["summary"]["flags_count"] == 1
        assert done_body["summary"]["high_flags_count"] == 1
        assert done_body["summary"]["media_count"] >= 1
        assert "pv_meter_cabinet_photo" in done_body["checklist_output"]["items"]
        assert done_body["checklist_output"]["items"]["pv_meter_cabinet_photo"]["status"] == "filled"
        assert len(done_body["checklist_output"]["flags"]) == 1
        assert any(m["media_id"] == media_id for m in done_body["media"])
        assert isinstance(done_body["voice_transcriptions"], list)
        assert isinstance(done_body["scenes3d"], list)

        # Download query parameter sets Content-Disposition attachment header
        dl = client.get(
            f"/api/v1/audits/{audit_id}/export",
            params={"download": "true"},
            headers=headers,
        )
        assert dl.status_code == 200
        disp = dl.headers.get("content-disposition", "")
        assert disp.startswith("attachment;")
        assert ".json" in disp
        assert dl.json()["audit_id"] == audit_id

        # Requesting more info resets all_steps_complete back to False
        rm = client.post(
            f"/api/v1/audits/{audit_id}/request-more",
            headers=headers,
            json={"by": "Reonic Engineer", "point_ids": ["pv_meter_cabinet"], "note": "Need closer angle"},
        )
        assert rm.status_code == 200
        reopened_export = client.get(f"/api/v1/audits/{audit_id}/export", headers=headers).json()
        assert reopened_export["all_steps_complete"] is False


def test_export_audit_bulk_upload_tracks_remaining_items(tmp_path: Path) -> None:
    app = _build_app(tmp_path, auth_required=False)
    with TestClient(app) as client:
        # Upload one photo for a bulk upload audit (leaves remaining points missing)
        up = client.post(
            "/api/v1/media/upload",
            data={"role": "homeowner_photo", "uploaded_by": "installer"},
            files={"file": ("meter_cabinet.png", _make_png_bytes(), "image/png")},
        )
        assert up.status_code == 200
        photo_media_id = up.json()["media_id"]

        created = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+491709998877",
                "homeowner_name": "Fam. Lindner",
                "address": "Birkenweg 7, 14195 Berlin",
                "mode": "bulk_upload",
                "enrich_property": False,
                "bulk_photo_media_ids": [photo_media_id],
            },
        )
        assert created.status_code == 201, created.text
        audit = created.json()
        audit_id = audit["audit_id"]
        assert audit["mode"] == "bulk_upload"
        assert audit["status"] == "submitted"

        # With unresolved missing items, bulk_upload all_steps_complete must be False
        partial = client.get(f"/api/v1/audits/{audit_id}/export").json()
        assert partial["mode"] == "bulk_upload"
        assert partial["all_steps_complete"] is False
        assert partial["summary"]["media_count"] >= 1

        # Resolve every remaining missing/flagged item across all checklist points
        for point in audit["checklist"]["points"].values():
            for item_id, item in point["items"].items():
                if item["status"] in ("needs_more", "conflict", "installer_todo"):
                    patch_res = client.patch(
                        f"/api/v1/audits/{audit_id}/items/{item_id}",
                        json={
                            "value": "verified",
                            "display_value": "Verified on site",
                            "status": "complete",
                        },
                    )
                    assert patch_res.status_code == 200, patch_res.text

        # Once all missing items are resolved, all_steps_complete becomes True
        complete = client.get(f"/api/v1/audits/{audit_id}/export").json()
        assert complete["all_steps_complete"] is True
        assert complete["summary"]["needs_more_points"] == 0
        assert complete["summary"]["conflict_points"] == 0
        assert complete["audit"]["audit_id"] == audit_id
        assert len(complete["checklist_output"]["items"]) > 0
