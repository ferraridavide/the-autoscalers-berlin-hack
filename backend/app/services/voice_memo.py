"""Gradium-backed voice memo processing: file storage, ffmpeg normalization, STT, and SQLite persistence."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import struct
import subprocess
import tempfile
import time
import wave
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from app.config import DEFAULT_GRADIUM_BASE_URL
from app.models import (
    AttachmentRole,
    ChatAttachment,
    SenderRole,
    TranscriptSegment,
    VoiceTranscription,
)
from app.store import LocalObjectStore, MediaRecord, SQLiteStore
from app.telemetry import get_tracer, record_span_exception, record_voice_metrics

logger = logging.getLogger(__name__)

GRADIUM_TARGET_SAMPLE_RATE = 24_000
DEFAULT_GRADIUM_TTS_VOICE_ID = "YTpq7expH9539ERJ"
DEFAULT_TTS_CACHE_MAX_ENTRIES = 64
DEFAULT_TTS_CACHE_MAX_BYTES = 32 * 1024 * 1024  # 32 MiB cap for in-memory WAV blobs


class VoiceTranscriptionError(RuntimeError):
    """Raised when audio normalization or Gradium STT transcription fails."""


@dataclass(frozen=True)
class TranscriptionResult:
    """Normalized output returned by a VoiceTranscriptionProvider."""

    text: str
    segments: list[TranscriptSegment] = field(default_factory=list)
    language: str | None = None
    provider: str = "gradium"
    model_name: str = "default"
    request_id: str | None = None
    duration_seconds: float | None = None


class VoiceTranscriptionProvider(Protocol):
    """Pluggable speech-to-text provider interface (Gradium in production, stubbable in tests)."""

    async def transcribe_file(
        self,
        audio_path: Path,
        *,
        mime_type: str | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        ...


def normalize_audio_to_wav_bytes(input_path: Path) -> tuple[bytes, float | None]:
    """Normalize any browser/phone voice memo (webm/opus, ogg, m4a, mp3, wav) to 24 kHz mono PCM WAV."""
    if not input_path.is_file():
        raise VoiceTranscriptionError(f"Audio file not found: {input_path}")
    if input_path.stat().st_size == 0:
        raise VoiceTranscriptionError("Audio file is empty.")

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        # Fallback if the input is already a readable WAV file and ffmpeg isn't installed.
        if input_path.suffix.lower() == ".wav":
            raw = input_path.read_bytes()
            return raw, _probe_wav_duration(input_path)
        raise VoiceTranscriptionError(
            "ffmpeg is required to normalize non-WAV voice memo audio for Gradium STT."
        )

    fd, tmp_name = tempfile.mkstemp(suffix=".wav", prefix="rsc_gradium_stt_")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-v",
            "error",
            "-i",
            str(input_path),
            "-ar",
            str(GRADIUM_TARGET_SAMPLE_RATE),
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(tmp_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            err = (proc.stderr or "").strip()[:300]
            raise VoiceTranscriptionError(f"ffmpeg audio conversion failed: {err or 'unknown error'}")

        wav_bytes = tmp_path.read_bytes()
        if len(wav_bytes) <= 44:
            raise VoiceTranscriptionError("Normalized audio contains no speech frames.")
        duration = _probe_wav_duration(tmp_path)
        return wav_bytes, duration
    except subprocess.TimeoutExpired as exc:
        raise VoiceTranscriptionError("ffmpeg audio conversion timed out.") from exc
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _fix_streaming_wav_header(wav_bytes: bytes, *, lead_in_ms: int = 320) -> bytes:
    """Patch streaming WAV placeholder sizes (0xFFFFFFFF) and prepend brief silence.

    Adding ~320 ms of PCM silence prevents browser/OS/Bluetooth audio wake-up from
    clipping the first syllable (e.g. "Thanks...") during autoplay.
    """
    if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        return wav_bytes
    fmt_idx = wav_bytes.find(b"fmt ", 12, min(len(wav_bytes), 256))
    data_idx = wav_bytes.find(b"data", 12, min(len(wav_bytes), 256))
    if data_idx < 0 or data_idx + 8 > len(wav_bytes):
        return wav_bytes

    silence = b""
    if lead_in_ms > 0 and fmt_idx >= 0 and fmt_idx + 24 <= len(wav_bytes):
        audio_format, num_channels, sample_rate, _byte_rate, block_align, _bits = struct.unpack_from(
            "<HHIIHH", wav_bytes, fmt_idx + 8
        )
        # Only prepend zero-byte silence for uncompressed PCM (format 1)
        if audio_format == 1 and sample_rate > 0 and block_align > 0:
            pad_frames = int(sample_rate * (lead_in_ms / 1000.0))
            silence = b"\x00" * (pad_frames * block_align)

    header = bytearray(wav_bytes[: data_idx + 8])
    pcm_data = wav_bytes[data_idx + 8 :]
    total_data_len = len(silence) + len(pcm_data)
    total_riff_len = (data_idx + 8 - 8) + total_data_len
    struct.pack_into("<I", header, 4, total_riff_len)
    struct.pack_into("<I", header, data_idx + 4, total_data_len)
    return bytes(header) + silence + pcm_data


def _probe_wav_duration(wav_path: Path) -> float | None:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = wf.getframerate()
            if rate > 0:
                return round(wf.getnframes() / float(rate), 3)
    except (wave.Error, EOFError, OSError):
        return None
    return None


class GradiumVoiceService:
    """Production Gradium STT/TTS service built on the official `gradium` Python SDK."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str = DEFAULT_GRADIUM_BASE_URL,
        model_name: str = "default",
        default_language: str = "en,de",
        tts_voice_id: str = DEFAULT_GRADIUM_TTS_VOICE_ID,
    ) -> None:
        self._api_key = (api_key or "").strip() or None
        self._base_url = base_url.strip() or DEFAULT_GRADIUM_BASE_URL
        self._model_name = model_name.strip() or "default"
        self._default_language = default_language.strip() or "en,de"
        self._tts_voice_id = tts_voice_id

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def default_language(self) -> str:
        return self._default_language

    def _build_client(self):
        if not self._api_key:
            raise VoiceTranscriptionError(
                "GRADIUM_API_KEY is not configured. Add it to .env to enable Gradium voice transcription."
            )
        import gradium

        return gradium.GradiumClient(api_key=self._api_key, base_url=self._base_url)

    async def transcribe_file(
        self,
        audio_path: Path,
        *,
        mime_type: str | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        """Normalize a stored voice memo and transcribe it using Gradium STT."""
        del mime_type  # Normalization handles all browser/phone audio containers uniformly.
        tracer = get_tracer("app.services.voice_memo")
        t0 = time.perf_counter()
        resolved_language = (language or self._default_language).strip() or "en,de"
        with tracer.start_as_current_span("voice.gradium_stt") as span:
            span.set_attribute("voice.provider", "gradium")
            span.set_attribute("voice.operation", "stt")
            span.set_attribute("voice.language", resolved_language)
            span.set_attribute("voice.model", self._model_name)
            span.set_attribute("voice.file", audio_path.name)
            try:
                client = self._build_client()
                wav_bytes, duration_seconds = await asyncio.to_thread(
                    normalize_audio_to_wav_bytes, audio_path
                )
                span.set_attribute("voice.wav_bytes", len(wav_bytes))
                if duration_seconds is not None:
                    span.set_attribute("voice.duration_seconds", float(duration_seconds))

                setup = {
                    "model_name": self._model_name,
                    "input_format": "wav",
                    "json_config": {"language": resolved_language},
                }
                try:
                    result = await client.stt(setup=setup, audio=wav_bytes)
                except Exception as exc:
                    raise VoiceTranscriptionError(f"Gradium STT request failed: {exc}") from exc

                segments = [
                    TranscriptSegment(
                        text=seg.text,
                        start_s=round(float(seg.start_s), 3),
                        stop_s=round(float(seg.stop_s), 3),
                    )
                    for seg in (result.text_with_timestamps or [])
                    if seg.text
                ]
                cleaned_text = " ".join((result.text or "").split())
                span.set_attribute("voice.transcript_chars", len(cleaned_text))
                span.set_attribute("voice.segments_count", len(segments))
                span.set_attribute("voice.ok", True)
                record_voice_metrics(
                    operation="stt",
                    provider="gradium",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    status="ok",
                    audio_duration_s=duration_seconds,
                )
                return TranscriptionResult(
                    text=cleaned_text,
                    segments=segments,
                    language=resolved_language,
                    provider="gradium",
                    model_name=self._model_name,
                    request_id=result.request_id,
                    duration_seconds=duration_seconds,
                )
            except Exception as exc:
                record_span_exception(span, exc)
                span.set_attribute("voice.ok", False)
                record_voice_metrics(
                    operation="stt",
                    provider="gradium",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    status="error",
                )
                raise

    async def synthesize_speech(
        self,
        text: str,
        *,
        voice_id: str | None = None,
        output_format: str = "wav",
    ) -> bytes:
        """Synthesize spoken audio using Gradium TTS (useful for agent voice instructions)."""
        cleaned = text.strip()
        if not cleaned:
            raise VoiceTranscriptionError("Cannot synthesize empty text.")
        tracer = get_tracer("app.services.voice_memo")
        t0 = time.perf_counter()
        resolved_voice = voice_id or self._tts_voice_id
        with tracer.start_as_current_span("voice.gradium_tts") as span:
            span.set_attribute("voice.provider", "gradium")
            span.set_attribute("voice.operation", "tts")
            span.set_attribute("voice.id", resolved_voice)
            span.set_attribute("voice.text_chars", len(cleaned))
            try:
                client = self._build_client()
                setup = {
                    "model_name": self._model_name,
                    "output_format": output_format,
                    "voice_id": resolved_voice,
                }
                result = await client.tts(setup=setup, text=cleaned[:1400])
                span.set_attribute("voice.audio_bytes", len(result.raw_data))
                span.set_attribute("voice.ok", True)
                record_voice_metrics(
                    operation="tts",
                    provider="gradium",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    status="ok",
                    cached=False,
                    text_chars=len(cleaned),
                )
                return result.raw_data
            except Exception as exc:
                record_span_exception(span, exc)
                span.set_attribute("voice.ok", False)
                record_voice_metrics(
                    operation="tts",
                    provider="gradium",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    status="error",
                    cached=False,
                )
                raise VoiceTranscriptionError(f"Gradium TTS request failed: {exc}") from exc


class VoiceMemoProcessor:
    """Coordinates voice memo file storage, Gradium STT transcription, and SQLite persistence."""

    def __init__(
        self,
        *,
        store: SQLiteStore,
        object_store: LocalObjectStore,
        provider: VoiceTranscriptionProvider | None = None,
        default_language: str = "en,de",
        tts_cache_max_entries: int = DEFAULT_TTS_CACHE_MAX_ENTRIES,
        tts_cache_max_bytes: int = DEFAULT_TTS_CACHE_MAX_BYTES,
    ) -> None:
        self._store = store
        self._object_store = object_store
        self._provider = provider
        self._default_language = default_language
        self._tts_cache: OrderedDict[str, bytes] = OrderedDict()
        self._tts_cache_bytes: int = 0
        self._tts_cache_max_entries: int = max(1, tts_cache_max_entries)
        self._tts_cache_max_bytes: int = max(1024, tts_cache_max_bytes)

    def _get_cached_tts(self, cache_key: str) -> bytes | None:
        wav_bytes = self._tts_cache.get(cache_key)
        if wav_bytes is not None:
            self._tts_cache.move_to_end(cache_key)
        return wav_bytes

    def _put_cached_tts(self, cache_key: str, wav_bytes: bytes) -> None:
        size = len(wav_bytes)
        if size > self._tts_cache_max_bytes:
            return
        existing = self._tts_cache.pop(cache_key, None)
        if existing is not None:
            self._tts_cache_bytes -= len(existing)
        self._tts_cache[cache_key] = wav_bytes
        self._tts_cache_bytes += size
        while (
            len(self._tts_cache) > self._tts_cache_max_entries
            or self._tts_cache_bytes > self._tts_cache_max_bytes
        ):
            _, evicted = self._tts_cache.popitem(last=False)
            self._tts_cache_bytes -= len(evicted)

    @property
    def provider(self) -> VoiceTranscriptionProvider | None:
        return self._provider

    def set_provider(self, provider: VoiceTranscriptionProvider | None) -> None:
        """Swap the active VoiceTranscriptionProvider at runtime."""
        self._provider = provider

    def store_voice_memo(
        self,
        data: bytes,
        *,
        mime_type: str | None = None,
        original_filename: str | None = None,
        thread_id: str | None = None,
        audit_id: str | None = None,
        uploaded_by: SenderRole = "homeowner",
        role: AttachmentRole | None = None,
        language: str | None = None,
    ) -> tuple[MediaRecord, VoiceTranscription]:
        """Persist raw audio bytes into file storage and register media + pending transcription in SQLite."""
        stored = self._object_store.put_bytes(
            data,
            mime_type=mime_type,
            original_filename=original_filename,
        )
        if stored.kind != "audio":
            self._object_store.delete(stored.storage_key)
            raise ValueError(
                f"Expected an audio file for voice memo upload, got '{stored.mime_type}'."
            )

        resolved_role = role or ("homeowner_voice" if uploaded_by == "homeowner" else "agent_voice")
        record = self._store.save_media_record(
            media_id=stored.media_id,
            installation_id=audit_id,
            thread_id=thread_id,
            uploaded_by=uploaded_by,
            kind=stored.kind,
            role=resolved_role,
            original_filename=stored.original_filename,
            mime_type=stored.mime_type,
            storage_key=stored.storage_key,
            thumbnail_key=stored.thumbnail_key,
            size_bytes=stored.size_bytes,
            width=stored.width,
            height=stored.height,
            duration_seconds=stored.duration_seconds,
            sha256=stored.sha256,
        )
        transcription = self._store.upsert_voice_transcription(
            media_id=record.media_id,
            storage_key=record.storage_key,
            installation_id=record.installation_id,
            thread_id=record.thread_id,
            status="pending",
            language=language or self._default_language,
            duration_seconds=record.duration_seconds,
        )
        return record, transcription

    async def synthesize_agent_voice(
        self,
        text: str,
        *,
        audit_id: str | None = None,
        thread_id: str | None = None,
        voice_id: str | None = None,
    ) -> ChatAttachment | None:
        """Synthesize spoken WAV instruction via Gradium TTS, persist in object store + SQLite."""
        cleaned = text.strip()
        if not cleaned:
            return None
        provider = self._provider
        if provider is None or not hasattr(provider, "synthesize_speech"):
            return None
        # Skip gracefully in offline / unit-test environments when no Gradium API key is set.
        if isinstance(provider, GradiumVoiceService) and not provider._api_key:
            return None

        cache_key = f"{voice_id or ''}::{cleaned}"
        wav_bytes = self._get_cached_tts(cache_key)
        if wav_bytes is not None:
            record_voice_metrics(
                operation="tts",
                provider="gradium",
                duration_ms=0.2,
                status="ok",
                cached=True,
            )
        if wav_bytes is None:
            try:
                wav_bytes = await provider.synthesize_speech(cleaned, voice_id=voice_id)
            except Exception as exc:
                logger.warning("Gradium agent TTS synthesis failed: %s", exc)
                return None
            if not wav_bytes or len(wav_bytes) <= 44:
                return None
            wav_bytes = _fix_streaming_wav_header(wav_bytes)
            self._put_cached_tts(cache_key, wav_bytes)

        stored = await asyncio.to_thread(
            self._object_store.put_bytes,
            wav_bytes,
            mime_type="audio/wav",
            original_filename="agent_instruction.wav",
        )
        record = self._store.save_media_record(
            media_id=stored.media_id,
            installation_id=audit_id,
            thread_id=thread_id,
            uploaded_by="agent",
            kind=stored.kind,
            role="agent_voice",
            original_filename=stored.original_filename,
            mime_type=stored.mime_type,
            storage_key=stored.storage_key,
            thumbnail_key=stored.thumbnail_key,
            size_bytes=stored.size_bytes,
            width=stored.width,
            height=stored.height,
            duration_seconds=stored.duration_seconds,
            sha256=stored.sha256,
        )
        return record.to_chat_attachment(caption=cleaned, role="agent_voice")

    def register_audio_media(
        self,
        record: MediaRecord,
        *,
        language: str | None = None,
    ) -> VoiceTranscription:
        """Ensure an audio MediaRecord has a tracking row in SQLite voice_transcriptions."""
        existing = self._store.get_voice_transcription_by_media(record.media_id)
        if existing is not None:
            return existing
        return self._store.upsert_voice_transcription(
            media_id=record.media_id,
            storage_key=record.storage_key,
            installation_id=record.installation_id,
            thread_id=record.thread_id,
            status="pending",
            language=language or self._default_language,
            duration_seconds=record.duration_seconds,
        )

    async def transcribe_media(
        self,
        media_id: str,
        *,
        message_id: str | None = None,
        audit_id: str | None = None,
        thread_id: str | None = None,
        language: str | None = None,
        force: bool = False,
    ) -> VoiceTranscription:
        """Transcribe a stored audio media item via Gradium and persist the transcript in SQLite."""
        record = self._store.get_media_record(media_id)
        if record is None:
            raise LookupError(f"Media not found: {media_id}")
        if record.kind != "audio":
            raise ValueError(f"Media {media_id} is '{record.kind}', not an audio voice memo.")

        existing = self._store.get_voice_transcription_by_media(media_id)
        resolved_audit_id = audit_id or record.installation_id or (existing.audit_id if existing else None)
        resolved_thread_id = thread_id or record.thread_id or (existing.thread_id if existing else None)
        resolved_message_id = message_id or (existing.message_id if existing else None)

        # Reuse completed transcription from SQLite unless force=True.
        if existing is not None and existing.status == "completed" and not force:
            needs_link = (
                (resolved_message_id and existing.message_id != resolved_message_id)
                or (resolved_audit_id and existing.audit_id != resolved_audit_id)
                or (resolved_thread_id and existing.thread_id != resolved_thread_id)
            )
            if needs_link:
                existing = self._store.upsert_voice_transcription(
                    media_id=media_id,
                    storage_key=record.storage_key,
                    status="completed",
                    provider=existing.provider,
                    model_name=existing.model_name,
                    message_id=resolved_message_id,
                    installation_id=resolved_audit_id,
                    thread_id=resolved_thread_id,
                )
            if resolved_message_id:
                self._sync_message_with_transcription(resolved_message_id, existing)
            return existing

        resolved_language = (
            language or (existing.language if existing and existing.language else None) or self._default_language
        )

        # Mark processing in SQLite before calling Gradium.
        self._store.upsert_voice_transcription(
            media_id=media_id,
            storage_key=record.storage_key,
            status="processing",
            message_id=resolved_message_id,
            installation_id=resolved_audit_id,
            thread_id=resolved_thread_id,
            language=resolved_language,
            error_message=None,
        )

        if self._provider is None:
            failed = self._store.upsert_voice_transcription(
                media_id=media_id,
                storage_key=record.storage_key,
                status="failed",
                message_id=resolved_message_id,
                installation_id=resolved_audit_id,
                thread_id=resolved_thread_id,
                language=resolved_language,
                error_message="Voice transcription service is not configured.",
            )
            if resolved_message_id:
                self._sync_message_with_transcription(resolved_message_id, failed)
            return failed

        if not self._object_store.exists(record.storage_key):
            failed = self._store.upsert_voice_transcription(
                media_id=media_id,
                storage_key=record.storage_key,
                status="failed",
                message_id=resolved_message_id,
                installation_id=resolved_audit_id,
                thread_id=resolved_thread_id,
                language=resolved_language,
                error_message=f"Stored audio file missing on disk: {record.storage_key}",
            )
            if resolved_message_id:
                self._sync_message_with_transcription(resolved_message_id, failed)
            return failed

        audio_path = self._object_store.resolve_path(record.storage_key)
        try:
            result = await self._provider.transcribe_file(
                audio_path,
                mime_type=record.mime_type,
                language=resolved_language,
            )
        except Exception as exc:
            logger.warning("Voice memo transcription failed for %s: %s", media_id, exc)
            failed = self._store.upsert_voice_transcription(
                media_id=media_id,
                storage_key=record.storage_key,
                status="failed",
                message_id=resolved_message_id,
                installation_id=resolved_audit_id,
                thread_id=resolved_thread_id,
                language=resolved_language,
                error_message=str(exc),
            )
            if resolved_message_id:
                self._sync_message_with_transcription(resolved_message_id, failed)
            return failed

        duration = result.duration_seconds if result.duration_seconds is not None else record.duration_seconds
        if duration is not None and record.duration_seconds is None:
            self._store.update_media_duration(media_id, duration)

        completed = self._store.upsert_voice_transcription(
            media_id=media_id,
            storage_key=record.storage_key,
            status="completed",
            provider=result.provider,
            model_name=result.model_name,
            message_id=resolved_message_id,
            installation_id=resolved_audit_id,
            thread_id=resolved_thread_id,
            language=result.language or resolved_language,
            text=result.text,
            segments=result.segments,
            duration_seconds=duration,
            request_id=result.request_id,
            error_message=None,
        )
        if resolved_message_id:
            self._sync_message_with_transcription(resolved_message_id, completed)
        return completed

    def _sync_message_with_transcription(
        self,
        message_id: str,
        transcription: VoiceTranscription,
    ) -> None:
        """Keep the stored ChatMessage row synchronized with its SQLite voice transcription."""
        msg = self._store.get_message(message_id)
        if msg is None:
            return

        updated_attachments = []
        changed = False
        for att in msg.attachments:
            if att.media_id == transcription.media_id:
                updated_attachments.append(
                    att.model_copy(
                        update={
                            "duration_seconds": transcription.duration_seconds
                            if transcription.duration_seconds is not None
                            else att.duration_seconds,
                            "transcript": transcription.text
                            if transcription.status == "completed"
                            else att.transcript,
                            "transcription_status": transcription.status,
                        }
                    )
                )
                changed = True
            else:
                updated_attachments.append(att)

        next_text = msg.text
        if transcription.status == "completed" and transcription.text:
            if not (next_text and next_text.strip()):
                next_text = transcription.text
                changed = True
            elif transcription.text not in next_text:
                next_text = f"{next_text.strip()}\n{transcription.text}"
                changed = True

        if changed:
            self._store.update_message_content(
                message_id,
                text=next_text,
                attachments=updated_attachments,
            )
