"""FastAPI entrypoint for SiteCheck backend."""

from __future__ import annotations

import ipaddress
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Iterable
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.agent.interface import SessionAgent
from app.config import Settings
from app.deps import AUTH_COOKIE_NAME, HOMEOWNER_COOKIE_NAME, AppContainer, require_backoffice_user
from app.models import Check
from app.routes import (
    audits_router,
    auth_router,
    media_router,
    messaging_router,
    scenes3d_router,
    telemetry_router,
    voice_router,
)
from app.services import PropertyIntelProvider, VerifyProvider, VoiceTranscriptionProvider
from app.telemetry import flush_telemetry, get_telemetry_status, init_telemetry

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "fixtures"

_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_UNSAFE_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SESSION_COOKIE_NAMES = frozenset({AUTH_COOKIE_NAME, HOMEOWNER_COOKIE_NAME})


def _is_valid_hostname(hostname: str) -> bool:
    if not hostname or len(hostname) > 253:
        return False
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass
    if hostname.startswith(".") or hostname.endswith(".") or ".." in hostname:
        return False
    return all(_HOST_LABEL_RE.fullmatch(label) is not None for label in hostname.split("."))


def normalize_cors_origin(raw: str) -> str | None:
    """Validate and canonicalize an exact RFC 6454 HTTP(S) origin, or return None if invalid."""
    if not isinstance(raw, str):
        return None
    candidate = raw.strip()
    if not candidate or candidate.lower() == "null" or "*" in candidate:
        return None
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
        return None
    if "?" in candidate or "#" in candidate or "@" in candidate:
        return None

    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None

    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        return None
    if parsed.netloc.endswith(":"):
        return None

    hostname = (parsed.hostname or "").lower()
    if not _is_valid_hostname(hostname):
        return None

    try:
        port = parsed.port
    except ValueError:
        return None
    if port is not None and not (1 <= port <= 65535):
        return None

    formatted_host = f"[{hostname}]" if ":" in hostname else hostname
    is_default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    if port is not None and not is_default_port:
        return f"{scheme}://{formatted_host}:{port}"
    return f"{scheme}://{formatted_host}"


def sanitize_cors_origins(raw_origins: Iterable[str]) -> list[str]:
    """Return deduplicated, strictly validated origins; fails closed to [] when none are valid."""
    sanitized: list[str] = []
    for raw in raw_origins:
        normalized = normalize_cors_origin(raw)
        if normalized is not None:
            sanitized.append(normalized)
    return list(dict.fromkeys(sanitized))


def _extract_request_headers(scope: Scope, target_name: bytes) -> list[str]:
    return [
        value.decode("latin-1")
        for name, value in scope.get("headers", ())
        if name.lower() == target_name
    ]


def _has_session_cookie(scope: Scope) -> bool:
    for raw_cookie in _extract_request_headers(scope, b"cookie"):
        for pair in raw_cookie.split(";"):
            if "=" not in pair:
                continue
            cookie_name, cookie_val = pair.split("=", 1)
            if cookie_name.strip() in _SESSION_COOKIE_NAMES and cookie_val.strip():
                return True
    return False


def _resolve_target_origin(scope: Scope) -> str | None:
    hosts = _extract_request_headers(scope, b"host")
    if len(hosts) != 1:
        return None
    host = hosts[0].strip()
    if not host:
        return None
    raw_scheme = str(scope.get("scheme") or "http").lower()
    scheme = "https" if raw_scheme in ("https", "wss") else "http"
    if scheme == "http":
        forwarded_protos = _extract_request_headers(scope, b"x-forwarded-proto")
        if forwarded_protos:
            first_proto = forwarded_protos[0].split(",", 1)[0].strip().lower()
            if first_proto == "https":
                scheme = "https"
    return normalize_cors_origin(f"{scheme}://{host}")


class CookieOriginValidationMiddleware:
    """Reject cross-origin cookie-authenticated mutations and untrusted-Origin WebSocket handshakes."""

    def __init__(self, app: ASGIApp, *, allowed_origins: Iterable[str]) -> None:
        self.app = app
        self._allowed_origins = frozenset(sanitize_cors_origins(allowed_origins))

    def _is_origin_allowed(self, scope: Scope, raw_origins: list[str]) -> bool:
        if len(raw_origins) != 1:
            return False
        normalized_origin = normalize_cors_origin(raw_origins[0])
        if normalized_origin is None:
            return False
        if normalized_origin in self._allowed_origins:
            return True
        target_origin = _resolve_target_origin(scope)
        return target_origin is not None and normalized_origin == target_origin

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope.get("type")
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        raw_origins = _extract_request_headers(scope, b"origin")
        if not raw_origins:
            await self.app(scope, receive, send)
            return

        if scope_type == "websocket":
            if not self._is_origin_allowed(scope, raw_origins):
                await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return

        if len(raw_origins) > 1:
            response = JSONResponse(
                status_code=400,
                content={"detail": "Multiple Origin headers are not permitted."},
            )
            await response(scope, receive, send)
            return

        method = str(scope.get("method") or "GET").upper()
        if method in _UNSAFE_HTTP_METHODS and _has_session_cookie(scope):
            if not self._is_origin_allowed(scope, raw_origins):
                response = JSONResponse(
                    status_code=403,
                    content={"detail": "Cross-origin cookie-authenticated request rejected."},
                )
                await response(scope, receive, send)
                return

        await self.app(scope, receive, send)


def create_app(
    *,
    settings: Settings | None = None,
    agent: SessionAgent | None = None,
    property_service: PropertyIntelProvider | None = ...,  # type: ignore[assignment]
    voice_service: VoiceTranscriptionProvider | None = ...,  # type: ignore[assignment]
    verify_service: VerifyProvider | None = ...,  # type: ignore[assignment]
) -> FastAPI:
    """Build a configured FastAPI application with SQLite + local object storage + WS hub."""
    container = AppContainer.build(
        settings=settings,
        agent=agent,
        property_service=property_service,
        voice_service=voice_service,
        verify_service=verify_service,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.container = container
        try:
            yield
        finally:
            flush_telemetry()
            container.close()

    application = FastAPI(
        title="SiteCheck API",
        version="0.2.0",
        description="SiteCheck backend (Reonic Track, Big Berlin Hack 2026)",
        lifespan=lifespan,
    )
    # Also attach immediately so TestClient without context manager or direct inspection works.
    application.state.container = container

    allowed_origins = sanitize_cors_origins(container.settings.cors_allow_origins)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_origin_regex=None,
        allow_credentials=bool(allowed_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "X-Homeowner-Token",
            "X-API-Key",
            "X-Webhook-Secret",
            "X-Scene3D-Webhook-Secret",
            "X-Scene3D-Secret",
        ],
    )
    application.add_middleware(
        CookieOriginValidationMiddleware,
        allowed_origins=allowed_origins,
    )

    @application.get("/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "remote-site-check",
        }

    @application.get("/api/v1/health/details")
    def health_details(_user: Any = Depends(require_backoffice_user)) -> dict[str, Any]:
        return {
            "ok": True,
            "service": "remote-site-check",
            "phase": 1,
            "db_path": str(container.settings.db_path),
            "media_dir": str(container.settings.media_dir),
            "telemetry": get_telemetry_status(),
        }

    @application.get("/fixtures/{name}")
    def get_fixture(name: str) -> Any:
        """Serve validated Phase 0 fixtures so the frontend can build against them immediately."""
        allowed = {"check_in_progress", "check_submitted", "eval_latest"}
        if name not in allowed:
            raise HTTPException(status_code=404, detail=f"Unknown fixture: {name}")
        path = FIXTURES_DIR / f"{name}.json"
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Fixture file missing: {path.name}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if name.startswith("check_"):
            return Check.model_validate(data).model_dump(mode="json")
        return data

    application.include_router(auth_router)
    application.include_router(messaging_router)
    application.include_router(media_router)
    application.include_router(audits_router)
    application.include_router(scenes3d_router)
    application.include_router(voice_router)
    application.include_router(telemetry_router)

    init_telemetry(application)

    return application


app = create_app()
