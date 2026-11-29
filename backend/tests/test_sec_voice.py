"""Security regression tests for Voice APIs (`backend/app/routes/voice.py`).

Covers:
1. Unauthenticated rejection (401) across all 7 voice endpoints (no bulk disclosure, no upload/transcribe).
2. Cross-homeowner read/write IDOR rejection (401 on backoffice-only routes, 403 on cross-homeowner routes).
3. Cross-audit evidence injection prevention (unbound homeowner upload, mismatched thread_id/audit_id,
   missing audit/thread, pre-storage validation so rejected requests write no files or DB/STT entries).
4. Homeowner-message impersonation & sender spoofing prevention (`send_message=true`, `phone_number`, `uploaded_by`).
5. Active-content / spoofed MIME upload rejection on `/api/v1/voice/memos`.
6. Authorized backoffice and homeowner happy paths (cookie + X-Homeowner-Token header).
"""

from __future__ import annotations

import asyncio
import io
import math
import struct
import threading
import time
import wave
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.agent import DummySessionAgent
from app.config import Settings
from app.main import create_app
from app.models import TranscriptSegment
from app.services.voice_memo import TranscriptionResult
from app.services.vonage_verify import VerifyExpiredError, VerifyInvalidCodeError


BACKOFFICE_PHONE = "+4915100099900"
HOMEOWNER_A_PHONE = "+4915100011111"
HOMEOWNER_B_PHONE = "+4915100022222"


def _make_wav_bytes(
    duration_s: float = 0.25,
    sample_rate: int = 16_000,
    freq_hz: float = 440.0,
) -> bytes:
    """Build a valid 16-bit mono PCM WAV payload."""
    num_frames = int(duration_s * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(num_frames):
            val = int(10_000 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


class _StubVerifyProvider:
    def __init__(self, expected_code: str = "246810") -> None:
        self.expected_code = expected_code
        self._active: dict[str, str] = {}
        self._seq = 0

    async def start_verification(self, phone_e164: str) -> str:
        self._seq += 1
        req_id = f"vreq_{self._seq}"
        self._active[req_id] = phone_e164
        return req_id

    async def check_verification(self, request_id: str, code: str) -> bool:
        if request_id not in self._active:
            raise VerifyExpiredError("Expired")
        if code != self.expected_code:
            raise VerifyInvalidCodeError("Invalid")
        del self._active[request_id]
        return True

    async def cancel_verification(self, request_id: str) -> None:
        self._active.pop(request_id, None)


class _StubVoiceService:
    def __init__(self, text: str = "Basement meter cabinet has three fuses.") -> None:
        self.text = text
        self.calls: list[dict[str, Any]] = []

    async def transcribe_file(
        self,
        audio_path: Path,
        *,
        mime_type: str | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        self.calls.append({"audio_path": audio_path, "mime_type": mime_type, "language": language})
        return TranscriptionResult(
            text=self.text,
            segments=[TranscriptSegment(text=self.text, start_s=0.0, stop_s=1.2)],
            language=language or "en",
            provider="gradium",
            model_name="default",
            request_id=f"req_{uuid4().hex[:8]}",
            duration_seconds=1.2,
        )


def _make_sec_app(
    tmp_path: Path,
    *,
    max_upload_bytes: int | None = None,
    voice_service: Any | None = None,
) -> tuple[Any, Any]:
    voice_stub = voice_service if voice_service is not None else _StubVoiceService()
    verify_stub = _StubVerifyProvider()
    settings_kwargs: dict[str, Any] = {
        "data_dir": tmp_path,
        "db_path": tmp_path / "app.db",
        "media_dir": tmp_path / "media",
        "auto_enrich_property": False,
        "auto_transcribe_voice_memos": True,
        "auth_required": True,
        "auth_otp_cooldown_seconds": 0,
        "backoffice_allowed_phones": (BACKOFFICE_PHONE,),
    }
    if max_upload_bytes is not None:
        settings_kwargs["max_upload_bytes"] = max_upload_bytes
    settings = Settings(**settings_kwargs)
    app = create_app(
        settings=settings,
        agent=DummySessionAgent(),
        property_service=None,
        voice_service=voice_stub,
        verify_service=verify_stub,
    )
    return app, voice_stub


def _login_backoffice(client: TestClient) -> dict[str, str]:
    start = client.post(
        "/api/v1/auth/otp/start",
        json={"phone_number": BACKOFFICE_PHONE},
    )
    assert start.status_code == 200, start.text
    verify = client.post(
        "/api/v1/auth/otp/verify",
        json={
            "challenge_id": start.json()["challenge_id"],
            "phone_number": BACKOFFICE_PHONE,
            "code": "246810",
        },
    )
    assert verify.status_code == 200, verify.text
    token = verify.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_actors_and_audits(
    bo_client: TestClient,
    ho_a_client: TestClient,
    ho_b_client: TestClient,
) -> dict[str, Any]:
    bo_headers = _login_backoffice(bo_client)

    reg_a = ho_a_client.post(
        "/api/v1/messaging/register",
        json={"phone_number": HOMEOWNER_A_PHONE, "display_name": "Alice Homeowner"},
    )
    assert reg_a.status_code == 200, reg_a.text
    tok_a = reg_a.json()["session_token"]

    reg_b = ho_b_client.post(
        "/api/v1/messaging/register",
        json={"phone_number": HOMEOWNER_B_PHONE, "display_name": "Bob Homeowner"},
    )
    assert reg_b.status_code == 200, reg_b.text
    tok_b = reg_b.json()["session_token"]

    audit_a1 = bo_client.post(
        "/api/v1/audits",
        headers=bo_headers,
        json={
            "homeowner_phone": HOMEOWNER_A_PHONE,
            "homeowner_name": "Alice Homeowner",
            "address": "Sonnenallee 1, Berlin",
        },
    )
    assert audit_a1.status_code == 201, audit_a1.text

    audit_a2 = bo_client.post(
        "/api/v1/audits",
        headers=bo_headers,
        json={
            "homeowner_phone": HOMEOWNER_A_PHONE,
            "homeowner_name": "Alice Homeowner",
            "address": "Sonnenallee 2, Berlin",
        },
    )
    assert audit_a2.status_code == 201, audit_a2.text

    audit_b = bo_client.post(
        "/api/v1/audits",
        headers=bo_headers,
        json={
            "homeowner_phone": HOMEOWNER_B_PHONE,
            "homeowner_name": "Bob Homeowner",
            "address": "Torstrasse 99, Berlin",
        },
    )
    assert audit_b.status_code == 201, audit_b.text

    return {
        "bo_headers": bo_headers,
        "tok_a": tok_a,
        "tok_b": tok_b,
        "audit_a1": audit_a1.json(),
        "audit_a2": audit_a2.json(),
        "audit_b": audit_b.json(),
    }


def _media_files(tmp_path: Path) -> set[Path]:
    return {p for p in (tmp_path / "media").rglob("*") if p.is_file()}


def test_unauthenticated_blocked_on_all_voice_endpoints(tmp_path: Path) -> None:
    app, voice_stub = _make_sec_app(tmp_path)
    wav = _make_wav_bytes()

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
        TestClient(app) as anon_client,
    ):
        ctx = _seed_actors_and_audits(bo_client, ho_a_client, ho_b_client)
        audit_a1 = ctx["audit_a1"]
        bo_headers = ctx["bo_headers"]

        # Seed a real voice memo as Homeowner A
        seed = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "true"},
            files={"file": ("memo_a.wav", wav, "audio/wav")},
        )
        assert seed.status_code == 200, seed.text
        media_a = seed.json()["media"]["media_id"]
        trn_a = seed.json()["transcription"]["transcription_id"]
        calls_before = len(voice_stub.calls)
        files_before = _media_files(tmp_path)

        # Every single voice route must return 401 for unauthenticated callers
        assert anon_client.get("/api/v1/voice/transcriptions").status_code == 401
        assert anon_client.get(f"/api/v1/voice/transcriptions/{trn_a}").status_code == 401
        assert anon_client.get(f"/api/v1/voice/memos/{media_a}/transcription").status_code == 401
        assert anon_client.post(f"/api/v1/voice/memos/{media_a}/transcribe").status_code == 401
        assert (
            anon_client.get(f"/api/v1/audits/{audit_a1['audit_id']}/transcriptions").status_code
            == 401
        )
        assert (
            anon_client.get(
                f"/api/v1/messaging/threads/{audit_a1['thread_id']}/transcriptions"
            ).status_code
            == 401
        )
        assert (
            anon_client.post(
                "/api/v1/voice/memos",
                data={"thread_id": audit_a1["thread_id"], "send_message": "true"},
                files={"file": ("anon.wav", wav, "audio/wav")},
            ).status_code
            == 401
        )
        assert (
            anon_client.post(
                "/api/v1/voice/memos",
                data={"audit_id": audit_a1["audit_id"]},
                files={"file": ("anon2.wav", wav, "audio/wav")},
            ).status_code
            == 401
        )
        assert (
            anon_client.post(
                "/api/v1/voice/memos",
                files={"file": ("anon3.wav", wav, "audio/wav")},
            ).status_code
            == 401
        )

        # Query-string bearer token must NOT bypass auth on backoffice voice routes
        raw_bo_token = bo_headers["Authorization"].split(" ", 1)[1]
        assert (
            anon_client.get(f"/api/v1/voice/transcriptions?token={raw_bo_token}").status_code == 401
        )
        assert (
            anon_client.get(
                f"/api/v1/voice/transcriptions/{trn_a}?token={raw_bo_token}"
            ).status_code
            == 401
        )

        # Invalid/forged tokens must return 401
        assert (
            anon_client.get(
                f"/api/v1/voice/memos/{media_a}/transcription",
                headers={"X-Homeowner-Token": "tok_forged_invalid"},
            ).status_code
            == 401
        )
        assert (
            anon_client.get(
                "/api/v1/voice/transcriptions",
                headers={"Authorization": "Bearer forged_invalid_token"},
            ).status_code
            == 401
        )

        # Zero side effects from rejected unauthenticated calls
        assert len(voice_stub.calls) == calls_before
        assert _media_files(tmp_path) == files_before


def test_cross_homeowner_read_bulk_and_transcribe_blocked(tmp_path: Path) -> None:
    app, voice_stub = _make_sec_app(tmp_path)
    wav = _make_wav_bytes()

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
    ):
        ctx = _seed_actors_and_audits(bo_client, ho_a_client, ho_b_client)
        audit_a1 = ctx["audit_a1"]
        bo_headers = ctx["bo_headers"]

        # Homeowner A uploads voice memo to their own thread
        up_a = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "true"},
            files={"file": ("secret_a.wav", wav, "audio/wav")},
        )
        assert up_a.status_code == 200, up_a.text
        media_a = up_a.json()["media"]["media_id"]
        trn_a = up_a.json()["transcription"]["transcription_id"]

        # Backoffice uploads an unbound voice memo (e.g. bulk_upload workflow)
        up_unbound = bo_client.post(
            "/api/v1/voice/memos",
            headers=bo_headers,
            data={"auto_transcribe": "false"},
            files={"file": ("unbound_bo.wav", wav, "audio/wav")},
        )
        assert up_unbound.status_code == 200, up_unbound.text
        media_unbound = up_unbound.json()["media"]["media_id"]

        calls_before = len(voice_stub.calls)

        # Backoffice-only listing/detail routes reject homeowners with 401
        assert ho_b_client.get("/api/v1/voice/transcriptions").status_code == 401
        assert ho_b_client.get(f"/api/v1/voice/transcriptions/{trn_a}").status_code == 401
        assert (
            ho_b_client.get(f"/api/v1/audits/{audit_a1['audit_id']}/transcriptions").status_code
            == 401
        )
        # Even Homeowner A cannot use backoffice-only bulk/audit routes
        assert ho_a_client.get("/api/v1/voice/transcriptions").status_code == 401
        assert ho_a_client.get(f"/api/v1/voice/transcriptions/{trn_a}").status_code == 401
        assert (
            ho_a_client.get(f"/api/v1/audits/{audit_a1['audit_id']}/transcriptions").status_code
            == 401
        )

        # Cross-homeowner read & transcribe routes reject Homeowner B with 403
        assert ho_b_client.get(f"/api/v1/voice/memos/{media_a}/transcription").status_code == 403
        assert (
            ho_b_client.post(
                f"/api/v1/voice/memos/{media_a}/transcribe",
                json={"force": True},
            ).status_code
            == 403
        )
        assert (
            ho_b_client.get(
                f"/api/v1/messaging/threads/{audit_a1['thread_id']}/transcriptions"
            ).status_code
            == 403
        )

        # Neither homeowner can read or transcribe unbound backoffice audio (403)
        assert (
            ho_a_client.get(f"/api/v1/voice/memos/{media_unbound}/transcription").status_code
            == 403
        )
        assert (
            ho_b_client.post(f"/api/v1/voice/memos/{media_unbound}/transcribe").status_code == 403
        )

        # Verify STT was never triggered by blocked calls
        assert len(voice_stub.calls) == calls_before


def test_cross_audit_evidence_injection_and_impersonation_blocked(tmp_path: Path) -> None:
    app, voice_stub = _make_sec_app(tmp_path)
    wav = _make_wav_bytes()

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
    ):
        ctx = _seed_actors_and_audits(bo_client, ho_a_client, ho_b_client)
        audit_a1 = ctx["audit_a1"]
        audit_a2 = ctx["audit_a2"]
        audit_b = ctx["audit_b"]
        bo_headers = ctx["bo_headers"]

        files_before = _media_files(tmp_path)
        calls_before = len(voice_stub.calls)
        msgs_a1_before = len(
            bo_client.get(
                f"/api/v1/messaging/threads/{audit_a1['thread_id']}/messages",
                headers=bo_headers,
            ).json()["messages"]
        )

        # 1. Homeowner B cannot inject voice evidence into Homeowner A's thread_id
        r = ho_b_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "true"},
            files={"file": ("inj1.wav", wav, "audio/wav")},
        )
        assert r.status_code == 403

        # 2. Homeowner B cannot inject voice evidence into Homeowner A's audit_id
        r = ho_b_client.post(
            "/api/v1/voice/memos",
            data={"audit_id": audit_a1["audit_id"], "auto_transcribe": "true"},
            files={"file": ("inj2.wav", wav, "audio/wav")},
        )
        assert r.status_code == 403

        # 3. Homeowner B cannot mix own thread_id with Homeowner A's audit_id
        r = ho_b_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_b["thread_id"], "audit_id": audit_a1["audit_id"]},
            files={"file": ("inj3.wav", wav, "audio/wav")},
        )
        assert r.status_code == 403

        # 4. Homeowner B cannot impersonate Homeowner A via send_message=true
        r = ho_b_client.post(
            "/api/v1/voice/memos",
            data={
                "thread_id": audit_a1["thread_id"],
                "send_message": "true",
                "phone_number": HOMEOWNER_A_PHONE,
            },
            files={"file": ("impersonate_b.wav", wav, "audio/wav")},
        )
        assert r.status_code == 403

        # 5. Homeowner A cannot upload an unbound voice memo (no thread_id/audit_id)
        r = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"auto_transcribe": "true"},
            files={"file": ("unbound_ho.wav", wav, "audio/wav")},
        )
        assert r.status_code == 403

        # 6. Homeowner A cannot mix own thread_a1 with own audit_a2
        r = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "audit_id": audit_a2["audit_id"]},
            files={"file": ("cross_own.wav", wav, "audio/wav")},
        )
        assert r.status_code == 403

        # 7. Homeowner A cannot spoof phone_number to Homeowner B
        r = ho_a_client.post(
            "/api/v1/voice/memos",
            data={
                "thread_id": audit_a1["thread_id"],
                "phone_number": HOMEOWNER_B_PHONE,
                "send_message": "true",
            },
            files={"file": ("spoof_phone.wav", wav, "audio/wav")},
        )
        assert r.status_code == 403

        # 8. Homeowner A cannot spoof uploaded_by role as installer or agent
        for spoofed_role in ("installer", "agent"):
            r = ho_a_client.post(
                "/api/v1/voice/memos",
                data={
                    "thread_id": audit_a1["thread_id"],
                    "uploaded_by": spoofed_role,
                },
                files={"file": ("spoof_role.wav", wav, "audio/wav")},
            )
            assert r.status_code == 403, f"expected 403 for uploaded_by={spoofed_role}"

        # 9. send_message=true without thread_id rejected BEFORE storing/transcribing (422)
        r = ho_a_client.post(
            "/api/v1/voice/memos",
            data={
                "audit_id": audit_a1["audit_id"],
                "send_message": "true",
                "auto_transcribe": "true",
            },
            files={"file": ("missing_thread.wav", wav, "audio/wav")},
        )
        assert r.status_code == 422

        # 10. Backoffice mismatched thread_id + audit_id rejected BEFORE storing/transcribing (422)
        r = bo_client.post(
            "/api/v1/voice/memos",
            headers=bo_headers,
            data={"thread_id": audit_a1["thread_id"], "audit_id": audit_b["audit_id"]},
            files={"file": ("bo_mismatch.wav", wav, "audio/wav")},
        )
        assert r.status_code == 422

        # 11. Backoffice send_message=true with mismatched phone_number rejected BEFORE storing (403)
        r = bo_client.post(
            "/api/v1/voice/memos",
            headers=bo_headers,
            data={
                "thread_id": audit_a1["thread_id"],
                "send_message": "true",
                "phone_number": HOMEOWNER_B_PHONE,
            },
            files={"file": ("bo_phone_mismatch.wav", wav, "audio/wav")},
        )
        assert r.status_code == 403

        # 12. Non-existent audit_id or thread_id rejected with 404 BEFORE storing (no FK 500 or orphan)
        r = bo_client.post(
            "/api/v1/voice/memos",
            headers=bo_headers,
            data={"audit_id": "aud_does_not_exist"},
            files={"file": ("bad_audit.wav", wav, "audio/wav")},
        )
        assert r.status_code == 404
        r = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": "thr_does_not_exist"},
            files={"file": ("bad_thread.wav", wav, "audio/wav")},
        )
        assert r.status_code == 404

        # Verify ZERO files, ZERO transcriptions, ZERO STT calls, ZERO injected messages
        assert _media_files(tmp_path) == files_before
        assert len(voice_stub.calls) == calls_before
        assert (
            bo_client.get("/api/v1/voice/transcriptions", headers=bo_headers).json()["total"] == 0
        )
        msgs_a1_after = len(
            bo_client.get(
                f"/api/v1/messaging/threads/{audit_a1['thread_id']}/messages",
                headers=bo_headers,
            ).json()["messages"]
        )
        assert msgs_a1_after == msgs_a1_before


def test_voice_upload_blocks_active_web_content_and_non_audio(tmp_path: Path) -> None:
    app, voice_stub = _make_sec_app(tmp_path)
    wav = _make_wav_bytes()

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
    ):
        ctx = _seed_actors_and_audits(bo_client, ho_a_client, ho_b_client)
        audit_a1 = ctx["audit_a1"]
        files_before = _media_files(tmp_path)

        # HTML payload disguised as audio/wav
        r_html = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"]},
            files={"file": ("memo.wav", b"<html><script>alert(1)</script></html>", "audio/wav")},
        )
        assert r_html.status_code == 422

        # SVG payload disguised as audio/ogg
        r_svg = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"]},
            files={"file": ("memo.ogg", b"<svg onload=alert(1)></svg>", "audio/ogg")},
        )
        assert r_svg.status_code == 422

        # Disallowed .html filename even with valid WAV bytes
        r_ext = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"]},
            files={"file": ("evil.html", wav, "audio/wav")},
        )
        assert r_ext.status_code == 422

        # Non-audio MIME (text/plain)
        r_txt = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"]},
            files={"file": ("notes.txt", b"hello world", "text/plain")},
        )
        assert r_txt.status_code == 422

        assert _media_files(tmp_path) == files_before
        assert len(voice_stub.calls) == 0


def test_authorized_homeowner_and_backoffice_voice_happy_paths(tmp_path: Path) -> None:
    app, voice_stub = _make_sec_app(tmp_path)
    wav = _make_wav_bytes()

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
        TestClient(app) as hdr_client,
    ):
        ctx = _seed_actors_and_audits(bo_client, ho_a_client, ho_b_client)
        audit_a1 = ctx["audit_a1"]
        bo_headers = ctx["bo_headers"]
        tok_a = ctx["tok_a"]

        # 1. Homeowner A uploads & sends voice memo on own thread (via session cookie)
        up_send = ho_a_client.post(
            "/api/v1/voice/memos",
            data={
                "thread_id": audit_a1["thread_id"],
                "auto_transcribe": "true",
                "send_message": "true",
            },
            files={"file": ("my_memo.wav", wav, "audio/wav")},
        )
        assert up_send.status_code == 200, up_send.text
        body = up_send.json()
        media_id = body["media"]["media_id"]
        trn_id = body["transcription"]["transcription_id"]
        assert body["transcription"]["status"] == "completed"
        assert body["transcription"]["text"] == voice_stub.text
        assert body["message"] is not None
        assert body["message"]["sender"]["role"] == "homeowner"
        assert body["message"]["text"] == voice_stub.text

        # 2. Homeowner A can upload targeting own audit_id (resolves thread_id too)
        up_by_audit = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"audit_id": audit_a1["audit_id"], "auto_transcribe": "false"},
            files={"file": ("by_audit.wav", wav, "audio/wav")},
        )
        assert up_by_audit.status_code == 200, up_by_audit.text
        media_id_2 = up_by_audit.json()["media"]["media_id"]
        assert up_by_audit.json()["transcription"]["thread_id"] == audit_a1["thread_id"]

        # 3. Homeowner A can read & trigger transcription via X-Homeowner-Token header
        ho_hdrs = {"X-Homeowner-Token": tok_a}
        assert (
            hdr_client.get(
                f"/api/v1/voice/memos/{media_id}/transcription", headers=ho_hdrs
            ).status_code
            == 200
        )
        retry_res = hdr_client.post(
            f"/api/v1/voice/memos/{media_id_2}/transcribe",
            headers=ho_hdrs,
            json={"language": "en"},
        )
        assert retry_res.status_code == 200, retry_res.text
        assert retry_res.json()["status"] == "completed"

        thread_list = hdr_client.get(
            f"/api/v1/messaging/threads/{audit_a1['thread_id']}/transcriptions",
            headers=ho_hdrs,
        )
        assert thread_list.status_code == 200
        assert thread_list.json()["total"] == 2

        # 4. Backoffice user has full authorized access to all voice endpoints
        all_trns = bo_client.get("/api/v1/voice/transcriptions", headers=bo_headers)
        assert all_trns.status_code == 200
        assert all_trns.json()["total"] == 2

        one_trn = bo_client.get(f"/api/v1/voice/transcriptions/{trn_id}", headers=bo_headers)
        assert one_trn.status_code == 200
        assert one_trn.json()["media_id"] == media_id

        audit_trns = bo_client.get(
            f"/api/v1/audits/{audit_a1['audit_id']}/transcriptions", headers=bo_headers
        )
        assert audit_trns.status_code == 200
        assert audit_trns.json()["total"] == 2

        bo_thread_trns = bo_client.get(
            f"/api/v1/messaging/threads/{audit_a1['thread_id']}/transcriptions",
            headers=bo_headers,
        )
        assert bo_thread_trns.status_code == 200
        assert bo_thread_trns.json()["total"] == 2

        bo_media_trn = bo_client.get(
            f"/api/v1/voice/memos/{media_id}/transcription", headers=bo_headers
        )
        assert bo_media_trn.status_code == 200

        bo_retranscribe = bo_client.post(
            f"/api/v1/voice/memos/{media_id}/transcribe",
            headers=bo_headers,
            json={"force": True, "language": "de"},
        )
        assert bo_retranscribe.status_code == 200
        assert bo_retranscribe.json()["language"] == "de"


def test_voice_upload_rate_limit_and_transcribe_limit(tmp_path: Path) -> None:
    """Enforce upload request count and transcription rate limits (429 + Retry-After) on voice endpoints."""
    app, voice_stub = _make_sec_app(tmp_path)
    wav = _make_wav_bytes(duration_s=0.05)

    # Tighten app-scoped limits for deterministic rate-limit testing
    app.state.media_upload_window_seconds = 60.0
    app.state.media_upload_max_per_window = 10
    app.state.media_transcribe_max_per_window = 1
    app.state.media_upload_max_bytes_per_window = 10_000_000

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
    ):
        ctx = _seed_actors_and_audits(bo_client, ho_a_client, ho_b_client)
        audit_a1 = ctx["audit_a1"]

        # 1. First auto-transcribe upload succeeds
        first = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "true"},
            files={"file": ("memo1.wav", wav, "audio/wav")},
        )
        assert first.status_code == 200, first.text
        media_id = first.json()["media"]["media_id"]
        assert len(voice_stub.calls) == 1
        files_after_first = _media_files(tmp_path)

        # 2. Second auto-transcribe upload exceeds transcribe limit -> 429 + Retry-After, zero disk/STT writes
        second = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "true"},
            files={"file": ("memo2.wav", wav, "audio/wav")},
        )
        assert second.status_code == 429
        assert "retry-after" in second.headers
        assert int(second.headers["retry-after"]) >= 1
        assert len(voice_stub.calls) == 1
        assert _media_files(tmp_path) == files_after_first

        # 3. Direct /transcribe endpoint shares the transcription bucket -> 429 + Retry-After
        direct_tr = ho_a_client.post(
            f"/api/v1/voice/memos/{media_id}/transcribe",
            json={"force": True},
        )
        assert direct_tr.status_code == 429
        assert "retry-after" in direct_tr.headers
        assert len(voice_stub.calls) == 1

        # 4. Upload request count limit (even with auto_transcribe=false) -> 429 + Retry-After
        app.state.media_upload_max_per_window = 2
        limited = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "false"},
            files={"file": ("memo3.wav", wav, "audio/wav")},
        )
        assert limited.status_code == 429
        assert "retry-after" in limited.headers
        assert int(limited.headers["retry-after"]) >= 1
        assert _media_files(tmp_path) == files_after_first


def test_voice_upload_size_limit_and_byte_quota(tmp_path: Path) -> None:
    """Enforce bounded file size (413/400) and sliding-window byte quota (429 + Retry-After) on voice uploads."""
    wav = _make_wav_bytes(duration_s=0.05)  # ~1644 bytes
    wav_len = len(wav)
    assert wav_len > 1000

    app, voice_stub = _make_sec_app(tmp_path, max_upload_bytes=wav_len + 100)
    app.state.media_upload_window_seconds = 60.0
    app.state.media_upload_max_per_window = 50
    app.state.media_transcribe_max_per_window = 50
    # Allow exactly one wav upload within the rolling window, block the second
    app.state.media_upload_max_bytes_per_window = wav_len + (wav_len // 2)

    with (
        TestClient(app) as bo_client,
        TestClient(app) as ho_a_client,
        TestClient(app) as ho_b_client,
    ):
        ctx = _seed_actors_and_audits(bo_client, ho_a_client, ho_b_client)
        audit_a1 = ctx["audit_a1"]
        files_before = _media_files(tmp_path)

        # 1. Single oversized upload (> max_upload_bytes) -> 413, zero disk/STT writes
        too_big_wav = _make_wav_bytes(duration_s=0.2)
        assert len(too_big_wav) > wav_len + 100
        oversized = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "false"},
            files={"file": ("huge.wav", too_big_wav, "audio/wav")},
        )
        assert oversized.status_code == 413
        assert _media_files(tmp_path) == files_before
        assert len(voice_stub.calls) == 0

        # 2. Empty upload -> 400
        empty = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "false"},
            files={"file": ("empty.wav", b"", "audio/wav")},
        )
        assert empty.status_code == 400
        assert _media_files(tmp_path) == files_before

        # 3. First valid upload within byte quota succeeds (200)
        ok = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "true"},
            files={"file": ("quota1.wav", wav, "audio/wav")},
        )
        assert ok.status_code == 200, ok.text
        files_after_ok = _media_files(tmp_path)
        assert len(files_after_ok) == len(files_before) + 1
        assert len(voice_stub.calls) == 1

        # 4. Second valid upload pushes window total over byte quota -> 429 + Retry-After, zero side effects
        over_quota = ho_a_client.post(
            "/api/v1/voice/memos",
            data={"thread_id": audit_a1["thread_id"], "auto_transcribe": "true"},
            files={"file": ("quota2.wav", wav, "audio/wav")},
        )
        assert over_quota.status_code == 429
        assert "retry-after" in over_quota.headers
        assert int(over_quota.headers["retry-after"]) >= 1
        assert _media_files(tmp_path) == files_after_ok
        assert len(voice_stub.calls) == 1


def test_voice_upload_concurrency_semaphore_and_error_release(tmp_path: Path) -> None:
    """Enforce bounded upload/STT processing concurrency and guarantee semaphore release on completion & errors."""

    class _SlowTrackingVoiceService:
        def __init__(self) -> None:
            self.active = 0
            self.peak = 0
            self.calls = 0

        async def transcribe_file(
            self,
            audio_path: Path,
            *,
            mime_type: str | None = None,
            language: str | None = None,
        ) -> TranscriptionResult:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.calls += 1
            try:
                await asyncio.sleep(0.05)
                return TranscriptionResult(
                    text="Meter cabinet check complete.",
                    segments=[TranscriptSegment(text="Meter cabinet check complete.", start_s=0.0, stop_s=0.5)],
                    language=language or "en",
                    provider="gradium",
                    model_name="default",
                    request_id=f"req_{uuid4().hex[:8]}",
                    duration_seconds=0.5,
                )
            finally:
                self.active -= 1

    slow_voice = _SlowTrackingVoiceService()
    app, _ = _make_sec_app(tmp_path, voice_service=slow_voice)
    app.state.media_upload_max_concurrent = 1
    app.state.media_upload_max_per_window = 50
    app.state.media_transcribe_max_per_window = 50
    app.state.media_upload_max_bytes_per_window = 50_000_000

    wav = _make_wav_bytes(duration_s=0.05)

    # Instrument store_voice_memo to measure real in-flight concurrency across worker threads
    orig_store = app.state.container.voice_processor.store_voice_memo
    store_lock = threading.Lock()
    store_state = {"active": 0, "peak": 0, "fail_next": False}

    def tracked_store(*args: Any, **kwargs: Any) -> Any:
        with store_lock:
            store_state["active"] += 1
            store_state["peak"] = max(store_state["peak"], store_state["active"])
            should_fail = store_state["fail_next"]
            store_state["fail_next"] = False
        try:
            time.sleep(0.05)
            if should_fail:
                raise ValueError("Simulated storage error")
            return orig_store(*args, **kwargs)
        finally:
            with store_lock:
                store_state["active"] -= 1

    app.state.container.voice_processor.store_voice_memo = tracked_store

    async def _run_concurrency_and_release_checks() -> None:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # Seed backoffice user, homeowner A, and audit A1 within the active lifespan
                start = await client.post(
                    "/api/v1/auth/otp/start",
                    json={"phone_number": BACKOFFICE_PHONE},
                )
                assert start.status_code == 200, start.text
                verify = await client.post(
                    "/api/v1/auth/otp/verify",
                    json={
                        "challenge_id": start.json()["challenge_id"],
                        "phone_number": BACKOFFICE_PHONE,
                        "code": "246810",
                    },
                )
                assert verify.status_code == 200, verify.text
                bo_headers = {"Authorization": f"Bearer {verify.json()['access_token']}"}

                reg_a = await client.post(
                    "/api/v1/messaging/register",
                    json={"phone_number": HOMEOWNER_A_PHONE, "display_name": "Alice Homeowner"},
                )
                assert reg_a.status_code == 200, reg_a.text
                tok_a = reg_a.json()["session_token"]

                audit_res = await client.post(
                    "/api/v1/audits",
                    headers=bo_headers,
                    json={
                        "homeowner_phone": HOMEOWNER_A_PHONE,
                        "homeowner_name": "Alice Homeowner",
                        "address": "Sonnenallee 1, Berlin",
                    },
                )
                assert audit_res.status_code == 201, audit_res.text
                thread_id = audit_res.json()["thread_id"]
                headers = {"X-Homeowner-Token": tok_a}

                # 1. Three concurrent uploads must be serialized by the concurrency=1 semaphore
                responses = await asyncio.gather(
                    *[
                        client.post(
                            "/api/v1/voice/memos",
                            headers=headers,
                            data={"thread_id": thread_id, "auto_transcribe": "true"},
                            files={"file": (f"conc_{i}.wav", wav, "audio/wav")},
                        )
                        for i in range(3)
                    ]
                )
                for res in responses:
                    assert res.status_code == 200, res.text
                assert store_state["peak"] == 1
                assert slow_voice.peak == 1
                assert slow_voice.calls == 3

                sem: asyncio.Semaphore = app.state._media_processing_semaphore
                assert not sem.locked()

                # 2. Semaphore is released when store_voice_memo raises ValueError (422)
                store_state["fail_next"] = True
                err_store_res = await client.post(
                    "/api/v1/voice/memos",
                    headers=headers,
                    data={"thread_id": thread_id, "auto_transcribe": "false"},
                    files={"file": ("fail_store.wav", wav, "audio/wav")},
                )
                assert err_store_res.status_code == 422
                assert not sem.locked()

                # 3. Semaphore is released when transcribe_media raises an unexpected error (500)
                orig_transcribe = app.state.container.voice_processor.transcribe_media

                async def failing_transcribe(*args: Any, **kwargs: Any) -> Any:
                    raise RuntimeError("Simulated unexpected STT crash")

                app.state.container.voice_processor.transcribe_media = failing_transcribe
                try:
                    err_tr_res = await client.post(
                        "/api/v1/voice/memos",
                        headers=headers,
                        data={"thread_id": thread_id, "auto_transcribe": "true"},
                        files={"file": ("fail_tr.wav", wav, "audio/wav")},
                    )
                    assert err_tr_res.status_code == 500
                    assert not sem.locked()
                finally:
                    app.state.container.voice_processor.transcribe_media = orig_transcribe

                # 4. Subsequent normal authorized upload succeeds (semaphore was not leaked)
                after_err_res = await client.post(
                    "/api/v1/voice/memos",
                    headers=headers,
                    data={"thread_id": thread_id, "auto_transcribe": "true"},
                    files={"file": ("after_err.wav", wav, "audio/wav")},
                )
                assert after_err_res.status_code == 200, after_err_res.text
                assert not sem.locked()

    asyncio.run(_run_concurrency_and_release_checks())
