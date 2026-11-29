"""API route modules."""

from app.routes.audits import router as audits_router
from app.routes.auth import router as auth_router
from app.routes.media import router as media_router
from app.routes.messaging import router as messaging_router
from app.routes.scenes3d import router as scenes3d_router
from app.routes.telemetry import router as telemetry_router
from app.routes.voice import router as voice_router

__all__ = [
    "audits_router",
    "auth_router",
    "media_router",
    "messaging_router",
    "scenes3d_router",
    "telemetry_router",
    "voice_router",
]
