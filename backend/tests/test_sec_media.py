"""Security regression tests for media routes (/api/v1/media/*).

Covers:
1. Stored XSS prevention (HTML/SVG/XHTML/XML/JS/UTF-16/padded/GIF-polyglot/extension-bypass
   upload rejection + strict response headers nosniff/CSP/X-Frame-Options/attachment +
   defense-in-depth sniffing of legacy stored files).
2. Unauthenticated upload rejection, homeowner unbound-upload rejection, oversized upload
   rejection (413), empty upload rejection (400), image decompression bomb rejection (422),
   and per-actor/IP rate & byte-quota limits (429 + Retry-After).
3. Cross-homeowner media download/thumbnail/upload IDOR rejection (403) and valid authorized
   homeowner + backoffice upload/download flows.
"""

from __future__ import annotations

import io
import struct
import zlib
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from app.agent import DummySessionAgent
from app.config import Settings
from app.main import create_app
from app.services.voice_memo import TranscriptionResult
from app.services.vonage_verify import VerifyExpiredError, VerifyInvalidCodeError


class _StubVerifyService:
    """Deterministic Vonage Verify stub for backoffice authentication in security tests."""

    def __init__(self, expected_code: str = "246810") -> None:
        self.expected_code = expected_code
        self._counter = 0
        self._active: dict[str, str] = {}

    async def start_verification(self, phone_e164: str) -> str:
        self._counter += 1
        req_id = f"req_sec_media_{self._counter}"
        self._active[req_id] = phone_e164
        return req_id

    async def check_verification(self, request_id: str, code: str) -> bool:
        if request_id not in self._active:
            raise VerifyExpiredError("Expired")
        if code != self.expected_code:
            raise VerifyInvalidCodeError("Invalid code")
        del self._active[request_id]
        return True

    async def cancel_verification(self, request_id: str) -> None:
        self._active.pop(request_id, None)


class _StubVoiceService:
    """Counts transcription calls so tests verify rejected uploads never hit STT workers."""

    def __init__(self) -> None:
        self.calls: int = 0

    async def transcribe_file(
        self,
        audio_path: Path,
        *,
        mime_type: str | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        self.calls += 1
        return TranscriptionResult(
            text="meter cabinet check",
            language=language or "en",
            provider="stub",
            model_name="stub",
            duration_seconds=1.2,
        )


def _make_png_bytes(width: int = 64, height: int = 48) -> bytes:
    img = Image.new("RGB", (width, height), color=(20, 110, 190))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_png_bomb_header(width: int = 20_000, height: int = 20_000) -> bytes:
    """Create a tiny valid-header PNG claiming 400 MP to trigger decompression bomb rejection."""
    sig = b"\x89PNG\r\n\x1a\n"

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" * 16)
    return sig + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _auth_settings(
    tmp_path: Path,
    *,
    max_upload_bytes: int = 5 * 1024 * 1024,
    backoffice_phone: str = "+4915100099901",
) -> Settings:
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        max_upload_bytes=max_upload_bytes,
        auto_enrich_property=False,
        auto_transcribe_voice_memos=False,
        auth_required=True,
        backoffice_allowed_phones=(backoffice_phone,),
    )


def _login_backoffice(client: TestClient, phone: str = "+4915100099901") -> dict[str, str]:
    start = client.post("/api/v1/auth/otp/start", json={"phone_number": phone})
    assert start.status_code == 200, start.text
    verify = client.post(
        "/api/v1/auth/otp/verify",
        json={
            "challenge_id": start.json()["challenge_id"],
            "phone_number": phone,
            "code": "246810",
        },
    )
    assert verify.status_code == 200, verify.text
    return {"Authorization": f"Bearer {verify.json()['access_token']}"}


def _list_media_files(tmp_path: Path) -> set[Path]:
    media_root = tmp_path / "media"
    if not media_root.exists():
        return set()
    return {p for p in media_root.rglob("*") if p.is_file()}


def test_stored_xss_upload_rejections_and_safe_serve_headers(tmp_path: Path) -> None:
    """Block HTML/SVG/XHTML/JS/UTF-16/padded/GIF-polyglot/extension-bypass uploads and harden responses."""
    app = create_app(
        settings=_auth_settings(tmp_path),
        agent=DummySessionAgent(),
        property_service=None,
        verify_service=_StubVerifyService(),
        voice_service=None,
    )
    with TestClient(app) as client:
        bo_headers = _login_backoffice(client)
        files_before = _list_media_files(tmp_path)

        # 1. Dangerous active payloads and smuggling bypasses MUST be rejected (415) with 0 disk writes
        utf16_svg = b"\xff\xfe" + "<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>".encode(
            "utf-16-le"
        )
        nul_padded_script = b"<\x00s\x00c\x00r\x00i\x00p\x00t\x00>alert(1)</script>"
        padded_xss = (b" " * 5000) + b"<!-- pad --><script>alert(1)</script>"
        gif_polyglot = b"GIF89a<html><script>alert(1)</script></html>"
        valid_png = _make_png_bytes()

        malicious_cases = [
            ("poc.html", b"<html><script>alert(1)</script></html>", "text/html"),
            ("vector.svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>", "image/svg+xml"),
            ("page.xhtml", b"<html xmlns='http://www.w3.org/1999/xhtml'><script>alert(1)</script></html>", "application/xhtml+xml"),
            ("script.js", b"fetch('/api/v1/audits')", "text/javascript"),
            ("doc.xml", b"<?xml version='1.0'?><root/>", "application/xml"),
            ("ssi.shtml", valid_png, "image/png"),
            ("archive.mhtml", valid_png, "image/png"),
            ("trailing_space.html ", valid_png, "image/png"),
            ("trailing_dot.svg.", valid_png, "image/png"),
            ("nul_bypass.html\x00.png", valid_png, "image/png"),
            ("encoded_nul.html%00.png", valid_png, "image/png"),
            ("img_event.png", b"<img src=x onerror=alert(1)>", "image/png"),
            ("utf16_svg.png", utf16_svg, "image/png"),
            ("nul_script.jpg", nul_padded_script, "image/jpeg"),
            ("padded_xss.jpg", padded_xss, "image/jpeg"),
            ("polyglot.gif", gif_polyglot, "image/gif"),
            ("txt_xss.txt", b"<script>alert(document.domain)</script>", "text/plain"),
        ]
        for filename, payload, content_type in malicious_cases:
            res = client.post(
                "/api/v1/media/upload",
                headers=bo_headers,
                files={"file": (filename, payload, content_type)},
            )
            assert res.status_code == 415, (
                f"Expected 415 for {filename!r} ({content_type}), got {res.status_code}: {res.text}"
            )
        assert _list_media_files(tmp_path) == files_before

        # 2. Safe raster image serves inline with strict security headers
        up_png = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("cabinet.png", valid_png, "image/png")},
        )
        assert up_png.status_code == 200, up_png.text
        png_id = up_png.json()["media_id"]

        raw_png = client.get(f"/api/v1/media/{png_id}", headers=bo_headers)
        assert raw_png.status_code == 200
        assert raw_png.headers["content-type"] == "image/png"
        assert raw_png.headers["x-content-type-options"] == "nosniff"
        assert "default-src 'none'" in raw_png.headers["content-security-policy"]
        assert "sandbox" in raw_png.headers["content-security-policy"]
        assert raw_png.headers["x-frame-options"] == "DENY"
        assert "private" in raw_png.headers["cache-control"]
        assert "content-disposition" not in raw_png.headers
        assert raw_png.content == valid_png

        thumb_png = client.get(f"/api/v1/media/{png_id}/thumbnail", headers=bo_headers)
        assert thumb_png.status_code == 200
        assert thumb_png.headers["content-type"] == "image/jpeg"
        assert thumb_png.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in thumb_png.headers["content-security-policy"]
        assert thumb_png.headers["x-frame-options"] == "DENY"

        # 3. Non-inline document (PDF / text) is forced to octet-stream + attachment + strict headers
        up_pdf = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("roof_plan.pdf", b"%PDF-1.4\n%safe\n", "application/pdf")},
        )
        assert up_pdf.status_code == 200, up_pdf.text
        pdf_res = client.get(f"/api/v1/media/{up_pdf.json()['media_id']}", headers=bo_headers)
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"].startswith("application/octet-stream")
        assert pdf_res.headers["content-disposition"] == 'attachment; filename="roof_plan.pdf"'
        assert pdf_res.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in pdf_res.headers["content-security-policy"]

        # 4. Defense-in-depth on serve: legacy stored HTML, SVG, AND spoofed image/png containing HTML
        for legacy_name, legacy_mime, legacy_bytes in [
            ("legacy.html", "text/html", b"<html><script>alert(1)</script></html>"),
            ("legacy.svg", "image/svg+xml", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"),
            ("spoofed.png", "image/png", b"<html><script>alert('spoofed')</script></html>"),
        ]:
            obj = app.state.container.object_store.put_bytes(
                legacy_bytes,
                mime_type=legacy_mime,
                original_filename=legacy_name,
            )
            app.state.container.store.save_media_record(
                media_id=obj.media_id,
                installation_id=None,
                thread_id=None,
                uploaded_by="homeowner",
                kind="document",
                role=None,
                original_filename=legacy_name,
                mime_type=legacy_mime,
                storage_key=obj.storage_key,
                thumbnail_key=None,
                size_bytes=obj.size_bytes,
                width=None,
                height=None,
                duration_seconds=None,
                sha256=obj.sha256,
            )
            served = client.get(f"/api/v1/media/{obj.media_id}", headers=bo_headers)
            assert served.status_code == 200
            assert served.headers["content-type"].startswith("application/octet-stream")
            assert served.headers["x-content-type-options"] == "nosniff"
            assert "sandbox" in served.headers["content-security-policy"]
            cd = served.headers.get("content-disposition", "")
            assert cd.startswith("attachment; filename=")
            if legacy_name.endswith((".html", ".svg")):
                assert cd.endswith('.bin"')


def test_media_auth_idor_and_unbound_homeowner_upload_blocked(tmp_path: Path) -> None:
    """Reject unauthenticated uploads/downloads, unbound homeowner uploads, and cross-homeowner IDOR."""
    voice_stub = _StubVoiceService()
    app = create_app(
        settings=_auth_settings(tmp_path),
        agent=DummySessionAgent(),
        property_service=None,
        verify_service=_StubVerifyService(),
        voice_service=voice_stub,
    )
    png_bytes = _make_png_bytes()

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
        TestClient(app) as anon_client,
    ):
        bo_headers = _login_backoffice(bo_client)

        reg_a = ho_a_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100010101", "display_name": "Homeowner A"},
        )
        assert reg_a.status_code == 200, reg_a.text
        tok_a = reg_a.json()["session_token"]

        reg_b = ho_b_client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+4915100020202", "display_name": "Homeowner B"},
        )
        assert reg_b.status_code == 200, reg_b.text
        tok_b = reg_b.json()["session_token"]

        audit_a = bo_client.post(
            "/api/v1/audits",
            headers=bo_headers,
            json={"homeowner_phone": "+4915100010101", "address": "Sonnenweg 1, Berlin"},
        ).json()
        audit_b = bo_client.post(
            "/api/v1/audits",
            headers=bo_headers,
            json={"homeowner_phone": "+4915100020202", "address": "Sonnenweg 2, Berlin"},
        ).json()

        files_before = _list_media_files(tmp_path)

        # 1. Unauthenticated upload is rejected with 401 and writes nothing to disk
        unauth_up = anon_client.post(
            "/api/v1/media/upload",
            data={"thread_id": audit_a["thread_id"], "transcribe": "true"},
            files={"file": ("unauth.ogg", b"OggS-unauth-audio", "audio/ogg")},
        )
        assert unauth_up.status_code == 401
        assert _list_media_files(tmp_path) == files_before
        assert voice_stub.calls == 0

        # 2. Authenticated homeowner CANNOT upload unbound orphan files or trigger transcription without an owned thread/audit
        unbound_up = ho_a_client.post(
            "/api/v1/media/upload",
            data={"transcribe": "true"},
            files={"file": ("orphan.ogg", b"OggS-orphan-audio", "audio/ogg")},
        )
        assert unbound_up.status_code == 403
        assert _list_media_files(tmp_path) == files_before
        assert voice_stub.calls == 0

        # 3. Homeowner B CANNOT upload into Homeowner A's thread_id or audit_id, or mismatched pair
        for bad_data in [
            {"thread_id": audit_a["thread_id"]},
            {"audit_id": audit_a["audit_id"]},
            {"thread_id": audit_b["thread_id"], "audit_id": audit_a["audit_id"]},
        ]:
            cross_up = ho_b_client.post(
                "/api/v1/media/upload",
                data=bad_data,
                files={"file": ("cross.png", png_bytes, "image/png")},
            )
            assert cross_up.status_code == 403, f"Expected 403 for {bad_data}, got {cross_up.status_code}"
        assert _list_media_files(tmp_path) == files_before

        # 4. Authorized homeowner A upload to own audit_id (trying to spoof uploaded_by/role) succeeds safely
        ok_up = ho_a_client.post(
            "/api/v1/media/upload",
            data={
                "audit_id": audit_a["audit_id"],
                "uploaded_by": "installer",
                "role": "agent_voice",
            },
            files={"file": ("own_meter.png", png_bytes, "image/png")},
        )
        assert ok_up.status_code == 200, ok_up.text
        meta_a = ok_up.json()
        media_a_id = meta_a["media_id"]
        rec_a = app.state.container.store.get_media_record(media_a_id)
        assert rec_a is not None
        assert rec_a.uploaded_by == "homeowner"
        assert rec_a.role == "homeowner_photo"
        assert rec_a.installation_id == audit_a["audit_id"]
        assert rec_a.thread_id == audit_a["thread_id"]

        # 5. Homeowner A can fetch own raw media + thumbnail (via cookie AND X-Homeowner-Token)
        assert ho_a_client.get(f"/api/v1/media/{media_a_id}").status_code == 200
        assert ho_a_client.get(f"/api/v1/media/{media_a_id}/thumbnail").status_code == 200
        assert (
            anon_client.get(
                f"/api/v1/media/{media_a_id}",
                headers={"X-Homeowner-Token": tok_a},
            ).status_code
            == 200
        )

        # 6. Unauthenticated caller gets 401 on raw media + thumbnail
        assert anon_client.get(f"/api/v1/media/{media_a_id}").status_code == 401
        assert anon_client.get(f"/api/v1/media/{media_a_id}/thumbnail").status_code == 401

        # 7. Cross-homeowner IDOR: Homeowner B gets 403 on Homeowner A's raw media + thumbnail (cookie & header)
        assert ho_b_client.get(f"/api/v1/media/{media_a_id}").status_code == 403
        assert ho_b_client.get(f"/api/v1/media/{media_a_id}/thumbnail").status_code == 403
        assert (
            anon_client.get(
                f"/api/v1/media/{media_a_id}",
                headers={"X-Homeowner-Token": tok_b},
            ).status_code
            == 403
        )

        # 8. Backoffice can upload unbound bulk-audit media and read both unbound and homeowner media;
        #    homeowners cannot read unbound backoffice media (403)
        bo_up = bo_client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("bulk_photo.png", png_bytes, "image/png")},
        )
        assert bo_up.status_code == 200, bo_up.text
        bo_media_id = bo_up.json()["media_id"]

        assert ho_a_client.get(f"/api/v1/media/{bo_media_id}").status_code == 403
        assert ho_a_client.get(f"/api/v1/media/{bo_media_id}/thumbnail").status_code == 403
        assert bo_client.get(f"/api/v1/media/{bo_media_id}", headers=bo_headers).status_code == 200
        assert bo_client.get(f"/api/v1/media/{media_a_id}", headers=bo_headers).status_code == 200


def test_media_upload_size_bomb_and_rate_quota_limits(tmp_path: Path) -> None:
    """Enforce bounded size limits (413), decompression bomb rejection (422), and rate/quota guards (429)."""
    voice_stub = _StubVoiceService()
    app = create_app(
        settings=_auth_settings(tmp_path, max_upload_bytes=1024),
        agent=DummySessionAgent(),
        property_service=None,
        verify_service=_StubVerifyService(),
        voice_service=voice_stub,
    )
    # Tighten app-scoped limits so we can test 429 enforcement deterministically
    app.state.media_upload_window_seconds = 60.0
    app.state.media_upload_max_per_window = 5
    app.state.media_transcribe_max_per_window = 1
    app.state.media_upload_max_bytes_per_window = 1200

    with TestClient(app) as client:
        bo_headers = _login_backoffice(client)

        # 1. Oversized upload (> max_upload_bytes) -> 413 with 0 disk writes
        files_before = _list_media_files(tmp_path)
        oversized = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("too_big.txt", b"A" * 1025, "text/plain")},
        )
        assert oversized.status_code == 413
        assert _list_media_files(tmp_path) == files_before

        # 2. Empty upload -> 400
        empty = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("empty.txt", b"", "text/plain")},
        )
        assert empty.status_code == 400

        # 3. Decompression bomb PNG -> 422 (and 0 files persisted)
        bomb = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("bomb.png", _make_png_bomb_header(), "image/png")},
        )
        assert bomb.status_code == 422, bomb.text
        assert _list_media_files(tmp_path) == files_before

        # 4. Transcribe rate limit (max 1 per window) -> first succeeds, second returns 429 + Retry-After
        tr1 = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            data={"transcribe": "true"},
            files={"file": ("v1.ogg", b"OggS-audio-1", "audio/ogg")},
        )
        assert tr1.status_code == 200, tr1.text
        assert voice_stub.calls == 1

        tr2 = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            data={"transcribe": "true"},
            files={"file": ("v2.ogg", b"OggS-audio-2", "audio/ogg")},
        )
        assert tr2.status_code == 429
        assert "retry-after" in tr2.headers
        assert voice_stub.calls == 1

        # 5. Rolling byte quota enforcement -> exceeding 1200 bytes in window returns 429 + Retry-After
        #    (Raise request count limit temporarily so byte quota is specifically exercised)
        app.state.media_upload_max_per_window = 50
        ok_chunk = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("chunk1.txt", b"B" * 800, "text/plain")},
        )
        assert ok_chunk.status_code == 200, ok_chunk.text

        over_quota = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("chunk2.txt", b"C" * 500, "text/plain")},
        )
        assert over_quota.status_code == 429
        assert "retry-after" in over_quota.headers

        # 6. Request count rate limit -> 429 + Retry-After
        app.state.media_upload_max_bytes_per_window = 10_000_000
        app.state.media_upload_max_per_window = 1
        request_limited = client.post(
            "/api/v1/media/upload",
            headers=bo_headers,
            files={"file": ("tiny.txt", b"ok", "text/plain")},
        )
        assert request_limited.status_code == 429
        assert "retry-after" in request_limited.headers
