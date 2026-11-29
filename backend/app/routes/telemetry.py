"""ClickHouse observability, OLAP fleet analytics, backfill, and evaluation benchmark routes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends

from app.deps import AppContainer, get_container, require_backoffice_user
from app.store import UserRecord
from app.telemetry import flush_telemetry, get_telemetry_overview, get_telemetry_status

router = APIRouter(tags=["telemetry"])

REPO_ROOT = Path(__file__).resolve().parents[3]
EVAL_LATEST_PATH = REPO_ROOT / "eval" / "results" / "latest.json"
FIXTURE_EVAL_PATH = REPO_ROOT / "fixtures" / "eval_latest.json"


@router.get("/api/v1/telemetry/overview")
def telemetry_overview(
    _user: UserRecord | None = Depends(require_backoffice_user),
) -> dict[str, Any]:
    """Return real-time ClickHouse observability, latency percentiles, token counts, and security telemetry."""
    return get_telemetry_overview()


@router.get("/api/v1/telemetry/fleet")
def telemetry_fleet_analytics(
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Return ClickHouse OLAP fleet analytics (PV capacity, risk flags, cities, completion rates)."""
    return container.clickhouse_olap.query_fleet_analytics(container.store)


@router.post("/api/v1/telemetry/backfill")
def telemetry_backfill_clickhouse(
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Backfill all SQLite audits, flags, and message facts into ClickHouse Cloud OLAP tables."""
    return container.clickhouse_olap.backfill_from_sqlite(container.store)


@router.post("/api/v1/telemetry/flush")
def telemetry_flush(
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Force-flush buffered OpenTelemetry spans/logs/metrics, SQL events, and OLAP sync batches."""
    flushed_otel = flush_telemetry(timeout_millis=4000)
    flushed_olap = container.clickhouse_olap.flush(timeout_s=4.0)
    return {
        "ok": bool(flushed_otel and flushed_olap),
        "connection": get_telemetry_status(),
        "olap_sync": container.clickhouse_olap.status(),
    }


@router.get("/api/v1/eval/latest")
def get_latest_eval_report(
    _user: UserRecord | None = Depends(require_backoffice_user),
) -> dict[str, Any]:
    """Serve the latest real evaluation suite results (falling back to the Phase 0 fixture)."""
    for candidate in (EVAL_LATEST_PATH, FIXTURE_EVAL_PATH):
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except Exception:
                continue
    return {
        "generated_at": "",
        "is_fixture": True,
        "point_cases": {
            "total": 0,
            "verdict_accuracy": 0.0,
            "missing_recall": 0.0,
            "retake_precision": 0.0,
            "value_accuracy": 0.0,
            "flag_recall": 0.0,
            "median_turn_seconds": 0.0,
            "failures": [],
        },
        "simulated_homeowners": {"decision_accuracy": 0.0, "runs": []},
    }
