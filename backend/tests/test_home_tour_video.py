"""End-to-end tests for the post-questionnaire user-side POV Home Tour Video task.

Covers both self-audit (`homeowner`) and `bulk_upload` modes:
- Strictly gated until all homeowner-facing questionnaires are completed (`409` before completion)
- Automatically prompted once all questionnaires complete (never duplicated)
- Supports optional skipping ("if possible") without re-triggering checklist points
- Streams video uploads into Scene3DService for backoffice 3D viewing and enforces auth/IDOR
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.agent.session_agent import SiteCheckSessionAgent
from app.config import Settings
from app.main import create_app
from app.models import utc_now
from app.services.home_tour import (
    HOME_TOUR_POINT_ID,
    HOME_TOUR_SKIP_QR_ID,
    HOME_TOUR_UPLOAD_QR_ID,
)
from app.services.scene3d import Scene3DService


def _make_app(tmp_path: Path, *, auth_required: bool = True):
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auto_transcribe_voice_memos=False,
        auth_required=auth_required,
        demo_auth_skip_enabled=True,
        backoffice_allowed_phones=("+4915123456789",),
    )
    app = create_app(
        settings=settings,
        agent=SiteCheckSessionAgent(
            use_llm=False,
            use_vision_cache=False,
            allow_live_tavily=False,
        ),
        property_service=None,
        voice_service=None,
    )
    app.state.scene3d_service = Scene3DService(
        state_dir=settings.data_dir,
        demo_step_delay=0.01,
    )
    return app


def _login_backoffice_demo(client: TestClient) -> dict[str, str]:
    res = client.post("/api/v1/auth/demo-login")
    assert res.status_code == 200, res.text
    token = res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _register_homeowner(client: TestClient, phone: str, name: str) -> dict:
    res = client.post(
        "/api/v1/messaging/register",
        json={"phone_number": phone, "display_name": name},
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_self_audit_home_tour_gated_until_questionnaires_complete_and_uploads_3d(
    tmp_path: Path, monkeypatch
) -> None:
    for var in ("GCP_PROJECT_ID", "GCP_3DGS_RAW_BUCKET", "GCP_3DGS_SCENES_BUCKET"):
        monkeypatch.setenv(var, "")

    app = _make_app(tmp_path, auth_required=True)
    with (
        TestClient(app) as admin_client,
        TestClient(app) as ho_client,
        TestClient(app) as other_ho_client,
    ):
        admin_headers = _login_backoffice_demo(admin_client)
        ho = _register_homeowner(ho_client, "+4915100010101", "Anna SelfAudit")
        ho_headers = {"X-Homeowner-Token": ho["session_token"]}

        other_ho = _register_homeowner(other_ho_client, "+4915100020202", "Other Homeowner")
        other_headers = {"X-Homeowner-Token": other_ho["session_token"]}

        # Create a 1-point self-audit (hp_indoor_passage) so we can cleanly test in_progress -> submitted
        create_res = admin_client.post(
            "/api/v1/audits",
            headers=admin_headers,
            json={
                "homeowner_phone": ho["phone_number"],
                "homeowner_name": "Anna SelfAudit",
                "address": "Sonnenweg 12, 10115 Berlin",
                "mode": "homeowner",
                "enrich_property": False,
            },
        )
        assert create_res.status_code == 201, create_res.text
        audit = create_res.json()
        audit_id = audit["audit_id"]
        thread_id = audit["thread_id"]

        # Trim ordered points in store to just 1 interactive point for deterministic single-turn completion
        stored = app.state.container.store.get_installation(audit_id)
        assert stored is not None
        narrow_checklist = stored.checklist.model_copy(deep=True)
        narrow_checklist.ordered_point_ids = ["hp_indoor_passage"]
        narrow_checklist.points = {"hp_indoor_passage": stored.checklist.points["hp_indoor_passage"]}
        narrow_checklist.total_points = 1
        narrow_checklist.completed_points = 0
        narrow_agent = stored.session.agent.model_copy(
            update={
                "current_point_id": "hp_indoor_passage",
                "current_point_title": "Narrowest passage to boiler room",
                "step_index": 1,
                "total_steps": 1,
            }
        )
        app.state.container.store.save_installation_state(
            audit_id=audit_id,
            checklist=narrow_checklist,
            agent_state=narrow_agent,
        )

        # 1. While questionnaire is still in progress: home_tour_status is 'locked' and upload is rejected (409)
        reg_before = ho_client.post(
            "/api/v1/messaging/register",
            headers=ho_headers,
            json={"phone_number": ho["phone_number"]},
        ).json()
        assert reg_before["threads"][0]["home_tour_status"] == "locked"

        early_upload = ho_client.post(
            f"/api/v1/messaging/threads/{thread_id}/home-tour-video",
            headers=ho_headers,
            data={"zone_name": "Solar Installation Room"},
            files={"file": ("tour.mp4", b"\x00\x00\x00\x18ftypmp42fakevideo", "video/mp4")},
        )
        assert early_upload.status_code == 409, early_upload.text

        # 2. Complete the questionnaire over WS -> completion message prompts for POV home tour video
        with ho_client.websocket_connect(ho["ws_url"]) as ws:
            connected = ws.receive_json()
            assert connected["type"] == "session.connected"
            assert connected["payload"]["threads"][0]["home_tour_status"] == "locked"

            ws.send_json(
                {
                    "id": "evt_complete_q",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "cli_q_1",
                        "thread_id": thread_id,
                        "text": "The narrowest doorway is 82 cm wide and 200 cm high.",
                    },
                }
            )

            received_msg = None
            thread_upd = None
            for _ in range(8):
                frame = ws.receive_json()
                if frame["type"] == "message.received":
                    received_msg = frame["payload"]["message"]
                elif frame["type"] == "thread.updated":
                    thread_upd = frame["payload"]
                    break

            assert received_msg is not None
            assert "pov video" in (received_msg["text"] or "").lower()
            assert "solar component" in (received_msg["text"] or "").lower()
            qr_ids = [qr["id"] for qr in received_msg.get("quick_replies", [])]
            assert HOME_TOUR_UPLOAD_QR_ID in qr_ids
            assert HOME_TOUR_SKIP_QR_ID in qr_ids

            assert thread_upd is not None
            assert thread_upd["status"] == "waiting_review"
            assert thread_upd["home_tour_status"] == "prompted"

            # 3. Security checks: unauthenticated -> 401, other homeowner -> 403, non-video -> 415
            unauth = TestClient(app).post(
                f"/api/v1/messaging/threads/{thread_id}/home-tour-video",
                files={"file": ("tour.mp4", b"fake-mp4", "video/mp4")},
            )
            assert unauth.status_code == 401

            cross_ho = other_ho_client.post(
                f"/api/v1/messaging/threads/{thread_id}/home-tour-video",
                headers=other_headers,
                files={"file": ("tour.mp4", b"fake-mp4", "video/mp4")},
            )
            assert cross_ho.status_code == 403

            bad_type = ho_client.post(
                f"/api/v1/messaging/threads/{thread_id}/home-tour-video",
                headers=ho_headers,
                files={"file": ("evil.html", b"<script>alert(1)</script>", "text/html")},
            )
            assert bad_type.status_code == 415

            # 4. Valid POV video upload succeeds, starts Scene3D job, and updates thread to 'uploaded'
            up_res = ho_client.post(
                f"/api/v1/messaging/threads/{thread_id}/home-tour-video",
                headers=ho_headers,
                data={"zone_name": "Solar Installation Room", "note": "Full 360 pan of utility wall"},
                files={"file": ("solar_room_pov.mp4", b"\x00\x00\x00\x18ftypmp42fakevideo", "video/mp4")},
            )
            assert up_res.status_code == 200, up_res.text
            body = up_res.json()
            assert body["home_tour_status"] == "uploaded"
            assert body["scene3d_job_id"].startswith("s3d_")
            assert body["zone_name"] == "Solar Installation Room"
            assert body["homeowner_message"]["point_id"] == HOME_TOUR_POINT_ID
            assert body["assistant_message"]["point_id"] == HOME_TOUR_POINT_ID

            # Verify live WS frames for upload confirmation
            ws_types: list[str] = []
            last_thread_upd = None
            for _ in range(5):
                frame = ws.receive_json()
                ws_types.append(frame["type"])
                if frame["type"] == "thread.updated":
                    last_thread_upd = frame["payload"]
                    break
            assert "message.received" in ws_types
            assert last_thread_upd is not None
            assert last_thread_upd["home_tour_status"] == "uploaded"

        # 5. Backoffice 3D Site Tour tab immediately sees the uploaded scene
        scenes_res = admin_client.get(
            f"/api/v1/audits/{audit_id}/scenes3d?include_demo=false",
            headers=admin_headers,
        )
        assert scenes_res.status_code == 200, scenes_res.text
        scenes = scenes_res.json()["scenes"]
        assert len(scenes) == 1
        assert scenes[0]["job_id"] == body["scene3d_job_id"]
        assert scenes[0]["zone_name"] == "Solar Installation Room"


def test_self_audit_home_tour_skip_does_not_reopen_questionnaire(tmp_path: Path) -> None:
    app = _make_app(tmp_path, auth_required=True)
    with TestClient(app) as admin_client, TestClient(app) as ho_client:
        admin_headers = _login_backoffice_demo(admin_client)
        ho = _register_homeowner(ho_client, "+4915100030303", "Skip Owner")
        ho_headers = {"X-Homeowner-Token": ho["session_token"]}

        create_res = admin_client.post(
            "/api/v1/audits",
            headers=admin_headers,
            json={
                "homeowner_phone": ho["phone_number"],
                "homeowner_name": "Skip Owner",
                "address": "Lindenallee 5, 14050 Berlin",
                "mode": "homeowner",
                "enrich_property": False,
            },
        )
        assert create_res.status_code == 201
        audit_id = create_res.json()["audit_id"]
        thread_id = create_res.json()["thread_id"]

        # Mark single interactive point complete & submitted
        stored = app.state.container.store.get_installation(audit_id)
        assert stored is not None
        narrow_checklist = stored.checklist.model_copy(deep=True)
        narrow_checklist.ordered_point_ids = ["hp_indoor_passage"]
        narrow_checklist.points = {"hp_indoor_passage": stored.checklist.points["hp_indoor_passage"]}
        narrow_checklist.total_points = 1
        narrow_agent = stored.session.agent.model_copy(
            update={"current_point_id": "hp_indoor_passage", "step_index": 1, "total_steps": 1}
        )
        app.state.container.store.save_installation_state(
            audit_id=audit_id,
            checklist=narrow_checklist,
            agent_state=narrow_agent,
        )

        with ho_client.websocket_connect(ho["ws_url"]) as ws:
            assert ws.receive_json()["type"] == "session.connected"

            # Complete questionnaire
            ws.send_json(
                {
                    "id": "evt_1",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "cli_1",
                        "thread_id": thread_id,
                        "text": "Doorway is 80 cm wide and 195 cm high.",
                    },
                }
            )
            for _ in range(8):
                frame = ws.receive_json()
                if frame["type"] == "thread.updated":
                    assert frame["payload"]["home_tour_status"] == "prompted"
                    break

            # Homeowner skips the optional home tour video
            ws.send_json(
                {
                    "id": "evt_2",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "cli_2",
                        "thread_id": thread_id,
                        "text": "Skip home tour video for now",
                    },
                }
            )
            ack_msg = None
            skip_thread_upd = None
            for _ in range(8):
                frame = ws.receive_json()
                if frame["type"] == "message.received":
                    ack_msg = frame["payload"]["message"]
                elif frame["type"] == "thread.updated":
                    skip_thread_upd = frame["payload"]
                    break

            assert ack_msg is not None
            assert ack_msg["point_id"] == HOME_TOUR_POINT_ID
            assert "no problem" in (ack_msg["text"] or "").lower()
            assert skip_thread_upd is not None
            assert skip_thread_upd["home_tour_status"] == "skipped"
            assert skip_thread_upd["status"] == "waiting_review"

        # Audit remains submitted (did NOT regress back to in_progress)
        detail = admin_client.get(f"/api/v1/audits/{audit_id}", headers=admin_headers).json()
        assert detail["status"] == "submitted"
        # Still allows uploading later if homeowner changes their mind
        reg_after = ho_client.post(
            "/api/v1/messaging/register",
            headers=ho_headers,
            json={"phone_number": ho["phone_number"]},
        ).json()
        assert reg_after["threads"][0]["home_tour_status"] == "skipped"


def test_bulk_upload_prompts_home_tour_only_after_all_questionnaires_completed(
    tmp_path: Path, monkeypatch
) -> None:
    for var in ("GCP_PROJECT_ID", "GCP_3DGS_RAW_BUCKET", "GCP_3DGS_SCENES_BUCKET"):
        monkeypatch.setenv(var, "")

    app = _make_app(tmp_path, auth_required=True)
    with TestClient(app) as admin_client, TestClient(app) as ho_client:
        admin_headers = _login_backoffice_demo(admin_client)
        ho = _register_homeowner(ho_client, "+4915100040404", "Bulk Homeowner")
        ho_headers = {"X-Homeowner-Token": ho["session_token"]}

        with ho_client.websocket_connect(ho["ws_url"]) as ws:
            assert ws.receive_json()["type"] == "session.connected"

            # 1. Create a bulk_upload audit with incomplete checklist (no audio/photos -> all points needs_more)
            bulk_res = admin_client.post(
                "/api/v1/audits",
                headers=admin_headers,
                json={
                    "homeowner_phone": ho["phone_number"],
                    "homeowner_name": "Bulk Homeowner",
                    "address": "Kastanienallee 77, 10435 Berlin",
                    "mode": "bulk_upload",
                    "enrich_property": False,
                },
            )
            assert bulk_res.status_code == 201, bulk_res.text
            bulk_audit = bulk_res.json()
            audit_id = bulk_audit["audit_id"]
            thread_id = bulk_audit["thread_id"]

            # No home tour prompt yet while questionnaire items remain needs_more!
            assert not any(m.get("point_id") == HOME_TOUR_POINT_ID for m in bulk_audit["messages"])

            # Ping proves no homeowner WS prompt was sent prematurely
            ws.send_json({"id": "evt_p1", "type": "ping", "ts": utc_now().isoformat(), "payload": {}})
            assert ws.receive_json()["type"] == "pong"

            # Direct upload attempt is blocked with 409 until questionnaires are completed
            blocked_up = ho_client.post(
                f"/api/v1/messaging/threads/{thread_id}/home-tour-video",
                headers=ho_headers,
                files={"file": ("tour.mp4", b"\x00\x00\x00\x18ftypmp42fakevideo", "video/mp4")},
            )
            assert blocked_up.status_code == 409

            # 2. Mark all non-installer points complete except 1 final item, then patch that last item
            stored = app.state.container.store.get_installation(audit_id)
            assert stored is not None
            cl = stored.checklist.model_copy(deep=True)
            for pid, pc in cl.points.items():
                if pid.endswith("_installer"):
                    continue
                if pid == "hp_indoor_passage":
                    # Leave just 1 item as needs_more
                    pc.verdict = "needs_more"
                    for item in pc.items.values():
                        item.status = "needs_more"
                else:
                    pc.verdict = "complete"
                    pc.missing = []
                    for item in pc.items.values():
                        item.status = "complete"
                        item.value = item.value or "ok"
            app.state.container.store.save_installation_state(audit_id=audit_id, checklist=cl)

            # Completing the final questionnaire item triggers the user-side home tour video prompt!
            patch_res = admin_client.patch(
                f"/api/v1/audits/{audit_id}/items/hp_narrowest_passage",
                headers=admin_headers,
                json={
                    "value": "85 cm x 205 cm",
                    "display_value": "85 cm x 205 cm",
                    "status": "complete",
                },
            )
            assert patch_res.status_code == 200, patch_res.text
            patched = patch_res.json()
            ht_msgs = [m for m in patched["messages"] if m.get("point_id") == HOME_TOUR_POINT_ID]
            assert len(ht_msgs) == 1
            assert "pov video" in (ht_msgs[0]["text"] or "").lower()
            assert "solar component" in (ht_msgs[0]["text"] or "").lower()

            # Homeowner receives incoming notification + prompt message + thread.updated(prompted)
            seen_events: dict[str, dict] = {}
            for _ in range(6):
                frame = ws.receive_json()
                seen_events[frame["type"]] = frame["payload"]
                if (
                    "notification.incoming_audit" in seen_events
                    and "message.received" in seen_events
                    and seen_events.get("thread.updated", {}).get("home_tour_status") == "prompted"
                ):
                    break

            assert "notification.incoming_audit" in seen_events
            assert "message.received" in seen_events
            assert seen_events["thread.updated"]["home_tour_status"] == "prompted"

            # 3. Editing another item afterwards must NOT send a duplicate prompt
            patch_again = admin_client.patch(
                f"/api/v1/audits/{audit_id}/items/hp_narrowest_passage",
                headers=admin_headers,
                json={
                    "value": "86 cm x 205 cm",
                    "display_value": "86 cm x 205 cm",
                    "status": "complete",
                },
            )
            assert patch_again.status_code == 200
            ht_msgs_after = [
                m for m in patch_again.json()["messages"] if m.get("point_id") == HOME_TOUR_POINT_ID
            ]
            assert len(ht_msgs_after) == 1

            # 4. Now the homeowner uploads their POV home tour video on the bulk-upload audit!
            up_res = ho_client.post(
                f"/api/v1/messaging/threads/{thread_id}/home-tour-video",
                headers=ho_headers,
                data={"zone_name": "Basement"},
                files={"file": ("bulk_room_pov.mp4", b"\x00\x00\x00\x18ftypmp42fakevideo", "video/mp4")},
            )
            assert up_res.status_code == 200, up_res.text
            assert up_res.json()["home_tour_status"] == "uploaded"

        scenes = admin_client.get(
            f"/api/v1/audits/{audit_id}/scenes3d?include_demo=false",
            headers=admin_headers,
        ).json()["scenes"]
        assert len(scenes) == 1
        assert scenes[0]["zone_name"] == "Basement"


def test_demo_homeowner_test_case_login_allowlisted_and_fail_closed(tmp_path: Path) -> None:
    """Test-case login presets work for allowlisted seeded phones and fail closed otherwise."""
    app_enabled = _make_app(tmp_path, auth_required=True)
    with TestClient(app_enabled) as admin_client, TestClient(app_enabled) as client:
        admin_headers = _login_backoffice_demo(admin_client)

        # Create a real audit for one of the allowlisted test cases (Clara & Lukas Hoffmann)
        seeded = admin_client.post(
            "/api/v1/audits",
            headers=admin_headers,
            json={
                "homeowner_phone": "+491705550199",
                "homeowner_name": "Clara & Lukas Hoffmann",
                "address": "Lindenstraße 8, 12207 Berlin",
                "mode": "homeowner",
                "enrich_property": False,
            },
        )
        assert seeded.status_code == 201, seeded.text
        seeded_thread_id = seeded.json()["thread_id"]

        # Create an audit for a NON-allowlisted private phone
        private = admin_client.post(
            "/api/v1/audits",
            headers=admin_headers,
            json={
                "homeowner_phone": "+4915199998877",
                "homeowner_name": "Private Customer",
                "address": "Privatweg 99, 10115 Berlin",
                "mode": "homeowner",
                "enrich_property": False,
            },
        )
        assert private.status_code == 201

        # 1. GET /api/v1/messaging/demo-cases lists the 4 seeded test cases (never private phones)
        cases_res = client.get("/api/v1/messaging/demo-cases")
        assert cases_res.status_code == 200, cases_res.text
        cases_body = cases_res.json()
        assert cases_body["enabled"] is True
        phones = [c["phone_number"] for c in cases_body["cases"]]
        assert phones == [
            "+491705550199",
            "+491705550200",
            "+491701110001",
            "+491701110002",
        ]
        assert "+4915199998877" not in phones
        hoffmann_case = cases_body["cases"][0]
        assert hoffmann_case["thread_count"] == 1
        assert hoffmann_case["status"] == "in_progress"

        # 2. POST /api/v1/messaging/demo-login signs directly into the allowlisted test case
        login_res = client.post(
            "/api/v1/messaging/demo-login",
            json={"phone_number": "+49 170 555 0199"},
        )
        assert login_res.status_code == 200, login_res.text
        assert "rsc_homeowner_session" in login_res.cookies
        login_data = login_res.json()
        assert login_data["phone_number"] == "+491705550199"
        assert len(login_data["threads"]) == 1
        assert login_data["threads"][0]["thread_id"] == seeded_thread_id

        # Subsequent /register resume with the issued token succeeds
        resume_res = client.post(
            "/api/v1/messaging/register",
            headers={"X-Homeowner-Token": login_data["session_token"]},
            json={"phone_number": "+491705550199"},
        )
        assert resume_res.status_code == 200, resume_res.text

        # WS connection works immediately
        with client.websocket_connect(login_data["ws_url"]) as ws:
            conn = ws.receive_json()
            assert conn["type"] == "session.connected"
            assert conn["payload"]["phone_number"] == "+491705550199"

        # 3. Non-allowlisted private phone is rejected with 403
        denied_private = client.post(
            "/api/v1/messaging/demo-login",
            json={"phone_number": "+4915199998877"},
        )
        assert denied_private.status_code == 403

    # 4. When RSC_DEMO_AUTH_SKIP is disabled, demo-cases is empty and demo-login returns 403
    disabled_settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auto_transcribe_voice_memos=False,
        auth_required=True,
        demo_auth_skip_enabled=False,
    )
    app_disabled = create_app(settings=disabled_settings, property_service=None, voice_service=None)
    with TestClient(app_disabled) as client_off:
        off_cases = client_off.get("/api/v1/messaging/demo-cases").json()
        assert off_cases == {"enabled": False, "cases": []}
        off_login = client_off.post(
            "/api/v1/messaging/demo-login",
            json={"phone_number": "+491705550199"},
        )
        assert off_login.status_code == 403

