"""Security regression tests for Homeowner Messaging routes (`backend/app/routes/messaging.py`).

Covers:
1. Unauthenticated messaging registration cannot retrieve an existing homeowner's session token,
   cookie, or threads, nor overwrite their display name (including phone formatting variants
   and when auth_required=False).
2. Cross-homeowner registration attempts return 403 and leak nothing.
3. Legitimate authenticated session resume via HttpOnly cookie or X-Homeowner-Token works
   seamlessly (preserving clientchat-frontend reload/reconnect flows).
4. Unauthenticated / cross-homeowner / non-backoffice callers cannot claim a phone number
   that already has pre-existing installations/threads.
5. Unauthenticated bulk disclosure & cross-object access on /api/v1/messaging/online-phones,
   /api/v1/messaging/threads/{thread_id}/messages, and /ws/messaging (including cross-thread
   send/read and unbound/cross-thread media attachment hijacking).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent import DummySessionAgent
from app.config import Settings
from app.main import create_app


class _StubVerifyProvider:
    def __init__(self, expected_code: str = "123456") -> None:
        self.expected_code = expected_code
        self._counter = 0

    async def start_verification(self, phone_e164: str) -> str:
        self._counter += 1
        return f"req_sec_msg_{self._counter}"

    async def check_verification(self, request_id: str, code: str) -> bool:
        return code == self.expected_code

    async def cancel_verification(self, request_id: str) -> None:
        return None


_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
    b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
)

BACKOFFICE_PHONE = "+4915100099900"
OTHER_USER_PHONE = "+4915100099901"


def _make_settings(
    tmp_path: Path,
    *,
    auth_required: bool = True,
    backoffice_phones: tuple[str, ...] = (BACKOFFICE_PHONE,),
) -> Settings:
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auto_transcribe_voice_memos=False,
        auth_required=auth_required,
        auth_otp_cooldown_seconds=0,
        auth_otp_max_per_window=50,
        auth_otp_max_per_ip_window=50,
        backoffice_allowed_phones=backoffice_phones,
    )


def _login_backoffice(client: TestClient, phone: str = BACKOFFICE_PHONE) -> dict[str, str]:
    s = client.post("/api/v1/auth/otp/start", json={"phone_number": phone})
    assert s.status_code == 200, s.text
    v = client.post(
        "/api/v1/auth/otp/verify",
        json={
            "challenge_id": s.json()["challenge_id"],
            "phone_number": phone,
            "code": "123456",
        },
    )
    assert v.status_code == 200, v.text
    return {"Authorization": f"Bearer {v.json()['access_token']}"}


def _create_non_backoffice_user_token(app, phone: str = OTHER_USER_PHONE) -> dict[str, str]:
    """Create a valid OTP user session for a phone NOT in backoffice_allowed_phones."""
    store = app.state.container.store
    user, _created = store.upsert_user_on_login(phone)
    raw_token, _session = store.create_user_session(user.user_id, ttl_hours=2)
    return {"Authorization": f"Bearer {raw_token}"}


def test_unauthenticated_register_cannot_steal_existing_homeowner_token_or_threads(
    tmp_path: Path,
) -> None:
    """Critical: POST /api/v1/messaging/register must never return an existing homeowner's token."""
    app = create_app(
        settings=_make_settings(tmp_path, auth_required=True),
        agent=DummySessionAgent(),
        property_service=None,
        verify_service=_StubVerifyProvider(),
    )

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
        TestClient(app) as attacker_client,
    ):
        bo_headers = _login_backoffice(bo_client)

        # Homeowner A registers for the first time (brand-new phone)
        reg_a_res = ho_a_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+49 151 0001 1111", "display_name": "Alice Original"},
        )
        assert reg_a_res.status_code == 200, reg_a_res.text
        assert "no-store" in reg_a_res.headers.get("cache-control", "").lower()
        assert "rsc_homeowner_session" in reg_a_res.cookies
        reg_a = reg_a_res.json()
        tok_a = reg_a["session_token"]
        assert reg_a["threads"] == []

        # Backoffice creates a sensitive audit for Homeowner A
        audit_a = bo_client.post(
            "/api/v1/audits",
            headers=bo_headers,
            json={
                "homeowner_phone": "+4915100011111",
                "homeowner_name": "Alice Original",
                "address": "Geheimweg 42, 10115 Berlin",
                "enrich_property": False,
            },
        ).json()
        assert audit_a["thread_id"]

        # Homeowner B registers a separate phone
        reg_b_res = ho_b_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100022222", "display_name": "Bob"},
        )
        assert reg_b_res.status_code == 200
        tok_b = reg_b_res.json()["session_token"]

        # 1. Unauthenticated attacker tries to register Homeowner A's phone (exact + format variants)
        for variant in ("+4915100011111", "+49 151-0001 1111", "0049 151 0001 1111"):
            steal_res = attacker_client.post(
                "/api/v1/messaging/register",
                json={"phone_number": variant, "display_name": "Attacker Overwrite"},
            )
            assert steal_res.status_code == 401, (variant, steal_res.status_code, steal_res.text)
            assert tok_a not in steal_res.text
            assert "Geheimweg 42" not in steal_res.text
            assert audit_a["thread_id"] not in steal_res.text
            assert "rsc_homeowner_session" not in steal_res.cookies
            assert "rsc_homeowner_session" not in attacker_client.cookies

        # 2. Invalid/bogus X-Homeowner-Token rejected with 401
        bad_tok_res = attacker_client.post(
            "/api/v1/messaging/register",
            headers={"X-Homeowner-Token": "tok_forged_invalid"},
            json={"phone_number": "+4915100011111", "display_name": "Attacker"},
        )
        assert bad_tok_res.status_code == 401
        assert tok_a not in bad_tok_res.text

        # 3. Cross-homeowner (Homeowner B via cookie OR header) rejected with 403
        cross_cookie_res = ho_b_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100011111", "display_name": "Bob Hijack"},
        )
        assert cross_cookie_res.status_code == 403
        assert tok_a not in cross_cookie_res.text
        assert "Geheimweg 42" not in cross_cookie_res.text

        cross_hdr_res = attacker_client.post(
            "/api/v1/messaging/register",
            headers={"X-Homeowner-Token": tok_b},
            json={"phone_number": "+4915100011111", "display_name": "Bob Hijack"},
        )
        assert cross_hdr_res.status_code == 403
        assert tok_a not in cross_hdr_res.text

        # Homeowner A's display_name in DB must NOT have been mutated by any failed attempt
        ho_record = app.state.container.store.get_homeowner_by_phone("+4915100011111")
        assert ho_record is not None
        assert ho_record.display_name == "Alice Original"

        # 4. Legitimate Homeowner A CAN resume via HttpOnly cookie (clientchat-frontend reload flow)
        resume_cookie = ho_a_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100011111", "display_name": "Alice Updated"},
        )
        assert resume_cookie.status_code == 200, resume_cookie.text
        resumed = resume_cookie.json()
        assert resumed["session_token"] == tok_a
        assert resumed["display_name"] == "Alice Updated"
        assert len(resumed["threads"]) == 1
        assert resumed["threads"][0]["thread_id"] == audit_a["thread_id"]

        # 5. Legitimate Homeowner A CAN also resume via X-Homeowner-Token header
        resume_hdr = attacker_client.post(
            "/api/v1/messaging/register",
            headers={"X-Homeowner-Token": tok_a},
            json={"phone_number": "+4915100011111"},
        )
        assert resume_hdr.status_code == 200, resume_hdr.text
        assert resume_hdr.json()["session_token"] == tok_a
        assert len(resume_hdr.json()["threads"]) == 1

        # 6. Symbol-only / short phone numbers rejected with 422
        assert attacker_client.post("/api/v1/messaging/register", json={"phone_number": "++++"}).status_code == 422
        assert attacker_client.post("/api/v1/messaging/register", json={"phone_number": "123"}).status_code == 422


def test_register_existing_phone_stays_fail_closed_even_when_auth_disabled(
    tmp_path: Path,
) -> None:
    """Existing homeowner token disclosure must remain blocked even if auth_required=False."""
    app = create_app(
        settings=_make_settings(tmp_path, auth_required=False),
        agent=DummySessionAgent(),
        property_service=None,
    )
    with TestClient(app) as ho_client, TestClient(app) as attacker_client:
        first = ho_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915177770001", "display_name": "Real Owner"},
        )
        assert first.status_code == 200
        tok = first.json()["session_token"]

        steal = attacker_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915177770001", "display_name": "Impostor"},
        )
        assert steal.status_code == 401
        assert tok not in steal.text


def test_unauthenticated_register_cannot_claim_phone_with_preexisting_installations(
    tmp_path: Path,
) -> None:
    """Critical: Unauthenticated/cross-homeowner callers cannot claim an unregistered phone that already has audits."""
    app = create_app(
        settings=_make_settings(tmp_path, auth_required=True),
        agent=DummySessionAgent(),
        property_service=None,
        verify_service=_StubVerifyProvider(),
    )

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_b_client,
        TestClient(app) as anon_client,
    ):
        bo_headers = _login_backoffice(bo_client)
        non_bo_headers = _create_non_backoffice_user_token(app)

        # Backoffice creates an installation BEFORE the homeowner has ever called /register
        preexisting_phone = "+4915100088888"
        audit = bo_client.post(
            "/api/v1/audits",
            headers=bo_headers,
            json={
                "homeowner_phone": preexisting_phone,
                "homeowner_name": "Preexisting Victim",
                "address": "Privatstraße 7, Berlin",
                "enrich_property": False,
            },
        )
        assert audit.status_code == 201, audit.text
        thread_id = audit.json()["thread_id"]
        assert app.state.container.store.get_homeowner_by_phone(preexisting_phone) is None

        # Register unrelated Homeowner B
        reg_b = ho_b_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100022222", "display_name": "Bob"},
        )
        assert reg_b.status_code == 200

        # 1. Unauthenticated caller tries to claim the phone -> 401
        anon_claim = anon_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": preexisting_phone},
        )
        assert anon_claim.status_code == 401
        assert "Privatstraße 7" not in anon_claim.text
        assert thread_id not in anon_claim.text
        assert "rsc_homeowner_session" not in anon_claim.cookies
        assert app.state.container.store.get_homeowner_by_phone(preexisting_phone) is None

        # 2. Homeowner B tries to claim the phone -> 403
        cross_claim = ho_b_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": preexisting_phone},
        )
        assert cross_claim.status_code == 403
        assert app.state.container.store.get_homeowner_by_phone(preexisting_phone) is None

        # 3. Authenticated non-backoffice user tries to claim the phone -> 403
        non_bo_claim = anon_client.post(
            "/api/v1/messaging/register",
            headers=non_bo_headers,
            json={"phone_number": preexisting_phone},
        )
        assert non_bo_claim.status_code == 403
        assert app.state.container.store.get_homeowner_by_phone(preexisting_phone) is None

        # 4. Authorized backoffice user CAN provision the homeowner record for the existing audit
        bo_provision = bo_client.post(
            "/api/v1/messaging/register",
            headers=bo_headers,
            json={"phone_number": preexisting_phone, "display_name": "Preexisting Victim"},
        )
        assert bo_provision.status_code == 200, bo_provision.text
        provisioned_tok = bo_provision.json()["session_token"]
        assert len(bo_provision.json()["threads"]) == 1
        assert bo_provision.json()["threads"][0]["thread_id"] == thread_id

        # 5. Once provisioned, an unauthenticated caller STILL gets 401 and no token
        post_anon = anon_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": preexisting_phone},
        )
        assert post_anon.status_code == 401
        assert provisioned_tok not in post_anon.text


def test_messaging_rest_and_ws_authz_and_cross_object_isolation(tmp_path: Path) -> None:
    """Critical: Block unauthenticated bulk disclosure, cross-thread access, and unbound-media hijacking."""
    app = create_app(
        settings=_make_settings(tmp_path, auth_required=True),
        agent=DummySessionAgent(),
        property_service=None,
        verify_service=_StubVerifyProvider(),
    )

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
        TestClient(app) as anon_client,
    ):
        bo_headers = _login_backoffice(bo_client)
        non_bo_headers = _create_non_backoffice_user_token(app)

        reg_a = ho_a_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100033331", "display_name": "Alice"},
        ).json()
        reg_b = ho_b_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100033332", "display_name": "Bob"},
        ).json()
        tok_a = reg_a["session_token"]
        tok_b = reg_b["session_token"]

        audit_a = bo_client.post(
            "/api/v1/audits",
            headers=bo_headers,
            json={
                "homeowner_phone": "+4915100033331",
                "homeowner_name": "Alice",
                "address": "Alpha Str 1, Berlin",
                "enrich_property": False,
            },
        ).json()
        audit_b = bo_client.post(
            "/api/v1/audits",
            headers=bo_headers,
            json={
                "homeowner_phone": "+4915100033332",
                "homeowner_name": "Bob",
                "address": "Beta Str 2, Berlin",
                "enrich_property": False,
            },
        ).json()
        thread_a = audit_a["thread_id"]
        thread_b = audit_b["thread_id"]

        # 1. GET /api/v1/messaging/online-phones: backoffice-only
        assert anon_client.get("/api/v1/messaging/online-phones").status_code == 401
        assert ho_a_client.get("/api/v1/messaging/online-phones").status_code == 401
        assert (
            anon_client.get("/api/v1/messaging/online-phones", headers=non_bo_headers).status_code
            == 403
        )
        bo_online = bo_client.get("/api/v1/messaging/online-phones", headers=bo_headers)
        assert bo_online.status_code == 200
        assert "private" in bo_online.headers.get("cache-control", "").lower()

        # 2. GET /api/v1/messaging/threads/{thread_id}/messages: strict auth + ownership
        assert anon_client.get(f"/api/v1/messaging/threads/{thread_a}/messages").status_code == 401
        assert (
            anon_client.get(
                f"/api/v1/messaging/threads/{thread_a}/messages", headers=non_bo_headers
            ).status_code
            == 403
        )
        assert ho_b_client.get(f"/api/v1/messaging/threads/{thread_a}/messages").status_code == 403
        assert (
            anon_client.get(
                f"/api/v1/messaging/threads/{thread_a}/messages",
                headers={"X-Homeowner-Token": tok_b},
            ).status_code
            == 403
        )
        own_msgs = ho_a_client.get(f"/api/v1/messaging/threads/{thread_a}/messages")
        assert own_msgs.status_code == 200
        assert "private" in own_msgs.headers.get("cache-control", "").lower()
        assert len(own_msgs.json()["messages"]) >= 1
        assert (
            bo_client.get(
                f"/api/v1/messaging/threads/{thread_a}/messages", headers=bo_headers
            ).status_code
            == 200
        )

        # 3. WS /ws/messaging authentication checks
        # Missing token -> UNAUTHORIZED
        with anon_client.websocket_connect(f"/ws/messaging?phone={reg_a['phone_number']}") as ws_missing:
            err = ws_missing.receive_json()
            assert err["type"] == "error"
            assert err["payload"]["code"] == "UNAUTHORIZED"

        # Homeowner B's token paired with Homeowner A's phone -> UNAUTHORIZED
        with anon_client.websocket_connect(
            f"/ws/messaging?phone={reg_a['phone_number']}&token={tok_b}"
        ) as ws_mismatch:
            err = ws_mismatch.receive_json()
            assert err["type"] == "error"
            assert err["payload"]["code"] == "UNAUTHORIZED"

        # Cookie-authenticated WS without token in query string works for legitimate owner
        with ho_a_client.websocket_connect(f"/ws/messaging?phone={reg_a['phone_number']}") as ws_cookie:
            conn = ws_cookie.receive_json()
            assert conn["type"] == "session.connected"
            assert conn["payload"]["phone_number"] == reg_a["phone_number"]

        # 4. Upload (a) media bound to thread_a and (b) unbound backoffice media (e.g. bulk upload staging)
        media_a = ho_a_client.post(
            "/api/v1/media/upload",
            data={"thread_id": thread_a},
            files={"file": ("alice.png", _TINY_PNG, "image/png")},
        )
        assert media_a.status_code == 200, media_a.text
        media_a_id = media_a.json()["media_id"]

        unbound_bo_media = bo_client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("secret_staging.png", _TINY_PNG, "image/png")},
        )
        assert unbound_bo_media.status_code == 200, unbound_bo_media.text
        unbound_media_id = unbound_bo_media.json()["media_id"]

        now_ts = datetime.now(timezone.utc).isoformat()
        with ho_b_client.websocket_connect(reg_b["ws_url"]) as ws_b:
            assert ws_b.receive_json()["type"] == "session.connected"

            # 4a. Homeowner B tries to send a message into Homeowner A's thread -> FORBIDDEN
            ws_b.send_json(
                {
                    "id": "evt_cross_send",
                    "type": "message.send",
                    "ts": now_ts,
                    "payload": {
                        "client_msg_id": "tmp_cross_1",
                        "thread_id": thread_a,
                        "text": "Injected into Alice's thread",
                    },
                }
            )
            err_send = ws_b.receive_json()
            assert err_send["type"] == "error"
            assert err_send["payload"]["code"] == "FORBIDDEN"

            # Verify no injected message landed in thread_a
            msgs_a = ho_a_client.get(f"/api/v1/messaging/threads/{thread_a}/messages").json()["messages"]
            assert all("Injected" not in (m.get("text") or "") for m in msgs_a)

            # 4b. Homeowner B tries to mark Homeowner A's thread as read -> FORBIDDEN
            ws_b.send_json(
                {
                    "id": "evt_cross_read",
                    "type": "message.read",
                    "ts": now_ts,
                    "payload": {
                        "thread_id": thread_a,
                        "last_read_message_id": msgs_a[-1]["message_id"],
                    },
                }
            )
            err_read = ws_b.receive_json()
            assert err_read["type"] == "error"
            assert err_read["payload"]["code"] == "FORBIDDEN"

            # 4c. Homeowner B tries to attach Homeowner A's media to Homeowner B's own thread -> FORBIDDEN
            ws_b.send_json(
                {
                    "id": "evt_cross_media",
                    "type": "message.send",
                    "ts": now_ts,
                    "payload": {
                        "client_msg_id": "tmp_cross_media",
                        "thread_id": thread_b,
                        "text": "Steal Alice media",
                        "attachments": [{"media_id": media_a_id}],
                    },
                }
            )
            err_media = ws_b.receive_json()
            assert err_media["type"] == "error"
            assert err_media["payload"]["code"] == "FORBIDDEN"

            # 4d. Homeowner B tries to hijack UNBOUND backoffice media by attaching it to thread_b -> FORBIDDEN
            ws_b.send_json(
                {
                    "id": "evt_unbound_media",
                    "type": "message.send",
                    "ts": now_ts,
                    "payload": {
                        "client_msg_id": "tmp_unbound_media",
                        "thread_id": thread_b,
                        "text": "Hijack unbound media",
                        "attachments": [{"media_id": unbound_media_id}],
                    },
                }
            )
            err_unbound = ws_b.receive_json()
            assert err_unbound["type"] == "error"
            assert err_unbound["payload"]["code"] == "FORBIDDEN"

        # Verify unbound media was NOT rebound to thread_b and remains inaccessible to Homeowner B
        unbound_rec = app.state.container.store.get_media_record(unbound_media_id)
        assert unbound_rec is not None
        assert unbound_rec.thread_id is None
        assert unbound_rec.installation_id is None
        assert ho_b_client.get(f"/api/v1/media/{unbound_media_id}").status_code == 403

        # 5. Legitimate Homeowner A attaching own bound media to own thread still succeeds
        with ho_a_client.websocket_connect(reg_a["ws_url"]) as ws_a:
            assert ws_a.receive_json()["type"] == "session.connected"
            ws_a.send_json(
                {
                    "id": "evt_legit_media",
                    "type": "message.send",
                    "ts": now_ts,
                    "payload": {
                        "client_msg_id": "tmp_legit_1",
                        "thread_id": thread_a,
                        "text": "My meter photo",
                        "attachments": [{"media_id": media_a_id}],
                    },
                }
            )
            ack = ws_a.receive_json()
            assert ack["type"] == "message.ack"
            assert ack["payload"]["thread_id"] == thread_a
