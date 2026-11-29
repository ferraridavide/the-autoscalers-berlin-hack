"""End-to-end tests for homeowner voice memo file storage, Gradium STT processing, and SQLite persistence."""

from __future__ import annotations

import io
import math
import shutil
import struct
import subprocess
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.agent.interface import AgentResult, FinalizeResult
from app.config import Settings
from app.main import create_app
from app.models import (
    AuditDetail,
    ChatMessage,
    MessageSender,
    TranscriptSegment,
    utc_now,
)
from app.services.voice_memo import (
    GradiumVoiceService,
    TranscriptionResult,
    VoiceTranscriptionError,
    normalize_audio_to_wav_bytes,
)


def _make_wav_bytes(duration_s: float = 0.6, sample_rate: int = 16_000, freq_hz: float = 440.0) -> bytes:
    """Create a valid 16-bit mono PCM WAV buffer for deterministic testing."""
    num_frames = int(duration_s * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(num_frames):
            val = int(12_000 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


class StubGradiumVoiceService:
    """Deterministic stub implementing VoiceTranscriptionProvider for offline testing."""

    def __init__(
        self,
        *,
        transcript_text: str = "The meter cabinet is in the basement hallway and the roof has clay tiles.",
        fail_times: int = 0,
    ) -> None:
        self.transcript_text = transcript_text
        self.fail_times = fail_times
        self.calls: list[dict[str, Any]] = []

    async def transcribe_file(
        self,
        audio_path: Path,
        *,
        mime_type: str | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        self.calls.append(
            {
                "audio_path": audio_path,
                "exists": audio_path.is_file(),
                "size": audio_path.stat().st_size if audio_path.is_file() else 0,
                "mime_type": mime_type,
                "language": language,
            }
        )
        if self.fail_times > 0:
            self.fail_times -= 1
            raise VoiceTranscriptionError("Simulated Gradium API outage")

        return TranscriptionResult(
            text=self.transcript_text,
            segments=[
                TranscriptSegment(text="The meter cabinet is in the basement hallway", start_s=0.05, stop_s=1.8),
                TranscriptSegment(text="and the roof has clay tiles.", start_s=1.85, stop_s=3.1),
            ],
            language=language or "en,de",
            provider="gradium",
            model_name="default",
            request_id=f"req_{uuid4().hex[:8]}",
            duration_seconds=3.15,
        )


class VoiceCapturingAgent:
    """SessionAgent that records the homeowner ChatMessage text & media paths it receives."""

    def __init__(self) -> None:
        self.received_messages: list[ChatMessage] = []
        self.received_media_paths: list[list[Path]] = []
        self._sender = MessageSender(role="agent", name="Reonic Site Assistant")

    def _msg(self, audit: AuditDetail, text: str) -> ChatMessage:
        return ChatMessage(
            message_id=f"msg_agent_{uuid4().hex[:10]}",
            thread_id=audit.thread_id,
            audit_id=audit.audit_id,
            sender=self._sender,
            text=text,
            delivery_status="delivered",
            created_at=utc_now(),
        )

    async def start_session(self, audit: AuditDetail) -> AgentResult:
        return AgentResult(
            outbound_messages=[
                self._msg(audit, f"Hi {audit.homeowner_name or 'there'}! Please send a voice note or photo.")
            ],
            agent_state="awaiting_homeowner",
            status_detail="Waiting for homeowner reply.",
            audit_status="in_progress",
            current_point_id="pv_meter_cabinet",
            current_point_title="Meter cabinet",
            step_index=1,
            total_steps=3,
        )

    async def handle_homeowner_message(
        self,
        audit: AuditDetail,
        message: ChatMessage,
        media_paths: list[Path],
    ) -> AgentResult:
        self.received_messages.append(message)
        self.received_media_paths.append(list(media_paths))
        heard = message.text or "(no transcript)"
        return AgentResult(
            outbound_messages=[
                self._msg(audit, f"Got your voice memo! I noted: {heard}")
            ],
            agent_state="awaiting_homeowner",
            status_detail="Processed homeowner voice memo.",
        )

    async def handle_request_more(
        self,
        audit: AuditDetail,
        point_ids: list[str],
        note: str | None = None,
    ) -> AgentResult:
        return AgentResult(
            outbound_messages=[self._msg(audit, f"Follow up on {', '.join(point_ids)}")],
            agent_state="awaiting_followup",
            audit_status="more_requested",
        )

    async def finalize(self, audit: AuditDetail) -> FinalizeResult:
        return FinalizeResult(flags=audit.flags)


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auto_transcribe_voice_memos=True,
        auth_required=False,
    )


def test_whatsapp_ws_voice_memo_flow_file_storage_and_sqlite_persistence(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    voice_stub = StubGradiumVoiceService()
    agent = VoiceCapturingAgent()
    app = create_app(
        settings=settings,
        agent=agent,
        property_service=None,
        voice_service=voice_stub,
    )
    wav_bytes = _make_wav_bytes(duration_s=0.6)

    with TestClient(app) as client:
        # 1. Homeowner registers & connects WhatsApp WebSocket; Auditor connects Platform WS
        reg = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+49 151 7778 8899", "display_name": "Frau Weber"},
        ).json()

        with (
            client.websocket_connect("/ws/platform") as ws_platform,
            client.websocket_connect(reg["ws_url"]) as ws_ho,
        ):
            assert ws_ho.receive_json()["type"] == "session.connected"
            assert ws_platform.receive_json()["type"] == "homeowner.presence_changed"

            # 2. Installer starts an audit for this homeowner
            audit = client.post(
                "/api/v1/audits",
                json={
                    "homeowner_phone": "+4915177788899",
                    "homeowner_name": "Frau Weber",
                    "address": "Schönhauser Allee 99, Berlin",
                },
            ).json()
            audit_id = audit["audit_id"]
            thread_id = audit["thread_id"]

            assert ws_ho.receive_json()["type"] == "notification.incoming_audit"
            assert ws_ho.receive_json()["type"] == "message.received"
            assert ws_platform.receive_json()["type"] == "audit.created"

            # 3. Homeowner records & uploads voice memo via /api/v1/media/upload (same as ChatThread.tsx)
            upload_res = client.post(
                "/api/v1/media/upload",
                files={"file": ("voice-note-1.wav", wav_bytes, "audio/wav")},
                data={"thread_id": thread_id},
            )
            assert upload_res.status_code == 200, upload_res.text
            uploaded = upload_res.json()
            media_id = uploaded["media_id"]
            assert uploaded["kind"] == "audio"
            assert uploaded["duration_seconds"] == pytest.approx(0.6, abs=0.05)

            # Audio file is kept on disk under media/voice_memos/ and streams back intact
            media_rec = app.state.container.store.get_media_record(media_id)
            assert media_rec is not None
            assert media_rec.storage_key.startswith("voice_memos/")
            stored_path = app.state.container.object_store.resolve_path(media_rec.storage_key)
            assert stored_path.is_file()
            assert stored_path.read_bytes() == wav_bytes
            assert client.get(uploaded["url"]).content == wav_bytes

            # Pending transcription row already exists in SQLite
            pending_trn = client.get(f"/api/v1/voice/memos/{media_id}/transcription").json()
            assert pending_trn["status"] == "pending"
            assert pending_trn["storage_key"] == media_rec.storage_key

            # 4. Homeowner sends WS message.send referencing only the voice attachment (no text)
            ws_ho.send_json(
                {
                    "id": "evt_voice_1",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "tmp_voice_1",
                        "thread_id": thread_id,
                        "attachments": [{"media_id": media_id}],
                    },
                }
            )

            # Homeowner receives ack -> typing("Transcribing voice memo...") -> updated homeowner message with transcript
            # -> typing(false) -> status(read) -> agent reply -> thread.updated
            ho_events = [ws_ho.receive_json() for _ in range(7)]
            assert [e["type"] for e in ho_events] == [
                "message.ack",
                "agent.typing",
                "message.received",
                "agent.typing",
                "message.status",
                "message.received",
                "thread.updated",
            ]
            homeowner_msg_id = ho_events[0]["payload"]["message_id"]
            assert ho_events[1]["payload"]["is_typing"] is True
            assert "Transcribing" in (ho_events[1]["payload"]["status_hint"] or "")

            # Updated homeowner message delivered back to WhatsApp UI contains transcript + attachment metadata
            updated_ho_msg = ho_events[2]["payload"]["message"]
            assert updated_ho_msg["message_id"] == homeowner_msg_id
            assert updated_ho_msg["text"] == voice_stub.transcript_text
            assert updated_ho_msg["attachments"][0]["role"] == "homeowner_voice"
            assert updated_ho_msg["attachments"][0]["transcript"] == voice_stub.transcript_text
            assert updated_ho_msg["attachments"][0]["transcription_status"] == "completed"

            # Agent reply received the transcribed text directly!
            agent_reply = ho_events[5]["payload"]["message"]
            assert voice_stub.transcript_text in agent_reply["text"]
            assert len(agent.received_messages) == 1
            assert agent.received_messages[0].text == voice_stub.transcript_text
            assert len(voice_stub.calls) == 1
            assert voice_stub.calls[0]["exists"] is True

            # Platform WS receives live voice.transcription_updated event
            plat_events = [ws_platform.receive_json() for _ in range(5)]
            assert [e["type"] for e in plat_events] == [
                "audit.message_added",
                "audit.state_changed",
                "voice.transcription_updated",
                "audit.message_added",
                "audit.state_changed",
            ]
            trn_evt = plat_events[2]["payload"]["transcription"]
            assert trn_evt["status"] == "completed"
            assert trn_evt["provider"] == "gradium"
            assert trn_evt["text"] == voice_stub.transcript_text
            assert len(trn_evt["segments"]) == 2

            # Query endpoints return the persisted SQLite transcription
            audit_trns = client.get(f"/api/v1/audits/{audit_id}/transcriptions").json()
            assert audit_trns["total"] == 1
            assert audit_trns["items"][0]["message_id"] == homeowner_msg_id
            assert audit_trns["items"][0]["text"] == voice_stub.transcript_text

            thread_trns = client.get(f"/api/v1/messaging/threads/{thread_id}/transcriptions").json()
            assert thread_trns["total"] == 1
            assert thread_trns["items"][0]["media_id"] == media_id

    # 5. Restart app against same SQLite DB & file storage -> verify full persistence
    restarted = create_app(
        settings=settings,
        agent=VoiceCapturingAgent(),
        property_service=None,
        voice_service=StubGradiumVoiceService(),
    )
    with TestClient(restarted) as client2:
        persisted_trn = client2.get(f"/api/v1/voice/memos/{media_id}/transcription").json()
        assert persisted_trn["status"] == "completed"
        assert persisted_trn["text"] == voice_stub.transcript_text
        assert len(persisted_trn["segments"]) == 2
        assert client2.get(persisted_trn["audio_url"]).content == wav_bytes

        msgs = client2.get(f"/api/v1/messaging/threads/{thread_id}/messages").json()["messages"]
        ho_msgs = [m for m in msgs if m["sender"]["role"] == "homeowner"]
        assert len(ho_msgs) == 1
        assert ho_msgs[0]["text"] == voice_stub.transcript_text
        assert ho_msgs[0]["attachments"][0]["transcript"] == voice_stub.transcript_text


def test_rest_voice_memo_endpoint_idempotency_and_error_retry(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    voice_stub = StubGradiumVoiceService(
        transcript_text="We have a 10 kilowatt peak system planned with a heat pump.",
        fail_times=1,
    )
    agent = VoiceCapturingAgent()
    app = create_app(
        settings=settings,
        agent=agent,
        property_service=None,
        voice_service=voice_stub,
    )
    wav_bytes = _make_wav_bytes(duration_s=0.4)

    with TestClient(app) as client:
        audit = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+491705556677",
                "homeowner_name": "Herr Klein",
                "address": "Torstraße 10, Berlin",
            },
        ).json()
        thread_id = audit["thread_id"]

        # Non-audio file rejected with 422
        bad_res = client.post(
            "/api/v1/voice/memos",
            files={"file": ("notes.txt", b"hello", "text/plain")},
            data={"thread_id": thread_id},
        )
        assert bad_res.status_code == 422

        # 1. First upload triggers simulated Gradium failure -> file still kept, SQLite records status='failed'
        res_fail = client.post(
            "/api/v1/voice/memos",
            files={"file": ("memo.wav", wav_bytes, "audio/wav")},
            data={"thread_id": thread_id, "auto_transcribe": "true"},
        )
        assert res_fail.status_code == 200, res_fail.text
        body_fail = res_fail.json()
        media_id = body_fail["media"]["media_id"]
        assert body_fail["transcription"]["status"] == "failed"
        assert "Simulated Gradium API outage" in (body_fail["transcription"]["error_message"] or "")
        assert client.get(body_fail["media"]["url"]).content == wav_bytes

        # 2. Retry transcription via POST /api/v1/voice/memos/{media_id}/transcribe -> succeeds & updates SQLite
        res_retry = client.post(
            f"/api/v1/voice/memos/{media_id}/transcribe",
            json={"language": "en"},
        )
        assert res_retry.status_code == 200, res_retry.text
        retried = res_retry.json()
        assert retried["status"] == "completed"
        assert retried["text"] == voice_stub.transcript_text
        assert retried["language"] == "en"
        assert len(voice_stub.calls) == 2

        # 3. Calling transcribe again without force=True reuses cached SQLite transcription (no extra Gradium call)
        res_cached = client.post(f"/api/v1/voice/memos/{media_id}/transcribe")
        assert res_cached.status_code == 200
        assert res_cached.json()["transcription_id"] == retried["transcription_id"]
        assert len(voice_stub.calls) == 2

        # 4. Upload with auto_transcribe=True AND send_message=True -> transcribes once and dispatches to agent
        res_send = client.post(
            "/api/v1/voice/memos",
            files={"file": ("memo2.wav", wav_bytes, "audio/wav")},
            data={
                "thread_id": thread_id,
                "auto_transcribe": "true",
                "send_message": "true",
            },
        )
        assert res_send.status_code == 200, res_send.text
        sent_body = res_send.json()
        assert sent_body["transcription"]["status"] == "completed"
        assert sent_body["message"] is not None
        assert sent_body["message"]["text"] == voice_stub.transcript_text
        assert sent_body["transcription"]["message_id"] == sent_body["message"]["message_id"]
        # Should only have called Gradium once for memo2 (orchestrator reused SQLite completed record)
        assert len(voice_stub.calls) == 3

        # List endpoint filters by status & audit_id
        completed_list = client.get(
            f"/api/v1/voice/transcriptions?audit_id={audit['audit_id']}&status=completed"
        ).json()
        assert completed_list["total"] == 2

        # Single transcription lookup by transcription_id
        single = client.get(
            f"/api/v1/voice/transcriptions/{sent_body['transcription']['transcription_id']}"
        )
        assert single.status_code == 200
        assert single.json()["text"] == voice_stub.transcript_text


def test_paused_agent_still_transcribes_homeowner_voice_memo(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    voice_stub = StubGradiumVoiceService(transcript_text="Can we schedule a quick call tomorrow?")
    agent = VoiceCapturingAgent()
    app = create_app(
        settings=settings,
        agent=agent,
        property_service=None,
        voice_service=voice_stub,
    )

    with TestClient(app) as client:
        reg = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+491513334455", "display_name": "Herr Schulz"},
        ).json()
        audit = client.post(
            "/api/v1/audits",
            json={
                "homeowner_phone": "+491513334455",
                "address": "Bergmannstraße 5, Berlin",
            },
        ).json()
        client.patch(f"/api/v1/audits/{audit['audit_id']}", json={"agent_paused": True})

        uploaded = client.post(
            "/api/v1/media/upload",
            files={"file": ("paused_memo.wav", _make_wav_bytes(0.3), "audio/wav")},
            data={"thread_id": audit["thread_id"]},
        ).json()

        with client.websocket_connect(reg["ws_url"]) as ws_ho:
            assert ws_ho.receive_json()["type"] == "session.connected"
            ws_ho.send_json(
                {
                    "id": "evt_paused_voice",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "tmp_paused_voice",
                        "thread_id": audit["thread_id"],
                        "attachments": [{"media_id": uploaded["media_id"]}],
                    },
                }
            )
            evts = [ws_ho.receive_json() for _ in range(3)]
            assert [e["type"] for e in evts] == ["message.ack", "message.received", "message.status"]
            assert evts[1]["payload"]["message"]["text"] == "Can we schedule a quick call tomorrow?"
            assert evts[2]["payload"]["delivery_status"] == "delivered"

        # Agent was NOT invoked while paused, but transcription IS stored in SQLite!
        assert len(agent.received_messages) == 0
        trn = client.get(f"/api/v1/voice/memos/{uploaded['media_id']}/transcription").json()
        assert trn["status"] == "completed"
        assert trn["text"] == "Can we schedule a quick call tomorrow?"


def test_ffmpeg_webm_opus_normalization_for_gradium(tmp_path: Path) -> None:
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")

    src_wav = tmp_path / "src.wav"
    src_wav.write_bytes(_make_wav_bytes(duration_s=0.5, sample_rate=48_000))
    webm_path = tmp_path / "whatsapp_memo.webm"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(src_wav), "-c:a", "libopus", str(webm_path)],
        check=True,
    )

    normalized_bytes, duration = normalize_audio_to_wav_bytes(webm_path)
    assert len(normalized_bytes) > 44
    assert duration is not None and duration == pytest.approx(0.5, abs=0.1)

    with wave.open(io.BytesIO(normalized_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24_000


def test_gradium_service_missing_key_raises_structured_error(tmp_path: Path) -> None:
    wav_path = tmp_path / "memo.wav"
    wav_path.write_bytes(_make_wav_bytes(0.2))
    svc = GradiumVoiceService(api_key=None)
    assert svc.is_configured is False
    with pytest.raises(VoiceTranscriptionError, match="GRADIUM_API_KEY"):
        import asyncio

        asyncio.run(svc.transcribe_file(wav_path))


def test_agent_voice_delegates_to_gradium_voice_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """agent/voice.py delegates to GradiumVoiceService (voice_id, EU base_url, 24kHz, WAV header fix)."""
    import asyncio

    from app.agent import voice as agent_voice
    from app.services.voice_memo import TranscriptionResult

    monkeypatch.setattr(agent_voice, "TTS_CACHE_DIR", tmp_path / "tts_cache")

    calls: dict[str, object] = {}

    class _StubService:
        is_configured = True

        async def transcribe_file(self, audio_path: Path, *, language: str | None = None) -> TranscriptionResult:
            calls["stt"] = (audio_path, language)
            return TranscriptionResult(text="  Hello solar roof  ", language=language)

        async def synthesize_speech(
            self, text: str, *, voice_id: str | None = None, output_format: str = "wav"
        ) -> bytes:
            calls["tts"] = (text, voice_id, output_format)
            return _make_wav_bytes(0.2, sample_rate=24_000)

    monkeypatch.setattr(agent_voice, "_build_gradium_service", lambda: _StubService())

    wav_path = tmp_path / "memo.wav"
    wav_path.write_bytes(_make_wav_bytes(0.2, sample_rate=24_000))

    transcript = asyncio.run(agent_voice.transcribe_audio(wav_path, language="de"))
    assert transcript == "Hello solar roof"
    assert calls["stt"] == (wav_path, "de")

    out_path = asyncio.run(
        agent_voice.synthesize_speech("Please photograph the meter.", voice="custom_voice_123")
    )
    assert out_path is not None and out_path.exists()
    assert calls["tts"] == ("Please photograph the meter.", "custom_voice_123", "wav")
    assert out_path.stat().st_size > 44

    # Default service builder uses EU base_url and GradiumVoiceService
    monkeypatch.setenv("GRADIUM_API_KEY", "test_key")
    monkeypatch.delenv("GRADIUM_BASE_URL", raising=False)
    monkeypatch.undo()  # restore _build_gradium_service
    monkeypatch.setenv("GRADIUM_API_KEY", "test_key")
    built = agent_voice._build_gradium_service()
    assert built.base_url.startswith("https://eu.api.gradium.ai")
    assert built.is_configured is True
