"""OpenTelemetry tracing, logs, and metrics exporter for ClickHouse Cloud (ClickStack / OTLP)
with batched ClickHouse SQL event logging, live analytics queries, security telemetry, and PII masking.
"""

from __future__ import annotations

import json
import logging
import math
import os
import queue
import re
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass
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


@dataclass(frozen=True)
class TelemetryConfig:
    """Resolved ClickHouse OTLP + optional ClickHouse SQL configuration."""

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

    # Disable cleanly if explicitly opted out or during pytest unless explicitly allowed
    disabled_reason: str | None = None
    if _is_truthy(os.environ.get("OTEL_SDK_DISABLED"), default=False):
        disabled_reason = "OTEL_SDK_DISABLED=true"
    elif not _is_truthy(os.environ.get("RSC_TELEMETRY_ENABLED"), default=True):
        disabled_reason = "RSC_TELEMETRY_ENABLED=false"
    elif os.environ.get("PYTEST_CURRENT_TEST") and not _is_truthy(
        os.environ.get("RSC_TELEMETRY_ALLOW_IN_TESTS"), default=False
    ):
        disabled_reason = "disabled_in_pytest"
    elif not otlp_endpoint and not sql_host:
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
            self.llm_by_model: Counter[str] = Counter()
            self.llm_by_operation: Counter[str] = Counter()

            self.vision_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.vision_total: int = 0
            self.vision_cached: int = 0
            self.vision_clear: int = 0
            self.vision_on_target: int = 0

            self.voice_stt_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.voice_tts_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self.voice_stt_total: int = 0
            self.voice_stt_errors: int = 0
            self.voice_tts_total: int = 0
            self.voice_tts_cached: int = 0
            self.voice_tts_errors: int = 0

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

    def record_vision(
        self,
        *,
        duration_ms: float,
        cached: bool,
        clear: bool,
        on_target: bool,
    ) -> None:
        with self._lock:
            self.vision_total += 1
            if cached:
                self.vision_cached += 1
            if clear:
                self.vision_clear += 1
            if on_target:
                self.vision_on_target += 1
            self.vision_latencies_ms.append(float(duration_ms))

    def record_voice(
        self,
        *,
        operation: str,
        duration_ms: float,
        status: str,
        cached: bool = False,
    ) -> None:
        with self._lock:
            if operation == "stt":
                self.voice_stt_total += 1
                if status != "ok":
                    self.voice_stt_errors += 1
                self.voice_stt_latencies_ms.append(float(duration_ms))
            else:
                self.voice_tts_total += 1
                if cached:
                    self.voice_tts_cached += 1
                if status != "ok":
                    self.voice_tts_errors += 1
                self.voice_tts_latencies_ms.append(float(duration_ms))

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
            return {
                "started_at": self.started_at,
                "llm": {
                    "calls_total": self.llm_calls_total,
                    "errors_total": self.llm_errors_total,
                    "input_tokens_total": self.llm_input_tokens_total,
                    "output_tokens_total": self.llm_output_tokens_total,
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
                    "p50_ms": _percentile(vis_lat, 50),
                    "p95_ms": _percentile(vis_lat, 95),
                },
                "voice": {
                    "stt_total": self.voice_stt_total,
                    "stt_errors": self.voice_stt_errors,
                    "stt_p50_ms": _percentile(stt_lat, 50),
                    "stt_p95_ms": _percentile(stt_lat, 95),
                    "tts_total": self.voice_tts_total,
                    "tts_cached": self.voice_tts_cached,
                    "tts_errors": self.voice_tts_errors,
                    "tts_p50_ms": _percentile(tts_lat, 50),
                    "tts_p95_ms": _percentile(tts_lat, 95),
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
    """Non-blocking background batch writer for ClickHouse SQL (`rsc_events` MergeTree table).

    Replaces per-event client/thread spawning with a single persistent queue & reused client,
    flushing on batch size (`batch_size`) or interval (`flush_interval_s`).
    """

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
        self._queue: queue.Queue[list[Any] | None] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self._flush_event = threading.Event()
        self._flush_done = threading.Event()
        self._client: Any = None
        self._table_ready: bool = False
        self.rows_written: int = 0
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
            self._queue.put_nowait(row)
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
        # Keep compatibility if table was created by an older schema without `category`.
        try:
            client.command(
                "ALTER TABLE rsc_events ADD COLUMN IF NOT EXISTS category LowCardinality(String) DEFAULT 'analytics'"
            )
        except Exception:
            pass
        self._table_ready = True

    def _flush_batch(self, batch: list[list[Any]]) -> None:
        if not batch:
            return
        try:
            client = self._get_client()
            self._ensure_table(client)
            client.insert(
                "rsc_events",
                batch,
                column_names=[
                    "event_type",
                    "category",
                    "audit_id",
                    "point_id",
                    "latency_ms",
                    "payload",
                ],
            )
            self.rows_written += len(batch)
            self.batches_written += 1
            self.last_error = None
        except Exception as exc:
            self.last_error = mask_pii(str(exc))[:240]
            logger.warning("ClickHouse SQL batch insert failed (%d rows): %s", len(batch), self.last_error)
            # Reset client on transport error so next flush reconnects cleanly
            self._client = None

    def _run(self) -> None:
        batch: list[list[Any]] = []
        last_flush = time.monotonic()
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
                                batch.append(extra)
                        except queue.Empty:
                            break
                    self._flush_batch(batch)
                    batch.clear()
                    self._flush_done.set()
                    return
                batch.append(item)
            except queue.Empty:
                pass

            now = time.monotonic()
            should_flush = (
                len(batch) >= self._batch_size
                or (batch and (now - last_flush) >= self._flush_interval_s)
                or self._flush_event.is_set()
            )
            if should_flush:
                while len(batch) < self._batch_size * 2:
                    try:
                        extra = self._queue.get_nowait()
                        if extra is None:
                            self._stop_event.set()
                            break
                        batch.append(extra)
                    except queue.Empty:
                        break
                self._flush_batch(batch)
                batch.clear()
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
        self.sql_writer: _ClickHouseBatchWriter | None = None
        self._instrumented_apps: set[int] = set()
        self._logging_handler: logging.Handler | None = None

    def init(self, app: Any | None = None, *, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if force and self.initialized:
                self._shutdown_locked()

            if not self.initialized:
                self.config = resolve_telemetry_config()
                if self.config.enabled and self.config.otlp_endpoint:
                    self._setup_otel_locked(self.config)
                if self.config.enabled and self.config.sql_host:
                    self.sql_writer = _ClickHouseBatchWriter(self.config)
                self.initialized = True

            if app is not None and self.config.enabled and self.config.otlp_endpoint:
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

        # 1. Traces -> <endpoint>/v1/traces
        span_exporter = OTLPSpanExporter(
            endpoint=f"{endpoint}/v1/traces",
            headers=headers,
            timeout=5,
        )
        tracer_provider = TracerProvider(resource=resource)
        tracer_provider.add_span_processor(
            BatchSpanProcessor(
                span_exporter,
                schedule_delay_millis=2000,
                export_timeout_millis=5000,
                max_queue_size=2048,
                max_export_batch_size=256,
            )
        )
        trace.set_tracer_provider(tracer_provider)
        self.tracer_provider = tracer_provider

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
            description="Count of Remote Site Check analytics events",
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
        self._instrumented_apps.clear()
        self.initialized = False

    def status(self) -> dict[str, Any]:
        cfg = self.config
        otlp_active = bool(self.tracer_provider is not None and cfg.enabled and cfg.otlp_endpoint)
        sql_active = bool(cfg.enabled and cfg.sql_host and self.sql_writer is not None)
        return {
            "enabled": bool(cfg.enabled and (otlp_active or sql_active)),
            "initialized": self.initialized,
            "service_name": cfg.service_name,
            "service_version": cfg.service_version,
            "environment": cfg.environment,
            "otlp_enabled": otlp_active,
            "otlp_endpoint": cfg.otlp_endpoint,
            "otlp_auth_configured": bool(cfg.otlp_headers),
            "signals": ["traces", "logs", "metrics"] if otlp_active else [],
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
) -> None:
    _ANALYTICS.record_llm(
        model=model,
        operation=operation,
        duration_ms=duration_ms,
        status=status,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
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


def record_vision_metrics(
    *,
    point_id: str,
    duration_ms: float,
    cached: bool,
    clear: bool,
    on_target: bool,
) -> None:
    _ANALYTICS.record_vision(
        duration_ms=duration_ms,
        cached=cached,
        clear=clear,
        on_target=on_target,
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
                },
            )
        except Exception:
            pass


def record_voice_metrics(
    *,
    operation: str,
    provider: str = "gradium",
    duration_ms: float,
    status: str = "ok",
    cached: bool = False,
) -> None:
    _ANALYTICS.record_voice(
        operation=operation,
        duration_ms=duration_ms,
        status=status,
        cached=cached,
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
                    quantile(0.50)(latency_ms) AS p50_ms,
                    quantile(0.95)(latency_ms) AS p95_ms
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
        finally:
            client.close()

        total_events, security_events, p50_ms, p95_ms = agg_rows[0] if agg_rows else (0, 0, None, None)
        return {
            "window": "24h",
            "total_events": int(total_events or 0),
            "security_events": int(security_events or 0),
            "p50_ms": round(float(p50_ms), 1) if p50_ms is not None and not math.isnan(float(p50_ms)) else None,
            "p95_ms": round(float(p95_ms), 1) if p95_ms is not None and not math.isnan(float(p95_ms)) else None,
            "events_by_type": {str(r[0]): int(r[1]) for r in by_type_rows},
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
