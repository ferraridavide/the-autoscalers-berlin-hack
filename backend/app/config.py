"""Application settings for the Remote Site Check backend."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = REPO_ROOT / "state"
DEFAULT_GRADIUM_BASE_URL = "https://eu.api.gradium.ai/api/"


@dataclass(frozen=True)
class Settings:
    """Runtime configuration for SQLite DB, local object storage, and voice/property services."""

    data_dir: Path
    db_path: Path
    media_dir: Path
    max_upload_bytes: int = 25 * 1024 * 1024  # 25 MiB default limit
    auto_enrich_property: bool = True
    gradium_api_key: str | None = None
    gradium_base_url: str = DEFAULT_GRADIUM_BASE_URL
    gradium_stt_model: str = "default"
    gradium_language: str = "en,de"
    auto_transcribe_voice_memos: bool = True

    @classmethod
    def from_env(cls, data_dir: Path | None = None) -> Settings:
        load_dotenv(REPO_ROOT / ".env", override=False)
        base_dir = data_dir or Path(os.getenv("RSC_DATA_DIR", str(DEFAULT_STATE_DIR)))
        db_path = Path(os.getenv("RSC_DB_PATH", str(base_dir / "app.db")))
        media_dir = Path(os.getenv("RSC_MEDIA_DIR", str(base_dir / "media")))
        max_bytes = int(os.getenv("RSC_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
        auto_enrich = os.getenv("RSC_AUTO_ENRICH_PROPERTY", "1").strip().lower() not in (
            "0",
            "false",
            "no",
        )
        raw_gradium_key = os.getenv("GRADIUM_API_KEY", "").strip()
        gradium_base_url = (
            os.getenv("GRADIUM_BASE_URL", DEFAULT_GRADIUM_BASE_URL).strip()
            or DEFAULT_GRADIUM_BASE_URL
        )
        gradium_stt_model = os.getenv("GRADIUM_STT_MODEL", "default").strip() or "default"
        gradium_language = os.getenv("GRADIUM_LANGUAGE", "en,de").strip() or "en,de"
        auto_transcribe = os.getenv("RSC_AUTO_TRANSCRIBE_VOICE", "1").strip().lower() not in (
            "0",
            "false",
            "no",
        )
        return cls(
            data_dir=base_dir,
            db_path=db_path,
            media_dir=media_dir,
            max_upload_bytes=max_bytes,
            auto_enrich_property=auto_enrich,
            gradium_api_key=raw_gradium_key or None,
            gradium_base_url=gradium_base_url,
            gradium_stt_model=gradium_stt_model,
            gradium_language=gradium_language,
            auto_transcribe_voice_memos=auto_transcribe,
        )
