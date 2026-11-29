"""Application settings for the Remote Site Check backend."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = REPO_ROOT / "state"
DEFAULT_GRADIUM_BASE_URL = "https://eu.api.gradium.ai/api/"
DEFAULT_VONAGE_VERIFY_BASE_URL = "https://api.nexmo.com/v2/verify"


@dataclass(frozen=True)
class Settings:
    """Runtime configuration for SQLite DB, local object storage, auth, and voice/property services."""

    data_dir: Path
    db_path: Path
    media_dir: Path
    max_upload_bytes: int = 50 * 1024 * 1024  # 50 MiB default limit
    auto_enrich_property: bool = True
    gradium_api_key: str | None = None
    gradium_base_url: str = DEFAULT_GRADIUM_BASE_URL
    gradium_stt_model: str = "default"
    gradium_language: str = "en,de"
    auto_transcribe_voice_memos: bool = True
    vonage_api_key: str | None = None
    vonage_api_secret: str | None = None
    vonage_brand: str = "ReonicCheck"
    vonage_verify_base_url: str = DEFAULT_VONAGE_VERIFY_BASE_URL
    vonage_code_length: int = 6
    vonage_channel_timeout: int = 300
    auth_session_ttl_hours: int = 168
    auth_otp_cooldown_seconds: int = 30
    auth_otp_max_per_window: int = 5
    auth_required: bool = True

    @classmethod
    def from_env(cls, data_dir: Path | None = None) -> Settings:
        load_dotenv(REPO_ROOT / ".env", override=False)
        base_dir = data_dir or Path(os.getenv("RSC_DATA_DIR", str(DEFAULT_STATE_DIR)))
        db_path = Path(os.getenv("RSC_DB_PATH", str(base_dir / "app.db")))
        media_dir = Path(os.getenv("RSC_MEDIA_DIR", str(base_dir / "media")))
        max_bytes = int(os.getenv("RSC_MAX_UPLOAD_BYTES", str(50 * 1024 * 1024)))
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
        raw_vonage_key = os.getenv("VONAGE_API_KEY", "").strip()
        raw_vonage_secret = os.getenv("VONAGE_API_SECRET", "").strip()
        vonage_brand = (os.getenv("VONAGE_FROM", "ReonicCheck").strip() or "ReonicCheck")[:18]
        vonage_verify_base_url = (
            os.getenv("VONAGE_VERIFY_BASE_URL", DEFAULT_VONAGE_VERIFY_BASE_URL).strip()
            or DEFAULT_VONAGE_VERIFY_BASE_URL
        ).rstrip("/")
        raw_code_len = int(os.getenv("VONAGE_CODE_LENGTH", "6"))
        vonage_code_length = max(4, min(10, raw_code_len))
        raw_channel_timeout = int(os.getenv("VONAGE_CHANNEL_TIMEOUT", "300"))
        vonage_channel_timeout = max(60, min(900, raw_channel_timeout))
        auth_session_ttl_hours = max(1, int(os.getenv("RSC_AUTH_SESSION_TTL_HOURS", "168")))
        auth_otp_cooldown_seconds = max(0, int(os.getenv("RSC_AUTH_OTP_COOLDOWN_SECONDS", "30")))
        auth_otp_max_per_window = max(1, int(os.getenv("RSC_AUTH_OTP_MAX_PER_WINDOW", "5")))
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
            vonage_api_key=raw_vonage_key or None,
            vonage_api_secret=raw_vonage_secret or None,
            vonage_brand=vonage_brand,
            vonage_verify_base_url=vonage_verify_base_url,
            vonage_code_length=vonage_code_length,
            vonage_channel_timeout=vonage_channel_timeout,
            auth_session_ttl_hours=auth_session_ttl_hours,
            auth_otp_cooldown_seconds=auth_otp_cooldown_seconds,
            auth_otp_max_per_window=auth_otp_max_per_window,
            auth_required=True,
        )
