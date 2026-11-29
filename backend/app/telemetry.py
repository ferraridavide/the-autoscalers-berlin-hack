"""OpenTelemetry tracing, logs, and metrics exporter for ClickHouse Cloud (ClickStack / OTLP)
with batched ClickHouse SQL event logging, live analytics queries, security telemetry, and PII masking.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import os
import queue
import re
import sys
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv
from opentelemetry import _logs as otel_logs
from opentelemetry import metrics, trace
from opentelemetry.trace import Status, StatusCode, Tracer

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env", override=False)

logger = logging.getLogger("app.telemetry")

# Patterns for sensitive fields mentioned in Reonic's dataset (DOB, meter numbers, IBANs, emails, phone numbers)
_RE_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b", re.IGNORECASE)
_RE_METER = re.compile(r"\b1[A-Z]{3}\d{8,14}\b", re.IGNORECASE)
_RE_DOB = re.compile(
    r"\b(?:\d{1,2}[./-]\d{1,2}[./-](?:19|20)\d{2}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_RE_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_RE_PHONE = re.compile(
    r"(?:"
    r"(?:\+|00)\d[\d\s\-/()]{7,16}\d"
    r"|(?:(?<!\w)\(0[1-9]\d{1,4}\)|\b0[1-9]\d{1,4})[\s\-/]+\d[\d\s\-]{5,12}\d\b"
    r"|\b01[567]\d{7,10}\b"
    r")"
)

_PII_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("iban", _RE_IBAN, "[REDACTED_IBAN]"),
    ("meter", _RE_METER, "[REDACTED_METER]"),
    ("dob", _RE_DOB, "[REDACTED_DOB]"),
    ("email", _RE_EMAIL, "[REDACTED_EMAIL]"),
    ("phone", _RE_PHONE, "[REDACTED_PHONE]"),
)


def mask_pii_with_counts(text: str | None) -> tuple[str, dict[str, int]]:
    """Redact sensitive PII fields and return both masked text and per-category redaction counts."""
    if not text:
        return "", {}
    masked = text
    counts: dict[str, int] = {}
    for category, pattern, replacement in _PII_PATTERNS:
        masked, n = pattern.subn(replacement, masked)
        if n > 0:
            counts[category] = n
    return masked, counts


def mask_pii(text: str | None) -> str:
    """Redact dates of birth, meter serial numbers, IBANs, emails, and phone numbers before logging."""
    masked, counts = mask_pii_with_counts(text)
    if counts:
        _ANALYTICS.record_pii_redactions(counts)
    return masked


def _is_truthy(val: str | None, default: bool = False) -> bool:
    if val is None or not val.strip():
        return default
    return val.strip().lower() not in ("0", "false", "no", "off")


def _parse_otlp_headers(raw: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for pair in raw.split(","):
        if "=" not in pair:
            continue
        k, v = pair.split("=", 1)
        k = k.strip()
        v = v.strip()
        if k and v:
            headers[k] = v
    return headers


def _is_otlp_url(raw_host: str) -> bool:
    if not raw_host:
        return False
    parsed = urlparse(raw_host if "://" in raw_host else f"https://{raw_host}")
    host = (parsed.hostname or "").lower()
    port = parsed.port
    return ".otel." in host or port in (4317, 4318)


def _normalize_otlp_endpoint(raw_url: str) -> str:
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        return ""
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"
    # Strip signal suffix if a user pasted /v1/traces or /v1/logs directly
    for suffix in ("/v1/traces", "/v1/logs", "/v1/metrics"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)]
    return cleaned.rstrip("/")


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (p / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(ordered[lo], 1)
    frac = idx - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 1)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def estimate_llm_cost_eur(
    model: str,
    input_tokens: int | None,
    output_tokens: int | None,
) -> float:
    """Estimate Gemini API cost in EUR from token counts (Flash vs Pro pricing tiers)."""
    in_tok = max(0, int(input_tokens or 0))
    out_tok = max(0, int(output_tokens or 0))
    if in_tok == 0 and out_tok == 0:
        return 0.0
    low_model = (model or "").lower()
    if "pro" in low_model:
        in_rate_per_1k = 0.00115
        out_rate_per_1k = 0.00460
    elif "lite" in low_model:
        in_rate_per_1k = 0.00007
        out_rate_per_1k = 0.00028
    else:
        # Gemini Flash default (~€0.10 / 1M in, €0.40 / 1M out)
        in_rate_per_1k = 0.00010
        out_rate_per_1k = 0.00040
    return round((in_tok / 1000.0) * in_rate_per_1k + (out_tok / 1000.0) * out_rate_per_1k, 6)


def estimate_voice_cost_eur(
    *,
    operation: str,
    cached: bool = False,
    audio_duration_s: float | None = None,
    text_chars: int | None = None,
) -> float:
    """Estimate Gradium STT/TTS cost in EUR (cached TTS costs €0)."""
    if cached:
        return 0.0
    if operation == "stt":
        secs = max(1.0, float(audio_duration_s or 5.0))
        return round(secs * 0.0004, 6)
    chars = max(1, int(text_chars or 120))
    return round(chars * 0.000015, 6)


@dataclass(frozen=True)
class TelemetryConfig:
    """Resolved ClickHouse OTLP, ClickHouse SQL, and optional Langfuse OTLP configuration."""

    enabled: bool
    disabled_reason: str | None
    service_name: str
    service_version: str
    environment: str
    otlp_endpoint: str | None
    otlp_headers: dict[str, str]
    sql_host: str | None
    sql_port: int
    sql_secure: bool
    sql_user: str
    sql_password: str
    sql_database: str
    langfuse_otlp_endpoint: str | None = None
    langfuse_otlp_headers: dict[str, str] = field(default_factory=dict)


def resolve_telemetry_config() -> TelemetryConfig:
    """Resolve OTLP (ClickStack/ClickHouse Cloud) and optional SQL settings from environment."""
    service_name = os.environ.get("OTEL_SERVICE_NAME", "remote-site-check-backend").strip() or "remote-site-check-backend"
    service_version = os.environ.get("OTEL_SERVICE_VERSION", "0.2.0").strip() or "0.2.0"
    environment = os.environ.get("RSC_ENV", "hackathon").strip() or "hackathon"

    raw_ch_host = os.environ.get("CLICKHOUSE_HOST", "").strip()
    raw_otlp = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    raw_sql_host = os.environ.get("CLICKHOUSE_SQL_HOST", "").strip()

    otlp_endpoint: str | None = None
    if raw_otlp:
        otlp_endpoint = _normalize_otlp_endpoint(raw_otlp)
    elif _is_otlp_url(raw_ch_host):
        otlp_endpoint = _normalize_otlp_endpoint(raw_ch_host)

    otlp_headers: dict[str, str] = {}
    raw_headers = os.environ.get("OTEL_EXPORTER_OTLP_HEADERS", "").strip()
    if raw_headers:
        otlp_headers.update(_parse_otlp_headers(raw_headers))

    if "Authorization" not in otlp_headers and "authorization" not in otlp_headers:
        api_key = (
            os.environ.get("CLICKHOUSE_OTLP_API_KEY", "").strip()
            or (os.environ.get("CLICKHOUSE_PASSWORD", "").strip() if _is_otlp_url(raw_ch_host) else "")
        )
        if api_key:
            otlp_headers["Authorization"] = api_key

    # Optional separate ClickHouse SQL HTTP endpoint (port 8443 / 8123)
    sql_source = raw_sql_host or (raw_ch_host if raw_ch_host and not _is_otlp_url(raw_ch_host) else "")
    sql_host: str | None = None
    sql_port = int(os.environ.get("CLICKHOUSE_PORT", "8443") or "8443")
    sql_secure = sql_port == 8443
    if sql_source:
        parsed = urlparse(sql_source if "://" in sql_source else f"https://{sql_source}")
        sql_host = parsed.hostname or None
        sql_port = parsed.port or sql_port
        sql_secure = parsed.scheme == "https" if "://" in sql_source else (sql_port == 8443)

    sql_password = (
        os.environ.get("CLICKHOUSE_SQL_PASSWORD", "").strip()
        or os.environ.get("CLICKHOUSE_PASSWORD", "").strip()
    )

    # Optional Langfuse native OTLP trace ingestion (<base>/api/public/otel/v1/traces)
    raw_lf_base = (
        os.environ.get("LANGFUSE_BASE_URL", "").strip()
        or os.environ.get("LANGFUSE_HOST", "").strip()
    )
    raw_lf_pk = os.environ.get("LANGFUSE_PUBLIC_KEY", "").strip()
    raw_lf_sk = os.environ.get("LANGFUSE_SECRET_KEY", "").strip()
    langfuse_otlp_endpoint: str | None = None
    langfuse_otlp_headers: dict[str, str] = {}
    if raw_lf_base and raw_lf_pk and raw_lf_sk:
        lf_base = raw_lf_base.rstrip("/")
        if not lf_base.endswith("/api/public/otel"):
            lf_base = f"{lf_base}/api/public/otel"
        langfuse_otlp_endpoint = lf_base
        basic_token = base64.b64encode(f"{raw_lf_pk}:{raw_lf_sk}".encode("utf-8")).decode("ascii")
        langfuse_otlp_headers = {"Authorization": f"Basic {basic_token}"}

    # Disable cleanly if explicitly opted out or during pytest (including collection/import time)
    # unless explicitly allowed via RSC_TELEMETRY_ALLOW_IN_TESTS=1.
    disabled_reason: str | None = None
    if _is_truthy(os.environ.get("OTEL_SDK_DISABLED"), default=False):
        disabled_reason = "OTEL_SDK_DISABLED=true"
    elif not _is_truthy(os.environ.get("RSC_TELEMETRY_ENABLED"), default=True):
        disabled_reason = "RSC_TELEMETRY_ENABLED=false"
    elif (
        bool(os.environ.get("PYTEST_CURRENT_TEST")) or "pytest" in sys.modules
    ) and not _is_truthy(
        os.environ.get("RSC_TELEMETRY_ALLOW_IN_TESTS"), default=False
    ):
        disabled_reason = "disabled_in_pytest"
    elif not otlp_endpoint and not sql_host and not langfuse_otlp_endpoint:
        disabled_reason = "no_endpoint_configured"

    return TelemetryConfig(
        enabled=disabled_reason is None,
        disabled_reason=disabled_reason,
        service_name=service_name,
        service_version=service_version,
        environment=environment,
        otlp_endpoint=otlp_endpoint,
        otlp_headers=otlp_headers,
        sql_host=sql_host,
        sql_port=sql_port,
        sql_secure=sql_secure,
        sql_user=os.environ.get("CLICKHOUSE_USER", "default").strip() or "default",
        sql_password=sql_password,
        sql_database=os.environ.get("CLICKHOUSE_DATABASE", "default").strip() or "default",
        langfuse_otlp_endpoint=langfuse_otlp_endpoint,
        langfuse_otlp_headers=langfuse_otlp_headers,
    )


class _AnalyticsMirror:
    """Thread-safe rolling mirror of PII-masked telemetry exported to ClickHouse.

    Provides sub-millisecond real-time aggregates (p50/p95 latency, token counts,
    vision cache hits, Gradium voice timings, security/2FA audit counts, eval history,
    and PII redaction totals) even when only ClickHouse OTLP ingestion is configured
    without separate SQL read credentials.
    """

    def __init__(self, *, max_samples: int = 1000, max_events: int = 150) -> None:
        self._lock = threading.Lock()
        self._max_samples = max_samples
        self._max_events = max_events
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.started_at = _utc_iso()
            self.llm_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.llm_calls_total: int = 0
            self.llm_errors_total: int = 0
            self.llm_input_tokens_total: int = 0
            self.llm_output_tokens_total: int = 0
            self.llm_estimated_cost_eur: float = 0.0
            self.llm_by_model: Counter[str] = Counter()
            self.llm_by_operation: Counter[str] = Counter()

            self.vision_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.vision_total: int = 0
            self.vision_cached: int = 0
            self.vision_clear: int = 0
            self.vision_on_target: int = 0
            self.vision_short_circuit: int = 0
            self.vision_fallback: int = 0
            self.vision_issues: Counter[str] = Counter()

            self.voice_stt_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.voice_tts_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.voice_stt_total: int = 0
            self.voice_stt_errors: int = 0
            self.voice_stt_audio_seconds_total: float = 0.0
            self.voice_tts_total: int = 0
            self.voice_tts_cached: int = 0
            self.voice_tts_errors: int = 0
            self.voice_estimated_cost_eur: float = 0.0

            self.property_intel_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.property_intel_total: int = 0
            self.property_intel_by_status: Counter[str] = Counter()
            self.property_intel_sources_hit: Counter[str] = Counter()
            self.property_intel_source_errors: Counter[str] = Counter()

            self.scene3d_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.scene3d_events: Counter[str] = Counter()
            self.scene3d_by_mode: Counter[str] = Counter()

            self.verify_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.verify_total: int = 0
            self.verify_errors: int = 0
            self.verify_by_operation: Counter[str] = Counter()

            self.ops_audits_created: int = 0
            self.ops_decisions_by_choice: Counter[str] = Counter()
            self.ops_decision_reverts: int = 0
            self.ops_flags_dismissed: int = 0
            self.ops_flags_dismissed_by_id: Counter[str] = Counter()
            self.ops_item_overrides: int = 0
            self.ops_request_more_total: int = 0
            self.ops_nudges_total: int = 0
            self.ops_exports_total: int = 0
            self.ops_exports_by_channel: Counter[str] = Counter()
            self.ops_media_uploads_by_kind: Counter[str] = Counter()
            self.ops_media_bytes_total: int = 0
            self.ops_decision_age_s: deque[float] = deque(maxlen=self._max_samples)
            self.ops_ws_active_homeowners: int = 0
            self.ops_ws_connections_total: int = 0

            self.turn_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.event_counts: Counter[str] = Counter()
            self.security_counts: Counter[str] = Counter()
            self.security_outcomes: Counter[str] = Counter()
            self.pii_redactions: Counter[str] = Counter()

            self.eval_runs: deque[dict[str, Any]] = deque(maxlen=25)
            self.recent_events: deque[dict[str, Any]] = deque(maxlen=self._max_events)

    def record_pii_redactions(self, counts: dict[str, int]) -> None:
        with self._lock:
            for k, v in counts.items():
                self.pii_redactions[k] += int(v)

    def record_llm(
        self,
        *,
        model: str,
        operation: str,
        duration_ms: float,
        status: str,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        estimated_cost_eur: float = 0.0,
    ) -> None:
        with self._lock:
            self.llm_calls_total += 1
            if status != "ok":
                self.llm_errors_total += 1
            self.llm_latencies_ms.append(float(duration_ms))
            self.llm_by_model[model] += 1
            self.llm_by_operation[operation] += 1
            if input_tokens is not None and input_tokens > 0:
                self.llm_input_tokens_total += int(input_tokens)
            if output_tokens is not None and output_tokens > 0:
                self.llm_output_tokens_total += int(output_tokens)
            if estimated_cost_eur > 0:
                self.llm_estimated_cost_eur += float(estimated_cost_eur)

    def record_vision(
        self,
        *,
        duration_ms: float,
        cached: bool,
        clear: bool,
        on_target: bool,
        short_circuit: bool = False,
        fallback: bool = False,
        issues: list[str] | None = None,
    ) -> None:
        with self._lock:
            self.vision_total += 1
            if cached:
                self.vision_cached += 1
            if clear:
                self.vision_clear += 1
            if on_target:
                self.vision_on_target += 1
            if short_circuit:
                self.vision_short_circuit += 1
            if fallback:
                self.vision_fallback += 1
            for issue in issues or ():
                norm = str(issue).strip().lower()
                if norm:
                    self.vision_issues[norm] += 1
            self.vision_latencies_ms.append(float(duration_ms))

    def record_voice(
        self,
        *,
        operation: str,
        duration_ms: float,
        status: str,
        cached: bool = False,
        audio_duration_s: float | None = None,
        estimated_cost_eur: float = 0.0,
    ) -> None:
        with self._lock:
            if estimated_cost_eur > 0:
                self.voice_estimated_cost_eur += float(estimated_cost_eur)
            if operation == "stt":
                self.voice_stt_total += 1
                if status != "ok":
                    self.voice_stt_errors += 1
                if audio_duration_s is not None and audio_duration_s > 0:
                    self.voice_stt_audio_seconds_total += float(audio_duration_s)
                self.voice_stt_latencies_ms.append(float(duration_ms))
            else:
                self.voice_tts_total += 1
                if cached:
                    self.voice_tts_cached += 1
                if status != "ok":
                    self.voice_tts_errors += 1
                self.voice_tts_latencies_ms.append(float(duration_ms))

    def record_property_intel(
        self,
        *,
        status: str,
        duration_ms: float,
        data_sources: list[str],
        error_sources: list[str],
    ) -> None:
        with self._lock:
            self.property_intel_total += 1
            self.property_intel_by_status[status] += 1
            self.property_intel_latencies_ms.append(float(duration_ms))
            for src in data_sources:
                if src:
                    self.property_intel_sources_hit[src] += 1
            for err_src in error_sources:
                if err_src:
                    self.property_intel_source_errors[err_src] += 1

    def record_scene3d(
        self,
        *,
        event: str,
        execution_mode: str,
        duration_ms: float | None = None,
    ) -> None:
        with self._lock:
            self.scene3d_events[event] += 1
            if execution_mode:
                self.scene3d_by_mode[execution_mode] += 1
            if duration_ms is not None and duration_ms > 0:
                self.scene3d_latencies_ms.append(float(duration_ms))

    def record_verify(
        self,
        *,
        operation: str,
        duration_ms: float,
        status: str,
    ) -> None:
        with self._lock:
            self.verify_total += 1
            self.verify_by_operation[operation] += 1
            if status != "ok":
                self.verify_errors += 1
            self.verify_latencies_ms.append(float(duration_ms))

    def record_media_upload(self, *, kind: str, size_bytes: int) -> None:
        with self._lock:
            self.ops_media_uploads_by_kind[kind or "other"] += 1
            self.ops_media_bytes_total += max(0, int(size_bytes))

    def record_audit_lifecycle(
        self,
        *,
        action: str,
        choice: str | None = None,
        flag_id: str | None = None,
        channel: str | None = None,
        decision_age_s: float | None = None,
    ) -> None:
        with self._lock:
            if action == "audit_created":
                self.ops_audits_created += 1
            elif action == "audit_decision_submitted" and choice:
                self.ops_decisions_by_choice[choice] += 1
                if decision_age_s is not None and decision_age_s >= 0:
                    self.ops_decision_age_s.append(float(decision_age_s))
            elif action == "audit_decision_reverted":
                self.ops_decision_reverts += 1
            elif action == "flag_dismissed":
                self.ops_flags_dismissed += 1
                if flag_id:
                    self.ops_flags_dismissed_by_id[flag_id] += 1
            elif action == "checklist_item_edited":
                self.ops_item_overrides += 1
            elif action == "audit_more_requested":
                self.ops_request_more_total += 1
            elif action == "homeowner_nudged":
                self.ops_nudges_total += 1
            elif action == "audit_exported":
                self.ops_exports_total += 1
                if channel:
                    self.ops_exports_by_channel[channel] += 1

    def record_ws_presence(self, *, connected: bool, active_count: int) -> None:
        with self._lock:
            self.ops_ws_active_homeowners = max(0, int(active_count))
            if connected:
                self.ops_ws_connections_total += 1

    def record_event(
        self,
        *,
        event_type: str,
        category: str,
        audit_id: str,
        point_id: str,
        latency_ms: float | None,
        safe_payload: str,
        outcome: str | None = None,
    ) -> None:
        with self._lock:
            self.event_counts[event_type] += 1
            if latency_ms is not None and latency_ms > 0:
                self.turn_latencies_ms.append(float(latency_ms))
            if category == "security":
                self.security_counts[event_type] += 1
                if outcome:
                    self.security_outcomes[outcome] += 1
            self.recent_events.appendleft(
                {
                    "ts": _utc_iso(),
                    "event_type": event_type,
                    "category": category,
                    "audit_id": audit_id,
                    "point_id": point_id or None,
                    "latency_ms": round(float(latency_ms), 1) if latency_ms is not None else None,
                    "outcome": outcome,
                    "payload_preview": safe_payload[:280],
                }
            )

    def record_eval_run(self, summary: dict[str, Any]) -> None:
        with self._lock:
            self.eval_runs.appendleft(dict(summary))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            llm_lat = list(self.llm_latencies_ms)
            vis_lat = list(self.vision_latencies_ms)
            stt_lat = list(self.voice_stt_latencies_ms)
            tts_lat = list(self.voice_tts_latencies_ms)
            turn_lat = list(self.turn_latencies_ms)
            prop_lat = list(self.property_intel_latencies_ms)
            s3d_lat = list(self.scene3d_latencies_ms)
            ver_lat = list(self.verify_latencies_ms)
            dec_ages = list(self.ops_decision_age_s)
            return {
                "started_at": self.started_at,
                "llm": {
                    "calls_total": self.llm_calls_total,
                    "errors_total": self.llm_errors_total,
                    "error_rate": round(self.llm_errors_total / self.llm_calls_total, 3)
                    if self.llm_calls_total
                    else 0.0,
                    "input_tokens_total": self.llm_input_tokens_total,
                    "output_tokens_total": self.llm_output_tokens_total,
                    "estimated_cost_eur": round(self.llm_estimated_cost_eur, 5),
                    "p50_ms": _percentile(llm_lat, 50),
                    "p95_ms": _percentile(llm_lat, 95),
                    "by_model": dict(self.llm_by_model),
                    "by_operation": dict(self.llm_by_operation),
                },
                "vision": {
                    "inspections_total": self.vision_total,
                    "cache_hits": self.vision_cached,
                    "cache_hit_rate": round(self.vision_cached / self.vision_total, 3)
                    if self.vision_total
                    else 0.0,
                    "clear_rate": round(self.vision_clear / self.vision_total, 3)
                    if self.vision_total
                    else 0.0,
                    "on_target_rate": round(self.vision_on_target / self.vision_total, 3)
                    if self.vision_total
                    else 0.0,
                    "short_circuits": self.vision_short_circuit,
                    "fallbacks": self.vision_fallback,
                    "issues_by_type": dict(self.vision_issues),
                    "p50_ms": _percentile(vis_lat, 50),
                    "p95_ms": _percentile(vis_lat, 95),
                },
                "voice": {
                    "stt_total": self.voice_stt_total,
                    "stt_errors": self.voice_stt_errors,
                    "stt_audio_seconds_total": round(self.voice_stt_audio_seconds_total, 1),
                    "stt_p50_ms": _percentile(stt_lat, 50),
                    "stt_p95_ms": _percentile(stt_lat, 95),
                    "tts_total": self.voice_tts_total,
                    "tts_cached": self.voice_tts_cached,
                    "tts_errors": self.voice_tts_errors,
                    "tts_p50_ms": _percentile(tts_lat, 50),
                    "tts_p95_ms": _percentile(tts_lat, 95),
                    "estimated_cost_eur": round(self.voice_estimated_cost_eur, 5),
                },
                "property_intel": {
                    "enrich_total": self.property_intel_total,
                    "by_status": dict(self.property_intel_by_status),
                    "sources_hit": dict(self.property_intel_sources_hit),
                    "source_errors": dict(self.property_intel_source_errors),
                    "p50_ms": _percentile(prop_lat, 50),
                    "p95_ms": _percentile(prop_lat, 95),
                },
                "scene3d": {
                    "events": dict(self.scene3d_events),
                    "by_mode": dict(self.scene3d_by_mode),
                    "p50_ms": _percentile(s3d_lat, 50),
                    "p95_ms": _percentile(s3d_lat, 95),
                },
                "verify": {
                    "calls_total": self.verify_total,
                    "errors_total": self.verify_errors,
                    "by_operation": dict(self.verify_by_operation),
                    "p50_ms": _percentile(ver_lat, 50),
                    "p95_ms": _percentile(ver_lat, 95),
                },
                "operations": {
                    "audits_created": self.ops_audits_created,
                    "decisions_by_choice": dict(self.ops_decisions_by_choice),
                    "decision_reverts": self.ops_decision_reverts,
                    "flags_dismissed": self.ops_flags_dismissed,
                    "flags_dismissed_by_id": dict(self.ops_flags_dismissed_by_id),
                    "item_overrides": self.ops_item_overrides,
                    "request_more_total": self.ops_request_more_total,
                    "nudges_total": self.ops_nudges_total,
                    "exports_total": self.ops_exports_total,
                    "exports_by_channel": dict(self.ops_exports_by_channel),
                    "media_uploads_by_kind": dict(self.ops_media_uploads_by_kind),
                    "media_bytes_total": self.ops_media_bytes_total,
                    "decision_age_p50_s": _percentile(dec_ages, 50),
                    "ws_active_homeowners": self.ops_ws_active_homeowners,
                    "ws_connections_total": self.ops_ws_connections_total,
                },
                "turns": {
                    "samples": len(turn_lat),
                    "p50_ms": _percentile(turn_lat, 50),
                    "p95_ms": _percentile(turn_lat, 95),
                    "events_by_type": dict(self.event_counts),
                },
                "security": {
                    "events_total": sum(self.security_counts.values()),
                    "by_event": dict(self.security_counts),
                    "by_outcome": dict(self.security_outcomes),
                    "pii_redactions_total": sum(self.pii_redactions.values()),
                    "pii_redactions_by_type": dict(self.pii_redactions),
                },
                "eval_runs": list(self.eval_runs),
                "recent_events": list(self.recent_events)[:50],
            }


_ANALYTICS = _AnalyticsMirror()


class _ClickHouseBatchWriter:
    """Non-blocking background batch writer for ClickHouse SQL (`rsc_events` & `rsc_ai_metrics`).

    Replaces per-event client/thread spawning with a single persistent queue & reused client,
    flushing on batch size (`batch_size`) or interval (`flush_interval_s`).
    """

    _EVENT_COLUMNS = [
        "event_type",
        "category",
        "audit_id",
        "point_id",
        "latency_ms",
        "payload",
    ]
    _AI_METRIC_COLUMNS = [
        "subsystem",
        "provider",
        "operation",
        "model",
        "status",
        "cached",
        "duration_ms",
        "input_tokens",
        "output_tokens",
        "estimated_cost_eur",
        "audit_id",
        "point_id",
        "metadata",
    ]

    def __init__(
        self,
        cfg: TelemetryConfig,
        *,
        batch_size: int = 50,
        flush_interval_s: float = 2.0,
        max_queue_size: int = 4096,
        client_factory: Any | None = None,
    ) -> None:
        self._cfg = cfg
        self._batch_size = max(1, batch_size)
        self._flush_interval_s = max(0.2, flush_interval_s)
        self._client_factory = client_factory
        self._queue: queue.Queue[tuple[str, list[Any]] | None] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._flush_event = threading.Event()
        self._flush_done = threading.Event()
        self._client: Any = None
        self._table_ready: bool = False
        self.rows_written: int = 0
        self.ai_metrics_written: int = 0
        self.batches_written: int = 0
        self.dropped_rows: int = 0
        self.last_error: str | None = None
        self._thread = threading.Thread(
            target=self._run, name="clickhouse-sql-batch-writer", daemon=True
        )
        self._thread.start()

    def enqueue(
        self,
        *,
        event_type: str,
        category: str,
        audit_id: str,
        point_id: str,
        latency_ms: float,
        safe_payload: str,
    ) -> bool:
        if self._stop_event.is_set():
            return False
        row = [event_type, category, audit_id, point_id, float(latency_ms), safe_payload]
        try:
            self._queue.put_nowait(("rsc_events", row))
            return True
        except queue.Full:
            self.dropped_rows += 1
            return False

    def enqueue_ai_metric(
        self,
        *,
        subsystem: str,
        provider: str,
        operation: str,
        model: str = "",
        status: str = "ok",
        cached: bool = False,
        duration_ms: float = 0.0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        estimated_cost_eur: float = 0.0,
        audit_id: str = "",
        point_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        if self._stop_event.is_set():
            return False
        safe_meta = mask_pii(json.dumps(metadata or {}, default=str))[:800]
        row = [
            subsystem,
            provider,
            operation,
            model,
            status,
            1 if cached else 0,
            float(duration_ms),
            max(0, int(input_tokens or 0)),
            max(0, int(output_tokens or 0)),
            float(estimated_cost_eur or 0.0),
            audit_id,
            point_id,
            safe_meta,
        ]
        try:
            self._queue.put_nowait(("rsc_ai_metrics", row))
            return True
        except queue.Full:
            self.dropped_rows += 1
            return False

    def flush(self, timeout_s: float = 3.0) -> bool:
        if self._stop_event.is_set():
            return True
        self._flush_done.clear()
        self._flush_event.set()
        return self._flush_done.wait(timeout=timeout_s)

    def close(self, timeout_s: float = 3.0) -> None:
        if self._stop_event.is_set():
            return
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout=timeout_s)
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if self._client_factory is not None:
            self._client = self._client_factory(self._cfg)
            return self._client
        import clickhouse_connect  # type: ignore

        self._client = clickhouse_connect.get_client(
            host=self._cfg.sql_host,
            port=self._cfg.sql_port,
            username=self._cfg.sql_user,
            password=self._cfg.sql_password,
            database=self._cfg.sql_database,
            secure=self._cfg.sql_secure,
            connect_timeout=3,
            send_receive_timeout=5,
            query_retries=1,
        )
        return self._client

    def _ensure_table(self, client: Any) -> None:
        if self._table_ready:
            return
        client.command(
            """
            CREATE TABLE IF NOT EXISTS rsc_events (
                ts DateTime64(3) DEFAULT now64(3),
                event_type LowCardinality(String),
                category LowCardinality(String) DEFAULT 'analytics',
                audit_id String,
                point_id String,
                latency_ms Float32,
                payload String
            ) ENGINE = MergeTree()
            PARTITION BY toYYYYMM(ts)
            ORDER BY (category, event_type, ts, audit_id)
            """
        )
        client.command(
            """
            CREATE TABLE IF NOT EXISTS rsc_ai_metrics (
                ts DateTime64(3) DEFAULT now64(3),
                subsystem LowCardinality(String),
                provider LowCardinality(String),
                operation LowCardinality(String),
                model LowCardinality(String),
                status LowCardinality(String),
                cached UInt8,
                duration_ms Float32,
                input_tokens UInt32,
                output_tokens UInt32,
                estimated_cost_eur Float64,
                audit_id String,
                point_id LowCardinality(String),
                metadata String
            ) ENGINE = MergeTree()
            PARTITION BY toYYYYMM(ts)
            ORDER BY (subsystem, provider, operation, ts)
            """
        )
        # Keep compatibility if table was created by an older schema without `category`.
        try:
            client.command(
                "ALTER TABLE rsc_events ADD COLUMN IF NOT EXISTS category LowCardinality(String) DEFAULT 'analytics'"
            )
        except Exception:
            pass
        self._table_ready = True

    def _flush_buckets(self, buckets: dict[str, list[list[Any]]]) -> None:
        if not any(buckets.values()):
            return
        total_rows = sum(len(v) for v in buckets.values())
        try:
            client = self._get_client()
            self._ensure_table(client)
            col_map = {
                "rsc_events": self._EVENT_COLUMNS,
                "rsc_ai_metrics": self._AI_METRIC_COLUMNS,
            }
            for table, rows in buckets.items():
                if not rows:
                    continue
                client.insert(table, rows, column_names=col_map[table])
                if table == "rsc_events":
                    self.rows_written += len(rows)
                elif table == "rsc_ai_metrics":
                    self.ai_metrics_written += len(rows)
            self.batches_written += 1
            self.last_error = None
        except Exception as exc:
            self.last_error = mask_pii(str(exc))[:240]
            logger.warning("ClickHouse SQL batch insert failed (%d rows): %s", total_rows, self.last_error)
            # Close and reset client on transport error so next flush reconnects cleanly without leaking sockets
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:
                    pass
                self._client = None

    def _run(self) -> None:
        buckets: dict[str, list[list[Any]]] = {
            "rsc_events": [],
            "rsc_ai_metrics": [],
        }
        last_flush = time.monotonic()

        def _total_rows() -> int:
            return sum(len(v) for v in buckets.values())

        while True:
            timeout = max(0.05, self._flush_interval_s - (time.monotonic() - last_flush))
            try:
                item = self._queue.get(timeout=min(timeout, 0.25))
                if item is None:
                    # Drain any remaining items before exit
                    while True:
                        try:
                            extra = self._queue.get_nowait()
                            if extra is not None:
                                buckets[extra[0]].append(extra[1])
                        except queue.Empty:
                            break
                    self._flush_buckets(buckets)
                    for v in buckets.values():
                        v.clear()
                    self._flush_done.set()
                    return
                buckets[item[0]].append(item[1])
            except queue.Empty:
                pass

            now = time.monotonic()
            should_flush = (
                _total_rows() >= self._batch_size
                or (_total_rows() > 0 and (now - last_flush) >= self._flush_interval_s)
                or self._flush_event.is_set()
            )
            if should_flush:
                while _total_rows() < self._batch_size * 2:
                    try:
                        extra = self._queue.get_nowait()
                        if extra is None:
                            self._stop_event.set()
                            break
                        buckets[extra[0]].append(extra[1])
                    except queue.Empty:
                        break
                self._flush_buckets(buckets)
                for v in buckets.values():
                    v.clear()
                last_flush = time.monotonic()
                if self._flush_event.is_set():
                    self._flush_event.clear()
                    self._flush_done.set()
                if self._stop_event.is_set():
                    return

    def stats(self) -> dict[str, Any]:
        return {
            "queued_rows": self._queue.qsize(),
            "rows_written": self.rows_written,
            "ai_metrics_written": self.ai_metrics_written,
            "batches_written": self.batches_written,
            "dropped_rows": self.dropped_rows,
            "last_error": self.last_error,
        }


class _TelemetryRuntime:
    """Singleton holder for initialized OpenTelemetry providers, instruments, and ClickHouse batch writer."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.initialized: bool = False
        self.config: TelemetryConfig = resolve_telemetry_config()
        self.tracer_provider: Any = None
        self.logger_provider: Any = None
        self.meter_provider: Any = None
        self.otel_logger: Any = None
        self.event_counter: Any = None
        self.security_counter: Any = None
        self.llm_tokens_counter: Any = None
        self.turn_latency_hist: Any = None
        self.llm_latency_hist: Any = None
        self.vision_latency_hist: Any = None
        self.voice_latency_hist: Any = None
        self.property_intel_latency_hist: Any = None
        self.scene3d_latency_hist: Any = None
        self.verify_latency_hist: Any = None
        self.vision_issues_counter: Any = None
        self.ops_counter: Any = None
        self.media_bytes_counter: Any = None
        self.llm_cost_counter: Any = None
        self.sql_writer: _ClickHouseBatchWriter | None = None
        self._instrumented_apps: set[int] = set()
        self._logging_handler: logging.Handler | None = None

    def init(self, app: Any | None = None, *, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if force and self.initialized:
                self._shutdown_locked()

            if not self.initialized:
                self.config = resolve_telemetry_config()
                if self.config.enabled and (
                    self.config.otlp_endpoint or self.config.langfuse_otlp_endpoint
                ):
                    self._setup_otel_locked(self.config)
                if self.config.enabled and self.config.sql_host:
                    self.sql_writer = _ClickHouseBatchWriter(self.config)
                self.initialized = True

            if app is not None and self.config.enabled and (
                self.config.otlp_endpoint or self.config.langfuse_otlp_endpoint
            ):
                self._instrument_fastapi_locked(app)

            return self.status()

    def _setup_otel_locked(self, cfg: TelemetryConfig) -> None:
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk._logs import LoggerProvider
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        endpoint = cfg.otlp_endpoint or ""
        headers = dict(cfg.otlp_headers)
        resource = Resource.create(
            {
                "service.name": cfg.service_name,
                "service.version": cfg.service_version,
                "deployment.environment": cfg.environment,
                "deployment.environment.name": cfg.environment,
            }
        )

        # 1. Traces -> ClickHouse OTLP and/or Langfuse OTLP
        tracer_provider = TracerProvider(resource=resource)
        if endpoint:
            span_exporter = OTLPSpanExporter(
                endpoint=f"{endpoint}/v1/traces",
                headers=headers,
                timeout=5,
            )
            tracer_provider.add_span_processor(
                BatchSpanProcessor(
                    span_exporter,
                    schedule_delay_millis=2000,
                    export_timeout_millis=5000,
                    max_queue_size=2048,
                    max_export_batch_size=256,
                )
            )
        if cfg.langfuse_otlp_endpoint:
            lf_span_exporter = OTLPSpanExporter(
                endpoint=f"{cfg.langfuse_otlp_endpoint}/v1/traces",
                headers=dict(cfg.langfuse_otlp_headers),
                timeout=5,
            )
            tracer_provider.add_span_processor(
                BatchSpanProcessor(
                    lf_span_exporter,
                    schedule_delay_millis=2000,
                    export_timeout_millis=5000,
                    max_queue_size=2048,
                    max_export_batch_size=256,
                )
            )
        trace.set_tracer_provider(tracer_provider)
        self.tracer_provider = tracer_provider

        if not endpoint:
            return

        # 2. Logs & structured events -> <endpoint>/v1/logs
        log_exporter = OTLPLogExporter(
            endpoint=f"{endpoint}/v1/logs",
            headers=headers,
            timeout=5,
        )
        logger_provider = LoggerProvider(resource=resource)
        logger_provider.add_log_record_processor(
            BatchLogRecordProcessor(
                log_exporter,
                schedule_delay_millis=2000,
                export_timeout_millis=5000,
                max_queue_size=2048,
                max_export_batch_size=256,
            )
        )
        otel_logs.set_logger_provider(logger_provider)
        self.logger_provider = logger_provider
        self.otel_logger = logger_provider.get_logger("app.analytics", cfg.service_version)

        # Forward standard Python app.* logs (INFO+) to ClickHouse OTLP logs with PII masking
        otel_py_logger = logger_provider.get_logger("app.logging", cfg.service_version)

        class _MaskedOtelLogHandler(logging.Handler):
            _LEVEL_MAP = {
                logging.DEBUG: otel_logs.SeverityNumber.DEBUG,
                logging.INFO: otel_logs.SeverityNumber.INFO,
                logging.WARNING: otel_logs.SeverityNumber.WARN,
                logging.ERROR: otel_logs.SeverityNumber.ERROR,
                logging.CRITICAL: otel_logs.SeverityNumber.FATAL,
            }

            def emit(self, record: logging.LogRecord) -> None:
                # Never re-emit logs originating from app.telemetry itself (prevents OTLP error recursion).
                if record.name == "app.telemetry" or record.name.startswith("app.telemetry."):
                    return
                try:
                    msg = mask_pii(self.format(record))
                    ts_ns = int(record.created * 1e9)
                    otel_py_logger.emit(
                        timestamp=ts_ns,
                        observed_timestamp=time.time_ns(),
                        severity_number=self._LEVEL_MAP.get(
                            record.levelno, otel_logs.SeverityNumber.INFO
                        ),
                        severity_text=record.levelname,
                        body=msg,
                        attributes={
                            "code.filepath": record.pathname,
                            "code.lineno": record.lineno,
                            "code.function": record.funcName,
                            "logger.name": record.name,
                        },
                    )
                except Exception:
                    pass

        handler = _MaskedOtelLogHandler(level=logging.INFO)
        app_root_logger = logging.getLogger("app")
        app_root_logger.addHandler(handler)
        if app_root_logger.level == logging.NOTSET:
            app_root_logger.setLevel(logging.INFO)
        self._logging_handler = handler

        # 3. Metrics -> <endpoint>/v1/metrics
        metric_exporter = OTLPMetricExporter(
            endpoint=f"{endpoint}/v1/metrics",
            headers=headers,
            timeout=5,
        )
        metric_reader = PeriodicExportingMetricReader(
            metric_exporter,
            export_interval_millis=15000,
            export_timeout_millis=5000,
        )
        meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
        metrics.set_meter_provider(meter_provider)
        self.meter_provider = meter_provider

        meter = meter_provider.get_meter("app.telemetry", cfg.service_version)
        self.event_counter = meter.create_counter(
            name="rsc.analytics.events",
            description="Count of SiteCheck analytics events",
            unit="1",
        )
        self.security_counter = meter.create_counter(
            name="rsc.security.events",
            description="Count of security, 2FA, and safety risk flag events",
            unit="1",
        )
        self.llm_tokens_counter = meter.create_counter(
            name="rsc.llm.tokens",
            description="Gemini input/output token count",
            unit="1",
        )
        self.turn_latency_hist = meter.create_histogram(
            name="rsc.turn.duration_ms",
            description="End-to-end homeowner turn processing latency",
            unit="ms",
        )
        self.llm_latency_hist = meter.create_histogram(
            name="rsc.llm.duration_ms",
            description="Gemini structured LLM call latency",
            unit="ms",
        )
        self.vision_latency_hist = meter.create_histogram(
            name="rsc.vision.duration_ms",
            description="Photo inspection latency",
            unit="ms",
        )
        self.voice_latency_hist = meter.create_histogram(
            name="rsc.voice.duration_ms",
            description="Gradium STT/TTS latency",
            unit="ms",
        )
        self.property_intel_latency_hist = meter.create_histogram(
            name="rsc.property_intel.duration_ms",
            description="Property intelligence (ALKIS/LoD2/PVGIS/WMS) enrichment latency",
            unit="ms",
        )
        self.scene3d_latency_hist = meter.create_histogram(
            name="rsc.scene3d.duration_ms",
            description="3D Gaussian Splatting reconstruction latency",
            unit="ms",
        )
        self.verify_latency_hist = meter.create_histogram(
            name="rsc.verify.duration_ms",
            description="Vonage Verify 2FA API latency",
            unit="ms",
        )
        self.vision_issues_counter = meter.create_counter(
            name="rsc.vision.issues",
            description="Count of photo quality defects detected by OpenCV / Gemini Vision",
            unit="1",
        )
        self.ops_counter = meter.create_counter(
            name="rsc.audit.operations",
            description="Count of audit lifecycle & installer review operations",
            unit="1",
        )
        self.media_bytes_counter = meter.create_counter(
            name="rsc.media.upload_bytes",
            description="Total uploaded media payload bytes by kind",
            unit="By",
        )
        self.llm_cost_counter = meter.create_counter(
            name="rsc.llm.estimated_cost_eur",
            description="Estimated cumulative Gemini API cost in EUR",
            unit="EUR",
        )
        self.property_intel_latency_hist = meter.create_histogram(
            name="rsc.property_intel.duration_ms",
            description="Geospatial/cadastre/LoD2/PVGIS property enrichment latency",
            unit="ms",
        )
        self.scene3d_latency_hist = meter.create_histogram(
            name="rsc.scene3d.duration_ms",
            description="3D Gaussian Splatting reconstruction latency",
            unit="ms",
        )
        self.verify_latency_hist = meter.create_histogram(
            name="rsc.verify.duration_ms",
            description="Vonage Verify 2FA API latency",
            unit="ms",
        )
        self.vision_issues_counter = meter.create_counter(
            name="rsc.vision.issues",
            description="Count of detected homeowner photo quality/target defects",
            unit="1",
        )
        self.ops_counter = meter.create_counter(
            name="rsc.audit.operations",
            description="Count of backoffice installer lifecycle actions (decisions, dismissals, overrides, exports)",
            unit="1",
        )
        self.media_bytes_counter = meter.create_counter(
            name="rsc.media.upload_bytes",
            description="Uploaded photo and voice memo payload size in bytes",
            unit="By",
        )
        self.llm_cost_counter = meter.create_counter(
            name="rsc.llm.estimated_cost_eur",
            description="Estimated Gemini API cost in EUR",
            unit="EUR",
        )

    def _instrument_fastapi_locked(self, app: Any) -> None:
        app_id = id(app)
        if app_id in self._instrumented_apps:
            return
        try:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

            FastAPIInstrumentor.instrument_app(
                app,
                tracer_provider=self.tracer_provider,
                meter_provider=self.meter_provider,
            )
            self._instrumented_apps.add(app_id)
        except Exception as exc:
            logger.warning("Failed to instrument FastAPI app: %s", exc)

    def flush(self, timeout_millis: int = 3000) -> bool:
        ok = True
        for provider in (self.tracer_provider, self.logger_provider, self.meter_provider):
            if provider is None:
                continue
            try:
                res = provider.force_flush(timeout_millis=timeout_millis)
                if res is False:
                    ok = False
            except Exception as exc:
                logger.warning("Telemetry flush failed: %s", exc)
                ok = False
        if self.sql_writer is not None:
            if not self.sql_writer.flush(timeout_s=max(0.5, timeout_millis / 1000.0)):
                ok = False
        return ok

    def shutdown(self) -> None:
        with self._lock:
            self._shutdown_locked()

    def _shutdown_locked(self) -> None:
        if self._logging_handler is not None:
            logging.getLogger("app").removeHandler(self._logging_handler)
            self._logging_handler = None
        if self.sql_writer is not None:
            self.sql_writer.close(timeout_s=3.0)
            self.sql_writer = None
        for provider in (self.tracer_provider, self.logger_provider, self.meter_provider):
            if provider is None:
                continue
            try:
                provider.force_flush(timeout_millis=3000)
                provider.shutdown()
            except Exception:
                pass
        self.tracer_provider = None
        self.logger_provider = None
        self.meter_provider = None
        self.otel_logger = None
        self.event_counter = None
        self.security_counter = None
        self.llm_tokens_counter = None
        self.turn_latency_hist = None
        self.llm_latency_hist = None
        self.vision_latency_hist = None
        self.voice_latency_hist = None
        self.property_intel_latency_hist = None
        self.scene3d_latency_hist = None
        self.verify_latency_hist = None
        self.vision_issues_counter = None
        self.ops_counter = None
        self.media_bytes_counter = None
        self.llm_cost_counter = None
        self._instrumented_apps.clear()
        self.initialized = False

    def status(self) -> dict[str, Any]:
        cfg = self.config
        otlp_active = bool(self.tracer_provider is not None and cfg.enabled and cfg.otlp_endpoint)
        langfuse_active = bool(
            self.tracer_provider is not None and cfg.enabled and cfg.langfuse_otlp_endpoint
        )
        sql_active = bool(cfg.enabled and cfg.sql_host and self.sql_writer is not None)
        signals: list[str] = []
        if otlp_active:
            signals = ["traces", "logs", "metrics"]
        elif langfuse_active:
            signals = ["traces"]
        return {
            "enabled": bool(cfg.enabled and (otlp_active or langfuse_active or sql_active)),
            "initialized": self.initialized,
            "service_name": cfg.service_name,
            "service_version": cfg.service_version,
            "environment": cfg.environment,
            "otlp_enabled": otlp_active,
            "otlp_endpoint": cfg.otlp_endpoint,
            "otlp_auth_configured": bool(cfg.otlp_headers),
            "langfuse_enabled": langfuse_active,
            "langfuse_endpoint": cfg.langfuse_otlp_endpoint if langfuse_active else None,
            "signals": signals,
            "sql_enabled": sql_active,
            "sql_host": cfg.sql_host,
            "sql_database": cfg.sql_database if sql_active else None,
            "sql_batch_stats": self.sql_writer.stats() if self.sql_writer is not None else None,
            "disabled_reason": cfg.disabled_reason,
        }


_RUNTIME = _TelemetryRuntime()


def init_telemetry(app: Any | None = None, *, force: bool = False) -> dict[str, Any]:
    """Initialize ClickHouse OTLP telemetry (traces, logs, metrics) and instrument FastAPI."""
    return _RUNTIME.init(app=app, force=force)


def get_telemetry_status() -> dict[str, Any]:
    """Return safe runtime telemetry status without exposing secrets."""
    return _RUNTIME.status()


def flush_telemetry(timeout_millis: int = 3000) -> bool:
    """Force-flush buffered spans, logs, metrics, and SQL batches to ClickHouse."""
    return _RUNTIME.flush(timeout_millis=timeout_millis)


def shutdown_telemetry() -> None:
    """Flush and shut down telemetry providers cleanly."""
    _RUNTIME.shutdown()


def reset_analytics_mirror() -> None:
    """Clear the in-process analytics mirror (primarily for unit tests)."""
    _ANALYTICS.reset()


def get_tracer(name: str = "app") -> Tracer:
    """Get an OpenTelemetry tracer (real exporter if initialized, no-op otherwise)."""
    if _RUNTIME.tracer_provider is not None:
        return _RUNTIME.tracer_provider.get_tracer(name, _RUNTIME.config.service_version)
    return trace.get_tracer(name)


def record_span_exception(span: Any, exc: BaseException) -> None:
    """Record an exception on a span with PII masking on the error message."""
    if span is None or not span.is_recording():
        return
    safe_msg = mask_pii(str(exc))
    span.set_status(Status(StatusCode.ERROR, safe_msg))
    span.set_attribute("error.type", type(exc).__name__)
    span.set_attribute("error.message", safe_msg[:500])


def record_llm_metrics(
    *,
    model: str,
    operation: str,
    duration_ms: float,
    status: str = "ok",
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    audit_id: str = "",
    point_id: str = "",
) -> None:
    cost_eur = estimate_llm_cost_eur(model, input_tokens, output_tokens) if status == "ok" else 0.0
    _ANALYTICS.record_llm(
        model=model,
        operation=operation,
        duration_ms=duration_ms,
        status=status,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        estimated_cost_eur=cost_eur,
    )
    if _RUNTIME.llm_latency_hist is not None:
        try:
            _RUNTIME.llm_latency_hist.record(
                float(duration_ms),
                attributes={
                    "gen_ai.request.model": model,
                    "llm.operation": operation,
                    "status": status,
                },
            )
        except Exception:
            pass
    if _RUNTIME.llm_tokens_counter is not None:
        try:
            if input_tokens is not None and input_tokens > 0:
                _RUNTIME.llm_tokens_counter.add(
                    int(input_tokens),
                    attributes={
                        "gen_ai.request.model": model,
                        "llm.operation": operation,
                        "token.type": "input",
                    },
                )
            if output_tokens is not None and output_tokens > 0:
                _RUNTIME.llm_tokens_counter.add(
                    int(output_tokens),
                    attributes={
                        "gen_ai.request.model": model,
                        "llm.operation": operation,
                        "token.type": "output",
                    },
                )
        except Exception:
            pass
    if cost_eur > 0 and _RUNTIME.llm_cost_counter is not None:
        try:
            _RUNTIME.llm_cost_counter.add(
                float(cost_eur),
                attributes={"gen_ai.request.model": model, "llm.operation": operation},
            )
        except Exception:
            pass
    if _RUNTIME.sql_writer is not None:
        _RUNTIME.sql_writer.enqueue_ai_metric(
            subsystem="llm",
            provider="gemini",
            operation=operation,
            model=model,
            status=status,
            cached=False,
            duration_ms=duration_ms,
            input_tokens=int(input_tokens or 0),
            output_tokens=int(output_tokens or 0),
            estimated_cost_eur=cost_eur,
            audit_id=audit_id,
            point_id=point_id,
        )


def record_vision_metrics(
    *,
    point_id: str,
    duration_ms: float,
    cached: bool,
    clear: bool,
    on_target: bool,
    short_circuit: bool = False,
    fallback: bool = False,
    issues: list[str] | None = None,
    audit_id: str = "",
    model: str = "",
) -> None:
    _ANALYTICS.record_vision(
        duration_ms=duration_ms,
        cached=cached,
        clear=clear,
        on_target=on_target,
        short_circuit=short_circuit,
        fallback=fallback,
        issues=issues,
    )
    if _RUNTIME.vision_latency_hist is not None:
        try:
            _RUNTIME.vision_latency_hist.record(
                float(duration_ms),
                attributes={
                    "point.id": point_id,
                    "vision.cached": cached,
                    "vision.clear": clear,
                    "vision.on_target": on_target,
                    "vision.short_circuit": short_circuit,
                    "vision.fallback": fallback,
                },
            )
        except Exception:
            pass
    if issues and _RUNTIME.vision_issues_counter is not None:
        for issue in issues:
            norm = str(issue).strip().lower()
            if not norm:
                continue
            try:
                _RUNTIME.vision_issues_counter.add(
                    1,
                    attributes={"vision.issue": norm, "point.id": point_id},
                )
            except Exception:
                pass
    if _RUNTIME.sql_writer is not None:
        vis_status = "fallback" if fallback else ("ok" if clear and on_target else "needs_retake")
        _RUNTIME.sql_writer.enqueue_ai_metric(
            subsystem="vision",
            provider="opencv_gate" if short_circuit else "gemini_vision",
            operation="inspect_photo",
            model=model,
            status=vis_status,
            cached=cached,
            duration_ms=duration_ms,
            audit_id=audit_id,
            point_id=point_id,
            metadata={
                "clear": clear,
                "on_target": on_target,
                "short_circuit": short_circuit,
                "fallback": fallback,
                "issues": list(issues or ()),
            },
        )


def record_voice_metrics(
    *,
    operation: str,
    provider: str = "gradium",
    duration_ms: float,
    status: str = "ok",
    cached: bool = False,
    audio_duration_s: float | None = None,
    text_chars: int | None = None,
    audit_id: str = "",
) -> None:
    cost_eur = (
        estimate_voice_cost_eur(
            operation=operation,
            cached=cached,
            audio_duration_s=audio_duration_s,
            text_chars=text_chars,
        )
        if status == "ok"
        else 0.0
    )
    _ANALYTICS.record_voice(
        operation=operation,
        duration_ms=duration_ms,
        status=status,
        cached=cached,
        audio_duration_s=audio_duration_s,
        estimated_cost_eur=cost_eur,
    )
    if _RUNTIME.voice_latency_hist is not None:
        try:
            _RUNTIME.voice_latency_hist.record(
                float(duration_ms),
                attributes={
                    "voice.operation": operation,
                    "voice.provider": provider,
                    "voice.cached": cached,
                    "status": status,
                },
            )
        except Exception:
            pass
    if _RUNTIME.sql_writer is not None:
        _RUNTIME.sql_writer.enqueue_ai_metric(
            subsystem="voice",
            provider=provider,
            operation=operation,
            status=status,
            cached=cached,
            duration_ms=duration_ms,
            estimated_cost_eur=cost_eur,
            audit_id=audit_id,
            metadata={
                "audio_duration_s": audio_duration_s,
                "text_chars": text_chars,
            },
        )


def record_property_intel_metrics(
    *,
    status: str,
    duration_ms: float,
    data_sources: list[str] | None = None,
    error_sources: list[str] | None = None,
    audit_id: str = "",
    estimated_pv_kwp: float | None = None,
    pitch_assumed: bool | None = None,
) -> None:
    """Record geospatial/solar enrichment (ALKIS/LoD2/PVGIS/WMS) latency, source hits, and errors."""
    sources_list = list(data_sources or ())
    errors_list = list(error_sources or ())
    _ANALYTICS.record_property_intel(
        status=status,
        duration_ms=duration_ms,
        data_sources=sources_list,
        error_sources=errors_list,
    )
    if _RUNTIME.property_intel_latency_hist is not None:
        try:
            _RUNTIME.property_intel_latency_hist.record(
                float(duration_ms),
                attributes={
                    "property_intel.status": status,
                    "property_intel.sources_count": len(sources_list),
                    "property_intel.errors_count": len(errors_list),
                },
            )
        except Exception:
            pass
    if _RUNTIME.sql_writer is not None:
        _RUNTIME.sql_writer.enqueue_ai_metric(
            subsystem="property_intel",
            provider="geospatial_pipeline",
            operation="enrich",
            status=status,
            duration_ms=duration_ms,
            audit_id=audit_id,
            metadata={
                "data_sources": sources_list,
                "error_sources": errors_list,
                "estimated_pv_kwp": estimated_pv_kwp,
                "pitch_assumed": pitch_assumed,
            },
        )
    emit_analytics_event(
        "property_intel_enriched",
        audit_id=audit_id or "property_lookup",
        latency_ms=duration_ms,
        outcome="ok" if status == "ready" else status,
        payload={
            "status": status,
            "sources_count": len(sources_list),
            "data_sources": sources_list,
            "error_sources": errors_list,
            "estimated_pv_kwp": estimated_pv_kwp,
            "pitch_assumed": pitch_assumed,
        },
    )


def record_scene3d_metrics(
    *,
    event: str,
    execution_mode: str,
    audit_id: str,
    job_id: str = "",
    preset: str = "",
    duration_ms: float | None = None,
    gaussian_count: int | None = None,
    file_size_bytes: int | None = None,
    status: str = "ok",
    error: str | None = None,
) -> None:
    """Record 3D Gaussian Splatting pipeline lifecycle events and reconstruction timings."""
    _ANALYTICS.record_scene3d(
        event=event,
        execution_mode=execution_mode,
        duration_ms=duration_ms,
    )
    if duration_ms is not None and duration_ms > 0 and _RUNTIME.scene3d_latency_hist is not None:
        try:
            _RUNTIME.scene3d_latency_hist.record(
                float(duration_ms),
                attributes={
                    "scene3d.event": event,
                    "scene3d.mode": execution_mode,
                    "scene3d.preset": preset,
                    "status": status,
                },
            )
        except Exception:
            pass
    if _RUNTIME.sql_writer is not None:
        _RUNTIME.sql_writer.enqueue_ai_metric(
            subsystem="scene3d",
            provider=execution_mode or "local_demo",
            operation=event,
            model=preset,
            status=status,
            duration_ms=float(duration_ms or 0.0),
            audit_id=audit_id,
            metadata={
                "job_id": job_id,
                "gaussian_count": gaussian_count,
                "file_size_bytes": file_size_bytes,
                "error": error[:200] if error else None,
            },
        )
    emit_analytics_event(
        f"scene3d.{event}",
        audit_id=audit_id,
        latency_ms=duration_ms,
        outcome=status,
        payload={
            "job_id": job_id,
            "execution_mode": execution_mode,
            "preset": preset,
            "gaussian_count": gaussian_count,
            "file_size_bytes": file_size_bytes,
            "error": error[:200] if error else None,
        },
    )


def record_verify_metrics(
    *,
    operation: str,
    duration_ms: float,
    status: str = "ok",
    provider: str = "vonage",
    http_status: int | None = None,
) -> None:
    """Record Vonage Verify 2FA API upstream latency and error/outcome breakdown."""
    _ANALYTICS.record_verify(
        operation=operation,
        duration_ms=duration_ms,
        status=status,
    )
    if _RUNTIME.verify_latency_hist is not None:
        try:
            _RUNTIME.verify_latency_hist.record(
                float(duration_ms),
                attributes={
                    "verify.provider": provider,
                    "verify.operation": operation,
                    "status": status,
                },
            )
        except Exception:
            pass
    if _RUNTIME.sql_writer is not None:
        _RUNTIME.sql_writer.enqueue_ai_metric(
            subsystem="verify",
            provider=provider,
            operation=operation,
            status=status,
            duration_ms=duration_ms,
            metadata={"http_status": http_status},
        )


def record_tavily_metrics(
    *,
    flag_id: str,
    duration_ms: float,
    status: str = "ok",
    cached: bool = False,
) -> None:
    """Record Tavily regulatory guidance search latency and cache hit rate."""
    if _RUNTIME.sql_writer is not None:
        _RUNTIME.sql_writer.enqueue_ai_metric(
            subsystem="guidance",
            provider="tavily",
            operation="search",
            status=status,
            cached=cached,
            duration_ms=duration_ms,
            metadata={"flag_id": flag_id},
        )


def record_media_upload_metrics(
    *,
    kind: str,
    size_bytes: int,
    audit_id: str = "",
    uploaded_by: str = "",
    role: str = "",
) -> None:
    """Record media upload volume (count & bytes) by media kind."""
    _ANALYTICS.record_media_upload(kind=kind, size_bytes=size_bytes)
    if _RUNTIME.media_bytes_counter is not None:
        try:
            _RUNTIME.media_bytes_counter.add(
                max(0, int(size_bytes)),
                attributes={"media.kind": kind or "other", "media.uploaded_by": uploaded_by or "unknown"},
            )
        except Exception:
            pass
    emit_analytics_event(
        "media_uploaded",
        audit_id=audit_id or "unassigned",
        payload={
            "kind": kind,
            "size_bytes": max(0, int(size_bytes)),
            "uploaded_by": uploaded_by,
            "role": role,
        },
    )


def record_audit_lifecycle_event(
    action: str,
    *,
    audit_id: str,
    choice: str | None = None,
    flag_id: str | None = None,
    channel: str | None = None,
    decision_age_s: float | None = None,
    point_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Record an installer/backoffice audit workflow action (decision, dismissal, override, export)."""
    _ANALYTICS.record_audit_lifecycle(
        action=action,
        choice=choice,
        flag_id=flag_id,
        channel=channel,
        decision_age_s=decision_age_s,
    )
    if _RUNTIME.ops_counter is not None:
        try:
            attrs: dict[str, Any] = {"audit.action": action}
            if choice:
                attrs["audit.choice"] = choice
            if channel:
                attrs["audit.channel"] = channel
            _RUNTIME.ops_counter.add(1, attributes=attrs)
        except Exception:
            pass
    ev_payload: dict[str, Any] = dict(payload or {})
    if choice:
        ev_payload.setdefault("choice", choice)
    if flag_id:
        ev_payload.setdefault("flag_id", flag_id)
    if channel:
        ev_payload.setdefault("channel", channel)
    if decision_age_s is not None:
        ev_payload.setdefault("decision_age_s", round(float(decision_age_s), 1))
    emit_analytics_event(
        action,
        audit_id=audit_id,
        point_id=point_id,
        payload=ev_payload,
    )


def record_ws_presence_metrics(*, connected: bool, active_count: int) -> None:
    """Track live homeowner WebSocket presence counts."""
    _ANALYTICS.record_ws_presence(connected=connected, active_count=active_count)


def _flatten_safe_attrs(payload: dict[str, Any] | None) -> dict[str, str | int | float | bool]:
    attrs: dict[str, str | int | float | bool] = {}
    if not payload:
        return attrs
    for key, val in payload.items():
        safe_key = f"payload.{key}"
        if isinstance(val, (bool, int, float)):
            attrs[safe_key] = val
        elif isinstance(val, str):
            attrs[safe_key] = mask_pii(val)[:300]
        elif isinstance(val, list):
            attrs[safe_key] = mask_pii(json.dumps(val, default=str))[:300]
    return attrs


def emit_analytics_event(
    event_type: str,
    *,
    audit_id: str,
    point_id: str | None = None,
    latency_ms: float | None = None,
    payload: dict[str, Any] | None = None,
    category: str = "analytics",
    outcome: str | None = None,
) -> None:
    """Emit a PII-masked analytics/security event to ClickHouse via OTLP (traces + logs + metrics)
    and batched ClickHouse SQL if a SQL host is configured.
    """
    if not _RUNTIME.initialized:
        _RUNTIME.init()

    safe_payload = mask_pii(json.dumps(payload or {}, default=str))
    attrs: dict[str, Any] = {
        "event.type": event_type,
        "event.category": category,
        "audit.id": audit_id,
        "point.id": point_id or "",
        "payload.json": safe_payload,
    }
    if latency_ms is not None:
        attrs["latency_ms"] = float(latency_ms)
    if outcome:
        attrs["event.outcome"] = outcome
    attrs.update(_flatten_safe_attrs(payload))

    # Always update live rolling mirror so the backoffice observability view stays real-time.
    _ANALYTICS.record_event(
        event_type=event_type,
        category=category,
        audit_id=audit_id,
        point_id=point_id or "",
        latency_ms=latency_ms,
        safe_payload=safe_payload,
        outcome=outcome,
    )

    # 1. Attach as a span event on the active trace span (if any)
    current_span = trace.get_current_span()
    if current_span is not None and current_span.is_recording():
        current_span.add_event(name=event_type, attributes=attrs)

    cfg = _RUNTIME.config
    if not cfg.enabled:
        return

    # 2. Emit structured OTLP LogRecord (auto-correlated with active trace_id / span_id)
    if _RUNTIME.otel_logger is not None:
        try:
            now_ns = time.time_ns()
            sev_num = (
                otel_logs.SeverityNumber.WARN
                if outcome in ("denied", "failed", "rate_limited")
                else otel_logs.SeverityNumber.INFO
            )
            sev_text = "WARN" if sev_num == otel_logs.SeverityNumber.WARN else "INFO"
            _RUNTIME.otel_logger.emit(
                timestamp=now_ns,
                observed_timestamp=now_ns,
                severity_number=sev_num,
                severity_text=sev_text,
                body=f"{event_type} category={category} audit={audit_id} point={point_id or '-'}",
                attributes=attrs,
                event_name=event_type,
            )
        except Exception as exc:
            logger.warning("OTLP log emit failed for %s: %s", event_type, exc)

    # 3. Record OTLP metrics
    if _RUNTIME.event_counter is not None:
        try:
            _RUNTIME.event_counter.add(
                1,
                attributes={
                    "event.type": event_type,
                    "event.category": category,
                    "point.id": point_id or "",
                },
            )
        except Exception:
            pass
    if category == "security" and _RUNTIME.security_counter is not None:
        try:
            _RUNTIME.security_counter.add(
                1,
                attributes={
                    "event.type": event_type,
                    "event.outcome": outcome or "ok",
                },
            )
        except Exception:
            pass
    if latency_ms is not None and _RUNTIME.turn_latency_hist is not None:
        try:
            _RUNTIME.turn_latency_hist.record(
                float(latency_ms),
                attributes={"event.type": event_type, "point.id": point_id or ""},
            )
        except Exception:
            pass

    # 4. Batched non-blocking ClickHouse SQL insert (when SQL host is configured)
    if _RUNTIME.sql_writer is not None:
        _RUNTIME.sql_writer.enqueue(
            event_type=event_type,
            category=category,
            audit_id=audit_id,
            point_id=point_id or "",
            latency_ms=float(latency_ms or 0.0),
            safe_payload=safe_payload,
        )


def emit_security_event(
    event_type: str,
    *,
    outcome: str = "ok",
    audit_id: str = "system",
    actor: str | None = None,
    detail: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Emit a PII-masked security/auth/safety-flag audit event to ClickHouse."""
    payload: dict[str, Any] = {"outcome": outcome}
    if actor:
        payload["actor"] = actor
    if detail:
        payload["detail"] = detail
    if metadata:
        payload.update(metadata)
    emit_analytics_event(
        event_type,
        audit_id=audit_id,
        payload=payload,
        category="security",
        outcome=outcome,
    )


def emit_eval_run_event(report: dict[str, Any]) -> None:
    """Record an evaluation benchmark run into ClickHouse telemetry and the live mirror."""
    point_cases = report.get("point_cases") or {}
    sim = report.get("simulated_homeowners") or {}
    summary = {
        "generated_at": report.get("generated_at") or _utc_iso(),
        "total_point_cases": int(point_cases.get("total", 0) or 0),
        "verdict_accuracy": float(point_cases.get("verdict_accuracy", 0.0) or 0.0),
        "missing_recall": float(point_cases.get("missing_recall", 0.0) or 0.0),
        "retake_precision": float(point_cases.get("retake_precision", 0.0) or 0.0),
        "flag_recall": float(point_cases.get("flag_recall", 0.0) or 0.0),
        "decision_accuracy": float(sim.get("decision_accuracy", 0.0) or 0.0),
        "median_turn_seconds": float(point_cases.get("median_turn_seconds", 0.0) or 0.0),
        "simulated_runs": len(sim.get("runs") or []),
    }
    _ANALYTICS.record_eval_run(summary)
    emit_analytics_event(
        "eval_run_completed",
        audit_id="eval_suite",
        latency_ms=round(summary["median_turn_seconds"] * 1000.0, 1),
        payload=summary,
        category="eval",
    )


def _query_clickhouse_sql_overview(cfg: TelemetryConfig) -> dict[str, Any] | None:
    """Query real-time aggregates directly from ClickHouse SQL `rsc_events` when SQL host is configured."""
    if not (cfg.enabled and cfg.sql_host):
        return None
    try:
        import clickhouse_connect  # type: ignore

        client = clickhouse_connect.get_client(
            host=cfg.sql_host,
            port=cfg.sql_port,
            username=cfg.sql_user,
            password=cfg.sql_password,
            database=cfg.sql_database,
            secure=cfg.sql_secure,
            connect_timeout=2,
            send_receive_timeout=4,
            query_retries=0,
        )
        try:
            agg_rows = client.query(
                """
                SELECT
                    count() AS total_events,
                    countIf(category = 'security') AS security_events,
                    quantileIf(0.50)(latency_ms, latency_ms > 0) AS p50_ms,
                    quantileIf(0.95)(latency_ms, latency_ms > 0) AS p95_ms,
                    countIf(
                        NOT startsWith(audit_id, 'aud_sim_')
                        AND NOT startsWith(audit_id, 'aud_test_')
                        AND NOT startsWith(audit_id, 'aud_edge_')
                    ) AS non_test_events
                FROM rsc_events
                WHERE ts >= now() - INTERVAL 24 HOUR
                """
            ).result_rows
            by_type_rows = client.query(
                """
                SELECT event_type, count() AS cnt
                FROM rsc_events
                WHERE ts >= now() - INTERVAL 24 HOUR
                GROUP BY event_type
                ORDER BY cnt DESC
                LIMIT 20
                """
            ).result_rows
            recent_rows = client.query(
                """
                SELECT toString(ts), event_type, category, audit_id, point_id, latency_ms, payload
                FROM rsc_events
                ORDER BY ts DESC
                LIMIT 30
                """
            ).result_rows
            ai_metrics_24h: dict[str, Any] = {}
            try:
                ai_rows = client.query(
                    """
                    SELECT
                        subsystem,
                        count() AS calls,
                        countIf(status != 'ok') AS errors,
                        sum(cached) AS cache_hits,
                        sum(input_tokens) AS in_tokens,
                        sum(output_tokens) AS out_tokens,
                        round(sum(estimated_cost_eur), 6) AS cost_eur,
                        quantileIf(0.50)(duration_ms, duration_ms > 0) AS p50_ms,
                        quantileIf(0.95)(duration_ms, duration_ms > 0) AS p95_ms
                    FROM rsc_ai_metrics
                    WHERE ts >= now() - INTERVAL 24 HOUR
                    GROUP BY subsystem
                    ORDER BY calls DESC
                    """
                ).result_rows
                for r in ai_rows:
                    p50_v = round(float(r[7]), 1) if r[7] is not None and not math.isnan(float(r[7])) else None
                    p95_v = round(float(r[8]), 1) if r[8] is not None and not math.isnan(float(r[8])) else None
                    ai_metrics_24h[str(r[0])] = {
                        "calls": int(r[1] or 0),
                        "errors": int(r[2] or 0),
                        "cache_hits": int(r[3] or 0),
                        "input_tokens": int(r[4] or 0),
                        "output_tokens": int(r[5] or 0),
                        "estimated_cost_eur": float(r[6] or 0.0),
                        "p50_ms": p50_v,
                        "p95_ms": p95_v,
                    }
            except Exception:
                ai_metrics_24h = {}
        finally:
            client.close()

        row0 = agg_rows[0] if agg_rows else (0, 0, None, None, 0)
        total_events, security_events, p50_ms, p95_ms = row0[0], row0[1], row0[2], row0[3]
        non_test_events = row0[4] if len(row0) > 4 else total_events
        return {
            "window": "24h",
            "total_events": int(total_events or 0),
            "non_test_events": int(non_test_events or 0),
            "security_events": int(security_events or 0),
            "p50_ms": round(float(p50_ms), 1) if p50_ms is not None and not math.isnan(float(p50_ms)) else None,
            "p95_ms": round(float(p95_ms), 1) if p95_ms is not None and not math.isnan(float(p95_ms)) else None,
            "events_by_type": {str(r[0]): int(r[1]) for r in by_type_rows},
            "ai_metrics_by_subsystem": ai_metrics_24h,
            "recent_events": [
                {
                    "ts": str(r[0]),
                    "event_type": str(r[1]),
                    "category": str(r[2]),
                    "audit_id": str(r[3]),
                    "point_id": str(r[4]) or None,
                    "latency_ms": round(float(r[5]), 1) if r[5] is not None else None,
                    "outcome": None,
                    "payload_preview": str(r[6])[:280],
                }
                for r in recent_rows
            ],
        }
    except Exception as exc:
        logger.debug("ClickHouse SQL overview query unavailable: %s", exc)
        return None


def get_telemetry_overview() -> dict[str, Any]:
    """Return full ClickHouse observability & security summary for the backoffice dashboard."""
    if not _RUNTIME.initialized:
        _RUNTIME.init()

    status = _RUNTIME.status()
    mirror = _ANALYTICS.snapshot()
    sql_agg = _query_clickhouse_sql_overview(_RUNTIME.config)

    data_source = (
        "clickhouse_sql_and_otlp"
        if sql_agg is not None and status["otlp_enabled"]
        else "clickhouse_sql"
        if sql_agg is not None
        else "clickhouse_otlp_live"
        if status["otlp_enabled"]
        else "local_mirror"
    )

    return {
        "generated_at": _utc_iso(),
        "data_source": data_source,
        "connection": status,
        "metrics": mirror,
        "clickhouse_sql_24h": sql_agg,
    }
