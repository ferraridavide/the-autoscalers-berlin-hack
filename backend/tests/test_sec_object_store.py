"""Security regression tests for decoded-image memory exhaustion / decompression bombs."""

from __future__ import annotations

import io
import struct
import wave
import zlib
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from app.config import Settings
from app.main import create_app
from app.store import object_store as object_store_mod
from app.store.object_store import (
    _ACTIVE_WEB_SCAN_CHUNK_BYTES,
    MAX_IMAGE_DIMENSION,
    MAX_IMAGE_FRAMES,
    MAX_IMAGE_PIXELS,
    MAX_PNG_TEXT_CHUNK_BYTES,
    MAX_PNG_TEXT_MEMORY_BYTES,
    ImageDecompressionBombError,
    LocalObjectStore,
    validate_image_dimensions,
    validate_upload_content,
)


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", crc)


def _make_png_bomb(
    width: int,
    height: int,
    *,
    ac_tl_frames: int | None = None,
    ztxt_uncompressed_bytes: int | None = None,
    real_compressed_idat: bool = False,
) -> bytes:
    """Build a tiny valid-header PNG (optionally with real compressed IDAT, acTL, or zTXt bomb)."""
    # Use 1-bit grayscale when generating real compressed IDAT so even huge images take milliseconds.
    bit_depth = 1 if real_compressed_idat else 8
    color_type = 0 if real_compressed_idat else 2
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0)

    chunks = [b"\x89PNG\r\n\x1a\n", _png_chunk(b"IHDR", ihdr)]

    if ac_tl_frames is not None:
        # APNG acTL chunk: num_frames, num_plays
        chunks.append(_png_chunk(b"acTL", struct.pack(">II", ac_tl_frames, 0)))

    if ztxt_uncompressed_bytes is not None:
        compressed_text = zlib.compress(b"A" * ztxt_uncompressed_bytes, level=9)
        chunks.append(_png_chunk(b"zTXt", b"Comment\x00\x00" + compressed_text))

    if real_compressed_idat:
        row_bytes = (width + 7) // 8
        scanline = b"\x00" * (1 + row_bytes)
        comp = zlib.compressobj(level=9)
        idat_parts = [comp.compress(scanline) for _ in range(height)]
        idat_parts.append(comp.flush())
        idat = b"".join(idat_parts)
    else:
        idat = zlib.compress(b"\x00" * 64)

    chunks.append(_png_chunk(b"IDAT", idat))
    chunks.append(_png_chunk(b"IEND", b""))
    return b"".join(chunks)


def _make_gif_frame_bomb(
    num_frames: int,
    *,
    width: int = 16,
    height: int = 16,
    override_second_frame_dims: tuple[int, int] | None = None,
) -> bytes:
    """Build a compact GIF with `num_frames` descriptors (and optional oversized sub-frame)."""
    out = bytearray()
    out.extend(b"GIF89a")
    # Logical Screen Descriptor: global color table flag=1, 2 colors (size=0 -> 2 entries = 6 bytes)
    out.extend(struct.pack("<HHBBB", width, height, 0x80, 0, 0))
    out.extend(b"\x00\x00\x00\xff\xff\xff")  # Global color table

    for idx in range(num_frames):
        fw, fh = (
            override_second_frame_dims
            if (idx == 1 and override_second_frame_dims is not None)
            else (width, height)
        )
        # Image Descriptor (0x2C) + minimal LZW stream
        out.extend(b"\x2c")
        out.extend(struct.pack("<HHHHB", 0, 0, fw, fh, 0))
        out.extend(b"\x02\x02\x4c\x01\x00")

    out.extend(b"\x3b")
    return bytes(out)


def _make_valid_png(width: int = 800, height: int = 600, mode: str = "RGBA") -> bytes:
    color = (40, 120, 200, 255) if mode == "RGBA" else (40, 120, 200)
    img = Image.new(mode, (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_with_exif_orientation(width: int = 800, height: int = 600, orientation: int = 6) -> bytes:
    img = Image.new("RGB", (width, height), color=(20, 140, 90))
    exif = Image.Exif()
    exif[0x0112] = orientation
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _make_multipage_tiff(num_pages: int, *, page_size: tuple[int, int] = (32, 32)) -> bytes:
    pages = [Image.new("RGB", page_size, color=(i % 255, 100, 150)) for i in range(num_pages)]
    buf = io.BytesIO()
    pages[0].save(buf, format="TIFF", save_all=True, append_images=pages[1:])
    return buf.getvalue()


def _make_multipage_tiff_oversized_second_page() -> bytes:
    """Create a tiny 2-page TIFF whose page 0 is small (16x16) and page 1 declares 15000x15000."""
    # Minimal classic little-endian TIFF with two IFDs (header-only bomb on page 2).
    # IFD 0 at offset 8: 4 entries (ImageWidth=16, ImageLength=16, BitsPerSample=8, StripOffsets=100)
    def _ifd_entry(tag: int, typ: int, count: int, val: int) -> bytes:
        return struct.pack("<HHII", tag, typ, count, val)

    ifd0_offset = 8
    # 5 entries * 12 bytes + 2 (count) + 4 (next_ifd) = 66 bytes -> ends at 74
    ifd1_offset = 74
    pixel_offset = 140

    ifd0 = (
        struct.pack("<H", 5)
        + _ifd_entry(256, 4, 1, 16)  # ImageWidth
        + _ifd_entry(257, 4, 1, 16)  # ImageLength
        + _ifd_entry(258, 3, 1, 8)  # BitsPerSample
        + _ifd_entry(273, 4, 1, pixel_offset)  # StripOffsets
        + _ifd_entry(279, 4, 1, 256)  # StripByteCounts
        + struct.pack("<I", ifd1_offset)
    )
    ifd1 = (
        struct.pack("<H", 5)
        + _ifd_entry(256, 4, 1, 15_000)  # ImageWidth > MAX_IMAGE_DIMENSION
        + _ifd_entry(257, 4, 1, 15_000)  # ImageLength > MAX_IMAGE_DIMENSION
        + _ifd_entry(258, 3, 1, 8)
        + _ifd_entry(273, 4, 1, pixel_offset)
        + _ifd_entry(279, 4, 1, 256)
        + struct.pack("<I", 0)
    )
    header = b"II" + struct.pack("<HI", 42, ifd0_offset)
    return header + ifd0 + ifd1 + (b"\x00" * 256)


def test_pillow_global_limits_hardened() -> None:
    assert Image.MAX_IMAGE_PIXELS is not None
    assert Image.MAX_IMAGE_PIXELS <= MAX_IMAGE_PIXELS <= 25_000_000
    assert PngImagePlugin.MAX_TEXT_CHUNK <= MAX_PNG_TEXT_CHUNK_BYTES
    assert PngImagePlugin.MAX_TEXT_MEMORY <= MAX_PNG_TEXT_MEMORY_BYTES


def test_png_decompression_bombs_rejected_before_decode_and_disk_write(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path / "media")

    # 1. Massive 20,000 x 20,000 (400M px) real compressed PNG bomb (~40 KB)
    huge_bomb = _make_png_bomb(20_000, 20_000, real_compressed_idat=True)
    assert len(huge_bomb) < 128 * 1024  # Tiny compressed payload

    # 2. Mid-size 6,000 x 5,000 (30M px) bomb — below Pillow's ~89.5M default, above our 25M cap
    mid_bomb = _make_png_bomb(6_000, 5_000, real_compressed_idat=True)
    assert len(mid_bomb) < 64 * 1024

    # 3. Extreme single-dimension bombs (1M px total, under pixel cap, over 10,000 px edge cap)
    wide_bomb = _make_png_bomb(100_000, 10)
    tall_bomb = _make_png_bomb(10, 100_000)

    for label, payload in [
        ("20000x20000", huge_bomb),
        ("6000x5000", mid_bomb),
        ("100000x10", wide_bomb),
        ("10x100000", tall_bomb),
    ]:
        with patch.object(Image.Image, "load", side_effect=AssertionError(f"load() called for {label}")):
            with pytest.raises(ImageDecompressionBombError):
                validate_image_dimensions(payload)

            with pytest.raises(ImageDecompressionBombError):
                validate_upload_content(payload, mime_type="image/png", original_filename=f"{label}.png")

            with pytest.raises(ImageDecompressionBombError):
                store.put_bytes(payload, mime_type="image/png", original_filename=f"{label}.png")

    # Verify zero orphan blob or thumbnail files were persisted to disk
    assert list((tmp_path / "media" / "blobs").iterdir()) == []
    assert list((tmp_path / "media" / "thumbs").iterdir()) == []


def test_defense_in_depth_even_if_pillow_global_limit_is_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit header checks still reject bombs even if external code resets Image.MAX_IMAGE_PIXELS."""
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", None)
    store = LocalObjectStore(tmp_path / "media")
    bomb = _make_png_bomb(6_000, 5_000)  # 30M pixels > 25M cap

    with patch.object(Image.Image, "load", side_effect=AssertionError("load() must not be called")):
        with pytest.raises(ImageDecompressionBombError):
            store.put_bytes(bomb, mime_type="image/png", original_filename="bomb.png")

    assert list((tmp_path / "media" / "blobs").iterdir()) == []
    assert list((tmp_path / "media" / "thumbs").iterdir()) == []


def test_multiframe_and_metadata_bombs_rejected(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path / "media")

    # 1. Animated GIF with > MAX_IMAGE_FRAMES frames
    gif_many_frames = _make_gif_frame_bomb(MAX_IMAGE_FRAMES + 10)
    with pytest.raises(ImageDecompressionBombError):
        store.put_bytes(gif_many_frames, mime_type="image/gif", original_filename="many.gif")

    # 2. GIF with small 16x16 logical screen but oversized 15,000x15,000 second frame
    gif_hidden_subframe = _make_gif_frame_bomb(
        2, width=16, height=16, override_second_frame_dims=(15_000, 15_000)
    )
    with pytest.raises(ImageDecompressionBombError):
        store.put_bytes(gif_hidden_subframe, mime_type="image/gif", original_filename="subframe.gif")

    # 3. APNG declaring > MAX_IMAGE_FRAMES frames in acTL header
    apng_many_frames = _make_png_bomb(64, 64, ac_tl_frames=MAX_IMAGE_FRAMES + 5)
    with pytest.raises(ImageDecompressionBombError):
        store.put_bytes(apng_many_frames, mime_type="image/png", original_filename="many.png")

    # 4. PNG zTXt compressed metadata bomb (> MAX_PNG_TEXT_MEMORY_BYTES)
    ztxt_bomb = _make_png_bomb(64, 64, ztxt_uncompressed_bytes=MAX_PNG_TEXT_MEMORY_BYTES + 256 * 1024)
    with pytest.raises(ImageDecompressionBombError):
        store.put_bytes(ztxt_bomb, mime_type="image/png", original_filename="ztxt_bomb.png")

    # 5. Multi-page TIFF with > MAX_IMAGE_FRAMES pages
    tiff_many_pages = _make_multipage_tiff(MAX_IMAGE_FRAMES + 2)
    with pytest.raises(ImageDecompressionBombError):
        store.put_bytes(tiff_many_pages, mime_type="image/tiff", original_filename="many.tiff")

    # 6. 2-page TIFF with small page 0 and oversized page 1 (15,000x15,000)
    tiff_hidden_page = _make_multipage_tiff_oversized_second_page()
    with pytest.raises(ImageDecompressionBombError):
        store.put_bytes(tiff_hidden_page, mime_type="image/tiff", original_filename="hidden_page.tiff")

    assert list((tmp_path / "media" / "blobs").iterdir()) == []
    assert list((tmp_path / "media" / "thumbs").iterdir()) == []


def test_http_media_upload_rejects_decompression_bomb_cleanly(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=False,
    )
    app = create_app(settings=settings, property_service=None)

    bomb_png = _make_png_bomb(20_000, 20_000, real_compressed_idat=True)
    wide_png = _make_png_bomb(MAX_IMAGE_DIMENSION + 1, 10)

    with TestClient(app) as client:
        for fname, payload in [("bomb.png", bomb_png), ("wide.png", wide_png)]:
            res = client.post(
                "/api/v1/media/upload",
                files={"file": (fname, payload, "image/png")},
            )
            assert res.status_code in (400, 413, 415, 422), (
                f"Expected clean 4xx rejection for {fname}, got {res.status_code}: {res.text}"
            )

        # Ensure nothing was written to media storage
        assert list((tmp_path / "media" / "blobs").iterdir()) == []
        assert list((tmp_path / "media" / "thumbs").iterdir()) == []


def test_valid_images_and_exif_orientation_and_corrupted_bytes_happy_path(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path / "media")

    # 1. Valid RGBA PNG
    png_bytes = _make_valid_png(800, 600, mode="RGBA")
    assert validate_upload_content(png_bytes, mime_type="image/png", original_filename="roof.png") == "image/png"
    stored_png = store.put_bytes(png_bytes, mime_type="image/png", original_filename="roof.png")
    assert stored_png.width == 800
    assert stored_png.height == 600
    assert stored_png.thumbnail_key is not None
    with Image.open(store.resolve_path(stored_png.thumbnail_key)) as thumb:
        assert thumb.format == "JPEG"
        assert thumb.size == (480, 360)

    # 2. Valid JPEG with EXIF Orientation=6 (90° CW): dimensions swapped & thumbnail upright + EXIF stripped
    jpg_bytes = _make_jpeg_with_exif_orientation(800, 600, orientation=6)
    stored_jpg = store.put_bytes(jpg_bytes, mime_type="image/jpeg", original_filename="rotated.jpg")
    assert stored_jpg.width == 600
    assert stored_jpg.height == 800
    assert stored_jpg.thumbnail_key is not None
    with Image.open(store.resolve_path(stored_jpg.thumbnail_key)) as thumb:
        assert thumb.size == (360, 480)
        assert len(thumb.getexif()) == 0

    # 3. Valid small animated GIF (3 frames, genuinely encoded)
    gif_frames = [
        Image.new("RGB", (64, 48), color=c)
        for c in ((200, 40, 40), (40, 200, 40), (40, 40, 200))
    ]
    gif_buf = io.BytesIO()
    gif_frames[0].save(gif_buf, format="GIF", save_all=True, append_images=gif_frames[1:])
    stored_gif = store.put_bytes(gif_buf.getvalue(), mime_type="image/gif", original_filename="anim.gif")
    assert stored_gif.width == 64
    assert stored_gif.height == 48
    assert stored_gif.thumbnail_key is not None

    # 4. Corrupted non-image bytes remain accepted without crashing (downstream quality check flags corrupted_image)
    corrupt = b"not-a-jpeg-12345"
    assert validate_upload_content(corrupt, mime_type="image/jpeg", original_filename="bad.jpg") == "image/jpeg"
    stored_corrupt = store.put_bytes(corrupt, mime_type="image/jpeg", original_filename="bad.jpg")
    assert stored_corrupt.width is None
    assert stored_corrupt.height is None
    assert stored_corrupt.thumbnail_key is None


def _make_valid_gif(width: int = 32, height: int = 32) -> bytes:
    img = Image.new("RGB", (width, height), color=(120, 80, 200))
    buf = io.BytesIO()
    img.save(buf, format="GIF")
    return buf.getvalue()


def _make_valid_webp(width: int = 64, height: int = 48) -> bytes:
    img = Image.new("RGB", (width, height), color=(60, 180, 90))
    buf = io.BytesIO()
    img.save(buf, format="WEBP")
    return buf.getvalue()


def _make_valid_wav(num_frames: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * num_frames)
    return buf.getvalue()


def test_polyglot_active_web_payloads_rejected_beyond_4096_and_64kib(tmp_path: Path) -> None:
    """Valid binary headers (GIF/PNG) with active web payloads past 4 KiB and 64 KiB are rejected."""
    valid_gif = _make_valid_gif()
    valid_png = _make_valid_png(64, 48, mode="RGB")

    # 1. Valid GIF89a header + padding (>4096 bytes) + <script> payload
    gif_polyglot_over_4k = valid_gif + (b"\x00" * 5000) + b"<script>alert(1)</script>"
    with pytest.raises(ValueError, match="disallowed HTML/SVG/script markup"):
        validate_upload_content(
            gif_polyglot_over_4k, mime_type="image/gif", original_filename="poly_4k.gif"
        )

    # 2. Valid GIF89a header + padding (>64 KiB) + <script> payload
    gif_polyglot_over_64k = valid_gif + (b"\x00" * (70 * 1024)) + b"<script>alert(1)</script>"
    with pytest.raises(ValueError, match="disallowed HTML/SVG/script markup"):
        validate_upload_content(
            gif_polyglot_over_64k, mime_type="image/gif", original_filename="poly_64k.gif"
        )

    # 3. Valid GIF89a header with <script> straddling the exact 64 KiB chunk boundary
    boundary_pad_len = _ACTIVE_WEB_SCAN_CHUNK_BYTES - len(valid_gif) - 4
    gif_polyglot_boundary = valid_gif + (b"\x00" * boundary_pad_len) + b"<script>alert(1)</script>"
    with pytest.raises(ValueError, match="disallowed HTML/SVG/script markup"):
        validate_upload_content(
            gif_polyglot_boundary, mime_type="image/gif", original_filename="poly_boundary.gif"
        )

    # 4. Valid PNG header + <script> payload embedded past byte 4096 (and in a valid PNG tEXt chunk)
    png_polyglot_over_4k = valid_png + (b"\x00" * 5000) + b"<script>alert(1)</script>"
    with pytest.raises(ValueError, match="disallowed HTML/SVG/script markup"):
        validate_upload_content(
            png_polyglot_over_4k, mime_type="image/png", original_filename="poly_4k.png"
        )

    # Valid PNG structure with tEXt chunk after >4096 bytes of padding before IEND
    png_without_iend = valid_png[:-12]
    pad_chunk = _png_chunk(b"tEXt", b"Pad\x00" + (b"x" * 5000))
    xss_chunk = _png_chunk(b"tEXt", b"Comment\x00<script>alert(1)</script>")
    png_chunk_polyglot = png_without_iend + pad_chunk + xss_chunk + valid_png[-12:]
    with pytest.raises(ValueError, match="disallowed HTML/SVG/script markup"):
        validate_upload_content(
            png_chunk_polyglot, mime_type="image/png", original_filename="chunk_poly.png"
        )

    # 5. Other unambiguous polyglot markers past 4096 bytes inside binary headers
    for marker in (
        b"<!DOCTYPE html><body>x</body>",
        b"<html><body>x</body></html>",
        b"<svg onload=alert(1)>",
        b"javascript:alert(1)",
    ):
        payload = valid_gif + (b"\x00" * 5000) + marker
        with pytest.raises(ValueError, match="disallowed HTML/SVG/script markup"):
            validate_upload_content(payload, mime_type="image/gif", original_filename="poly.gif")

    # 6. End-to-end HTTP upload rejects GIF/PNG >4KiB and >64KiB polyglots with 415 and 0 disk writes
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=False,
    )
    app = create_app(settings=settings, property_service=None)
    with TestClient(app) as client:
        for fname, payload, ctype in [
            ("poly_4k.gif", gif_polyglot_over_4k, "image/gif"),
            ("poly_64k.gif", gif_polyglot_over_64k, "image/gif"),
            ("poly_4k.png", png_chunk_polyglot, "image/png"),
        ]:
            res = client.post(
                "/api/v1/media/upload",
                files={"file": (fname, payload, ctype)},
            )
            assert res.status_code == 415, f"Expected 415 for {fname}, got {res.status_code}: {res.text}"

    assert list((tmp_path / "media" / "blobs").iterdir()) == []
    assert list((tmp_path / "media" / "thumbs").iterdir()) == []


def test_clean_valid_media_payloads_accepted_without_false_positives() -> None:
    """Clean valid GIF, PNG, JPEG, WebP, and audio payloads (including >64 KiB) remain accepted."""
    valid_gif = _make_valid_gif(64, 64)
    # Use a larger multi-color PNG (>64 KiB) to exercise multi-chunk scanning on real compressed bytes
    large_img = Image.effect_noise((320, 320), 40.0).convert("RGB")
    large_png_buf = io.BytesIO()
    large_img.save(large_png_buf, format="PNG")
    large_png = large_png_buf.getvalue()
    assert len(large_png) > _ACTIVE_WEB_SCAN_CHUNK_BYTES

    valid_jpeg = _make_jpeg_with_exif_orientation(640, 480, orientation=6)
    valid_webp = _make_valid_webp(128, 96)
    valid_wav = _make_valid_wav(num_frames=8000)
    valid_ogg = b"OggS" + (b"\x00\x02\x01\x03" * 2000)
    valid_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + (b"\xff\xfb\x90\x00" * 2000)

    cases = [
        (valid_gif, "image/gif", "clean.gif"),
        (large_png, "image/png", "clean_large.png"),
        (valid_jpeg, "image/jpeg", "clean.jpg"),
        (valid_webp, "image/webp", "clean.webp"),
        (valid_wav, "audio/wav", "memo.wav"),
        (valid_ogg, "audio/ogg", "memo.ogg"),
        (valid_mp3, "audio/mpeg", "memo.mp3"),
    ]
    for payload, mime, fname in cases:
        assert validate_upload_content(payload, mime_type=mime, original_filename=fname) == mime


def test_image_dimension_validation_runs_at_most_once_per_upload(tmp_path: Path) -> None:
    """Image header/dimension validation executes exactly once per saved image (direct & HTTP)."""
    store = LocalObjectStore(tmp_path / "media")
    png_direct = _make_valid_png(320, 240, mode="RGB")

    # 1. Direct put_bytes opens and validates the image header exactly once
    with (
        patch.object(
            object_store_mod,
            "_validate_opened_image",
            wraps=object_store_mod._validate_opened_image,
        ) as validate_spy,
        patch.object(
            object_store_mod,
            "_open_image_checked",
            wraps=object_store_mod._open_image_checked,
        ) as open_spy,
    ):
        stored = store.put_bytes(png_direct, mime_type="image/png", original_filename="direct.png")
        assert stored.width == 320
        assert stored.height == 240
        assert stored.thumbnail_key is not None
        assert validate_spy.call_count == 1
        assert open_spy.call_count == 1

    # 2. validate_upload_content + put_bytes flow validates headers exactly once total
    png_flow = _make_valid_png(400, 300, mode="RGBA")
    with patch.object(
        object_store_mod,
        "_validate_opened_image",
        wraps=object_store_mod._validate_opened_image,
    ) as validate_spy:
        assert (
            validate_upload_content(png_flow, mime_type="image/png", original_filename="flow.png")
            == "image/png"
        )
        stored_flow = store.put_bytes(png_flow, mime_type="image/png", original_filename="flow.png")
        assert stored_flow.width == 400
        assert stored_flow.height == 300
        assert validate_spy.call_count == 1

    # 3. Full HTTP /api/v1/media/upload executes _validate_opened_image & _validate_gif_frames once
    settings = Settings(
        data_dir=tmp_path / "http",
        db_path=tmp_path / "http" / "app.db",
        media_dir=tmp_path / "http" / "media",
        auto_enrich_property=False,
        auth_required=False,
    )
    app = create_app(settings=settings, property_service=None)

    gif_frames = [
        Image.new("RGB", (48, 36), color=c)
        for c in ((180, 30, 30), (30, 180, 30), (30, 30, 180))
    ]
    gif_buf = io.BytesIO()
    gif_frames[0].save(gif_buf, format="GIF", save_all=True, append_images=gif_frames[1:])
    gif_bytes = gif_buf.getvalue()

    with TestClient(app) as client:
        with (
            patch.object(
                object_store_mod,
                "_validate_opened_image",
                wraps=object_store_mod._validate_opened_image,
            ) as validate_spy,
            patch.object(
                object_store_mod,
                "_validate_gif_frames",
                wraps=object_store_mod._validate_gif_frames,
            ) as gif_spy,
        ):
            res = client.post(
                "/api/v1/media/upload",
                files={"file": ("anim.gif", gif_bytes, "image/gif")},
            )
            assert res.status_code == 200, res.text
            assert validate_spy.call_count == 1
            assert gif_spy.call_count == 1

        # Re-uploading the same bytes in a fresh request still validates once (no stale cache leak)
        with patch.object(
            object_store_mod,
            "_validate_opened_image",
            wraps=object_store_mod._validate_opened_image,
        ) as validate_spy:
            res2 = client.post(
                "/api/v1/media/upload",
                files={"file": ("anim2.gif", gif_bytes, "image/gif")},
            )
            assert res2.status_code == 200, res2.text
            assert validate_spy.call_count == 1
