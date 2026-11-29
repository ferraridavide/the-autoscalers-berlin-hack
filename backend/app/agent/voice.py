"""Gradium voice helpers delegating to the canonical `GradiumVoiceService` in `app.services.voice_memo`."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

from app.config import DEFAULT_GRADIUM_BASE_URL

if TYPE_CHECKING:
    from app.services.voice_memo import GradiumVoiceService

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")

TTS_CACHE_DIR = Path(__file__).resolve().parents[2] / "cache" / "tts"
AUDIO_EXTENSIONS = {".wav", ".webm", ".ogg", ".opus", ".mp3", ".m4a", ".mp4", ".aac", ".flac"}


def is_audio_file(path: Path) -> bool:
    return path.suffix.lower() in AUDIO_EXTENSIONS


def _build_gradium_service() -> GradiumVoiceService:
    from app.services.voice_memo import DEFAULT_GRADIUM_TTS_VOICE_ID, GradiumVoiceService

    return GradiumVoiceService(
        api_key=os.environ.get("GRADIUM_API_KEY", "").strip() or None,
        base_url=os.environ.get("GRADIUM_BASE_URL", DEFAULT_GRADIUM_BASE_URL),
        model_name=os.environ.get("GRADIUM_STT_MODEL", "default"),
        default_language=os.environ.get("GRADIUM_LANGUAGE", "en,de"),
        tts_voice_id=os.environ.get("GRADIUM_TTS_VOICE_ID", DEFAULT_GRADIUM_TTS_VOICE_ID),
    )


def normalize_audio_to_wav(input_path: Path, output_path: Path | None = None) -> Path:
    """Convert any browser/phone recording to 24 kHz mono PCM WAV via the shared normalizer."""
    from app.services.voice_memo import normalize_audio_to_wav_bytes

    wav_bytes, _duration = normalize_audio_to_wav_bytes(input_path)
    created_temp = output_path is None
    if output_path is None:
        fd, tmp_name = tempfile.mkstemp(suffix=".wav", prefix="rsc_stt_")
        os.close(fd)
        output_path = Path(tmp_name)
    try:
        output_path.write_bytes(wav_bytes)
        return output_path
    except Exception:
        if created_temp and output_path.exists():
            try:
                output_path.unlink()
            except OSError:
                pass
        raise


async def transcribe_audio(audio_path: Path, *, language: str = "en") -> str:
    """Transcribe a homeowner voice recording via the canonical GradiumVoiceService."""
    service = _build_gradium_service()
    if not service.is_configured:
        return ""
    try:
        result = await service.transcribe_file(audio_path, language=language)
        return (result.text or "").strip()
    except Exception as exc:
        logger.warning("Gradium agent STT transcription failed for %s: %s", audio_path.name, exc)
        return ""


def _tts_cache_path(text: str, voice: str) -> Path:
    digest = hashlib.sha256(f"{voice}::{text}".encode("utf-8")).hexdigest()[:24]
    return TTS_CACHE_DIR / f"{digest}.wav"


async def synthesize_speech(
    text: str,
    *,
    voice: str = "default",
    use_cache: bool = True,
) -> Path | None:
    """Synthesize spoken bot reply via GradiumVoiceService (WAV), cached on disk by text hash."""
    clean_text = text.strip()
    if not clean_text:
        return None

    from app.services.voice_memo import DEFAULT_GRADIUM_TTS_VOICE_ID, _fix_streaming_wav_header

    resolved_voice_id = None if (not voice or voice == "default") else voice
    cache_key_voice = resolved_voice_id or DEFAULT_GRADIUM_TTS_VOICE_ID
    cache_path = _tts_cache_path(clean_text, cache_key_voice)
    if use_cache and cache_path.exists() and cache_path.stat().st_size > 44:
        return cache_path

    service = _build_gradium_service()
    if not service.is_configured:
        return None

    try:
        raw_wav = await service.synthesize_speech(clean_text, voice_id=resolved_voice_id)
        if not raw_wav or len(raw_wav) <= 44:
            return None
        fixed_wav = _fix_streaming_wav_header(raw_wav)

        def _write_cache() -> None:
            TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(fixed_wav)

        await asyncio.to_thread(_write_cache)
        return cache_path
    except Exception as exc:
        logger.warning("Gradium agent TTS synthesis failed: %s", exc)
        return None


async def pregenerate_point_scripts(voice: str = "default") -> dict[str, Path | None]:
    """Pre-generate and cache Gradium TTS audio for all interactive point scripts (C4)."""
    from app.checklist.points import get_interactive_points

    points = get_interactive_points("homeowner")
    results: dict[str, Path | None] = {}
    for pt in points:
        results[pt.point_id] = await synthesize_speech(pt.script, voice=voice, use_cache=True)
    return results
