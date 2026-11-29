"""Tests for phone-only user accounts, Vonage Verify API v2 SMS 2FA, and backoffice route auth."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import normalize_e164_phone
from app.services.vonage_verify import (
    VerifyConfigError,
    VerifyExpiredError,
    VerifyInvalidCodeError,
    VerifyInvalidPhoneError,
    VerifyRateLimitError,
    VonageVerifyService,
)


class StubVerifyProvider:
    """In-memory Vonage Verify v2 stand-in for deterministic auth flow testing."""

    def __init__(self, *, expected_code: str = "123456") -> None:
        self.expected_code = expected_code
        self.started: list[str] = []
        self.cancelled: list[str] = []
        self.checked: list[tuple[str, str]] = []
        self._active_requests: dict[str, str] = {}
        self._seq = 0
        self.fail_next_check_with: Exception | None = None

    async def start_verification(self, phone_e164: str) -> str:
        self._seq += 1
        req_id = f"vonage_req_{self._seq}"
        self.started.append(phone_e164)
        self._active_requests[req_id] = phone_e164
        return req_id

    async def check_verification(self, request_id: str, code: str) -> bool:
        self.checked.append((request_id, code))
        if self.fail_next_check_with is not None:
            exc = self.fail_next_check_with
            self.fail_next_check_with = None
            raise exc
        if request_id not in self._active_requests:
            raise VerifyExpiredError("Request expired or unknown.")
        if code != self.expected_code:
            raise VerifyInvalidCodeError("Incorrect verification code. Please try again.")
        del self._active_requests[request_id]
        return True

    async def cancel_verification(self, request_id: str) -> None:
        self.cancelled.append(request_id)
        self._active_requests.pop(request_id, None)


def _auth_settings(
    tmp_path: Path,
    *,
    cooldown_s: int = 30,
    max_per_window: int = 5,
    ttl_hours: int = 168,
    backoffice_allowed_phones: tuple[str, ...] = (
        "+4915123456789",
        "+491701112233",
        "+4915100099900",
    ),
) -> Settings:
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=True,
        auth_otp_cooldown_seconds=cooldown_s,
        auth_otp_max_per_window=max_per_window,
        auth_session_ttl_hours=ttl_hours,
        backoffice_allowed_phones=backoffice_allowed_phones,
    )


def test_normalize_e164_phone_validation() -> None:
    assert normalize_e164_phone("+49 151-2345 6789") == "+4915123456789"
    assert normalize_e164_phone("0049 151 2345 6789") == "+4915123456789"
    assert normalize_e164_phone("4915123456789") == "+4915123456789"

    for bad in ("", "1234", "+0123456789", "abc", "+491234567890123456"):
        with pytest.raises(ValueError):
            normalize_e164_phone(bad)


def test_vonage_verify_v2_http_contract_and_error_mapping() -> None:
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.method == "POST" and request.url.path == "/v2/verify":
            body = json.loads(request.content.decode("utf-8"))
            if body["workflow"][0]["to"] == "4999999999":
                return httpx.Response(422, json={"detail": "Invalid number"})
            if body["workflow"][0]["to"] == "4988888888":
                return httpx.Response(409, json={"detail": "Concurrent verification"})
            return httpx.Response(202, json={"request_id": "req-abc-123"})
        if request.method == "POST" and request.url.path == "/v2/verify/req-abc-123":
            body = json.loads(request.content.decode("utf-8"))
            if body["code"] == "654321":
                return httpx.Response(200, json={"request_id": "req-abc-123", "status": "completed"})
            if body["code"] == "000000":
                return httpx.Response(400, json={"detail": "The code provided does not match"})
            if body["code"] == "999999":
                return httpx.Response(410, json={"detail": "Too many attempts"})
        if request.method == "DELETE" and request.url.path == "/v2/verify/req-abc-123":
            return httpx.Response(204)
        return httpx.Response(404, json={"detail": "Not found"})

    service = VonageVerifyService(
        api_key="my_key",
        api_secret="my_secret",
        brand="SiteCheck",
        base_url="https://api.nexmo.com/v2/verify",
        transport=httpx.MockTransport(handler),
    )

    async def _run() -> None:
        req_id = await service.start_verification("+4915123456789")
        assert req_id == "req-abc-123"

        # Verify HTTP Basic Auth header & E.164 digits without '+'
        start_req = seen_requests[0]
        expected_auth = "Basic " + base64.b64encode(b"my_key:my_secret").decode("ascii")
        assert start_req.headers["authorization"] == expected_auth
        payload = json.loads(start_req.content.decode("utf-8"))
        assert payload["brand"] == "SiteCheck"
        assert payload["workflow"] == [{"channel": "sms", "to": "4915123456789"}]

        assert await service.check_verification("req-abc-123", "654321") is True

        with pytest.raises(VerifyInvalidCodeError):
            await service.check_verification("req-abc-123", "000000")

        with pytest.raises(VerifyExpiredError):
            await service.check_verification("req-abc-123", "999999")

        with pytest.raises(VerifyInvalidPhoneError):
            await service.start_verification("+4999999999")

        with pytest.raises(VerifyRateLimitError):
            await service.start_verification("+4988888888")

        await service.cancel_verification("req-abc-123")

        missing_creds = VonageVerifyService(api_key=None, api_secret=None)
        with pytest.raises(VerifyConfigError):
            await missing_creds.start_verification("+4915123456789")

    asyncio.run(_run())


def test_phone_only_vonage_2fa_full_flow_and_route_protection(tmp_path: Path) -> None:
    stub = StubVerifyProvider(expected_code="246810")
    app = create_app(
        settings=_auth_settings(tmp_path, cooldown_s=0),
        property_service=None,
        verify_service=stub,
    )

    with TestClient(app) as client:
        # 1. Unauthenticated requests to backoffice routes & WS are rejected
        assert client.get("/api/v1/audits").status_code == 401
        assert client.get("/api/v1/messaging/online-phones").status_code == 401
        assert client.get("/api/v1/scenes3d/config").status_code == 401
        assert client.get("/api/v1/auth/me").status_code == 401

        with client.websocket_connect("/ws/platform") as ws_unauth:
            err = ws_unauth.receive_json()
            assert err["type"] == "error"
            assert err["payload"]["code"] == "UNAUTHORIZED"

        # Invalid phone rejected with 422
        bad_phone = client.post("/api/v1/auth/otp/start", json={"phone_number": "123"})
        assert bad_phone.status_code == 422

        # 2. Start OTP challenge
        start_res = client.post(
            "/api/v1/auth/otp/start",
            json={"phone_number": "+49 151 2345 6789"},
        )
        assert start_res.status_code == 200, start_res.text
        challenge = start_res.json()
        assert challenge["phone_number"] == "+4915123456789"
        assert challenge["channel"] == "sms"
        assert stub.started == ["+4915123456789"]

        # 3. Wrong OTP fails with 401 and does not create a user account
        wrong_res = client.post(
            "/api/v1/auth/otp/verify",
            json={
                "challenge_id": challenge["challenge_id"],
                "phone_number": "+4915123456789",
                "code": "111111",
            },
        )
        assert wrong_res.status_code == 401

        # 4. Correct OTP creates phone-only account & returns bearer token
        verify_res = client.post(
            "/api/v1/auth/otp/verify",
            json={
                "challenge_id": challenge["challenge_id"],
                "phone_number": "+49 151 2345 6789",
                "code": "246810",
            },
        )
        assert verify_res.status_code == 200, verify_res.text
        session_data = verify_res.json()
        assert session_data["is_new_account"] is True
        assert session_data["token_type"] == "bearer"
        assert session_data["user"]["phone_number"] == "+4915123456789"
        token = session_data["access_token"]
        user_id = session_data["user"]["user_id"]
        assert token.startswith("usr_")

        # Ensure raw token is NOT stored in plaintext in SQLite (hashed only)
        raw_rows = app.state.container.store._conn.execute(
            "SELECT token_hash FROM user_sessions"
        ).fetchall()
        assert len(raw_rows) == 1
        assert raw_rows[0]["token_hash"] != token

        # 5. Replay of already-verified challenge is rejected (409)
        replay_res = client.post(
            "/api/v1/auth/otp/verify",
            json={
                "challenge_id": challenge["challenge_id"],
                "phone_number": "+4915123456789",
                "code": "246810",
            },
        )
        assert replay_res.status_code == 409

        # 6. Authenticated requests succeed across REST & WS
        headers = {"Authorization": f"Bearer {token}"}
        me_res = client.get("/api/v1/auth/me", headers=headers)
        assert me_res.status_code == 200
        assert me_res.json()["user"]["user_id"] == user_id
        assert me_res.json()["user"]["phone_number"] == "+4915123456789"

        assert client.get("/api/v1/audits", headers=headers).status_code == 200
        assert client.get("/api/v1/messaging/online-phones", headers=headers).status_code == 200
        assert client.get("/api/v1/scenes3d/config", headers=headers).status_code == 200

        with client.websocket_connect(f"/ws/platform?token={token}") as ws_auth:
            ws_auth.send_json({"type": "ping"})
            pong = ws_auth.receive_json()
            assert pong["type"] == "pong"

        # HttpOnly session cookie set by /otp/verify authenticates REST & WS without ?token= in URL
        assert "rsc_session=" in verify_res.headers.get("set-cookie", "")
        assert "httponly" in verify_res.headers.get("set-cookie", "").lower()
        assert client.get("/api/v1/scenes3d/config").status_code == 200
        with client.websocket_connect("/ws/platform") as ws_cookie_auth:
            ws_cookie_auth.send_json({"type": "ping"})
            pong_cookie = ws_cookie_auth.receive_json()
            assert pong_cookie["type"] == "pong"

        # 7. Returning login reuses same user_id with is_new_account=False
        start_2 = client.post(
            "/api/v1/auth/otp/start", json={"phone_number": "+4915123456789"}
        ).json()
        verify_2 = client.post(
            "/api/v1/auth/otp/verify",
            json={
                "challenge_id": start_2["challenge_id"],
                "phone_number": "+4915123456789",
                "code": "246810",
            },
        )
        assert verify_2.status_code == 200
        assert verify_2.json()["is_new_account"] is False
        assert verify_2.json()["user"]["user_id"] == user_id
        token_2 = verify_2.json()["access_token"]

        # 8. Logout revokes only token 1, keeping token 2 valid
        logout_res = client.post("/api/v1/auth/logout", headers=headers)
        assert logout_res.status_code == 200
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
        assert client.get("/api/v1/audits", headers=headers).status_code == 401
        assert (
            client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_2}"}).status_code
            == 200
        )


def test_otp_cooldown_rate_limit_and_homeowner_audit_creation(tmp_path: Path) -> None:
    stub = StubVerifyProvider(expected_code="123456")
    app = create_app(
        settings=_auth_settings(tmp_path, cooldown_s=30, max_per_window=2),
        property_service=None,
        verify_service=stub,
    )

    with TestClient(app) as client:
        # First OTP start succeeds
        r1 = client.post("/api/v1/auth/otp/start", json={"phone_number": "+491701112233"})
        assert r1.status_code == 200

        # Immediate resend hits 30s cooldown (429)
        r2 = client.post("/api/v1/auth/otp/start", json={"phone_number": "+491701112233"})
        assert r2.status_code == 429
        assert "retry-after" in r2.headers

        # Homeowner demo audit creation works with valid X-Homeowner-Token, rejected without it
        audit_payload = {
            "homeowner_phone": "+491709998877",
            "address": "Birkenweg 14, Berlin",
            "enrich_property": False,
        }
        assert client.post("/api/v1/audits", json=audit_payload).status_code == 401

        reg = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+491709998877", "display_name": "Fam. Becker"},
        ).json()
        # Wrong homeowner token rejected
        assert (
            client.post(
                "/api/v1/audits",
                json=audit_payload,
                headers={"X-Homeowner-Token": "wrong_tok"},
            ).status_code
            == 401
        )
        # Valid matching homeowner token accepted
        created = client.post(
            "/api/v1/audits",
            json=audit_payload,
            headers={"X-Homeowner-Token": reg["session_token"]},
        )
        assert created.status_code == 201, created.text


def test_otp_attempt_lockout_cooldown_non_pending_ip_limit_and_atomic_verify(tmp_path: Path) -> None:
    stub = StubVerifyProvider(expected_code="246810")
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=True,
        auth_otp_cooldown_seconds=30,
        auth_otp_max_per_window=5,
        auth_otp_max_attempts=2,
        auth_otp_max_per_ip_window=2,
        backoffice_allowed_phones=(
            "+4915111110001",
            "+4915111110002",
            "+4915111110003",
        ),
    )
    app = create_app(settings=settings, property_service=None, verify_service=stub)

    with TestClient(app) as client:
        # 1. Start OTP and exhaust max_attempts=2 -> challenge becomes locked (429)
        s1 = client.post("/api/v1/auth/otp/start", json={"phone_number": "+4915111110001"})
        assert s1.status_code == 200
        chl1 = s1.json()["challenge_id"]

        bad1 = client.post(
            "/api/v1/auth/otp/verify",
            json={"challenge_id": chl1, "phone_number": "+4915111110001", "code": "000000"},
        )
        assert bad1.status_code == 401

        bad2 = client.post(
            "/api/v1/auth/otp/verify",
            json={"challenge_id": chl1, "phone_number": "+4915111110001", "code": "000000"},
        )
        assert bad2.status_code == 429

        # Even the right code is now rejected because the challenge is locked
        after_lock = client.post(
            "/api/v1/auth/otp/verify",
            json={"challenge_id": chl1, "phone_number": "+4915111110001", "code": "246810"},
        )
        assert after_lock.status_code == 429

        # 2. Cooldown still applies even though latest challenge is now 'locked' (not 'pending')
        resend_locked = client.post(
            "/api/v1/auth/otp/start", json={"phone_number": "+4915111110001"}
        )
        assert resend_locked.status_code == 429

        # 3. Per-IP rate limit blocks SMS pumping across distinct phone numbers (limit=2)
        s2 = client.post("/api/v1/auth/otp/start", json={"phone_number": "+4915111110002"})
        assert s2.status_code == 200
        s3 = client.post("/api/v1/auth/otp/start", json={"phone_number": "+4915111110003"})
        assert s3.status_code == 429
        assert "retry-after" in s3.headers

        # 4. Atomic claim prevents concurrent verify races on a single challenge
        chl2 = s2.json()["challenge_id"]
        outcome1, rec1 = app.state.container.store.claim_otp_challenge_for_verify(
            chl2, "+4915111110002", max_attempts=2
        )
        outcome2, _rec2 = app.state.container.store.claim_otp_challenge_for_verify(
            chl2, "+4915111110002", max_attempts=2
        )
        assert outcome1 == "ok" and rec1 is not None
        assert outcome2 == "already_used"


def test_voice_media_and_thread_routes_require_auth_and_scope(tmp_path: Path) -> None:
    """F-03: Voice, media, and thread endpoints reject unauthenticated & cross-homeowner callers."""
    stub = StubVerifyProvider(expected_code="135790")
    app = create_app(
        settings=_auth_settings(tmp_path, cooldown_s=0),
        property_service=None,
        verify_service=stub,
    )

    # Login backoffice user on one client, register two homeowners on separate cookie jars
    with TestClient(app) as bo_client, TestClient(app) as ho_a_client, TestClient(app) as ho_b_client, TestClient(app) as anon_client:
        s = bo_client.post("/api/v1/auth/otp/start", json={"phone_number": "+4915100099900"}).json()
        v = bo_client.post(
            "/api/v1/auth/otp/verify",
            json={"challenge_id": s["challenge_id"], "phone_number": "+4915100099900", "code": "135790"},
        ).json()
        bo_headers = {"Authorization": f"Bearer {v['access_token']}"}

        reg_a = ho_a_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100011111", "display_name": "Homeowner A"},
        )
        assert reg_a.status_code == 200
        assert "rsc_homeowner_session" in reg_a.cookies
        tok_a = reg_a.json()["session_token"]

        reg_b = ho_b_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100022222", "display_name": "Homeowner B"},
        )
        assert reg_b.status_code == 200
        tok_b = reg_b.json()["session_token"]

        audit_a = bo_client.post(
            "/api/v1/audits",
            headers=bo_headers,
            json={"homeowner_phone": "+4915100011111", "address": "Allee 1, Berlin"},
        ).json()
        audit_b = bo_client.post(
            "/api/v1/audits",
            headers=bo_headers,
            json={"homeowner_phone": "+4915100022222", "address": "Allee 2, Berlin"},
        ).json()

        # Homeowner A uploads an image & voice memo to own thread
        tiny_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
            b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        up_a = ho_a_client.post(
            "/api/v1/media/upload",
            data={"thread_id": audit_a["thread_id"]},
            files={"file": ("photo.png", tiny_png, "image/png")},
        )
        assert up_a.status_code == 200, up_a.text
        media_a_id = up_a.json()["media_id"]

        # Own media returns private Cache-Control
        get_a = ho_a_client.get(f"/api/v1/media/{media_a_id}")
        assert get_a.status_code == 200
        assert "private" in get_a.headers.get("cache-control", "").lower()

        # Unauthenticated caller is blocked (401) everywhere
        assert anon_client.get("/api/v1/voice/transcriptions").status_code == 401
        assert anon_client.get(f"/api/v1/audits/{audit_a['audit_id']}/transcriptions").status_code == 401
        assert anon_client.get(f"/api/v1/messaging/threads/{audit_a['thread_id']}/messages").status_code == 401
        assert anon_client.get(f"/api/v1/messaging/threads/{audit_a['thread_id']}/transcriptions").status_code == 401
        assert anon_client.get(f"/api/v1/media/{media_a_id}").status_code == 401
        assert anon_client.get(f"/api/v1/media/{media_a_id}/thumbnail").status_code == 401
        assert (
            anon_client.post(
                "/api/v1/media/upload",
                files={"file": ("x.png", tiny_png, "image/png")},
            ).status_code
            == 401
        )
        assert (
            anon_client.post(
                "/api/v1/voice/memos",
                data={"thread_id": audit_a["thread_id"], "send_message": "true"},
                files={"file": ("v.wav", b"RIFF....WAVE", "audio/wav")},
            ).status_code
            == 401
        )
        assert anon_client.post(f"/api/v1/voice/memos/{media_a_id}/transcribe").status_code == 401

        # Homeowner B cannot access backoffice-only transcript dumps (401) or Homeowner A's resources (403)
        assert ho_b_client.get("/api/v1/voice/transcriptions").status_code == 401
        assert ho_b_client.get(f"/api/v1/audits/{audit_a['audit_id']}/transcriptions").status_code == 401
        assert ho_b_client.get(f"/api/v1/messaging/threads/{audit_a['thread_id']}/messages").status_code == 403
        assert ho_b_client.get(f"/api/v1/messaging/threads/{audit_a['thread_id']}/transcriptions").status_code == 403
        assert ho_b_client.get(f"/api/v1/media/{media_a_id}").status_code == 403
        assert (
            ho_b_client.post(
                "/api/v1/media/upload",
                data={"thread_id": audit_a["thread_id"]},
                files={"file": ("spoof.png", tiny_png, "image/png")},
            ).status_code
            == 403
        )
        assert (
            ho_b_client.post(
                "/api/v1/voice/memos",
                data={"thread_id": audit_a["thread_id"], "send_message": "true", "auto_transcribe": "false"},
                files={"file": ("spoof.wav", b"RIFF....WAVE", "audio/wav")},
            ).status_code
            == 403
        )

        # Homeowner A can access own messages via X-Homeowner-Token header (even without cookie)
        hdr_res = anon_client.get(
            f"/api/v1/messaging/threads/{audit_a['thread_id']}/messages",
            headers={"X-Homeowner-Token": tok_a},
        )
        assert hdr_res.status_code == 200
        assert (
            anon_client.get(
                f"/api/v1/messaging/threads/{audit_a['thread_id']}/messages",
                headers={"X-Homeowner-Token": tok_b},
            ).status_code
            == 403
        )

        # Backoffice user can access all of them cleanly
        assert bo_client.get("/api/v1/voice/transcriptions", headers=bo_headers).status_code == 200
        assert bo_client.get(f"/api/v1/audits/{audit_a['audit_id']}/transcriptions", headers=bo_headers).status_code == 200
        assert bo_client.get(f"/api/v1/media/{media_a_id}", headers=bo_headers).status_code == 200
        assert bo_client.get(f"/api/v1/messaging/threads/{audit_b['thread_id']}/messages", headers=bo_headers).status_code == 200
