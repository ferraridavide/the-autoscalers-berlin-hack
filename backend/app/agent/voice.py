"""Gradium voice integration: ffmpeg audio normalization, STT, cached TTS, and script pre-generation."""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import tempfile
from pathlib import Path

from dotenv import load_dotenv

from app.telemetry import get_tracer, record_span_exception

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")

TTS_CACHE_DIR = Path(__file__).resolve().parents[2] / "cache" / "tts"
AUDIO_EXTENSIONS = {".wav", ".webm", ".ogg", ".opus", ".mp3", ".m4a", ".mp4", ".aac", ".flac"}


def is_audio_file(path: Path) -> bool:
    return path.suffix.lower() in AUDIO_EXTENSIONS


def normalize_audio_to_wav(input_path: Path, output_path: Path | None = None) -> Path:
    """Convert any browser/phone recording (webm/opus, mp4/aac, m4a, etc.) to 16 kHz mono PCM WAV."""
    if output_path is None:
        fd, tmp_name = tempfile.mkstemp(suffix=".wav", prefix="rsc_stt_")
        os.close(fd)
        output_path = Path(tmp_name)

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(output_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg conversion failed: {proc.stderr.strip()[:300]}")
    return output_path


async def transcribe_audio(audio_path: Path, *, language: str = "en") -> str:
    """Transcribe a homeowner voice recording via ffmpeg -> Gradium STT."""
    tracer = get_tracer("app.agent.voice")
    with tracer.start_as_current_span("voice.gradium_stt") as span:
        span.set_attribute("voice.language", language)
        span.set_attribute("voice.file", audio_path.name)
        api_key = os.environ.get("GRADIUM_API_KEY", "").strip()
        if not api_key:
            span.set_attribute("voice.skipped", "missing_api_key")
            return ""

        tmp_wav: Path | None = None
        try:
            tmp_wav = await asyncio.to_thread(normalize_audio_to_wav, audio_path)
            wav_bytes = tmp_wav.read_bytes()
            span.set_attribute("voice.wav_bytes", len(wav_bytes))

            import gradium

            client = gradium.GradiumClient(api_key=api_key)
            setup: gradium.STTSetup = {
                "model_name": "default",
                "input_format": "wav",
                "json_config": {"language": language},
            }
            result = await client.stt(setup=setup, audio=wav_bytes)
            transcript = (result.text or "").strip()
            span.set_attribute("voice.transcript_chars", len(transcript))
            span.set_attribute("voice.ok", True)
            return transcript
        except Exception as exc:
            record_span_exception(span, exc)
            span.set_attribute("voice.ok", False)
            return ""
        finally:
            if tmp_wav and tmp_wav.exists():
                try:
                    tmp_wav.unlink()
                except Exception:
                    pass


def _tts_cache_path(text: str, voice: str) -> Path:
    digest = hashlib.sha256(f"{voice}::{text}".encode("utf-8")).hexdigest()[:24]
    return TTS_CACHE_DIR / f"{digest}.wav"


async def synthesize_speech(
    text: str,
    *,
    voice: str = "default",
    use_cache: bool = True,
) -> Path | None:
    """Synthesize spoken bot reply via Gradium TTS (WAV), cached on disk by text hash."""
    clean_text = text.strip()
    if not clean_text:
        return None

    tracer = get_tracer("app.agent.voice")
    with tracer.start_as_current_span("voice.gradium_tts") as span:
        span.set_attribute("voice.name", voice)
        span.set_attribute("voice.text_chars", len(clean_text))

        cache_path = _tts_cache_path(clean_text, voice)
        if use_cache and cache_path.exists() and cache_path.stat().st_size > 44:
            span.set_attribute("voice.cached", True)
            span.set_attribute("voice.ok", True)
            return cache_path

        span.set_attribute("voice.cached", False)
        api_key = os.environ.get("GRADIUM_API_KEY", "").strip()
        if not api_key:
            span.set_attribute("voice.skipped", "missing_api_key")
            return None

        try:
            import gradium

            client = gradium.GradiumClient(api_key=api_key)
            setup: gradium.TTSSetup = {
                "model_name": "default",
                "output_format": "wav",
            }
            if voice and voice != "default":
                setup["voice"] = voice
            # Gradium free tier caps at 1500 chars per session
            result = await client.tts(setup=setup, text=clean_text[:1400])
            TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(result.raw_data)
            span.set_attribute("voice.audio_bytes", len(result.raw_data))
            span.set_attribute("voice.ok", True)
            return cache_path
        except Exception as exc:
            record_span_exception(span, exc)
            span.set_attribute("voice.ok", False)
            return None


async def pregenerate_point_scripts(voice: str = "default") -> dict[str, Path | None]:
    """Pre-generate and cache Gradium TTS audio for all interactive point scripts (C4)."""
    from app.checklist.points import get_interactive_points

    points = get_interactive_points("homeowner")
    results: dict[str, Path | None] = {}
    for pt in points:
        results[pt.point_id] = await synthesize_speech(pt.script, voice=voice, use_cache=True)
    return results
