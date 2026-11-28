"""Gemini LLM helper, PII masking, and optional non-blocking ClickHouse event logger."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")

DEFAULT_FAST_MODEL = os.environ.get("GEMINI_FAST_MODEL", "gemini-3.8-flash")
DEFAULT_JUDGE_MODEL = os.environ.get("GEMINI_JUDGE_MODEL", "gemini-3.8-flash")

TModel = TypeVar("TModel", bound=BaseModel)

# Patterns for sensitive fields mentioned in Reonic's dataset (DOB, meter numbers, IBANs, phone numbers)
_RE_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b", re.IGNORECASE)
_RE_METER = re.compile(r"\b1[A-Z]{3}\d{8,14}\b", re.IGNORECASE)
_RE_DOB = re.compile(
    r"\b(?:\d{1,2}[./-]\d{1,2}[./-](?:19|20)\d{2}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_RE_PHONE = re.compile(r"(?:\+|00)\d[\d\s\-]{7,15}\d")


def mask_pii(text: str | None) -> str:
    """Redact dates of birth, meter serial numbers, IBANs, and phone numbers before logging."""
    if not text:
        return ""
    masked = _RE_IBAN.sub("[REDACTED_IBAN]", text)
    masked = _RE_METER.sub("[REDACTED_METER]", masked)
    masked = _RE_DOB.sub("[REDACTED_DOB]", masked)
    masked = _RE_PHONE.sub("[REDACTED_PHONE]", masked)
    return masked


def has_gemini_key() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY", "").strip())


def _generate_structured_sync(
    prompt: str,
    response_schema: type[TModel],
    *,
    model_name: str,
    temperature: float,
) -> TModel:
    from google import genai
    from google.genai import types

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured")

    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=response_schema,
            temperature=temperature,
        ),
    )
    if not resp.text:
        raise RuntimeError("Empty Gemini structured response")
    return response_schema.model_validate_json(resp.text)


async def generate_structured(
    prompt: str,
    response_schema: type[TModel],
    *,
    model_name: str = DEFAULT_FAST_MODEL,
    temperature: float = 0.1,
) -> TModel:
    """Call Gemini with Pydantic structured JSON output asynchronously."""
    return await asyncio.to_thread(
        _generate_structured_sync,
        prompt,
        response_schema,
        model_name=model_name,
        temperature=temperature,
    )


def log_analytics_event(
    event_type: str,
    *,
    audit_id: str,
    point_id: str | None = None,
    latency_ms: float | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Best-effort masked event log to ClickHouse (gracefully no-op if unavailable)."""
    raw_host = os.environ.get("CLICKHOUSE_HOST", "").strip()
    if not raw_host:
        return
    try:
        from urllib.parse import urlparse

        import clickhouse_connect  # type: ignore

        if "://" in raw_host:
            parsed = urlparse(raw_host)
            host = parsed.hostname or ""
            port = parsed.port or int(os.environ.get("CLICKHOUSE_PORT", "8443"))
            secure = parsed.scheme == "https"
        else:
            host = raw_host
            port = int(os.environ.get("CLICKHOUSE_PORT", "8443"))
            secure = port == 8443

        # Skip OTLP telemetry collectors (port 4318) that don't expose ClickHouse SQL HTTP
        if not host or port == 4318 or ".otel." in host:
            return

        user = os.environ.get("CLICKHOUSE_USER", "default")
        password = os.environ.get("CLICKHOUSE_PASSWORD", "")
        database = os.environ.get("CLICKHOUSE_DATABASE", "default")

        safe_payload = mask_pii(json.dumps(payload or {}, default=str))
        client = clickhouse_connect.get_client(
            host=host,
            port=port,
            username=user,
            password=password,
            database=database,
            secure=secure,
            connect_timeout=2,
            send_receive_timeout=3,
            query_retries=0,
        )
        client.command(
            """
            CREATE TABLE IF NOT EXISTS rsc_events (
                ts DateTime DEFAULT now(),
                event_type String,
                audit_id String,
                point_id String,
                latency_ms Float32,
                payload String
            ) ENGINE = MergeTree() ORDER BY (ts, audit_id)
            """
        )
        client.insert(
            "rsc_events",
            [[event_type, audit_id, point_id or "", float(latency_ms or 0.0), safe_payload]],
            column_names=["event_type", "audit_id", "point_id", "latency_ms", "payload"],
        )
    except Exception:
        # Never block or fail a live homeowner turn on analytics issues
        return
