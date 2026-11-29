"""Bounded chunked upload helpers preventing unbounded RAM buffering (DoS mitigation)."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from fastapi import HTTPException, Request, UploadFile

UPLOAD_CHUNK_BYTES = 64 * 1024  # 64 KiB


def _check_content_length(request: Request | None, max_bytes: int, label: str) -> None:
    if request is None:
        return
    raw_len = (request.headers.get("content-length") or "").strip()
    if not raw_len:
        return
    try:
        declared = int(raw_len)
    except ValueError:
        return
    if declared > max_bytes:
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
    # Note: multipart bodies include boundary/form overhead; only pre-reject when file.size itself exceeds max_bytes.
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


async def stream_request_body_to_tempfile(
    request: Request,
    max_bytes: int,
    *,
    suffix: str = ".bin",
    label: str = "Uploaded video",
) -> tuple[Path, int]:
    """Stream a raw HTTP request body to a temp file in chunks with constant memory usage."""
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
