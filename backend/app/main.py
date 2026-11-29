"""FastAPI entrypoint for Remote Site Check backend."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.agent.interface import SessionAgent
from app.config import Settings
from app.deps import AppContainer, require_backoffice_user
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
        title="Remote Site Check API",
        version="0.2.0",
        description="Site Visit Copilot backend (Reonic Track, Big Berlin Hack 2026)",
        lifespan=lifespan,
    )
    # Also attach immediately so TestClient without context manager or direct inspection works.
    application.state.container = container

    allowed_origins = [
        o.strip().rstrip("/")
        for o in container.settings.cors_allow_origins
        if o.strip() and o.strip() != "*"
    ]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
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
