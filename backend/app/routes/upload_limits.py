"""Bounded chunked upload helpers preventing unbounded RAM buffering and upload DoS."""

from __future__ import annotations

import asyncio
import math
import os
import tempfile
import time
from collections import OrderedDict, deque
from pathlib import Path

from fastapi import HTTPException, Request, UploadFile

UPLOAD_CHUNK_BYTES = 64 * 1024  # 64 KiB
MULTIPART_OVERHEAD_BYTES = 1024 * 1024  # 1 MiB allowance for multipart boundaries/headers
_MAX_TRACKED_UPLOAD_BUCKETS = 2048


def _check_content_length(
    request: Request | None,
    max_bytes: int,
    label: str,
    *,
    overhead_bytes: int = 0,
) -> None:
    if request is None:
        return
    raw_len = (request.headers.get("content-length") or "").strip()
    if not raw_len:
        return
    try:
        declared = int(raw_len)
    except ValueError:
        return
    if declared > max_bytes + overhead_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"{label} exceeds maximum size of {max_bytes} bytes.",
        )


async def read_upload_file_bounded(
    file: UploadFile,
    max_bytes: int,
    *,
    request: Request | None = None,
    label: str = "File",
) -> bytes:
    """Read an `UploadFile` in 64 KiB chunks, aborting immediately with 413 if `max_bytes` is exceeded."""
    if max_bytes <= 0:
        raise HTTPException(
            status_code=413,
            detail=f"{label} exceeds maximum size of {max_bytes} bytes.",
        )

    # Pre-reject blatantly oversized multipart requests via Content-Length (allowing multipart overhead).
    _check_content_length(request, max_bytes, label, overhead_bytes=MULTIPART_OVERHEAD_BYTES)

    if file.size is not None and file.size > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"{label} exceeds maximum size of {max_bytes} bytes.",
        )

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"{label} exceeds maximum size of {max_bytes} bytes.",
            )
        chunks.append(chunk)

    if total == 0:
        raise HTTPException(status_code=400, detail=f"Uploaded {label.lower()} is empty.")
    return b"".join(chunks)


def enforce_upload_rate_limit(
    request: Request,
    *,
    actor_key: str,
    max_requests: int,
    window_seconds: float,
    bucket_attr: str = "_media_upload_rate_buckets",
    label: str = "media upload",
) -> None:
    """Enforce a bounded sliding-window request rate limit scoped to the FastAPI app instance."""
    if max_requests <= 0 or window_seconds <= 0:
        return

    buckets: OrderedDict[str, deque[float]] | None = getattr(request.app.state, bucket_attr, None)
    if buckets is None:
        buckets = OrderedDict()
        setattr(request.app.state, bucket_attr, buckets)

    now_mono = time.monotonic()
    cutoff = now_mono - window_seconds
    dq = buckets.get(actor_key)
    if dq is None:
        dq = deque()
        buckets[actor_key] = dq
        while len(buckets) > _MAX_TRACKED_UPLOAD_BUCKETS:
            buckets.popitem(last=False)
    else:
        buckets.move_to_end(actor_key)

    while dq and dq[0] <= cutoff:
        dq.popleft()

    if len(dq) >= max_requests:
        retry_after = max(1, math.ceil((dq[0] + window_seconds) - now_mono))
        raise HTTPException(
            status_code=429,
            detail=f"Too many {label} requests. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    dq.append(now_mono)


def enforce_upload_byte_quota(
    request: Request,
    *,
    actor_key: str,
    size_bytes: int,
    max_bytes_per_window: int,
    window_seconds: float,
    bucket_attr: str = "_media_upload_byte_buckets",
    label: str = "media upload",
) -> None:
    """Enforce a bounded sliding-window uploaded-byte quota scoped to the FastAPI app instance."""
    if max_bytes_per_window <= 0 or window_seconds <= 0 or size_bytes <= 0:
        return

    buckets: OrderedDict[str, deque[tuple[float, int]]] | None = getattr(
        request.app.state, bucket_attr, None
    )
    if buckets is None:
        buckets = OrderedDict()
        setattr(request.app.state, bucket_attr, buckets)

    now_mono = time.monotonic()
    cutoff = now_mono - window_seconds
    dq = buckets.get(actor_key)
    if dq is None:
        dq = deque()
        buckets[actor_key] = dq
        while len(buckets) > _MAX_TRACKED_UPLOAD_BUCKETS:
            buckets.popitem(last=False)
    else:
        buckets.move_to_end(actor_key)

    while dq and dq[0][0] <= cutoff:
        dq.popleft()

    used_bytes = sum(entry[1] for entry in dq)
    if used_bytes + size_bytes > max_bytes_per_window:
        retry_after = (
            max(1, math.ceil((dq[0][0] + window_seconds) - now_mono))
            if dq
            else max(1, math.ceil(window_seconds))
        )
        raise HTTPException(
            status_code=429,
            detail=f"Exceeded {label} bandwidth quota. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    dq.append((now_mono, size_bytes))


def get_upload_processing_semaphore(
    request: Request,
    *,
    max_concurrent: int = 4,
    attr_name: str = "_media_processing_semaphore",
) -> asyncio.Semaphore:
    """Return a bounded concurrency semaphore scoped to the FastAPI app instance."""
    sem: asyncio.Semaphore | None = getattr(request.app.state, attr_name, None)
    if sem is None:
        sem = asyncio.Semaphore(max(1, max_concurrent))
        setattr(request.app.state, attr_name, sem)
    return sem


async def stream_request_body_to_tempfile(
    request: Request,
    max_bytes: int,
    *,
    suffix: str = ".bin",
    label: str = "Uploaded video",
) -> tuple[Path, int]:
    """Stream a raw HTTP request body to a temp file in chunks with constant memory usage."""
    if max_bytes <= 0:
        raise HTTPException(
            status_code=413,
            detail=f"{label} exceeds maximum size of {max_bytes} bytes.",
        )
    _check_content_length(request, max_bytes, label)

    fd, tmp_name = tempfile.mkstemp(suffix=suffix, prefix="rsc_upload_")
    tmp_path = Path(tmp_name)
    total = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            async for chunk in request.stream():
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"{label} exceeds maximum size of {max_bytes} bytes.",
                    )
                await asyncio.to_thread(fh.write, chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail=f"{label} payload is empty.")
        return tmp_path, total
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


async def stream_upload_file_to_tempfile(
    file: UploadFile,
    max_bytes: int,
    *,
    suffix: str = ".bin",
    label: str = "Uploaded video",
) -> tuple[Path, int]:
    """Stream an `UploadFile` to a temp file in 64 KiB chunks with constant memory usage."""
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"{label} exceeds maximum size of {max_bytes} bytes.",
        )

    fd, tmp_name = tempfile.mkstemp(suffix=suffix, prefix="rsc_upload_")
    tmp_path = Path(tmp_name)
    total = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"{label} exceeds maximum size of {max_bytes} bytes.",
                    )
                await asyncio.to_thread(fh.write, chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail=f"{label} payload is empty.")
        return tmp_path, total
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
