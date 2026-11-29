"""Security regression tests for CORS hardening and cross-origin cookie/WS origin checks."""

from __future__ import annotations

from pathlib import Path
import logging

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import DEFAULT_CORS_ALLOW_ORIGINS, Settings
from app.deps import AUTH_COOKIE_NAME
from app.main import create_app, normalize_cors_origin, sanitize_cors_origins


def _cors_settings(
    tmp_path: Path,
    *,
    cors_allow_origins: tuple[str, ...],
    backoffice_allowed_phones: tuple[str, ...] = (
        "+4915100007777",
        "+4915100007778",
        "+4915100007779",
        "+4915100007780",
    ),
) -> Settings:
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=True,
        backoffice_allowed_phones=backoffice_allowed_phones,
        cors_allow_origins=cors_allow_origins,
    )


def _create_session_token(app, phone: str = "+4915100007777") -> str:
    user, _ = app.state.container.store.upsert_user_on_login(phone)
    raw_token, _ = app.state.container.store.create_user_session(user.user_id)
    return raw_token


@pytest.mark.parametrize(
    "raw_origin",
    [
        "",
        "   ",
        "*",
        " * ",
        "*/",
        "*///",
        "null",
        "NULL",
        "Null",
        "https://*.reonic.example",
        "https://app.*.reonic.example",
        "http://*",
        "https://app.reonic.example/path",
        "https://app.reonic.example//",
        "https://app.reonic.example?foo=bar",
        "https://app.reonic.example?",
        "https://app.reonic.example#frag",
        "https://app.reonic.example#",
        "https://user:pass@app.reonic.example",
        "https://app.reonic.example@evil.example",
        "ftp://app.reonic.example",
        "javascript://app.reonic.example",
        "file://",
        "ws://localhost:5173",
        "http://localhost:",
        "http://localhost:0",
        "http://localhost:70000",
        "http://.example.com",
        "http://example.com.",
        "http://a..b.example.com",
        "http://localhost:5173\r\nX-Injected: 1",
        "http://localhost:5173 extra",
    ],
)
def test_normalize_cors_origin_rejects_wildcards_null_and_malformed_values(
    raw_origin: str,
) -> None:
    assert normalize_cors_origin(raw_origin) is None


def test_sanitize_cors_origins_canonicalizes_valid_and_fails_closed() -> None:
    assert sanitize_cors_origins(["*", "*/", "null", "https://*.reonic.example"]) == []
    assert sanitize_cors_origins(
        [
            "HTTPS://App.Reonic.Example:443/",
            "https://app.reonic.example",
            "http://localhost:80",
            "http://localhost:5173/",
            "http://127.0.0.1:5173",
            "http://[::1]:5173",
            "*/",
            "null",
            "https://*.reonic.example",
        ]
    ) == [
        "https://app.reonic.example",
        "http://localhost",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://[::1]:5173",
    ]


@pytest.mark.parametrize(
    "bad_configured_origins",
    [
        ("*",),
        ("*/",),
        ("null",),
        ("https://*.reonic.example",),
        ("*", "*/", "null", "https://*.reonic.example"),
    ],
)
def test_wildcard_and_invalid_configured_origins_fail_closed_without_reflecting(
    tmp_path: Path, bad_configured_origins: tuple[str, ...]
) -> None:
    app = create_app(
        settings=_cors_settings(tmp_path, cors_allow_origins=bad_configured_origins),
        property_service=None,
    )
    with TestClient(app) as client:
        for probe_origin in (
            "https://evil.example.com",
            "https://sibling.reonic.example",
            "https://sibling.localhost",
            "http://localhost:5173",
            "null",
        ):
            get_resp = client.get("/health", headers={"Origin": probe_origin})
            assert get_resp.status_code == 200
            assert "access-control-allow-origin" not in get_resp.headers
            assert "access-control-allow-credentials" not in get_resp.headers

            preflight = client.options(
                "/api/v1/auth/me",
                headers={
                    "Origin": probe_origin,
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert preflight.status_code == 400
            assert "access-control-allow-origin" not in preflight.headers


def test_explicit_production_origin_allows_exact_match_and_blocks_siblings_and_localhost(
    tmp_path: Path,
) -> None:
    app = create_app(
        settings=_cors_settings(
            tmp_path,
            cors_allow_origins=("https://app.reonic.example/", "*/", "null"),
        ),
        property_service=None,
    )
    with TestClient(app) as client:
        # Exact configured origin works for simple requests and preflights with credentials
        ok_get = client.get("/health", headers={"Origin": "https://app.reonic.example"})
        assert ok_get.status_code == 200
        assert ok_get.headers.get("access-control-allow-origin") == "https://app.reonic.example"
        assert ok_get.headers.get("access-control-allow-credentials") == "true"
        assert "origin" in ok_get.headers.get("vary", "").lower()

        ok_pre = client.options(
            "/api/v1/auth/logout",
            headers={
                "Origin": "https://app.reonic.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        assert ok_pre.status_code == 200
        assert ok_pre.headers.get("access-control-allow-origin") == "https://app.reonic.example"
        assert ok_pre.headers.get("access-control-allow-credentials") == "true"

        # Untrusted, sibling, scheme-downgraded, null, and localhost dev origins are all denied
        for denied_origin in (
            "https://sibling.reonic.example",
            "http://app.reonic.example",
            "https://app.reonic.example.evil.com",
            "https://evil.example.com",
            "https://sibling.localhost",
            "http://localhost:5173",
            "null",
        ):
            resp = client.get("/health", headers={"Origin": denied_origin})
            assert resp.status_code == 200
            assert "access-control-allow-origin" not in resp.headers

            pre = client.options(
                "/api/v1/auth/logout",
                headers={
                    "Origin": denied_origin,
                    "Access-Control-Request-Method": "POST",
                },
            )
            assert pre.status_code == 400
            assert "access-control-allow-origin" not in pre.headers


def test_cookie_authenticated_mutations_reject_untrusted_and_sibling_origins(
    tmp_path: Path,
) -> None:
    app = create_app(
        settings=_cors_settings(
            tmp_path,
            cors_allow_origins=("https://app.reonic.example",),
        ),
        property_service=None,
    )
    token = _create_session_token(app)

    with TestClient(app) as client:
        client.cookies.set(AUTH_COOKIE_NAME, token)

        # Untrusted & same-site sibling origins cannot execute cookie-authenticated POST mutations
        for bad_origin in (
            "https://sibling.reonic.example",
            "https://sibling.localhost",
            "https://evil.example.com",
            "http://localhost:5173",
            "null",
        ):
            blocked = client.post("/api/v1/auth/logout", headers={"Origin": bad_origin})
            assert blocked.status_code == 403
            assert "access-control-allow-origin" not in blocked.headers

        # Session must still be valid (logout was not executed)
        me_resp = client.get("/api/v1/auth/me")
        assert me_resp.status_code == 200

        # Cookie-authenticated GET from a sibling origin never receives Access-Control-Allow-Origin
        sibling_get = client.get(
            "/api/v1/auth/me", headers={"Origin": "https://sibling.reonic.example"}
        )
        assert sibling_get.status_code == 200
        assert "access-control-allow-origin" not in sibling_get.headers

        # Multiple Origin headers (header smuggling) are rejected before CORSMiddleware
        smuggled = client.post(
            "/api/v1/auth/logout",
            headers=[
                ("Origin", "https://app.reonic.example"),
                ("Origin", "https://sibling.reonic.example"),
            ],
        )
        assert smuggled.status_code == 400
        assert "access-control-allow-origin" not in smuggled.headers
        assert "access-control-allow-credentials" not in smuggled.headers

        # Same-origin HTTPS behind reverse proxy (matching Host + X-Forwarded-Proto) is allowed
        same_origin_resp = client.post(
            "/api/v1/auth/logout",
            headers={
                "Host": "sitecheck.example.com",
                "X-Forwarded-Proto": "https",
                "Origin": "https://sitecheck.example.com",
            },
        )
        assert same_origin_resp.status_code == 200

        # New session: explicitly allowed CORS origin works
        token2 = _create_session_token(app, "+4915100007778")
        client.cookies.set(AUTH_COOKIE_NAME, token2)
        allowed_resp = client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "https://app.reonic.example"},
        )
        assert allowed_resp.status_code == 200
        assert (
            allowed_resp.headers.get("access-control-allow-origin")
            == "https://app.reonic.example"
        )
        assert allowed_resp.headers.get("access-control-allow-credentials") == "true"

        # New session: non-browser API client (no Origin header) continues to work
        token3 = _create_session_token(app, "+4915100007779")
        client.cookies.set(AUTH_COOKIE_NAME, token3)
        no_origin_resp = client.post("/api/v1/auth/logout")
        assert no_origin_resp.status_code == 200


def test_websocket_handshake_rejects_untrusted_and_sibling_origins(tmp_path: Path) -> None:
    app = create_app(
        settings=_cors_settings(
            tmp_path,
            cors_allow_origins=("https://app.reonic.example",),
        ),
        property_service=None,
    )
    token = _create_session_token(app, "+4915100007780")

    with TestClient(app) as client:
        client.cookies.set(AUTH_COOKIE_NAME, token)

        for bad_origin in (
            "https://sibling.reonic.example",
            "https://sibling.localhost",
            "https://evil.example.com",
            "http://localhost:9999",
            "null",
        ):
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(
                    "/ws/platform", headers={"Origin": bad_origin}
                ):
                    pass

        # Explicitly allowed origin succeeds
        with client.websocket_connect(
            "/ws/platform", headers={"Origin": "https://app.reonic.example"}
        ) as ws_allowed:
            ws_allowed.send_json({"type": "ping"})
            assert ws_allowed.receive_json()["type"] == "pong"

        # Same-origin (testserver) succeeds
        with client.websocket_connect(
            "/ws/platform", headers={"Origin": "http://testserver"}
        ) as ws_same:
            ws_same.send_json({"type": "ping"})
            assert ws_same.receive_json()["type"] == "pong"

        # Non-browser client without Origin header succeeds
        with client.websocket_connect("/ws/platform") as ws_no_origin:
            ws_no_origin.send_json({"type": "ping"})
            assert ws_no_origin.receive_json()["type"] == "pong"


@pytest.mark.parametrize(
    "env_value,expected_invalid_count",
    [
        ("*", 1),
        ("*/", 1),
        ("null", 1),
        ("https://*.reonic.example", 1),
        ("*, */, null", 3),
        (",,,", 0),
    ],
)
def test_env_cors_allow_origins_all_invalid_warns_and_falls_back_to_defaults(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    env_value: str,
    expected_invalid_count: int,
) -> None:
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", env_value)
    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = Settings.from_env(data_dir=tmp_path)

    assert settings.cors_allow_origins == DEFAULT_CORS_ALLOW_ORIGINS
    assert "*" not in settings.cors_allow_origins

    invalid_warnings = [
        rec.message for rec in caplog.records if "Ignoring invalid CORS_ALLOW_ORIGINS entry" in rec.message
    ]
    fallback_warnings = [
        rec.message for rec in caplog.records if "falling back to DEFAULT_CORS_ALLOW_ORIGINS" in rec.message
    ]
    assert len(invalid_warnings) == expected_invalid_count
    assert len(fallback_warnings) == 1

    app = create_app(settings=settings, property_service=None)
    with TestClient(app) as client:
        # Untrusted & wildcard/null origins are still strictly denied (never reflected or '*')
        for denied_origin in ("https://evil.example.com", "https://sibling.reonic.example", "null", "*"):
            resp = client.get("/health", headers={"Origin": denied_origin})
            assert resp.status_code == 200
            assert "access-control-allow-origin" not in resp.headers

            pre = client.options(
                "/api/v1/auth/me",
                headers={
                    "Origin": denied_origin,
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert pre.status_code == 400
            assert "access-control-allow-origin" not in pre.headers

        # Local dev frontend default origin works with exact origin reflection (not wildcard)
        local_resp = client.get("/health", headers={"Origin": "http://localhost:5173"})
        assert local_resp.status_code == 200
        assert local_resp.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert local_resp.headers.get("access-control-allow-credentials") == "true"


def test_env_cors_allow_origins_mixed_valid_and_invalid_warns_without_default_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    long_garbage = "https://" + ("a" * 250) + ".invalid/path"
    monkeypatch.setenv(
        "CORS_ALLOW_ORIGINS",
        f"https://app.reonic.example/, *, null, https://user:topsecret@evil.example, {long_garbage}",
    )
    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = Settings.from_env(data_dir=tmp_path)

    assert settings.cors_allow_origins == ("https://app.reonic.example",)
    invalid_warnings = [
        rec.message for rec in caplog.records if "Ignoring invalid CORS_ALLOW_ORIGINS entry" in rec.message
    ]
    fallback_warnings = [
        rec.message for rec in caplog.records if "falling back to DEFAULT_CORS_ALLOW_ORIGINS" in rec.message
    ]
    assert len(invalid_warnings) == 4
    assert fallback_warnings == []
    assert all("topsecret" not in msg for msg in invalid_warnings)
    assert any("<redacted>@" in msg for msg in invalid_warnings)
    assert any("..." in msg for msg in invalid_warnings)


def test_env_cors_allow_origins_unset_or_empty_uses_defaults_and_validates_frontend_origin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "   ")
    monkeypatch.delenv("FRONTEND_ORIGIN", raising=False)
    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = Settings.from_env(data_dir=tmp_path)
    assert settings.cors_allow_origins == DEFAULT_CORS_ALLOW_ORIGINS
    assert caplog.records == []

    monkeypatch.setenv("FRONTEND_ORIGIN", "*")
    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings_bad_fe = Settings.from_env(data_dir=tmp_path)
    assert settings_bad_fe.cors_allow_origins == DEFAULT_CORS_ALLOW_ORIGINS
    assert any("Ignoring invalid FRONTEND_ORIGIN entry" in rec.message for rec in caplog.records)

    caplog.clear()
    monkeypatch.setenv("FRONTEND_ORIGIN", "https://portal.reonic.example/")
    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings_good_fe = Settings.from_env(data_dir=tmp_path)
    assert settings_good_fe.cors_allow_origins == (
        *DEFAULT_CORS_ALLOW_ORIGINS,
        "https://portal.reonic.example",
    )
    assert caplog.records == []
