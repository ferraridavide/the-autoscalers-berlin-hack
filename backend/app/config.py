"""Application settings for the SiteCheck backend."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from app.models import normalize_e164_phone

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = REPO_ROOT / "state"
DEFAULT_GRADIUM_BASE_URL = "https://eu.api.gradium.ai/api/"
DEFAULT_VONAGE_VERIFY_BASE_URL = "https://api.nexmo.com/v2/verify"
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_GEMINI_TIMEOUT_MS = 45_000
DEMO_BACKOFFICE_PHONE = "+490000000000"
DEMO_HOMEOWNER_TEST_CASES: tuple[dict[str, str], ...] = (
    {
        "phone_number": "+491705550199",
        "display_name": "Clara & Lukas Hoffmann",
        "address": "Lindenstraße 8, 12207 Berlin",
        "mode": "homeowner",
        "tag": "Self-audit · In progress",
    },
    {
        "phone_number": "+491705550200",
        "display_name": "Lena & Martin Becker",
        "address": "Birkenweg 14, 14195 Berlin",
        "mode": "homeowner",
        "tag": "Self-audit · Approved",
    },
    {
        "phone_number": "+491701110001",
        "display_name": "Stefan Weber",
        "address": "Onkel-Tom-Straße 50, 14169 Berlin",
        "mode": "bulk_upload",
        "tag": "Bulk upload · Follow-up",
    },
    {
        "phone_number": "+491701110002",
        "display_name": "Thomas Lindner",
        "address": "Lindenallee 31, 14050 Berlin",
        "mode": "bulk_upload",
        "tag": "Bulk upload · Submitted",
    },
)
DEMO_HOMEOWNER_PHONES: frozenset[str] = frozenset(
    tc["phone_number"] for tc in DEMO_HOMEOWNER_TEST_CASES
)
DEFAULT_CORS_ALLOW_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:5175",
    "http://127.0.0.1:5175",
)


def parse_backoffice_allowed_phones(
    raw: str | Iterable[str] | None,
) -> tuple[str, ...]:
    """Parse and normalize a fail-closed E.164 allowlist of backoffice operator phone numbers.

    Wildcards (e.g. ``*``) and invalid phone entries are ignored so misconfiguration fails closed.
    """
    if raw is None:
        return ()
    tokens = re.split(r"[,;\n]+", raw) if isinstance(raw, str) else list(raw)
    normalized: list[str] = []
    for item in tokens:
        candidate = str(item or "").strip()
        if not candidate:
            continue
        if "*" in candidate:
            logger.warning(
                "Ignoring wildcard entry in backoffice phone allowlist: %r",
                candidate,
            )
            continue
        try:
            normalized.append(normalize_e164_phone(candidate))
        except ValueError:
            logger.warning(
                "Ignoring invalid E.164 entry in backoffice phone allowlist: %r",
                candidate,
            )
    return tuple(dict.fromkeys(normalized))


_CORS_LOG_MAX_LEN = 120
_USERINFO_RE = re.compile(r"(://)[^/@\s]+@")


def _format_cors_entry_for_log(entry: str, max_len: int = _CORS_LOG_MAX_LEN) -> str:
    """Sanitize and truncate a rejected CORS config entry before logging."""
    redacted = _USERINFO_RE.sub(r"\1<redacted>@", entry)
    if len(redacted) > max_len:
        return f"{redacted[: max_len - 3]}..."
    return redacted


def parse_cors_origin(raw: str) -> str | None:
    """Validate and normalize a strict HTTP(S) CORS origin (rejecting wildcards, null, paths, userinfo)."""
    candidate = (raw or "").strip().rstrip("/")
    if not candidate or candidate.lower() == "null" or "*" in candidate:
        return None
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
        return None
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    if not parsed.netloc or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is not None and not (1 <= port <= 65535):
        return None
    host = parsed.hostname.lower()
    if "*" in host:
        return None
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{parsed.scheme}://{host}:{port}" if port is not None else f"{parsed.scheme}://{host}"


def parse_cors_allow_origins(
    raw: str | None,
    *,
    default_origins: tuple[str, ...] = DEFAULT_CORS_ALLOW_ORIGINS,
) -> tuple[str, ...]:
    """Parse comma-separated CORS_ALLOW_ORIGINS with warnings and fallback to defaults if all entries fail."""
    raw_value = (raw or "").strip()
    if not raw_value:
        return default_origins
    parsed_origins: list[str] = []
    for raw_entry in raw_value.split(","):
        entry = raw_entry.strip()
        if not entry:
            continue
        validated = parse_cors_origin(entry)
        if validated is None:
            logger.warning(
                "Ignoring invalid CORS_ALLOW_ORIGINS entry: %r",
                _format_cors_entry_for_log(entry),
            )
            continue
        parsed_origins.append(validated)
    if parsed_origins:
        return tuple(dict.fromkeys(parsed_origins))
    logger.warning(
        "CORS_ALLOW_ORIGINS was set but contained no valid HTTP(S) origins; "
        "falling back to DEFAULT_CORS_ALLOW_ORIGINS (%d origins).",
        len(default_origins),
    )
    return default_origins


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
    vonage_brand: str = "SiteCheck"
    vonage_verify_base_url: str = DEFAULT_VONAGE_VERIFY_BASE_URL
    vonage_code_length: int = 6
    vonage_channel_timeout: int = 300
    auth_session_ttl_hours: int = 168
    auth_otp_cooldown_seconds: int = 30
    auth_otp_max_per_window: int = 5
    auth_otp_max_attempts: int = 5
    auth_otp_max_per_ip_window: int = 15
    auth_required: bool = True
    demo_auth_skip_enabled: bool = True
    backoffice_allowed_phones: tuple[str, ...] = ()
    export_api_key: str | None = None
    gemini_fast_model: str = DEFAULT_GEMINI_MODEL
    gemini_judge_model: str = DEFAULT_GEMINI_MODEL
    gemini_vision_model: str = DEFAULT_GEMINI_MODEL
    gemini_timeout_ms: int = DEFAULT_GEMINI_TIMEOUT_MS
    cors_allow_origins: tuple[str, ...] = DEFAULT_CORS_ALLOW_ORIGINS

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "backoffice_allowed_phones",
            parse_backoffice_allowed_phones(self.backoffice_allowed_phones),
        )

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
        vonage_brand = (os.getenv("VONAGE_FROM", "SiteCheck").strip() or "SiteCheck")[:18]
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
        auth_otp_max_attempts = max(1, int(os.getenv("RSC_AUTH_OTP_MAX_ATTEMPTS", "5")))
        auth_otp_max_per_ip_window = max(
            1, int(os.getenv("RSC_AUTH_OTP_MAX_PER_IP_WINDOW", "15"))
        )
        raw_export_api_key = os.getenv("RSC_EXPORT_API_KEY", "").strip()
        demo_auth_skip_enabled = os.getenv("RSC_DEMO_AUTH_SKIP", "1").strip().lower() not in (
            "0",
            "false",
            "no",
        )
        backoffice_allowed_phones = parse_backoffice_allowed_phones(
            os.getenv("RSC_BACKOFFICE_ALLOWED_PHONES", "")
        )
        gemini_fast_model = (
            os.getenv("GEMINI_FAST_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
        )
        gemini_judge_model = (
            os.getenv("GEMINI_JUDGE_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
        )
        gemini_vision_model = (
            os.getenv("GEMINI_VISION_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
        )
        gemini_timeout_ms = max(
            5_000, int(os.getenv("GEMINI_TIMEOUT_MS", str(DEFAULT_GEMINI_TIMEOUT_MS)))
        )
        raw_cors_origins = os.getenv("CORS_ALLOW_ORIGINS", "").strip()
        if raw_cors_origins:
            cors_allow_origins = parse_cors_allow_origins(raw_cors_origins)
        else:
            raw_frontend_origin = os.getenv("FRONTEND_ORIGIN", "").strip()
            extra_origin = parse_cors_origin(raw_frontend_origin) if raw_frontend_origin else None
            if raw_frontend_origin and extra_origin is None:
                logger.warning(
                    "Ignoring invalid FRONTEND_ORIGIN entry: %r",
                    _format_cors_entry_for_log(raw_frontend_origin),
                )
            origins_list = list(DEFAULT_CORS_ALLOW_ORIGINS)
            if extra_origin and extra_origin not in origins_list:
                origins_list.append(extra_origin)
            cors_allow_origins = tuple(origins_list)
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
            auth_otp_max_attempts=auth_otp_max_attempts,
            auth_otp_max_per_ip_window=auth_otp_max_per_ip_window,
            auth_required=True,
            demo_auth_skip_enabled=demo_auth_skip_enabled,
            backoffice_allowed_phones=backoffice_allowed_phones,
            export_api_key=raw_export_api_key or None,
            gemini_fast_model=gemini_fast_model,
            gemini_judge_model=gemini_judge_model,
            gemini_vision_model=gemini_vision_model,
            gemini_timeout_ms=gemini_timeout_ms,
            cors_allow_origins=cors_allow_origins,
        )
