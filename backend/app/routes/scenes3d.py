"""3D House Tour (Gaussian Splatting / SPZ v2) FastAPI routes."""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.deps import require_backoffice_user, require_backoffice_user_or_query_token
from app.routes.upload_limits import (
    stream_request_body_to_tempfile,
    stream_upload_file_to_tempfile,
)
from app.store import UserRecord
from app.services.scene3d import (
    MAX_VIDEO_UPLOAD_BYTES,
    Scene3DAuthError,
    Scene3DConfigResponse,
    Scene3DConflictError,
    Scene3DJob,
    Scene3DListResponse,
    Scene3DNotFoundError,
    Scene3DProgressResponse,
    Scene3DService,
    Scene3DUnavailableError,
    Scene3DUploadUrlRequest,
    Scene3DUploadUrlResponse,
    Scene3DValidationError,
    Scene3DWebhookPayload,
)

router = APIRouter(tags=["scenes3d"])


def get_scene3d_service(request: Request) -> Scene3DService:
    """Lazily attach a Scene3DService bound to the app's configured data_dir."""
    service: Scene3DService | None = getattr(request.app.state, "scene3d_service", None)
    if service is None:
        container = request.app.state.container
        service = Scene3DService(state_dir=container.settings.data_dir)
        request.app.state.scene3d_service = service
    return service


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, Scene3DNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, Scene3DConflictError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, Scene3DValidationError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, Scene3DAuthError):
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if isinstance(exc, Scene3DUnavailableError):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    raise exc


@router.get("/api/v1/scenes3d/config", response_model=Scene3DConfigResponse)
def get_scenes3d_config(
    _user: UserRecord | None = Depends(require_backoffice_user),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DConfigResponse:
    """Return active 3DGS execution mode (`gcp` vs `local_demo`) and GCP Cloud Run/GCS config."""
    return service.get_config()


@router.get("/api/v1/audits/{audit_id}/scenes3d", response_model=Scene3DListResponse)
def list_audit_scenes3d(
    audit_id: str,
    include_demo: bool = Query(default=True),
    _user: UserRecord | None = Depends(require_backoffice_user),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DListResponse:
    """List 3D Gaussian Splatting scenes for an audit (auto-seeding the demo room when requested)."""
    scenes = service.list_scenes(audit_id, include_demo=include_demo)
    cfg = service.get_config()
    return Scene3DListResponse(audit_id=audit_id, mode=cfg.mode, scenes=scenes)


@router.post(
    "/api/v1/audits/{audit_id}/scenes3d/upload-url",
    response_model=Scene3DUploadUrlResponse,
)
def create_scene3d_upload_url(
    audit_id: str,
    req: Scene3DUploadUrlRequest,
    _user: UserRecord | None = Depends(require_backoffice_user),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DUploadUrlResponse:
    """Create a 3DGS job and issue a PUT upload URL (GCS V4 signed URL or local demo endpoint)."""
    try:
        return service.create_upload_session(
            audit_id=audit_id,
            zone_name=req.zone_name,
            filename=req.filename,
            content_type=req.content_type,
            preset=req.preset,
        )
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.put("/api/v1/scenes3d/jobs/{job_id}/upload", response_model=Scene3DJob)
async def upload_scene3d_video_raw(
    job_id: str,
    request: Request,
    _user: UserRecord | None = Depends(require_backoffice_user),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DJob:
    """Accept raw video bytes via HTTP PUT streamed to disk with bounded RAM."""
    tmp_path, size_bytes = await stream_request_body_to_tempfile(
        request,
        MAX_VIDEO_UPLOAD_BYTES,
        suffix=".video",
        label="Uploaded video",
    )
    try:
        return await asyncio.to_thread(
            service.save_uploaded_video_file,
            job_id,
            tmp_path,
            size_bytes,
            content_type=request.headers.get("content-type"),
        )
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    finally:
        tmp_path.unlink(missing_ok=True)


@router.post("/api/v1/scenes3d/jobs/{job_id}/upload", response_model=Scene3DJob)
async def upload_scene3d_video_multipart(
    job_id: str,
    file: UploadFile = File(...),
    _user: UserRecord | None = Depends(require_backoffice_user),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DJob:
    """Multipart/form-data fallback streamed to disk with bounded RAM."""
    tmp_path, size_bytes = await stream_upload_file_to_tempfile(
        file,
        MAX_VIDEO_UPLOAD_BYTES,
        suffix=".video",
        label="Uploaded video",
    )
    try:
        return await asyncio.to_thread(
            service.save_uploaded_video_file,
            job_id,
            tmp_path,
            size_bytes,
            filename=file.filename,
            content_type=file.content_type,
        )
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover
    finally:
        tmp_path.unlink(missing_ok=True)


@router.post("/api/v1/scenes3d/jobs/{job_id}/start", response_model=Scene3DJob)
async def start_scene3d_job(
    job_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DJob:
    """Start 3DGS reconstruction via Cloud Run GPU Job (`gcp`) or local async pipeline (`local_demo`)."""
    try:
        return await service.start_reconstruction(job_id)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.get("/api/v1/scenes3d/jobs/{job_id}", response_model=Scene3DJob)
def get_scene3d_job(
    job_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DJob:
    """Poll status, progress, camera presets, risk pins, and signed/local scene URLs."""
    try:
        return service.get_job(job_id)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.get("/api/v1/scenes3d/jobs/{job_id}/progress", response_model=Scene3DProgressResponse)
def get_scene3d_job_progress(
    job_id: str,
    _user: UserRecord | None = Depends(require_backoffice_user),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DProgressResponse:
    """Lightweight polling endpoint returning live-synced 3DGS generation progress."""
    try:
        return service.get_job_progress(job_id)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.get("/api/v1/scenes3d/jobs/{job_id}/events")
async def stream_scene3d_job_events(
    job_id: str,
    request: Request,
    poll_interval: float = Query(default=1.5, ge=0.1, le=10.0),
    _user: UserRecord | None = Depends(require_backoffice_user_or_query_token),
    service: Scene3DService = Depends(get_scene3d_service),
) -> StreamingResponse:
    """Stream realtime 3DGS generation progress via Server-Sent Events (SSE)."""
    try:
        initial = await asyncio.to_thread(service.get_job_progress, job_id)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    async def event_generator() -> AsyncIterator[str]:
        last_fingerprint: str | None = None
        keepalive_ticks = 0

        def _format(snap: Scene3DProgressResponse) -> tuple[str, str]:
            body = snap.model_dump(mode="json")
            fingerprint = json.dumps(
                {
                    "status": body["status"],
                    "progress_pct": body["progress_pct"],
                    "stage_message": body["stage_message"],
                    "progress_detail": body["progress_detail"],
                    "error_message": body["error_message"],
                },
                sort_keys=True,
            )
            event_name = snap.status if snap.is_terminal else "progress"
            return fingerprint, f"event: {event_name}\ndata: {json.dumps(body)}\n\n"

        last_fingerprint, chunk = _format(initial)
        yield chunk
        if initial.is_terminal:
            return

        while True:
            if await request.is_disconnected():
                break
            await asyncio.sleep(poll_interval)
            if await request.is_disconnected():
                break
            try:
                snap = await asyncio.to_thread(service.get_job_progress, job_id)
            except Scene3DNotFoundError:
                yield 'event: error\ndata: {"detail": "Job not found"}\n\n'
                break
            except Exception:
                continue

            fp, chunk = _format(snap)
            if fp != last_fingerprint:
                last_fingerprint = fp
                keepalive_ticks = 0
                yield chunk
            else:
                keepalive_ticks += 1
                if keepalive_ticks * poll_interval >= 10.0:
                    keepalive_ticks = 0
                    yield ": keepalive\n\n"

            if snap.is_terminal:
                break

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/v1/scenes3d/jobs/{job_id}/webhook", response_model=Scene3DJob)
def scene3d_job_webhook(
    job_id: str,
    payload: Scene3DWebhookPayload,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
    x_scene3d_webhook_secret: str | None = Header(default=None, alias="X-Scene3D-Webhook-Secret"),
    x_scene3d_secret: str | None = Header(default=None, alias="X-Scene3D-Secret"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DJob:
    """Receive status/progress/output callbacks from the Cloud Run 3DGS GPU worker."""
    secret: str | None = None
    for candidate in (x_webhook_secret, x_scene3d_webhook_secret, x_scene3d_secret):
        if candidate is not None and candidate.strip():
            secret = candidate.strip()
            break
    if not secret and authorization and authorization.lower().startswith("bearer "):
        bearer_token = authorization[7:].strip()
        if bearer_token:
            secret = bearer_token
    try:
        return service.handle_webhook(job_id, payload, secret_header=secret)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.get("/api/v1/scenes3d/jobs/{job_id}/asset/{filename:path}")
def get_scene3d_asset(
    job_id: str,
    filename: str,
    _user: UserRecord | None = Depends(require_backoffice_user_or_query_token),
    service: Scene3DService = Depends(get_scene3d_service),
) -> FileResponse:
    """Stream a local 3D scene asset (`.spz`, `thumbnail.jpg`, etc.) with traversal protection."""
    try:
        path, media_type = service.resolve_asset_path(job_id, filename)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover

    return FileResponse(
        path=path,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=3600"},
    )
