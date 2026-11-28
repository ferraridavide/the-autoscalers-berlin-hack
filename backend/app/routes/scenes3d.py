"""3D House Tour (Gaussian Splatting / SPZ v2) FastAPI routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from app.services.scene3d import (
    Scene3DAuthError,
    Scene3DConfigResponse,
    Scene3DJob,
    Scene3DListResponse,
    Scene3DNotFoundError,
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
    if isinstance(exc, Scene3DValidationError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, Scene3DAuthError):
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if isinstance(exc, Scene3DUnavailableError):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    raise exc


@router.get("/api/v1/scenes3d/config", response_model=Scene3DConfigResponse)
def get_scenes3d_config(
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DConfigResponse:
    """Return active 3DGS execution mode (`gcp` vs `local_demo`) and GCP Cloud Run/GCS config."""
    return service.get_config()


@router.get("/api/v1/audits/{audit_id}/scenes3d", response_model=Scene3DListResponse)
def list_audit_scenes3d(
    audit_id: str,
    include_demo: bool = Query(default=True),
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
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DJob:
    """Accept raw video bytes via HTTP PUT (matches GCS V4 Signed URL PUT upload semantics)."""
    data = await request.body()
    try:
        return service.save_uploaded_video(job_id, data)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.post("/api/v1/scenes3d/jobs/{job_id}/upload", response_model=Scene3DJob)
async def upload_scene3d_video_multipart(
    job_id: str,
    file: UploadFile = File(...),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DJob:
    """Multipart/form-data fallback for uploading a walkthrough video in local_demo mode."""
    data = await file.read()
    try:
        return service.save_uploaded_video(job_id, data, filename=file.filename)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.post("/api/v1/scenes3d/jobs/{job_id}/start", response_model=Scene3DJob)
async def start_scene3d_job(
    job_id: str,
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
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DJob:
    """Poll status, progress, camera presets, risk pins, and signed/local scene URLs."""
    try:
        return service.get_job(job_id)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.post("/api/v1/scenes3d/jobs/{job_id}/webhook", response_model=Scene3DJob)
def scene3d_job_webhook(
    job_id: str,
    payload: Scene3DWebhookPayload,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
    x_scene3d_secret: str | None = Header(default=None, alias="X-Scene3D-Webhook-Secret"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    service: Scene3DService = Depends(get_scene3d_service),
) -> Scene3DJob:
    """Receive status/progress/output callbacks from the Cloud Run 3DGS GPU worker."""
    secret = x_webhook_secret or x_scene3d_secret
    if not secret and authorization and authorization.lower().startswith("bearer "):
        secret = authorization[7:].strip()
    try:
        return service.handle_webhook(job_id, payload, secret_header=secret)
    except Exception as exc:
        _raise_http(exc)
        raise  # pragma: no cover


@router.get("/api/v1/scenes3d/jobs/{job_id}/asset/{filename:path}")
def get_scene3d_asset(
    job_id: str,
    filename: str,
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
