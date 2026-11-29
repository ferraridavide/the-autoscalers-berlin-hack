"""Security regression tests for fail-closed backoffice authorization (OTP & session authz)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.config import DEMO_BACKOFFICE_PHONE, Settings, parse_backoffice_allowed_phones
from app.deps import (
    AUTH_COOKIE_NAME,
    AppContainer,
    is_backoffice_user,
    is_phone_allowlisted_for_backoffice,
    require_backoffice_user,
    require_backoffice_user_or_query_token,
)
from app.main import create_app
from app.models import utc_now
from app.services.vonage_verify import VerifyExpiredError, VerifyInvalidCodeError


class _StubVerifyProvider:
    def __init__(self, expected_code: str = "246810") -> None:
        self.expected_code = expected_code
        self.started: list[str] = []
        self.checked: list[tuple[str, str]] = []
        self._active: dict[str, str] = {}
        self._seq = 0

    async def start_verification(self, phone_e164: str) -> str:
        self._seq += 1
        req_id = f"sec_req_{self._seq}"
        self.started.append(phone_e164)
        self._active[req_id] = phone_e164
        return req_id

    async def check_verification(self, request_id: str, code: str) -> bool:
        self.checked.append((request_id, code))
        if request_id not in self._active:
            raise VerifyExpiredError("Verification expired.")
        if code != self.expected_code:
            raise VerifyInvalidCodeError("Incorrect verification code.")
        del self._active[request_id]
        return True

    async def cancel_verification(self, request_id: str) -> None:
        self._active.pop(request_id, None)


def _settings(
    tmp_path: Path,
    *,
    allowed_phones: tuple[str, ...] = (),
    demo_auth_skip_enabled: bool = True,
) -> Settings:
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=True,
        demo_auth_skip_enabled=demo_auth_skip_enabled,
        auth_otp_cooldown_seconds=0,
        backoffice_allowed_phones=allowed_phones,
    )


def _tiny_png() -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
        b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def test_parse_allowlist_fail_closed_and_normalizes_e164(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Default / empty / wildcard / malformed entries fail closed to empty tuple
    assert parse_backoffice_allowed_phones("") == ()
    assert parse_backoffice_allowed_phones("*, +49*, not-a-phone, 123") == ()

    monkeypatch.setenv("RSC_BACKOFFICE_ALLOWED_PHONES", "*")
    wildcard_settings = Settings.from_env(data_dir=tmp_path)
    assert wildcard_settings.backoffice_allowed_phones == ()
    assert not is_phone_allowlisted_for_backoffice("+4915123456789", wildcard_settings)

    # Valid entries are normalized to E.164 and deduplicated while ignoring wildcards/junk
    monkeypatch.setenv(
        "RSC_BACKOFFICE_ALLOWED_PHONES",
        "+49 151-0000 0001, *, 0049 151 0000 0002; invalid\n+4915100000001",
    )
    env_settings = Settings.from_env(data_dir=tmp_path)
    assert env_settings.backoffice_allowed_phones == ("+4915100000001", "+4915100000002")
    assert is_phone_allowlisted_for_backoffice("+49 151 0000 0001", env_settings)
    assert is_phone_allowlisted_for_backoffice("+4915100000002", env_settings)
    assert not is_phone_allowlisted_for_backoffice("+4915199999999", env_settings)


def test_arbitrary_phone_blocked_from_otp_login_when_allowlist_empty(tmp_path: Path) -> None:
    stub = _StubVerifyProvider(expected_code="246810")
    app = create_app(
        settings=_settings(tmp_path, allowed_phones=()),
        property_service=None,
        verify_service=stub,
    )

    with TestClient(app) as client:
        # 1. Arbitrary phone cannot start OTP (403) and must never invoke Vonage Verify
        start_res = client.post(
            "/api/v1/auth/otp/start",
            json={"phone_number": "+4915199999999"},
        )
        assert start_res.status_code == 403
        assert stub.started == []

        # 2. Even if an OTP challenge row already exists in SQLite, /otp/verify refuses with 403
        challenge = app.state.container.store.create_otp_challenge(
            phone_number="+4915199999999",
            vonage_request_id="preexisting_req",
            expires_at=utc_now() + timedelta(minutes=5),
        )
        verify_res = client.post(
            "/api/v1/auth/otp/verify",
            json={
                "challenge_id": challenge.challenge_id,
                "phone_number": "+4915199999999",
                "code": "246810",
            },
        )
        assert verify_res.status_code == 403
        assert stub.checked == []


def test_non_allowlisted_user_session_denied_across_all_backoffice_gates(tmp_path: Path) -> None:
    """Even if a UserRecord + UserSessionRecord exists in DB for an unauthorized phone,
    every backoffice REST, query-token, shared, and WebSocket gate must deny authority."""
    stub = _StubVerifyProvider(expected_code="246810")
    allowed_phone = "+4915100000001"
    attacker_phone = "+4915199999999"
    app = create_app(
        settings=_settings(tmp_path, allowed_phones=(allowed_phone,)),
        property_service=None,
        verify_service=stub,
    )

    with (
        TestClient(app) as admin_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
        TestClient(app) as attacker_client,
    ):
        # Allowlisted operator logs in via OTP
        s = admin_client.post("/api/v1/auth/otp/start", json={"phone_number": "+49 151 0000 0001"})
        assert s.status_code == 200, s.text
        v = admin_client.post(
            "/api/v1/auth/otp/verify",
            json={
                "challenge_id": s.json()["challenge_id"],
                "phone_number": allowed_phone,
                "code": "246810",
            },
        )
        assert v.status_code == 200, v.text
        admin_token = v.json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        # Register two homeowners and create an audit + media for Homeowner A
        reg_a = ho_a_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100011111", "display_name": "Homeowner A"},
        )
        assert reg_a.status_code == 200
        tok_a = reg_a.json()["session_token"]

        reg_b = ho_b_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100022222", "display_name": "Homeowner B"},
        )
        assert reg_b.status_code == 200
        tok_b = reg_b.json()["session_token"]

        audit_a = admin_client.post(
            "/api/v1/audits",
            headers=admin_headers,
            json={"homeowner_phone": "+4915100011111", "address": "Allee 1, Berlin"},
        )
        assert audit_a.status_code == 201, audit_a.text
        audit_a_body = audit_a.json()

        up_a = ho_a_client.post(
            "/api/v1/media/upload",
            data={"thread_id": audit_a_body["thread_id"]},
            files={"file": ("photo.png", _tiny_png(), "image/png")},
        )
        assert up_a.status_code == 200, up_a.text
        media_a_id = up_a.json()["media_id"]

        # Attacker phone cannot log in via OTP at all
        assert (
            attacker_client.post("/api/v1/auth/otp/start", json={"phone_number": attacker_phone}).status_code
            == 403
        )

        # Simulate a pre-existing or externally provisioned DB user + session for attacker_phone
        store = app.state.container.store
        attacker_user, _ = store.upsert_user_on_login(attacker_phone)
        attacker_token, _ = store.create_user_session(attacker_user.user_id)
        attacker_headers = {"Authorization": f"Bearer {attacker_token}"}

        # 1. /auth/me denies non-backoffice user (403)
        assert attacker_client.get("/api/v1/auth/me", headers=attacker_headers).status_code == 403

        # 2. require_backoffice_user routes all return 403 Forbidden
        for path in (
            "/api/v1/audits",
            f"/api/v1/audits/{audit_a_body['audit_id']}",
            f"/api/v1/audits/{audit_a_body['audit_id']}/export",
            "/api/v1/messaging/online-phones",
            "/api/v1/scenes3d/config",
            "/api/v1/telemetry/overview",
            "/api/v1/export-api/keys",
            "/api/v1/voice/transcriptions",
            "/api/v1/health/details",
        ):
            res = attacker_client.get(path, headers=attacker_headers)
            assert res.status_code == 403, f"Expected 403 on GET {path}, got {res.status_code}"

        # Non-backoffice user session cannot create audits via POST /api/v1/audits (403)
        create_denied = attacker_client.post(
            "/api/v1/audits",
            headers=attacker_headers,
            json={"homeowner_phone": "+4915100011111", "address": "Injected 99, Berlin"},
        )
        assert create_denied.status_code == 403

        # 3. require_backoffice_user_or_query_token returns 403 (both header & ?token=)
        assert (
            attacker_client.get(
                f"/api/v1/scenes3d/jobs/job_missing/events?token={attacker_token}"
            ).status_code
            == 403
        )
        assert (
            attacker_client.get(
                "/api/v1/scenes3d/jobs/job_missing/asset/scene.spz",
                headers=attacker_headers,
            ).status_code
            == 403
        )

        # 4. require_backoffice_or_homeowner does NOT elevate attacker to backoffice (403)
        assert (
            attacker_client.get(f"/api/v1/media/{media_a_id}", headers=attacker_headers).status_code
            == 403
        )
        assert (
            attacker_client.get(
                f"/api/v1/messaging/threads/{audit_a_body['thread_id']}/messages",
                headers=attacker_headers,
            ).status_code
            == 403
        )

        # 5. Combining non-backoffice user bearer + Homeowner B token still enforces Homeowner B scope (403 on A)
        assert (
            attacker_client.get(
                f"/api/v1/media/{media_a_id}",
                headers={**attacker_headers, "X-Homeowner-Token": tok_b},
            ).status_code
            == 403
        )
        # Combining non-backoffice user bearer + Homeowner A token allows only Homeowner A's own resource
        assert (
            attacker_client.get(
                f"/api/v1/media/{media_a_id}",
                headers={**attacker_headers, "X-Homeowner-Token": tok_a},
            ).status_code
            == 200
        )

        # 6. /ws/platform rejects non-backoffice session via ?token=, Authorization header, and cookie
        with attacker_client.websocket_connect(f"/ws/platform?token={attacker_token}") as ws_q:
            frame = ws_q.receive_json()
            assert frame["type"] == "error"
            assert frame["payload"]["code"] == "UNAUTHORIZED"

        with attacker_client.websocket_connect("/ws/platform", headers=attacker_headers) as ws_h:
            frame = ws_h.receive_json()
            assert frame["type"] == "error"
            assert frame["payload"]["code"] == "UNAUTHORIZED"

        attacker_client.cookies.set("rsc_session", attacker_token)
        with attacker_client.websocket_connect("/ws/platform") as ws_c:
            frame = ws_c.receive_json()
            assert frame["type"] == "error"
            assert frame["payload"]["code"] == "UNAUTHORIZED"
        attacker_client.cookies.clear()

        # 7. Non-backoffice user can still cleanly revoke their session via /auth/logout
        logout_res = attacker_client.post("/api/v1/auth/logout", headers=attacker_headers)
        assert logout_res.status_code == 200
        assert attacker_client.get("/api/v1/audits", headers=attacker_headers).status_code == 401

        # 8. Authorized backoffice operator continues to succeed across REST & WS
        assert admin_client.get("/api/v1/auth/me", headers=admin_headers).status_code == 200
        assert admin_client.get("/api/v1/audits", headers=admin_headers).status_code == 200
        assert admin_client.get(f"/api/v1/media/{media_a_id}", headers=admin_headers).status_code == 200
        with admin_client.websocket_connect("/ws/platform", headers=admin_headers) as ws_ok:
            ws_ok.send_json({"type": "ping"})
            assert ws_ok.receive_json()["type"] == "pong"


def test_removing_phone_from_allowlist_immediately_revokes_backoffice_authority(
    tmp_path: Path,
) -> None:
    operator_phone = "+4915100000001"
    stub = _StubVerifyProvider(expected_code="246810")

    # Session issued while operator_phone is allowlisted
    app1 = create_app(
        settings=_settings(tmp_path, allowed_phones=(operator_phone,)),
        property_service=None,
        verify_service=stub,
    )
    with TestClient(app1) as client1:
        s = client1.post("/api/v1/auth/otp/start", json={"phone_number": operator_phone}).json()
        v = client1.post(
            "/api/v1/auth/otp/verify",
            json={"challenge_id": s["challenge_id"], "phone_number": operator_phone, "code": "246810"},
        ).json()
        token = v["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert client1.get("/api/v1/audits", headers=headers).status_code == 200

    # Restart app against the same DB with operator_phone removed from allowlist
    app2 = create_app(
        settings=_settings(tmp_path, allowed_phones=("+4915100000099",)),
        property_service=None,
        verify_service=stub,
    )
    with TestClient(app2) as client2:
        headers = {"Authorization": f"Bearer {token}"}
        assert client2.get("/api/v1/audits", headers=headers).status_code == 403
        assert client2.get("/api/v1/auth/me", headers=headers).status_code == 403
        with client2.websocket_connect("/ws/platform", headers=headers) as ws:
            frame = ws.receive_json()
            assert frame["type"] == "error"
            assert frame["payload"]["code"] == "UNAUTHORIZED"


def test_is_backoffice_user_respects_role_attribute_when_present(tmp_path: Path) -> None:
    settings = _settings(tmp_path, allowed_phones=("+4915100000001",))

    @dataclass(frozen=True)
    class _RoleUser:
        user_id: str
        phone_number: str
        created_at: datetime
        updated_at: datetime
        last_login_at: datetime | None
        role: str

    now = utc_now()
    user_role = _RoleUser("u1", "+4915100000001", now, now, now, role="user")
    backoffice_role = _RoleUser("u2", "+4915100000001", now, now, now, role="backoffice")
    admin_role = _RoleUser("u3", "+4915100000001", now, now, now, role="admin")
    unlisted_admin = _RoleUser("u4", "+4915199999999", now, now, now, role="admin")

    assert is_backoffice_user(user_role, settings) is False  # type: ignore[arg-type]
    assert is_backoffice_user(backoffice_role, settings) is True  # type: ignore[arg-type]
    assert is_backoffice_user(admin_role, settings) is True  # type: ignore[arg-type]
    assert is_backoffice_user(unlisted_admin, settings) is False  # type: ignore[arg-type]


def test_demo_login_enabled_grants_session_and_revokes_on_logout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RSC_DEMO_AUTH_SKIP", raising=False)
    assert Settings.from_env(data_dir=tmp_path).demo_auth_skip_enabled is True
    for disabled_val in ("0", "false", "FALSE", "no", "No"):
        monkeypatch.setenv("RSC_DEMO_AUTH_SKIP", disabled_val)
        assert Settings.from_env(data_dir=tmp_path).demo_auth_skip_enabled is False

    stub = _StubVerifyProvider(expected_code="246810")
    app = create_app(
        settings=_settings(tmp_path, allowed_phones=(), demo_auth_skip_enabled=True),
        property_service=None,
        verify_service=stub,
    )

    with TestClient(app) as client, TestClient(app) as attacker_client:
        # 1. POST /api/v1/auth/demo-login works with no body and matches /otp/verify response shape
        res = client.post("/api/v1/auth/demo-login")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["token_type"] == "bearer"
        assert body["access_token"].startswith("usr_")
        assert body["expires_at"]
        assert body["is_new_account"] is True
        assert body["user"]["phone_number"] == DEMO_BACKOFFICE_PHONE
        assert "rsc_session=" in res.headers.get("set-cookie", "")
        assert "httponly" in res.headers.get("set-cookie", "").lower()

        token = body["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 2. Demo session grants access to /auth/me, backoffice REST, and /ws/platform
        me_res = client.get("/api/v1/auth/me", headers=headers)
        assert me_res.status_code == 200
        assert me_res.json()["user"]["phone_number"] == DEMO_BACKOFFICE_PHONE
        assert client.get("/api/v1/audits", headers=headers).status_code == 200
        with client.websocket_connect("/ws/platform", headers=headers) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

        # 3. Also accepts empty JSON `{}` on repeat login (is_new_account=False)
        res2 = client.post("/api/v1/auth/demo-login", json={})
        assert res2.status_code == 200
        assert res2.json()["is_new_account"] is False

        # 4. Arbitrary phones are STILL 100% blocked on OTP login & direct DB sessions
        assert (
            attacker_client.post(
                "/api/v1/auth/otp/start", json={"phone_number": "+4915199999999"}
            ).status_code
            == 403
        )
        assert (
            attacker_client.post(
                "/api/v1/auth/otp/start", json={"phone_number": DEMO_BACKOFFICE_PHONE}
            ).status_code
            == 403
        )
        attacker_user, _ = app.state.container.store.upsert_user_on_login("+4915199999999")
        attacker_token, _ = app.state.container.store.create_user_session(attacker_user.user_id)
        attacker_headers = {"Authorization": f"Bearer {attacker_token}"}
        assert attacker_client.get("/api/v1/auth/me", headers=attacker_headers).status_code == 403
        assert attacker_client.get("/api/v1/audits", headers=attacker_headers).status_code == 403

        # 5. Logout revokes the demo session immediately
        logout_res = client.post("/api/v1/auth/logout", headers=headers)
        assert logout_res.status_code == 200
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
        assert client.get("/api/v1/audits", headers=headers).status_code == 401


def test_demo_login_disabled_blocks_endpoint_and_preexisting_demo_session(tmp_path: Path) -> None:
    stub = _StubVerifyProvider(expected_code="246810")

    # Create a demo session while demo_auth_skip_enabled=True
    app_enabled = create_app(
        settings=_settings(tmp_path, allowed_phones=(), demo_auth_skip_enabled=True),
        property_service=None,
        verify_service=stub,
    )
    with TestClient(app_enabled) as c1:
        demo_res = c1.post("/api/v1/auth/demo-login")
        assert demo_res.status_code == 200
        demo_token = demo_res.json()["access_token"]

    # Restart against same SQLite DB with demo_auth_skip_enabled=False
    app_disabled = create_app(
        settings=_settings(tmp_path, allowed_phones=(), demo_auth_skip_enabled=False),
        property_service=None,
        verify_service=stub,
    )
    with TestClient(app_disabled) as c2:
        # Endpoint returns 403
        denied = c2.post("/api/v1/auth/demo-login")
        assert denied.status_code == 403
        assert "disabled" in denied.json()["detail"].lower()

        # Pre-existing demo session is immediately rejected (403 on REST, UNAUTHORIZED on WS)
        headers = {"Authorization": f"Bearer {demo_token}"}
        assert c2.get("/api/v1/auth/me", headers=headers).status_code == 403
        assert c2.get("/api/v1/audits", headers=headers).status_code == 403
        with c2.websocket_connect("/ws/platform", headers=headers) as ws:
            frame = ws.receive_json()
            assert frame["type"] == "error"
            assert frame["payload"]["code"] == "UNAUTHORIZED"


def _make_request(
    *,
    path: str = "/api/v1/audits",
    headers: dict[str, str] | None = None,
    query_string: str = "",
) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string.encode("ascii"),
        "headers": raw_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    return Request(scope)


def test_require_backoffice_user_and_query_token_parity(tmp_path: Path) -> None:
    """Both backoffice auth dependencies share identical checks, status codes, details, and headers."""
    allowed_phone = "+4915100000001"
    non_backoffice_phone = "+4915199999999"

    container = AppContainer.build(
        settings=_settings(tmp_path, allowed_phones=(allowed_phone,), demo_auth_skip_enabled=False),
        property_service=None,
        voice_service=None,
        verify_service=None,
    )
    try:
        bo_user, _ = container.store.upsert_user_on_login(allowed_phone)
        bo_token, _ = container.store.create_user_session(bo_user.user_id)

        expired_token, expired_session = container.store.create_user_session(bo_user.user_id)
        past_iso = (utc_now() - timedelta(hours=2)).isoformat()
        with container.store._conn:
            container.store._conn.execute(
                "UPDATE user_sessions SET expires_at = ? WHERE session_id = ?",
                (past_iso, expired_session.session_id),
            )

        non_bo_user, _ = container.store.upsert_user_on_login(non_backoffice_phone)
        non_bo_token, _ = container.store.create_user_session(non_bo_user.user_id)

        # 1. Missing token -> identical 401 + WWW-Authenticate header
        req_missing = _make_request()
        with pytest.raises(HTTPException) as exc_std_missing:
            require_backoffice_user(req_missing, container)
        with pytest.raises(HTTPException) as exc_qry_missing:
            require_backoffice_user_or_query_token(req_missing, container)
        assert exc_std_missing.value.status_code == 401
        assert exc_qry_missing.value.status_code == 401
        assert exc_std_missing.value.detail == exc_qry_missing.value.detail
        assert exc_std_missing.value.headers == {"WWW-Authenticate": "Bearer"}
        assert exc_qry_missing.value.headers == {"WWW-Authenticate": "Bearer"}

        # 2. Invalid bearer token -> identical 401 + WWW-Authenticate header
        req_invalid = _make_request(headers={"Authorization": "Bearer usr_not_a_real_token"})
        with pytest.raises(HTTPException) as exc_std_invalid:
            require_backoffice_user(req_invalid, container)
        with pytest.raises(HTTPException) as exc_qry_invalid:
            require_backoffice_user_or_query_token(req_invalid, container)
        assert exc_std_invalid.value.status_code == 401
        assert exc_qry_invalid.value.status_code == 401
        assert exc_std_invalid.value.detail == exc_qry_invalid.value.detail
        assert exc_std_invalid.value.headers == {"WWW-Authenticate": "Bearer"}
        assert exc_qry_invalid.value.headers == {"WWW-Authenticate": "Bearer"}

        # 3. Expired session token -> identical 401 + WWW-Authenticate header
        req_expired = _make_request(headers={"Authorization": f"Bearer {expired_token}"})
        with pytest.raises(HTTPException) as exc_std_expired:
            require_backoffice_user(req_expired, container)
        with pytest.raises(HTTPException) as exc_qry_expired:
            require_backoffice_user_or_query_token(req_expired, container)
        assert exc_std_expired.value.status_code == 401
        assert exc_qry_expired.value.status_code == 401
        assert exc_std_expired.value.detail == exc_qry_expired.value.detail
        assert exc_std_expired.value.headers == {"WWW-Authenticate": "Bearer"}
        assert exc_qry_expired.value.headers == {"WWW-Authenticate": "Bearer"}

        # 4. Authenticated non-backoffice user -> identical 403
        req_forbidden = _make_request(headers={"Authorization": f"Bearer {non_bo_token}"})
        with pytest.raises(HTTPException) as exc_std_forbidden:
            require_backoffice_user(req_forbidden, container)
        with pytest.raises(HTTPException) as exc_qry_forbidden:
            require_backoffice_user_or_query_token(req_forbidden, container)
        assert exc_std_forbidden.value.status_code == 403
        assert exc_qry_forbidden.value.status_code == 403
        assert exc_std_forbidden.value.detail == "Backoffice authorization required."
        assert exc_qry_forbidden.value.detail == "Backoffice authorization required."

        # 5. Valid backoffice bearer & cookie -> both return the same UserRecord
        req_bearer = _make_request(headers={"Authorization": f"Bearer {bo_token}"})
        assert require_backoffice_user(req_bearer, container) == bo_user
        assert require_backoffice_user_or_query_token(req_bearer, container) == bo_user

        req_cookie = _make_request(headers={"Cookie": f"{AUTH_COOKIE_NAME}={bo_token}"})
        assert require_backoffice_user(req_cookie, container) == bo_user
        assert require_backoffice_user_or_query_token(req_cookie, container) == bo_user

        # 6. Query-token path (?token=) accepted ONLY by require_backoffice_user_or_query_token
        req_query_valid = _make_request(query_string=f"token={bo_token}")
        with pytest.raises(HTTPException) as exc_std_query:
            require_backoffice_user(req_query_valid, container)
        assert exc_std_query.value.status_code == 401
        assert require_backoffice_user_or_query_token(req_query_valid, container) == bo_user

        req_query_expired = _make_request(query_string=f"token={expired_token}")
        with pytest.raises(HTTPException) as exc_qry_expired_q:
            require_backoffice_user_or_query_token(req_query_expired, container)
        assert exc_qry_expired_q.value.status_code == 401
        assert exc_qry_expired_q.value.detail == exc_std_expired.value.detail
        assert exc_qry_expired_q.value.headers == {"WWW-Authenticate": "Bearer"}

        req_query_forbidden = _make_request(query_string=f"token={non_bo_token}")
        with pytest.raises(HTTPException) as exc_qry_forbidden_q:
            require_backoffice_user_or_query_token(req_query_forbidden, container)
        assert exc_qry_forbidden_q.value.status_code == 403
        assert exc_qry_forbidden_q.value.detail == "Backoffice authorization required."
    finally:
        container.close()

    # 7. auth_required=False -> both return None without requiring a token
    disabled_settings = Settings(
        data_dir=tmp_path / "disabled",
        db_path=tmp_path / "disabled" / "app.db",
        media_dir=tmp_path / "disabled" / "media",
        auto_enrich_property=False,
        auth_required=False,
    )
    disabled_container = AppContainer.build(
        settings=disabled_settings,
        property_service=None,
        voice_service=None,
        verify_service=None,
    )
    try:
        assert require_backoffice_user(_make_request(), disabled_container) is None
        assert require_backoffice_user_or_query_token(_make_request(), disabled_container) is None
    finally:
        disabled_container.close()



