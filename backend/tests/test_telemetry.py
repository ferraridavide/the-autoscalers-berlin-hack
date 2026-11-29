"""Unit tests for ClickHouse OTLP telemetry, tracing, and PII masking."""

from __future__ import annotations

import json
from typing import Any

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import telemetry
from app.agent.llm import log_analytics_event, mask_pii


def test_mask_pii_redacts_sensitive_fields() -> None:
    raw = (
        "IBAN DE89 3704 0044 0532 0130 00, meter 1EMH0012345678, "
        "DOB 14.05.1982, phone +49 170 1234567"
    )
    masked = mask_pii(raw)
    assert "DE89" not in masked
    assert "1EMH0012345678" not in masked
    assert "14.05.1982" not in masked
    assert "1234567" not in masked
    assert "[REDACTED_IBAN]" in masked
    assert "[REDACTED_METER]" in masked
    assert "[REDACTED_DOB]" in masked
    assert "[REDACTED_PHONE]" in masked


def test_resolve_telemetry_config_detects_clickhouse_otel_url(monkeypatch: Any) -> None:
    monkeypatch.setenv(
        "CLICKHOUSE_HOST",
        "https://saok5r92aj.otel.us-east-2.aws.clickhouse.cloud:4318/",
    )
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "test-api-key-1234")
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_HEADERS", raising=False)
    monkeypatch.delenv("CLICKHOUSE_SQL_HOST", raising=False)
    monkeypatch.setenv("RSC_TELEMETRY_ALLOW_IN_TESTS", "1")

    cfg = telemetry.resolve_telemetry_config()
    assert cfg.enabled is True
    assert cfg.otlp_endpoint == "https://saok5r92aj.otel.us-east-2.aws.clickhouse.cloud:4318"
    assert cfg.otlp_headers == {"Authorization": "test-api-key-1234"}
    assert cfg.sql_host is None


def test_resolve_telemetry_config_disabled_by_default_in_pytest(monkeypatch: Any) -> None:
    monkeypatch.setenv(
        "CLICKHOUSE_HOST",
        "https://saok5r92aj.otel.us-east-2.aws.clickhouse.cloud:4318/",
    )
    monkeypatch.delenv("RSC_TELEMETRY_ALLOW_IN_TESTS", raising=False)

    cfg = telemetry.resolve_telemetry_config()
    assert cfg.enabled is False
    assert cfg.disabled_reason == "disabled_in_pytest"


def test_analytics_event_attaches_masked_span_event() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test.telemetry")

    with tracer.start_as_current_span("agent.handle_turn"):
        log_analytics_event(
            "turn_advanced",
            audit_id="aud_test_1",
            point_id="pv_meter_cabinet",
            latency_ms=42.5,
            payload={"note": "Phone +49 170 9876543, meter 1EMH0099887766"},
        )

    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    events = spans[0].events
    assert len(events) == 1
    assert events[0].name == "turn_advanced"
    attrs = dict(events[0].attributes or {})
    assert attrs["audit.id"] == "aud_test_1"
    assert attrs["point.id"] == "pv_meter_cabinet"
    assert attrs["latency_ms"] == 42.5
    payload_json = json.loads(str(attrs["payload.json"]))
    assert "[REDACTED_PHONE]" in payload_json["note"]
    assert "[REDACTED_METER]" in payload_json["note"]
    assert "9876543" not in str(attrs["payload.json"])
