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


def test_mask_pii_redacts_emails_and_local_german_phones_without_breaking_non_pii() -> None:
    raw = (
        "Contact anna.becker@example.de or 0151 23456789 / (030) 9876543 / 01701234567; "
        "PLZ 01067, pitch 35.0 deg, audit aud_12345678, ts 2026-11-29T05:31:00Z"
    )
    masked = mask_pii(raw)
    assert "anna.becker@example.de" not in masked
    assert "23456789" not in masked
    assert "9876543" not in masked
    assert "01701234567" not in masked
    assert "[REDACTED_EMAIL]" in masked
    assert masked.count("[REDACTED_PHONE]") == 3
    # Non-PII operational fields remain intact
    assert "01067" in masked
    assert "35.0 deg" in masked
    assert "aud_12345678" in masked
    assert "2026-11-29T05:31:00Z" in masked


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


def test_clickhouse_batch_writer_batches_and_flushes() -> None:
    commands: list[str] = []
    inserts: list[tuple[str, list[list[Any]], list[str]]] = []

    class _FakeClient:
        def command(self, sql: str) -> None:
            commands.append(sql)

        def insert(self, table: str, rows: list[list[Any]], column_names: list[str]) -> None:
            inserts.append((table, list(rows), list(column_names)))

        def close(self) -> None:
            pass

    cfg = telemetry.TelemetryConfig(
        enabled=True,
        disabled_reason=None,
        service_name="test-svc",
        service_version="0.2.0",
        environment="test",
        otlp_endpoint=None,
        otlp_headers={},
        sql_host="example.clickhouse.cloud",
        sql_port=8443,
        sql_secure=True,
        sql_user="default",
        sql_password="secret",
        sql_database="default",
    )
    writer = telemetry._ClickHouseBatchWriter(
        cfg,
        batch_size=3,
        flush_interval_s=5.0,
        client_factory=lambda _c: _FakeClient(),
    )
    try:
        for i in range(4):
            assert writer.enqueue(
                event_type="turn_advanced",
                category="analytics",
                audit_id=f"aud_{i}",
                point_id="pv_meter_cabinet",
                latency_ms=120.0 + i,
                safe_payload='{"ok": true}',
            )
        assert writer.flush(timeout_s=2.0) is True
        stats = writer.stats()
        assert stats["rows_written"] == 4
        assert stats["batches_written"] >= 1
        assert stats["last_error"] is None
    finally:
        writer.close()

    assert any("CREATE TABLE IF NOT EXISTS rsc_events" in c for c in commands)
    total_inserted = sum(len(rows) for _, rows, _ in inserts)
    assert total_inserted == 4
    assert inserts[0][0] == "rsc_events"
    assert "category" in inserts[0][2]


def test_telemetry_overview_aggregates_metrics_security_and_pii_redactions() -> None:
    telemetry.reset_analytics_mirror()

    telemetry.record_llm_metrics(
        model="gemini-3.8-flash",
        operation="gemini_vision",
        duration_ms=420.0,
        status="ok",
        input_tokens=1500,
        output_tokens=220,
    )
    telemetry.record_llm_metrics(
        model="gemini-3.8-flash",
        operation="PointExtractionOut",
        duration_ms=680.0,
        status="ok",
        input_tokens=900,
        output_tokens=140,
    )
    telemetry.record_vision_metrics(
        point_id="pv_meter_cabinet",
        duration_ms=350.0,
        cached=True,
        clear=True,
        on_target=True,
    )
    telemetry.record_voice_metrics(
        operation="stt",
        provider="gradium",
        duration_ms=510.0,
        status="ok",
    )
    telemetry.record_voice_metrics(
        operation="tts",
        provider="gradium",
        duration_ms=320.0,
        status="ok",
        cached=True,
    )
    telemetry.emit_security_event(
        "auth.otp_verify_failed",
        outcome="denied",
        actor="+49 151 99887766",
        detail="Incorrect OTP code",
    )
    telemetry.emit_eval_run_event(
        {
            "generated_at": "2026-11-29T06:00:00Z",
            "point_cases": {
                "total": 22,
                "verdict_accuracy": 0.955,
                "missing_recall": 0.92,
                "retake_precision": 1.0,
                "flag_recall": 1.0,
                "median_turn_seconds": 0.4,
            },
            "simulated_homeowners": {"decision_accuracy": 1.0, "runs": [{"case_id": "becker"}]},
        }
    )

    overview = telemetry.get_telemetry_overview()
    m = overview["metrics"]
    assert m["llm"]["calls_total"] == 2
    assert m["llm"]["input_tokens_total"] == 2400
    assert m["llm"]["output_tokens_total"] == 360
    assert m["llm"]["p50_ms"] == 550.0
    assert m["vision"]["inspections_total"] == 1
    assert m["vision"]["cache_hit_rate"] == 1.0
    assert m["voice"]["stt_total"] == 1
    assert m["voice"]["tts_total"] == 1
    assert m["voice"]["tts_cached"] == 1
    assert m["security"]["events_total"] == 1
    assert m["security"]["by_event"]["auth.otp_verify_failed"] == 1
    assert m["security"]["pii_redactions_total"] >= 1
    assert m["security"]["pii_redactions_by_type"].get("phone", 0) >= 1
    assert len(m["eval_runs"]) == 1
    assert m["eval_runs"][0]["decision_accuracy"] == 1.0
    # Raw phone number must never appear in recent_events
    assert all("99887766" not in ev["payload_preview"] for ev in m["recent_events"])


def test_telemetry_and_eval_routes_require_auth_and_return_data(tmp_path: Any) -> None:
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=True,
        backoffice_allowed_phones=("+4915123456789",),
    )
    app = create_app(settings=settings, property_service=None, voice_service=None)
    client = TestClient(app)

    # Unauthenticated calls must be rejected with 401
    assert client.get("/api/v1/telemetry/overview").status_code == 401
    assert client.post("/api/v1/telemetry/flush").status_code == 401
    assert client.get("/api/v1/eval/latest").status_code == 401

    # Provision a valid backoffice session
    container = app.state.container
    user, _ = container.store.upsert_user_on_login("+4915123456789")
    token, _ = container.store.create_user_session(user.user_id)
    headers = {"Authorization": f"Bearer {token}"}

    ov_resp = client.get("/api/v1/telemetry/overview", headers=headers)
    assert ov_resp.status_code == 200
    body = ov_resp.json()
    assert "connection" in body
    assert "metrics" in body
    assert "data_source" in body

    flush_resp = client.post("/api/v1/telemetry/flush", headers=headers)
    assert flush_resp.status_code == 200
    assert flush_resp.json()["ok"] is True

    eval_resp = client.get("/api/v1/eval/latest", headers=headers)
    assert eval_resp.status_code == 200
    eval_body = eval_resp.json()
    assert "point_cases" in eval_body
    assert "simulated_homeowners" in eval_body

    # Fleet OLAP analytics & backfill endpoints also require auth
    assert client.get("/api/v1/telemetry/fleet").status_code == 401
    assert client.post("/api/v1/telemetry/backfill").status_code == 401

    fleet_resp = client.get("/api/v1/telemetry/fleet", headers=headers)
    assert fleet_resp.status_code == 200
    fleet_body = fleet_resp.json()
    assert "totals" in fleet_body
    assert "sync_status" in fleet_body

    backfill_resp = client.post("/api/v1/telemetry/backfill", headers=headers)
    assert backfill_resp.status_code == 200
    assert "status" in backfill_resp.json()


def test_clickhouse_batch_writer_closes_client_on_error_and_bounds_caches(tmp_path: Any) -> None:
    import asyncio
    from pathlib import Path

    from app.models import PhotoCheck, PhotoQuality
    from app.services.orchestrator import AgentOrchestrator
    from app.services.voice_memo import VoiceMemoProcessor
    from app.store import LocalObjectStore, SQLiteStore
    from app.vision import inspector
    from app.ws import WsHub

    # 1. ClickHouse batch writer closes its client on transport failure before clearing it
    closed_count = 0

    class _FailingClient:
        def command(self, _sql: str) -> None:
            raise RuntimeError("transient connection drop")

        def close(self) -> None:
            nonlocal closed_count
            closed_count += 1

    cfg = telemetry.TelemetryConfig(
        enabled=True,
        disabled_reason=None,
        service_name="test-svc",
        service_version="0.2.0",
        environment="test",
        otlp_endpoint=None,
        otlp_headers={},
        sql_host="example.clickhouse.cloud",
        sql_port=8443,
        sql_secure=True,
        sql_user="default",
        sql_password="secret",
        sql_database="default",
    )
    writer = telemetry._ClickHouseBatchWriter(
        cfg,
        batch_size=1,
        flush_interval_s=5.0,
        client_factory=lambda _c: _FailingClient(),
    )
    try:
        writer.enqueue(
            event_type="turn_advanced",
            category="analytics",
            audit_id="aud_err",
            point_id="p1",
            latency_ms=10.0,
            safe_payload="{}",
        )
        writer.flush(timeout_s=2.0)
        assert closed_count >= 1
        assert writer.last_error is not None
    finally:
        writer.close()

    # 2. VoiceMemoProcessor TTS cache enforces both entry count and byte budget via LRU
    store = SQLiteStore(Path(tmp_path) / "cache.db")
    obj_store = LocalObjectStore(Path(tmp_path) / "media")
    try:
        proc = VoiceMemoProcessor(
            store=store,
            object_store=obj_store,
            tts_cache_max_entries=2,
            tts_cache_max_bytes=2048,
        )
        proc._put_cached_tts("k1", b"a" * 600)
        proc._put_cached_tts("k2", b"b" * 600)
        assert proc._get_cached_tts("k1") is not None  # k1 becomes MRU
        proc._put_cached_tts("k3", b"c" * 600)  # evicts k2 (LRU)
        assert proc._get_cached_tts("k2") is None
        assert proc._get_cached_tts("k1") is not None
        assert proc._get_cached_tts("k3") is not None
        # Oversized single blob is skipped
        proc._put_cached_tts("huge", b"x" * 4096)
        assert proc._get_cached_tts("huge") is None

        # 3. Vision inspector cache includes model_name in key & evicts LRU entries
        old_max = inspector._MEM_CACHE_MAX_ENTRIES
        inspector._MEM_CACHE.clear()
        try:
            inspector._MEM_CACHE_MAX_ENTRIES = 2
            sample_pc = PhotoCheck(
                file="a.jpg",
                sha="deadbeef" * 8,
                on_target=True,
                quality=PhotoQuality(blur=100.0, brightness=120.0, width=800, height=600),
                clear=True,
            )
            inspector._mem_cache_put(("sha1", "pt1", "model-a"), sample_pc)
            inspector._mem_cache_put(("sha1", "pt1", "model-b"), sample_pc)
            assert ("sha1", "pt1", "model-a") in inspector._MEM_CACHE
            assert ("sha1", "pt1", "model-b") in inspector._MEM_CACHE
            assert inspector._cache_file("sha1", "pt1", "model-a") != inspector._cache_file(
                "sha1", "pt1", "model-b"
            )
            inspector._mem_cache_put(("sha2", "pt1", "model-a"), sample_pc)
            assert len(inspector._MEM_CACHE) == 2
            assert ("sha1", "pt1", "model-a") not in inspector._MEM_CACHE
        finally:
            inspector._MEM_CACHE_MAX_ENTRIES = old_max
            inspector._MEM_CACHE.clear()

        # 4. Orchestrator audit lock map is bounded and never evicts held locks
        orch = AgentOrchestrator(
            store=store,
            object_store=obj_store,
            hub=WsHub(),
            agent=None,  # type: ignore[arg-type]
        )
        orch._max_audit_locks = 2

        async def _check_locks() -> None:
            l1 = orch._lock_for("aud_1")
            async with l1:
                _l2 = orch._lock_for("aud_2")
                _l3 = orch._lock_for("aud_3")
                # l1 is held, so aud_2 (idle) was evicted instead of aud_1
                assert "aud_1" in orch._audit_locks
                assert "aud_2" not in orch._audit_locks
                assert "aud_3" in orch._audit_locks

        asyncio.run(_check_locks())
    finally:
        store.close()


def test_clickhouse_olap_sync_strips_pii_backfills_and_replicates_writes(tmp_path: Any) -> None:
    from app.models import ChatMessage, Flag, MessageSender, PropertyMetadata, RoofAnalysis, SolarPotential
    from app.services.clickhouse_olap import ClickHouseOLAPSync, audit_to_olap_row
    from app.store import SQLiteStore

    ddl_calls: list[str] = []
    inserts: list[tuple[str, list[list[Any]], list[str]]] = []

    class _FakeOLAPClient:
        def command(self, sql: str) -> None:
            ddl_calls.append(sql)

        def insert(self, table: str, rows: list[list[Any]], column_names: list[str]) -> None:
            inserts.append((table, list(rows), list(column_names)))

        def query(self, sql: str) -> Any:
            class _Res:
                def __init__(self, rows: list[Any]) -> None:
                    self.result_rows = rows

            if "FROM rsc_audits FINAL" in sql and "GROUP BY status" in sql:
                return _Res([("submitted", 1)])
            if "FROM rsc_audits FINAL" in sql and "GROUP BY mode" in sql:
                return _Res([("homeowner", 1)])
            if "FROM rsc_audits FINAL" in sql and "GROUP BY city_name" in sql:
                return _Res([("Berlin", 1, 11.4, 1)])
            if "FROM rsc_audits FINAL" in sql:
                return _Res([(1, 0, 1, 0, 1, 11.4, 11.2, 100.0, 0, 1, 0, 0)])
            if "FROM rsc_flags FINAL" in sql:
                return _Res([("flag_asbestos_roof", "high", 1, 1)])
            return _Res([(1, 0, 0)])

        def close(self) -> None:
            pass

    cfg = telemetry.TelemetryConfig(
        enabled=True,
        disabled_reason=None,
        service_name="test-olap",
        service_version="0.2.0",
        environment="test",
        otlp_endpoint=None,
        otlp_headers={},
        sql_host="example.clickhouse.cloud",
        sql_port=8443,
        sql_secure=True,
        sql_user="default",
        sql_password="secret",
        sql_database="default",
    )

    store = SQLiteStore(tmp_path / "olap.db")
    olap = ClickHouseOLAPSync(
        config=cfg,
        batch_size=2,
        flush_interval_s=5.0,
        client_factory=lambda _c: _FakeOLAPClient(),
    )
    store.set_change_hooks(on_audit_changed=olap.sync_audit, on_message_added=olap.sync_message)

    try:
        audit = store.create_installation(
            homeowner_phone="+4915199887766",
            homeowner_name="Erika Mustermann",
            address="Musterstraße 42, 10437 Berlin",
            property_metadata=PropertyMetadata(
                status="ready",
                roof=RoofAnalysis(estimated_pv_capacity_kwp=11.4, true_roof_area_m2=88.0, roof_pitch_deg=35.0),
                solar=SolarPotential(estimated_annual_generation_kwh=11200.0),
            ),
        )
        # Verify OLAP row strictly omits street address, phone, and homeowner name
        row = audit_to_olap_row(audit)
        row_str = " ".join(str(x) for x in row)
        assert "10437" in row_str
        assert "Berlin" in row_str
        assert "Musterstraße" not in row_str
        assert "Mustermann" not in row_str
        assert "99887766" not in row_str

        store.save_installation_state(
            audit_id=audit.audit_id,
            status="submitted",
            flags=[
                Flag(
                    flag_id="flag_asbestos_roof",
                    level="high",
                    text="Corrugated panels observed; call +49 151 99887766",
                    needs_site_visit=True,
                )
            ],
        )
        store.add_message(
            ChatMessage(
                message_id="msg_olap_1",
                thread_id=audit.thread_id,
                audit_id=audit.audit_id,
                sender=MessageSender(role="homeowner", name="Erika"),
                text="Here is my roof photo",
            )
        )

        assert olap.flush(timeout_s=3.0) is True
        st = olap.status()
        assert st["audits_synced"] >= 2
        assert st["flags_synced"] >= 1
        assert st["messages_synced"] >= 1
        assert st["last_error"] is None

        # Check PII masking in replicated rsc_flags rows
        flag_inserts = [rows for tbl, rows, _ in inserts if tbl == "rsc_flags"]
        assert flag_inserts
        assert "[REDACTED_PHONE]" in flag_inserts[0][0][4]
        assert "99887766" not in flag_inserts[0][0][4]

        # Query fleet analytics via ClickHouse SQL mock
        fleet = olap.query_fleet_analytics(store)
        assert fleet["source"] == "clickhouse_sql"
        assert fleet["totals"]["total_audits"] == 1
        assert fleet["totals"]["total_pv_kwp"] == 11.4
        assert fleet["top_flags"][0]["flag_id"] == "flag_asbestos_roof"

        # Backfill existing SQLite data cleanly
        bf = olap.backfill_from_sqlite(store)
        assert bf["ok"] is True
        assert bf["backfilled"]["audits"] == 1
        assert bf["backfilled"]["flags"] == 1
        assert bf["backfilled"]["messages"] == 1
    finally:
        olap.close()
        store.close()

    assert any("CREATE TABLE IF NOT EXISTS rsc_audits" in d for d in ddl_calls)
    assert any("CREATE TABLE IF NOT EXISTS rsc_flags" in d for d in ddl_calls)
    assert any("CREATE TABLE IF NOT EXISTS rsc_messages" in d for d in ddl_calls)


def test_pytest_collection_guard_and_extended_observability_metrics() -> None:
    """Verify pytest module detection blocks live ClickHouse export even without PYTEST_CURRENT_TEST,
    and verify cost, vision defects, property intel, 3DGS, verify, media, and audit lifecycle metrics.
    """
    import os

    old_current = os.environ.pop("PYTEST_CURRENT_TEST", None)
    old_allow = os.environ.pop("RSC_TELEMETRY_ALLOW_IN_TESTS", None)
    try:
        cfg = telemetry.resolve_telemetry_config()
        assert cfg.enabled is False
        assert cfg.disabled_reason == "disabled_in_pytest"
    finally:
        if old_current is not None:
            os.environ["PYTEST_CURRENT_TEST"] = old_current
        if old_allow is not None:
            os.environ["RSC_TELEMETRY_ALLOW_IN_TESTS"] = old_allow

    telemetry.reset_analytics_mirror()

    telemetry.record_llm_metrics(
        model="gemini-3.8-flash",
        operation="PointExtractionOut",
        duration_ms=410.0,
        status="ok",
        input_tokens=10_000,
        output_tokens=2_000,
    )
    telemetry.record_vision_metrics(
        point_id="pv_meter_cabinet",
        duration_ms=22.0,
        cached=False,
        clear=False,
        on_target=False,
        short_circuit=True,
        issues=["too_dark", "blurry"],
    )
    telemetry.record_voice_metrics(
        operation="stt",
        provider="gradium",
        duration_ms=340.0,
        status="ok",
        audio_duration_s=12.5,
    )
    telemetry.record_property_intel_metrics(
        status="ready",
        duration_ms=890.0,
        data_sources=["osm_nominatim", "berlin_alkis", "germany_lod2_3d_roof", "eu_jrc_pvgis_v5_3"],
        error_sources=[],
        audit_id="aud_obs_1",
        estimated_pv_kwp=14.2,
        pitch_assumed=False,
    )
    telemetry.record_scene3d_metrics(
        event="completed",
        execution_mode="local_demo",
        audit_id="aud_obs_1",
        job_id="s3d_1",
        preset="fast",
        duration_ms=2450.0,
        gaussian_count=42_000,
        file_size_bytes=512_000,
    )
    telemetry.record_verify_metrics(
        operation="start",
        duration_ms=215.0,
        status="ok",
        http_status=202,
    )
    telemetry.record_media_upload_metrics(
        kind="image",
        size_bytes=204_800,
        audit_id="aud_obs_1",
        uploaded_by="homeowner",
    )
    telemetry.record_audit_lifecycle_event(
        "flag_dismissed",
        audit_id="aud_obs_1",
        flag_id="flag_roof_obstacles",
    )
    telemetry.record_audit_lifecycle_event(
        "audit_decision_submitted",
        audit_id="aud_obs_1",
        choice="approve",
        decision_age_s=185.0,
    )
    telemetry.record_ws_presence_metrics(connected=True, active_count=3)

    snap = telemetry.get_telemetry_overview()["metrics"]
    assert snap["llm"]["estimated_cost_eur"] > 0
    assert snap["vision"]["short_circuits"] == 1
    assert snap["vision"]["issues_by_type"]["too_dark"] == 1
    assert snap["vision"]["issues_by_type"]["blurry"] == 1
    assert snap["voice"]["stt_audio_seconds_total"] == 12.5
    assert snap["voice"]["estimated_cost_eur"] > 0
    assert snap["property_intel"]["enrich_total"] == 1
    assert snap["property_intel"]["sources_hit"]["germany_lod2_3d_roof"] == 1
    assert snap["scene3d"]["events"]["completed"] == 1
    assert snap["verify"]["calls_total"] == 1
    assert snap["operations"]["flags_dismissed"] == 1
    assert snap["operations"]["decisions_by_choice"]["approve"] == 1
    assert snap["operations"]["decision_age_p50_s"] == 185.0
    assert snap["operations"]["media_bytes_total"] == 204_800
    assert snap["operations"]["ws_active_homeowners"] == 3


def test_clickhouse_batch_writer_writes_ai_metrics_and_flag_dismissal_tombstone() -> None:
    from app.services.clickhouse_olap import ClickHouseOLAPSync

    commands: list[str] = []
    inserts: list[tuple[str, list[list[Any]], list[str]]] = []

    class _FakeClient:
        def command(self, sql: str) -> None:
            commands.append(sql)

        def insert(self, table: str, rows: list[list[Any]], column_names: list[str]) -> None:
            inserts.append((table, list(rows), list(column_names)))

        def close(self) -> None:
            pass

    cfg = telemetry.TelemetryConfig(
        enabled=True,
        disabled_reason=None,
        service_name="test-svc",
        service_version="0.2.0",
        environment="test",
        otlp_endpoint=None,
        otlp_headers={},
        sql_host="example.clickhouse.cloud",
        sql_port=8443,
        sql_secure=True,
        sql_user="default",
        sql_password="secret",
        sql_database="default",
    )

    writer = telemetry._ClickHouseBatchWriter(
        cfg,
        batch_size=2,
        flush_interval_s=5.0,
        client_factory=lambda _c: _FakeClient(),
    )
    try:
        assert writer.enqueue_ai_metric(
            subsystem="llm",
            provider="gemini",
            operation="PointExtractionOut",
            model="gemini-3.8-flash",
            status="ok",
            duration_ms=420.0,
            input_tokens=1500,
            output_tokens=200,
            estimated_cost_eur=0.00023,
            audit_id="aud_m1",
        )
        assert writer.flush(timeout_s=2.0) is True
        assert writer.stats()["ai_metrics_written"] == 1
    finally:
        writer.close()

    assert any("CREATE TABLE IF NOT EXISTS rsc_ai_metrics" in c for c in commands)
    assert any(tbl == "rsc_ai_metrics" for tbl, _, _ in inserts)

    # Also test dismissed flag tombstone in ClickHouseOLAPSync
    olap_inserts: list[tuple[str, list[list[Any]], list[str]]] = []

    class _FakeOlap:
        def command(self, _sql: str) -> None:
            pass

        def insert(self, table: str, rows: list[list[Any]], column_names: list[str]) -> None:
            olap_inserts.append((table, list(rows), list(column_names)))

        def close(self) -> None:
            pass

    olap = ClickHouseOLAPSync(
        config=cfg,
        batch_size=1,
        flush_interval_s=5.0,
        client_factory=lambda _c: _FakeOlap(),
    )
    try:
        olap.sync_flag_dismissed(
            audit_id="aud_d1",
            flag_id="flag_old_meter_cabinet",
            level="high",
            address="Musterstr. 1, 10115 Berlin",
        )
        assert olap.flush(timeout_s=2.0) is True
    finally:
        olap.close()

    flag_batches = [(rows, cols) for tbl, rows, cols in olap_inserts if tbl == "rsc_flags"]
    assert flag_batches
    rows, cols = flag_batches[0]
    assert "is_active" in cols
    assert rows[0][cols.index("is_active")] == 0
    assert rows[0][cols.index("flag_id")] == "flag_old_meter_cabinet"


def test_resolve_telemetry_config_blocks_pytest_even_without_current_test_env(
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv(
        "CLICKHOUSE_HOST",
        "https://saok5r92aj.otel.us-east-2.aws.clickhouse.cloud:4318/",
    )
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("RSC_TELEMETRY_ALLOW_IN_TESTS", raising=False)

    # `pytest` is in sys.modules during collection and execution, preventing import-time leaks
    cfg = telemetry.resolve_telemetry_config()
    assert cfg.enabled is False
    assert cfg.disabled_reason == "disabled_in_pytest"


def test_expanded_observability_recorders_and_ai_metrics_batch_writer() -> None:
    telemetry.reset_analytics_mirror()

    telemetry.record_llm_metrics(
        model="gemini-3.8-flash",
        operation="PointExtractionOut",
        duration_ms=420.0,
        status="ok",
        input_tokens=10_000,
        output_tokens=1_000,
    )
    telemetry.record_vision_metrics(
        point_id="pv_meter_cabinet",
        duration_ms=28.0,
        cached=False,
        clear=False,
        on_target=False,
        short_circuit=True,
        issues=["too_dark", "blurry"],
    )
    telemetry.record_voice_metrics(
        operation="stt",
        provider="gradium",
        duration_ms=480.0,
        status="ok",
        audio_duration_s=12.5,
    )
    telemetry.record_property_intel_metrics(
        status="ready",
        duration_ms=1320.0,
        data_sources=["osm_nominatim", "berlin_alkis", "eu_jrc_pvgis_v5_3"],
        error_sources=[],
        audit_id="aud_obs_1",
        estimated_pv_kwp=12.4,
        pitch_assumed=False,
    )
    telemetry.record_scene3d_metrics(
        event="completed",
        execution_mode="local_demo",
        audit_id="aud_obs_1",
        job_id="s3d_1",
        preset="fast",
        duration_ms=2450.0,
        gaussian_count=125000,
        file_size_bytes=2_500_000,
    )
    telemetry.record_verify_metrics(
        operation="start",
        duration_ms=215.0,
        status="ok",
        http_status=202,
    )
    telemetry.record_media_upload_metrics(
        kind="image",
        size_bytes=524288,
        audit_id="aud_obs_1",
        uploaded_by="homeowner",
    )
    telemetry.record_audit_lifecycle_event(
        "flag_dismissed",
        audit_id="aud_obs_1",
        flag_id="flag_roof_obstacles",
    )
    telemetry.record_audit_lifecycle_event(
        "audit_decision_submitted",
        audit_id="aud_obs_1",
        choice="approve",
        decision_age_s=185.0,
    )
    telemetry.record_ws_presence_metrics(connected=True, active_count=3)

    m = telemetry.get_telemetry_overview()["metrics"]
    assert m["llm"]["estimated_cost_eur"] > 0
    assert m["vision"]["short_circuits"] == 1
    assert m["vision"]["issues_by_type"]["too_dark"] == 1
    assert m["voice"]["stt_audio_seconds_total"] == 12.5
    assert m["voice"]["estimated_cost_eur"] > 0
    assert m["property_intel"]["enrich_total"] == 1
    assert m["property_intel"]["sources_hit"]["berlin_alkis"] == 1
    assert m["scene3d"]["events"]["completed"] == 1
    assert m["verify"]["calls_total"] == 1
    assert m["operations"]["flags_dismissed"] == 1
    assert m["operations"]["decisions_by_choice"]["approve"] == 1
    assert m["operations"]["decision_age_p50_s"] == 185.0
    assert m["operations"]["media_bytes_total"] == 524288
    assert m["operations"]["ws_active_homeowners"] == 3

    # Verify _ClickHouseBatchWriter persists `rsc_ai_metrics` rows cleanly
    inserts: list[tuple[str, list[list[Any]], list[str]]] = []

    class _FakeMetricsClient:
        def command(self, _sql: str) -> None:
            pass

        def insert(self, table: str, rows: list[list[Any]], column_names: list[str]) -> None:
            inserts.append((table, list(rows), list(column_names)))

        def close(self) -> None:
            pass

    cfg = telemetry.TelemetryConfig(
        enabled=True,
        disabled_reason=None,
        service_name="test-svc",
        service_version="0.2.0",
        environment="test",
        otlp_endpoint=None,
        otlp_headers={},
        sql_host="example.clickhouse.cloud",
        sql_port=8443,
        sql_secure=True,
        sql_user="default",
        sql_password="secret",
        sql_database="default",
    )
    writer = telemetry._ClickHouseBatchWriter(
        cfg,
        batch_size=2,
        flush_interval_s=5.0,
        client_factory=lambda _c: _FakeMetricsClient(),
    )
    try:
        assert writer.enqueue_ai_metric(
            subsystem="llm",
            provider="gemini",
            operation="PointExtractionOut",
            model="gemini-3.8-flash",
            status="ok",
            duration_ms=410.0,
            input_tokens=5000,
            output_tokens=500,
            estimated_cost_eur=0.0007,
            audit_id="aud_obs_1",
        )
        assert writer.flush(timeout_s=2.0) is True
        assert writer.stats()["ai_metrics_written"] == 1
    finally:
        writer.close()

    assert any(tbl == "rsc_ai_metrics" for tbl, _, _ in inserts)


def test_olap_sync_flag_dismissed_writes_inactive_tombstone() -> None:
    from app.services.clickhouse_olap import ClickHouseOLAPSync

    inserts: list[tuple[str, list[list[Any]], list[str]]] = []

    class _FakeClient:
        def command(self, _sql: str) -> None:
            pass

        def insert(self, table: str, rows: list[list[Any]], column_names: list[str]) -> None:
            inserts.append((table, list(rows), list(column_names)))

        def close(self) -> None:
            pass

    cfg = telemetry.TelemetryConfig(
        enabled=True,
        disabled_reason=None,
        service_name="test-olap",
        service_version="0.2.0",
        environment="test",
        otlp_endpoint=None,
        otlp_headers={},
        sql_host="example.clickhouse.cloud",
        sql_port=8443,
        sql_secure=True,
        sql_user="default",
        sql_password="secret",
        sql_database="default",
    )
    olap = ClickHouseOLAPSync(
        config=cfg,
        batch_size=1,
        flush_interval_s=5.0,
        client_factory=lambda _c: _FakeClient(),
    )
    try:
        olap.sync_flag_dismissed(
            audit_id="aud_tomb_1",
            flag_id="flag_roof_obstacles",
            level="low",
            address="Musterstraße 1, 10115 Berlin",
        )
        assert olap.flush(timeout_s=2.0) is True
    finally:
        olap.close()

    flag_batches = [(rows, cols) for tbl, rows, cols in inserts if tbl == "rsc_flags"]
    assert flag_batches
    rows, cols = flag_batches[0]
    assert "is_active" in cols
    active_idx = cols.index("is_active")
    assert rows[0][active_idx] == 0
    assert "Musterstraße" not in " ".join(str(x) for x in rows[0])


def test_resolve_telemetry_config_detects_langfuse_otlp_and_basic_auth(monkeypatch: Any) -> None:
    import base64

    monkeypatch.delenv("CLICKHOUSE_HOST", raising=False)
    monkeypatch.delenv("CLICKHOUSE_SQL_HOST", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com/")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-secret")
    monkeypatch.setenv("RSC_TELEMETRY_ALLOW_IN_TESTS", "1")

    cfg = telemetry.resolve_telemetry_config()
    assert cfg.enabled is True
    assert cfg.langfuse_otlp_endpoint == "https://cloud.langfuse.com/api/public/otel"
    expected_basic = base64.b64encode(b"pk-lf-test:sk-lf-secret").decode("ascii")
    assert cfg.langfuse_otlp_headers == {"Authorization": f"Basic {expected_basic}"}
