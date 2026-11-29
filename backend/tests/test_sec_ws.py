"""Security regression tests for /ws/platform session revocation and expiry enforcement."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.main import create_app
from app.models import utc_now
from app.routes import audits as audits_route
from app.ws.hub import WS_CLOSE_SESSION_INVALID, WsHub


class _FakeWebSocket:
    """Minimal async WebSocket stand-in for unit-testing WsHub session enforcement."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.closed: bool = False
        self.close_calls: list[tuple[int, str | None]] = []

    async def send_json(self, data: dict[str, Any]) -> None:
        if self.closed:
            raise RuntimeError("WebSocket is already closed")
        self.sent.append(data)

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        self.closed = True
        self.close_calls.append((code, reason))


def _ws_auth_settings(
    tmp_path: Path,
    *,
    allowed_phones: tuple[str, ...] = ("+4915123456789", "+4915199999999"),
    ttl_hours: int = 24,
) -> Settings:
    kwargs: dict[str, Any] = {
        "data_dir": tmp_path,
        "db_path": tmp_path / "app.db",
        "media_dir": tmp_path / "media",
        "auto_enrich_property": False,
        "auth_required": True,
        "auth_otp_cooldown_seconds": 0,
        "auth_session_ttl_hours": ttl_hours,
    }
    if "backoffice_allowed_phones" in Settings.__dataclass_fields__:
        kwargs["backoffice_allowed_phones"] = allowed_phones
    return Settings(**kwargs)


def _create_session(app: Any, phone: str, *, ttl_hours: int = 24) -> tuple[str, str, str]:
    """Create a user + session directly in SQLiteStore; return (raw_token, session_id, user_id)."""
    store = app.state.container.store
    user, _ = store.upsert_user_on_login(phone)
    raw_token, session = store.create_user_session(user.user_id, ttl_hours=ttl_hours)
    return raw_token, session.session_id, user.user_id


def _assert_unauthorized_and_closed_4401(ws: Any) -> None:
    frame = ws.receive_json()
    assert frame["type"] == "error", f"Expected error frame, got {frame!r}"
    assert frame["payload"]["code"] == "UNAUTHORIZED"
    with pytest.raises(WebSocketDisconnect) as exc_info:
        ws.receive_json()
    assert exc_info.value.code == WS_CLOSE_SESSION_INVALID


# ---------------------------------------------------------------------------
# Unit tests for WsHub session enforcement
# ---------------------------------------------------------------------------


def test_hub_broadcast_blocks_expired_session_and_closes_4401() -> None:
    async def _run() -> None:
        hub = WsHub()
        ws_expired = _FakeWebSocket()
        ws_active = _FakeWebSocket()

        await hub.connect_platform(
            ws_expired,
            session_id="ses_exp",
            user_id="usr_1",
            expires_at=utc_now() - timedelta(seconds=1),
        )
        await hub.connect_platform(
            ws_active,
            session_id="ses_ok",
            user_id="usr_2",
            expires_at=utc_now() + timedelta(hours=1),
        )

        delivered = await hub.broadcast_platform("audit.updated", {"secret": "classified"})
        assert delivered == 1

        # Active client received the broadcast
        assert len(ws_active.sent) == 1
        assert ws_active.sent[0]["type"] == "audit.updated"
        assert not ws_active.closed
        assert hub.is_platform_connected(ws_active)

        # Expired client NEVER received the broadcast, received UNAUTHORIZED error, and closed 4401
        assert all(frame["type"] != "audit.updated" for frame in ws_expired.sent)
        assert len(ws_expired.sent) == 1
        assert ws_expired.sent[0]["type"] == "error"
        assert ws_expired.sent[0]["payload"]["code"] == "UNAUTHORIZED"
        assert ws_expired.closed
        assert ws_expired.close_calls[0][0] == WS_CLOSE_SESSION_INVALID
        assert not hub.is_platform_connected(ws_expired)

    asyncio.run(_run())


def test_hub_broadcast_blocks_revoked_validator_and_fails_closed_on_error() -> None:
    async def _run() -> None:
        hub = WsHub()
        ws_revoked = _FakeWebSocket()
        ws_broken = _FakeWebSocket()
        ws_valid = _FakeWebSocket()
        is_valid = True

        def _broken_validator() -> bool:
            raise RuntimeError("simulated store failure")

        await hub.connect_platform(
            ws_revoked,
            session_id="ses_rev",
            user_id="usr_1",
            expires_at=utc_now() + timedelta(hours=1),
            session_validator=lambda: is_valid,
        )
        await hub.connect_platform(
            ws_broken,
            session_id="ses_err",
            user_id="usr_2",
            expires_at=utc_now() + timedelta(hours=1),
            session_validator=_broken_validator,
        )
        await hub.connect_platform(
            ws_valid,
            session_id="ses_valid",
            user_id="usr_3",
            expires_at=utc_now() + timedelta(hours=1),
            session_validator=lambda: True,
        )

        # Revoke ws_revoked before broadcast
        is_valid = False
        delivered = await hub.broadcast_platform("audit.message", {"text": "sensitive"})
        assert delivered == 1

        assert len(ws_valid.sent) == 1
        assert ws_valid.sent[0]["type"] == "audit.message"
        assert not ws_valid.closed

        for ws_bad in (ws_revoked, ws_broken):
            assert all(f["type"] != "audit.message" for f in ws_bad.sent)
            assert ws_bad.sent[0]["type"] == "error"
            assert ws_bad.sent[0]["payload"]["code"] == "UNAUTHORIZED"
            assert ws_bad.closed
            assert ws_bad.close_calls[0][0] == WS_CLOSE_SESSION_INVALID
            assert not hub.is_platform_connected(ws_bad)

    asyncio.run(_run())


def test_hub_disconnect_session_and_disconnect_user_scoping() -> None:
    async def _run() -> None:
        hub = WsHub()
        ws_u1_s1_tab1 = _FakeWebSocket()
        ws_u1_s1_tab2 = _FakeWebSocket()
        ws_u1_s2 = _FakeWebSocket()
        ws_u2_s1 = _FakeWebSocket()

        exp = utc_now() + timedelta(hours=1)
        await hub.connect_platform(ws_u1_s1_tab1, session_id="ses_u1_1", user_id="usr_1", expires_at=exp)
        await hub.connect_platform(ws_u1_s1_tab2, session_id="ses_u1_1", user_id="usr_1", expires_at=exp)
        await hub.connect_platform(ws_u1_s2, session_id="ses_u1_2", user_id="usr_1", expires_at=exp)
        await hub.connect_platform(ws_u2_s1, session_id="ses_u2_1", user_id="usr_2", expires_at=exp)

        closed_session = await hub.disconnect_session("ses_u1_1")
        assert closed_session == 2
        for ws in (ws_u1_s1_tab1, ws_u1_s1_tab2):
            assert ws.closed
            assert ws.close_calls[0][0] == WS_CLOSE_SESSION_INVALID
            assert ws.sent[0]["payload"]["code"] == "UNAUTHORIZED"
            assert not hub.is_platform_connected(ws)

        # Second validation after disconnect is idempotent and does not double-close
        assert await hub.validate_platform_socket(ws_u1_s1_tab1) is False
        assert len(ws_u1_s1_tab1.close_calls) == 1
        assert len(ws_u1_s1_tab1.sent) == 1

        # Other session of usr_1 and usr_2 remain connected and receive broadcasts
        assert await hub.broadcast_platform("audit.ping", {"ok": True}) == 2
        assert not ws_u1_s2.closed
        assert not ws_u2_s1.closed

        # disconnect_user closes remaining sockets for usr_1 only
        closed_user = await hub.disconnect_user("usr_1")
        assert closed_user == 1
        assert ws_u1_s2.closed
        assert ws_u1_s2.close_calls[0][0] == WS_CLOSE_SESSION_INVALID
        assert not ws_u2_s1.closed
        assert await hub.broadcast_platform("audit.ping2", {"ok": True}) == 1

    asyncio.run(_run())


def test_hub_disconnect_expired_platform_sessions_sweeps_stale() -> None:
    async def _run() -> None:
        hub = WsHub()
        ws_stale = _FakeWebSocket()
        ws_live = _FakeWebSocket()

        await hub.connect_platform(
            ws_stale,
            session_id="ses_stale",
            user_id="usr_1",
            expires_at=utc_now() - timedelta(seconds=5),
        )
        await hub.connect_platform(
            ws_live,
            session_id="ses_live",
            user_id="usr_2",
            expires_at=utc_now() + timedelta(hours=1),
        )

        swept = await hub.disconnect_expired_platform_sessions()
        assert swept == 1
        assert ws_stale.closed
        assert ws_stale.close_calls[0][0] == WS_CLOSE_SESSION_INVALID
        assert not ws_live.closed
        assert hub.is_platform_connected(ws_live)

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# End-to-end /ws/platform session revocation & expiry tests
# ---------------------------------------------------------------------------


def test_platform_ws_revoked_session_blocks_broadcast_and_closes_4401(tmp_path: Path) -> None:
    app = create_app(settings=_ws_auth_settings(tmp_path), property_service=None, verify_service=None)

    with TestClient(app) as client:
        tok_1, _ses_1, _uid = _create_session(app, "+4915123456789")
        tok_2, _ses_2, _uid2 = _create_session(app, "+4915123456789")

        with (
            client.websocket_connect("/ws/platform", headers={"Authorization": f"Bearer {tok_1}"}) as ws_1,
            client.websocket_connect("/ws/platform", headers={"Authorization": f"Bearer {tok_2}"}) as ws_2,
        ):
            # Both active sessions work normally
            ws_1.send_json({"type": "ping"})
            assert ws_1.receive_json()["type"] == "pong"
            ws_2.send_json({"type": "ping"})
            assert ws_2.receive_json()["type"] == "pong"

            # Revoke session 1 directly in SQLite (simulating out-of-band / DB revocation)
            assert app.state.container.store.revoke_user_session(tok_1) is True

            # Broadcast a platform event: must ONLY reach session 2
            delivered = asyncio.run(
                app.state.container.hub.broadcast_platform(
                    "audit.updated",
                    {"audit_id": "aud_confidential", "status": "submitted"},
                )
            )
            assert delivered == 1

            # Revoked WS receives UNAUTHORIZED + close 4401 and NEVER receives the broadcast
            _assert_unauthorized_and_closed_4401(ws_1)

            # Active WS still receives the broadcast and remains usable
            evt = ws_2.receive_json()
            assert evt["type"] == "audit.updated"
            assert evt["payload"]["audit_id"] == "aud_confidential"
            ws_2.send_json({"type": "ping"})
            assert ws_2.receive_json()["type"] == "pong"


def test_platform_ws_revoked_session_rejects_incoming_frames(tmp_path: Path) -> None:
    app = create_app(settings=_ws_auth_settings(tmp_path), property_service=None, verify_service=None)

    with TestClient(app) as client:
        tok_1, _ses_1, _uid = _create_session(app, "+4915123456789")

        with client.websocket_connect(f"/ws/platform?token={tok_1}") as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

            # Revoke in store without triggering any broadcast
            assert app.state.container.store.revoke_user_session(tok_1) is True

            # Sending a ping must NOT receive a pong; server must close with UNAUTHORIZED / 4401
            ws.send_json({"type": "ping"})
            _assert_unauthorized_and_closed_4401(ws)


def test_platform_ws_expired_session_blocks_broadcast_and_closes_4401(tmp_path: Path) -> None:
    app = create_app(settings=_ws_auth_settings(tmp_path), property_service=None, verify_service=None)

    with TestClient(app) as client:
        tok_1, ses_1, _uid = _create_session(app, "+4915123456789")

        with client.websocket_connect("/ws/platform", headers={"Authorization": f"Bearer {tok_1}"}) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

            # Force session expiry in SQLite
            expired_iso = (utc_now() - timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
            with app.state.container.store._lock:
                app.state.container.store._conn.execute(
                    "UPDATE user_sessions SET expires_at = ? WHERE session_id = ?",
                    (expired_iso, ses_1),
                )

            delivered = asyncio.run(
                app.state.container.hub.broadcast_platform(
                    "audit.state_changed",
                    {"audit_id": "aud_123"},
                )
            )
            assert delivered == 0
            _assert_unauthorized_and_closed_4401(ws)


def test_platform_ws_idle_natural_expiry_closes_without_traffic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even with zero broadcasts and zero incoming frames, an expired WS is actively closed."""
    monkeypatch.setattr(audits_route, "PLATFORM_WS_SESSION_CHECK_INTERVAL_SECONDS", 5.0)
    app = create_app(settings=_ws_auth_settings(tmp_path), property_service=None, verify_service=None)

    with TestClient(app) as client:
        tok_1, ses_1, _uid = _create_session(app, "+4915123456789")
        # Set session to expire 200ms from now BEFORE connecting so server tracks exact expires_at
        near_exp = (utc_now() + timedelta(milliseconds=200)).isoformat().replace("+00:00", "Z")
        with app.state.container.store._lock:
            app.state.container.store._conn.execute(
                "UPDATE user_sessions SET expires_at = ? WHERE session_id = ?",
                (near_exp, ses_1),
            )

        with client.websocket_connect("/ws/platform", headers={"Authorization": f"Bearer {tok_1}"}) as ws:
            # Stay completely idle — no ping, no broadcast — server must close right after expiry
            _assert_unauthorized_and_closed_4401(ws)


def test_platform_ws_idle_periodic_check_catches_silent_db_revocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Periodic receive-loop re-validation closes an idle WS whose session was revoked in DB."""
    monkeypatch.setattr(audits_route, "PLATFORM_WS_SESSION_CHECK_INTERVAL_SECONDS", 0.05)
    app = create_app(settings=_ws_auth_settings(tmp_path), property_service=None, verify_service=None)

    with TestClient(app) as client:
        tok_1, _ses_1, _uid = _create_session(app, "+4915123456789")

        with client.websocket_connect("/ws/platform", headers={"Authorization": f"Bearer {tok_1}"}) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

            # Revoke in DB with no broadcast and no further client frames
            assert app.state.container.store.revoke_user_session(tok_1) is True

            _assert_unauthorized_and_closed_4401(ws)


def test_platform_ws_logout_closes_only_logged_out_session_and_keeps_other_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /api/v1/auth/logout immediately disconnects session 1 via WsHub while session 2 stays live."""
    # Keep periodic check interval long (30s) to prove /auth/logout actively pushes disconnect_session
    monkeypatch.setattr(audits_route, "PLATFORM_WS_SESSION_CHECK_INTERVAL_SECONDS", 30.0)
    app = create_app(settings=_ws_auth_settings(tmp_path), property_service=None, verify_service=None)

    with TestClient(app) as client:
        tok_1, _ses_1, _uid = _create_session(app, "+4915123456789")
        tok_2, _ses_2, _uid2 = _create_session(app, "+4915123456789")

        with (
            client.websocket_connect("/ws/platform", headers={"Authorization": f"Bearer {tok_1}"}) as ws_1,
            client.websocket_connect("/ws/platform", headers={"Authorization": f"Bearer {tok_2}"}) as ws_2,
        ):
            ws_1.send_json({"type": "ping"})
            assert ws_1.receive_json()["type"] == "pong"
            ws_2.send_json({"type": "ping"})
            assert ws_2.receive_json()["type"] == "pong"

            # Logout session 1 via REST endpoint — must immediately close ws_1 without waiting 30s
            res = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {tok_1}"})
            assert res.status_code == 200

            # Session 1 WS must be closed immediately with UNAUTHORIZED / 4401
            _assert_unauthorized_and_closed_4401(ws_1)

            # Subsequent broadcast must ONLY go to session 2
            delivered = asyncio.run(
                app.state.container.hub.broadcast_platform(
                    "audit.updated", {"audit_id": "aud_after_logout"}
                )
            )
            assert delivered == 1
            evt = ws_2.receive_json()
            assert evt["type"] == "audit.updated"
            assert evt["payload"]["audit_id"] == "aud_after_logout"
            ws_2.send_json({"type": "ping"})
            assert ws_2.receive_json()["type"] == "pong"


def test_platform_ws_cookie_auth_logout_immediately_closes_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cookie-authenticated /ws/platform connections are immediately closed on /auth/logout."""
    monkeypatch.setattr(audits_route, "PLATFORM_WS_SESSION_CHECK_INTERVAL_SECONDS", 30.0)
    app = create_app(settings=_ws_auth_settings(tmp_path), property_service=None, verify_service=None)

    with TestClient(app) as client:
        tok_1, _ses_1, _uid = _create_session(app, "+4915123456789")
        client.cookies.set("rsc_session", tok_1)

        with client.websocket_connect("/ws/platform") as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

            res = client.post("/api/v1/auth/logout")
            assert res.status_code == 200

            _assert_unauthorized_and_closed_4401(ws)
