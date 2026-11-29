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
        self._sender = MessageSender(role="agent", name="SiteCheck Assistant")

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
                ),
                "hp_wall_penetrations_installer": PointCheck(
                    point_id="hp_wall_penetrations_installer",
                    title="Wall penetrations (installer)",
                    verdict="skipped",
                    missing=["Installer technical verification needed"],
                    items={
                        "hp_wall_penetration_inside": FilledItem(
                            item_id="hp_wall_penetration_inside",
                            title="Inside wall penetration photo",
                            value=[],
                            status="installer_todo",
                            note="Installer-only field — never asked of homeowner for safety.",
                        ),
                        "hp_wall_penetration_outside": FilledItem(
                            item_id="hp_wall_penetration_outside",
                            title="Outside wall penetration photo",
                            value=[],
                            status="installer_todo",
                            note="Installer-only field — never asked of homeowner for safety.",
                        ),
                    },
                ),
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
        pid = point_ids[0]
        existing = audit.checklist.points.get(pid)
        reopened = existing.model_copy(deep=True) if existing else PointCheck(point_id=pid, title=pid, verdict="needs_more")
        reopened.verdict = "needs_more"
        reopened.missing = [note or "Need closer angle"]
        return AgentResult(
            outbound_messages=[self._msg(audit, f"Please resend {pid}", pid)],
            updated_points={pid: reopened},
            agent_state="awaiting_followup",
            status_detail="Waiting follow-up",
            audit_status="more_requested",
            current_point_id=pid,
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


def _build_app(
    tmp_path: Path,
    *,
    auth_required: bool = True,
    export_api_key: str | None = None,
):
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=auth_required,
        auth_otp_cooldown_seconds=0,
        backoffice_allowed_phones=("+4915123456789",),
        export_api_key=export_api_key,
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

        # Homeowner steps finished, but installer-only wall penetrations are still `installer_todo`
        # -> all_steps_complete MUST remain False until installer fills them too!
        partial_after_ho = client.get(f"/api/v1/audits/{audit_id}/export", headers=headers)
        assert partial_after_ho.status_code == 200
        partial_body = partial_after_ho.json()
        assert partial_body["status"] == "submitted"
        assert partial_body["all_steps_complete"] is False

        # Installer uploads a photo directly for an installer-only item in self-guided mode
        inst_up = client.post(
            "/api/v1/media/upload",
            data={"role": "homeowner_photo", "uploaded_by": "installer"},
            files={"file": ("wall_inside.png", _make_png_bytes(), "image/png")},
        )
        assert inst_up.status_code == 200
        inst_media_id = inst_up.json()["media_id"]

        attach_res = client.post(
            f"/api/v1/audits/{audit_id}/items/hp_wall_penetration_inside/photo",
            headers=headers,
            json={"media_id": inst_media_id, "note": "Core drill 60mm through basement masonry wall"},
        )
        assert attach_res.status_code == 200, attach_res.text

        # Still 1 installer item remaining -> still False
        still_partial = client.get(f"/api/v1/audits/{audit_id}/export", headers=headers).json()
        assert still_partial["all_steps_complete"] is False

        # Installer fills the final installer-only item with a note
        patch_outside = client.patch(
            f"/api/v1/audits/{audit_id}/items/hp_wall_penetration_outside",
            headers=headers,
            json={
                "value": "Exterior exit sealed above grade",
                "display_value": "Exterior exit sealed above grade",
                "status": "complete",
                "note": "Exterior exit sealed above grade",
            },
        )
        assert patch_outside.status_code == 200, patch_outside.text

        # Now EVERY question (homeowner + installer-only) is answered -> all_steps_complete=True
        done_export = client.get(f"/api/v1/audits/{audit_id}/export", headers=headers)
        assert done_export.status_code == 200
        done_body = done_export.json()
        assert done_body["all_steps_complete"] is True
        assert done_body["status"] == "submitted"
        assert done_body["summary"]["address"] == "Kastanienallee 14, 10435 Berlin"
        assert done_body["summary"]["flags_count"] == 1
        assert done_body["summary"]["high_flags_count"] == 1
        assert done_body["summary"]["media_count"] >= 2
        assert "pv_meter_cabinet_photo" in done_body["checklist_output"]["items"]
        assert done_body["checklist_output"]["items"]["pv_meter_cabinet_photo"]["status"] == "filled"
        assert done_body["checklist_output"]["items"]["hp_wall_penetration_inside"]["status"] == "filled"
        assert done_body["checklist_output"]["items"]["hp_wall_penetration_outside"]["status"] == "filled"
        assert len(done_body["checklist_output"]["flags"]) == 1
        assert any(m["media_id"] == media_id for m in done_body["media"])
        assert any(m["media_id"] == inst_media_id for m in done_body["media"])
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
            json={"by": "SiteCheck Engineer", "point_ids": ["pv_meter_cabinet"], "note": "Need closer angle"},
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


def test_service_api_key_retrieves_multiple_audits_and_supports_rotation_revocation(
    tmp_path: Path,
) -> None:
    app = _build_app(tmp_path, auth_required=True)
    with TestClient(app) as client, TestClient(app) as external:
        headers = _login_headers(client)

        # Create two distinct audits to verify one service API key works across all audits
        a1 = client.post(
            "/api/v1/audits",
            headers=headers,
            json={
                "homeowner_phone": "+491701112233",
                "homeowner_name": "Fam. Weber",
                "address": "Kastanienallee 14, 10435 Berlin",
                "mode": "homeowner",
                "enrich_property": False,
            },
        )
        assert a1.status_code == 201, a1.text
        audit_1 = a1.json()["audit_id"]

        a2 = client.post(
            "/api/v1/audits",
            headers=headers,
            json={
                "homeowner_phone": "+491704445566",
                "homeowner_name": "Fam. Brandt",
                "address": "Birkenweg 9, 14195 Berlin",
                "mode": "homeowner",
                "enrich_property": False,
            },
        )
        assert a2.status_code == 201, a2.text
        audit_2 = a2.json()["audit_id"]

        # Management routes require backoffice auth; public route requires a service API key
        assert external.get("/api/v1/export-api/keys").status_code == 401
        assert external.post("/api/v1/export-api/keys", json={"service_name": "CRM"}).status_code == 401
        assert external.post("/api/v1/export-api/keys/skey_missing/rotate").status_code == 401
        assert external.delete("/api/v1/export-api/keys/skey_missing").status_code == 401
        assert external.get(f"/api/v1/public/audits/{audit_1}/export").status_code == 401

        # Initially no service API keys
        listed_empty = client.get("/api/v1/export-api/keys", headers=headers)
        assert listed_empty.status_code == 200
        assert listed_empty.json()["keys"] == []

        # Issue one API key for a consuming service ("Reonic CRM")
        created = client.post(
            "/api/v1/export-api/keys",
            headers=headers,
            json={"service_name": "Reonic CRM"},
        )
        assert created.status_code == 201, created.text
        created_body = created.json()
        key_id = created_body["key"]["key_id"]
        service_key = created_body["api_key"]
        assert service_key.startswith("rsc_svc_")
        assert created_body["key"]["service_name"] == "Reonic CRM"
        assert created_body["key"]["key_prefix"] == service_key[:16]

        # Listing keys never returns the raw secret
        listed = client.get("/api/v1/export-api/keys", headers=headers).json()
        assert len(listed["keys"]) == 1
        assert listed["keys"][0]["key_id"] == key_id
        assert "api_key" not in listed["keys"][0]

        # Retrieve audit_1 automatically via X-API-Key header (cookie-free external client)
        pub_1 = external.get(
            f"/api/v1/public/audits/{audit_1}/export",
            headers={"X-API-Key": service_key},
        )
        assert pub_1.status_code == 200, pub_1.text
        assert pub_1.headers.get("x-audit-id") == audit_1
        assert pub_1.headers.get("x-audit-all-steps-complete") == "false"
        assert pub_1.headers.get("cache-control") == "no-store"
        pub_payload = pub_1.json()

        # Verify exact structural parity with the backoffice Export JSON endpoint
        bo_payload = client.get(f"/api/v1/audits/{audit_1}/export", headers=headers).json()
        assert pub_payload["audit_id"] == bo_payload["audit_id"]
        assert pub_payload["summary"] == bo_payload["summary"]
        assert pub_payload["checklist_output"] == bo_payload["checklist_output"]
        assert pub_payload["audit"] == bo_payload["audit"]

        # Same service key also retrieves audit_2 (one key per service, per-audit retrieval by ID)
        pub_2 = external.get(
            f"/api/v1/public/audits/{audit_2}/export",
            headers={"X-API-Key": service_key},
        )
        assert pub_2.status_code == 200, pub_2.text
        assert pub_2.json()["audit_id"] == audit_2
        assert pub_2.json()["summary"]["address"] == "Birkenweg 9, 14195 Berlin"

        # Unknown audit returns 404 with valid service key
        assert (
            external.get(
                "/api/v1/public/audits/aud_missing/export",
                headers={"X-API-Key": service_key},
            ).status_code
            == 404
        )

        # Also works via Authorization: Bearer, ?api_key=, and on /api/v1/audits/{id}/export
        assert (
            external.get(
                f"/api/v1/public/audits/{audit_1}/export",
                headers={"Authorization": f"Bearer {service_key}"},
            ).status_code
            == 200
        )
        assert (
            external.get(
                f"/api/v1/public/audits/{audit_1}/export",
                params={"api_key": service_key},
            ).status_code
            == 200
        )
        assert (
            external.get(
                f"/api/v1/audits/{audit_1}/export",
                headers={"X-API-Key": service_key},
            ).status_code
            == 200
        )

        # format=checklist & download=true options work
        checklist_only = external.get(
            f"/api/v1/public/audits/{audit_1}/export",
            headers={"X-API-Key": service_key},
            params={"format": "checklist", "download": "true"},
        )
        assert checklist_only.status_code == 200
        assert "items" in checklist_only.json()
        assert "flags" in checklist_only.json()
        assert "_checklist.json" in checklist_only.headers.get("content-disposition", "")

        # require_complete=true returns 409 while questions remain unanswered
        not_ready = external.get(
            f"/api/v1/public/audits/{audit_1}/export",
            headers={"X-API-Key": service_key},
            params={"require_complete": "true"},
        )
        assert not_ready.status_code == 409

        # Usage metadata tracks access_count and last_used_at
        listed_after = client.get("/api/v1/export-api/keys", headers=headers).json()
        assert listed_after["keys"][0]["access_count"] >= 6
        assert listed_after["keys"][0]["last_used_at"] is not None

        # Rotating the service key immediately invalidates the old key and activates the new one
        rotated = client.post(
            f"/api/v1/export-api/keys/{key_id}/rotate",
            headers=headers,
        )
        assert rotated.status_code == 200, rotated.text
        rotated_key = rotated.json()["api_key"]
        assert rotated_key != service_key
        assert (
            external.get(
                f"/api/v1/public/audits/{audit_1}/export",
                headers={"X-API-Key": service_key},
            ).status_code
            == 401
        )
        assert (
            external.get(
                f"/api/v1/public/audits/{audit_1}/export",
                headers={"X-API-Key": rotated_key},
            ).status_code
            == 200
        )

        # Revoking disables access immediately and removes it from active list
        revoked = client.delete(f"/api/v1/export-api/keys/{key_id}", headers=headers)
        assert revoked.status_code == 200
        assert revoked.json() == {"ok": True, "key_id": key_id}
        assert client.get("/api/v1/export-api/keys", headers=headers).json()["keys"] == []
        assert (
            external.get(
                f"/api/v1/public/audits/{audit_1}/export",
                headers={"X-API-Key": rotated_key},
            ).status_code
            == 401
        )


def test_public_export_api_enforces_key_even_when_backoffice_auth_disabled_and_supports_global_key(
    tmp_path: Path,
) -> None:
    app = _build_app(
        tmp_path,
        auth_required=False,
        export_api_key="global_server_export_secret_123",
    )
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+491708887766",
                "homeowner_name": "Fam. Keller",
                "address": "Lindenstr. 22, 10969 Berlin",
                "mode": "homeowner",
                "enrich_property": False,
            },
        )
        assert created.status_code == 201
        audit_id = created.json()["audit_id"]

        # Public endpoint ALWAYS requires a valid key even when auth_required=False
        assert client.get(f"/api/v1/public/audits/{audit_id}/export").status_code == 401
        assert (
            client.get(
                f"/api/v1/public/audits/{audit_id}/export",
                headers={"X-API-Key": "wrong_key"},
            ).status_code
            == 401
        )

        # Global server export API key can retrieve any audit by ID
        ok = client.get(
            f"/api/v1/public/audits/{audit_id}/export",
            headers={"X-API-Key": "global_server_export_secret_123"},
        )
        assert ok.status_code == 200
        assert ok.json()["audit_id"] == audit_id

        # Missing audit with valid global key returns 404
        missing = client.get(
            "/api/v1/public/audits/aud_does_not_exist/export",
            headers={"X-API-Key": "global_server_export_secret_123"},
        )
        assert missing.status_code == 404
