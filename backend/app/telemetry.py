"""OpenTelemetry tracing, logs, and metrics exporter for ClickHouse Cloud (ClickStack / OTLP)
with optional non-blocking ClickHouse SQL event logging and PII masking.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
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
        sql_password=os.environ.get("CLICKHOUSE_PASSWORD", "").strip(),
        sql_database=os.environ.get("CLICKHOUSE_DATABASE", "default").strip() or "default",
    )


class _TelemetryRuntime:
    """Singleton holder for initialized OpenTelemetry providers, instruments, and SQL client."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.initialized: bool = False
        self.config: TelemetryConfig = resolve_telemetry_config()
        self.tracer_provider: Any = None
        self.logger_provider: Any = None
        self.meter_provider: Any = None
        self.otel_logger: Any = None
        self.event_counter: Any = None
        self.turn_latency_hist: Any = None
        self.llm_latency_hist: Any = None
        self.vision_latency_hist: Any = None
        self._instrumented_apps: set[int] = set()
        self._logging_handler: logging.Handler | None = None
        self._sql_table_ready: bool = False

    def init(self, app: Any | None = None, *, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if force and self.initialized:
                self._shutdown_locked()

            if not self.initialized:
                self.config = resolve_telemetry_config()
                if self.config.enabled and self.config.otlp_endpoint:
                    self._setup_otel_locked(self.config)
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
        return ok

    def shutdown(self) -> None:
        with self._lock:
            self._shutdown_locked()

    def _shutdown_locked(self) -> None:
        if self._logging_handler is not None:
            logging.getLogger("app").removeHandler(self._logging_handler)
            self._logging_handler = None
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
        self.turn_latency_hist = None
        self.llm_latency_hist = None
        self.vision_latency_hist = None
        self._instrumented_apps.clear()
        self.initialized = False

    def status(self) -> dict[str, Any]:
        cfg = self.config
        otlp_active = bool(self.tracer_provider is not None and cfg.enabled and cfg.otlp_endpoint)
        return {
            "enabled": bool(cfg.enabled and (otlp_active or cfg.sql_host)),
            "initialized": self.initialized,
            "service_name": cfg.service_name,
            "otlp_enabled": otlp_active,
            "otlp_endpoint": cfg.otlp_endpoint,
            "otlp_auth_configured": bool(cfg.otlp_headers),
            "signals": ["traces", "logs", "metrics"] if otlp_active else [],
            "sql_enabled": bool(cfg.enabled and cfg.sql_host),
            "sql_host": cfg.sql_host,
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
    """Force-flush buffered spans, logs, and metrics to ClickHouse."""
    return _RUNTIME.flush(timeout_millis=timeout_millis)


def shutdown_telemetry() -> None:
    """Flush and shut down telemetry providers cleanly."""
    _RUNTIME.shutdown()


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
) -> None:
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


def record_vision_metrics(
    *,
    point_id: str,
    duration_ms: float,
    cached: bool,
    clear: bool,
    on_target: bool,
) -> None:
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


def _insert_clickhouse_sql_async(
    cfg: TelemetryConfig,
    event_type: str,
    audit_id: str,
    point_id: str,
    latency_ms: float,
    safe_payload: str,
) -> None:
    """Non-blocking background SQL insert into rsc_events when a ClickHouse SQL host is configured."""

    def _worker() -> None:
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
                send_receive_timeout=3,
                query_retries=0,
            )
            if not _RUNTIME._sql_table_ready:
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
                _RUNTIME._sql_table_ready = True
            client.insert(
                "rsc_events",
                [[event_type, audit_id, point_id, latency_ms, safe_payload]],
                column_names=["event_type", "audit_id", "point_id", "latency_ms", "payload"],
            )
        except Exception as exc:
            logger.warning("ClickHouse SQL insert failed for %s: %s", event_type, exc)

    t = threading.Thread(target=_worker, name="ch-sql-insert", daemon=True)
    t.start()


def emit_analytics_event(
    event_type: str,
    *,
    audit_id: str,
    point_id: str | None = None,
    latency_ms: float | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Emit a PII-masked analytics event to ClickHouse via OTLP (traces + logs + metrics)
    and optionally ClickHouse SQL if a separate SQL host is configured.
    """
    if not _RUNTIME.initialized:
        _RUNTIME.init()

    safe_payload = mask_pii(json.dumps(payload or {}, default=str))
    attrs: dict[str, Any] = {
        "event.type": event_type,
        "audit.id": audit_id,
        "point.id": point_id or "",
        "payload.json": safe_payload,
    }
    if latency_ms is not None:
        attrs["latency_ms"] = float(latency_ms)
    attrs.update(_flatten_safe_attrs(payload))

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
            _RUNTIME.otel_logger.emit(
                timestamp=now_ns,
                observed_timestamp=now_ns,
                severity_number=otel_logs.SeverityNumber.INFO,
                severity_text="INFO",
                body=f"{event_type} audit={audit_id} point={point_id or '-'}",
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
                attributes={"event.type": event_type, "point.id": point_id or ""},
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

    # 4. Optional non-blocking ClickHouse SQL insert (only if a non-OTLP SQL host is configured)
    if cfg.sql_host:
        _insert_clickhouse_sql_async(
            cfg,
            event_type=event_type,
            audit_id=audit_id,
            point_id=point_id or "",
            latency_ms=float(latency_ms or 0.0),
            safe_payload=safe_payload,
        )
