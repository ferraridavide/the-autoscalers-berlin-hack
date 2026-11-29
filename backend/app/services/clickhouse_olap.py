"""Hybrid OLTP -> ClickHouse OLAP sync & fleet analytics service (Option A).

Keeps SQLite as the transactional store for auth, sessions, and live chat while
continuously replicating PII-masked domain snapshots (`rsc_audits`, `rsc_flags`,
`rsc_messages`) into ClickHouse Cloud (`ReplacingMergeTree` / `MergeTree`) for
real-time fleet-wide solar, risk, and operations analytics.
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from app.models import AuditDetail, ChatMessage
from app.store.database import SQLiteStore, compute_flags_summary
from app.telemetry import TelemetryConfig, mask_pii, resolve_telemetry_config

logger = logging.getLogger("app.services.clickhouse_olap")

_POSTAL_CITY_RE = re.compile(r"\b(\d{5})\s+([A-Za-zÄÖÜäöüß\- ]{2,40})")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _extract_postal_and_city(address: str | None) -> tuple[str, str]:
    """Extract coarse postal code & city only (never street address or house number)."""
    if not address:
        return "", ""
    m = _POSTAL_CITY_RE.search(address)
    if m:
        return m.group(1).strip(), m.group(2).strip().rstrip(",")
    parts = [p.strip() for p in address.split(",") if p.strip()]
    if len(parts) >= 2:
        tail = parts[-1]
        tokens = tail.split()
        if tokens and tokens[0].isdigit() and len(tokens[0]) == 5:
            return tokens[0], " ".join(tokens[1:])
        return "", tail[:40]
    return "", ""


def _dt_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def audit_to_olap_row(audit: AuditDetail) -> list[Any]:
    """Convert an AuditDetail into a strictly PII-free ClickHouse `rsc_audits` row."""
    postal, city = _extract_postal_and_city(audit.address)
    summary = audit.session.checklist_summary
    flags_sum = compute_flags_summary(audit.flags)
    roof = audit.property_metadata.roof if audit.property_metadata else None
    solar = audit.property_metadata.solar if audit.property_metadata else None
    property_status = str(audit.property_metadata.status) if audit.property_metadata else "none"
    decision_choice = audit.decision.choice if audit.decision else ""
    return [
        audit.audit_id,
        str(audit.mode),
        str(audit.status),
        city,
        postal,
        int(summary.total_points),
        int(summary.completed_points),
        int(summary.needs_more_points),
        int(summary.conflict_points),
        int(summary.skipped_points),
        int(summary.pending_retakes),
        int(flags_sum.high),
        int(flags_sum.medium),
        int(flags_sum.low),
        1 if flags_sum.needs_site_visit else 0,
        float(roof.estimated_pv_capacity_kwp or 0.0) if roof else 0.0,
        float(solar.estimated_annual_generation_kwh or 0.0) if solar else 0.0,
        float(roof.true_roof_area_m2 or 0.0) if roof else 0.0,
        float(roof.roof_pitch_deg or 0.0) if roof else 0.0,
        property_status,
        str(decision_choice),
        int(audit.session.version),
        _dt_utc(audit.created_at),
        _dt_utc(audit.updated_at),
    ]


def audit_to_flag_rows(audit: AuditDetail) -> list[list[Any]]:
    """Convert an AuditDetail's flags into PII-masked `rsc_flags` rows."""
    _postal, city = _extract_postal_and_city(audit.address)
    updated_at = _dt_utc(audit.updated_at)
    rows: list[list[Any]] = []
    for fl in audit.flags:
        rows.append(
            [
                audit.audit_id,
                str(fl.flag_id),
                str(fl.level),
                1 if fl.needs_site_visit else 0,
                mask_pii(fl.text)[:300],
                city,
                1,
                updated_at,
            ]
        )
    return rows


def dismissed_flag_to_olap_row(
    *,
    audit_id: str,
    flag_id: str,
    level: str = "low",
    address: str | None = None,
    updated_at: datetime | None = None,
) -> list[Any]:
    """Build a ReplacingMergeTree tombstone row (`is_active = 0`) for a dismissed flag."""
    _postal, city = _extract_postal_and_city(address)
    return [
        audit_id,
        str(flag_id),
        str(level),
        0,
        "[dismissed]",
        city,
        0,
        _dt_utc(updated_at),
    ]


def message_to_olap_row(msg: ChatMessage) -> list[Any]:
    """Convert a ChatMessage into a PII-free metadata fact row for `rsc_messages`."""
    has_image = 1 if any(a.kind == "image" for a in msg.attachments) else 0
    has_audio = 1 if any(a.kind == "audio" for a in msg.attachments) else 0
    return [
        msg.message_id,
        msg.audit_id,
        str(msg.sender.role),
        str(msg.point_id or ""),
        has_image,
        has_audio,
        len(msg.text or ""),
        _dt_utc(msg.created_at),
    ]


_AUDITS_COLUMNS = [
    "audit_id",
    "mode",
    "status",
    "city",
    "postal_code",
    "total_points",
    "completed_points",
    "needs_more_points",
    "conflict_points",
    "skipped_points",
    "pending_retakes",
    "high_flags",
    "medium_flags",
    "low_flags",
    "needs_site_visit",
    "estimated_pv_kwp",
    "estimated_annual_kwh",
    "true_roof_area_m2",
    "roof_pitch_deg",
    "property_status",
    "decision_choice",
    "session_version",
    "created_at",
    "updated_at",
]

_FLAGS_COLUMNS = [
    "audit_id",
    "flag_id",
    "level",
    "needs_site_visit",
    "text",
    "city",
    "is_active",
    "updated_at",
]

_MESSAGES_COLUMNS = [
    "message_id",
    "audit_id",
    "sender_role",
    "point_id",
    "has_image",
    "has_audio",
    "text_chars",
    "created_at",
]

_DDL_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS rsc_audits (
        audit_id String,
        mode LowCardinality(String),
        status LowCardinality(String),
        city LowCardinality(String),
        postal_code String,
        total_points UInt16,
        completed_points UInt16,
        needs_more_points UInt16,
        conflict_points UInt16,
        skipped_points UInt16,
        pending_retakes UInt16,
        high_flags UInt16,
        medium_flags UInt16,
        low_flags UInt16,
        needs_site_visit UInt8,
        estimated_pv_kwp Float32,
        estimated_annual_kwh Float32,
        true_roof_area_m2 Float32,
        roof_pitch_deg Float32,
        property_status LowCardinality(String) DEFAULT 'none',
        decision_choice LowCardinality(String),
        session_version UInt32,
        created_at DateTime64(3, 'UTC'),
        updated_at DateTime64(3, 'UTC')
    ) ENGINE = ReplacingMergeTree(updated_at)
    ORDER BY (audit_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS rsc_flags (
        audit_id String,
        flag_id LowCardinality(String),
        level LowCardinality(String),
        needs_site_visit UInt8,
        text String,
        city LowCardinality(String),
        is_active UInt8 DEFAULT 1,
        updated_at DateTime64(3, 'UTC')
    ) ENGINE = ReplacingMergeTree(updated_at)
    ORDER BY (audit_id, flag_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS rsc_messages (
        message_id String,
        audit_id String,
        sender_role LowCardinality(String),
        point_id LowCardinality(String),
        has_image UInt8,
        has_audio UInt8,
        text_chars UInt32,
        created_at DateTime64(3, 'UTC')
    ) ENGINE = MergeTree()
    PARTITION BY toYYYYMM(created_at)
    ORDER BY (audit_id, created_at, message_id)
    """,
)

_SCHEMA_MIGRATIONS = (
    "ALTER TABLE rsc_audits ADD COLUMN IF NOT EXISTS property_status LowCardinality(String) DEFAULT 'none'",
    "ALTER TABLE rsc_flags ADD COLUMN IF NOT EXISTS is_active UInt8 DEFAULT 1",
)


class ClickHouseOLAPSync:
    """Non-blocking background replicator & fleet analytics reader for ClickHouse Cloud SQL."""

    def __init__(
        self,
        *,
        config: TelemetryConfig | None = None,
        batch_size: int = 50,
        flush_interval_s: float = 2.0,
        client_factory: Any | None = None,
    ) -> None:
        self._cfg = config or resolve_telemetry_config()
        self._batch_size = max(1, batch_size)
        self._flush_interval_s = max(0.2, flush_interval_s)
        self._client_factory = client_factory
        self._queue: queue.Queue[tuple[str, list[Any]] | None] = queue.Queue(maxsize=8192)
        self._stop_event = threading.Event()
        self._flush_event = threading.Event()
        self._flush_done = threading.Event()
        self._client: Any = None
        self._tables_ready: bool = False
        self.audits_synced: int = 0
        self.flags_synced: int = 0
        self.messages_synced: int = 0
        self.last_sync_at: str | None = None
        self.last_error: str | None = None
        self._thread: threading.Thread | None = None

        if self.is_sql_active:
            self._thread = threading.Thread(
                target=self._run, name="clickhouse-olap-sync", daemon=True
            )
            self._thread.start()

    @property
    def is_sql_active(self) -> bool:
        return bool(self._cfg.enabled and self._cfg.sql_host)

    def _build_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory(self._cfg)
        import clickhouse_connect  # type: ignore

        return clickhouse_connect.get_client(
            host=self._cfg.sql_host,
            port=self._cfg.sql_port,
            username=self._cfg.sql_user,
            password=self._cfg.sql_password,
            database=self._cfg.sql_database,
            secure=self._cfg.sql_secure,
            connect_timeout=3,
            send_receive_timeout=6,
            query_retries=1,
        )

    def _ensure_tables(self, client: Any) -> None:
        if self._tables_ready:
            return
        for ddl in _DDL_STATEMENTS:
            client.command(ddl)
        for migration in _SCHEMA_MIGRATIONS:
            try:
                client.command(migration)
            except Exception:
                pass
        self._tables_ready = True

    def sync_audit(self, audit: AuditDetail) -> None:
        """Enqueue a PII-masked audit snapshot + its risk flags for ClickHouse replication."""
        if not self.is_sql_active or self._stop_event.is_set():
            return
        try:
            self._queue.put_nowait(("rsc_audits", audit_to_olap_row(audit)))
            for frow in audit_to_flag_rows(audit):
                self._queue.put_nowait(("rsc_flags", frow))
        except queue.Full:
            pass

    def sync_flag_dismissed(
        self,
        *,
        audit_id: str,
        flag_id: str,
        level: str = "low",
        address: str | None = None,
    ) -> None:
        """Enqueue a ReplacingMergeTree tombstone (`is_active = 0`) when a flag is dismissed."""
        if not self.is_sql_active or self._stop_event.is_set():
            return
        try:
            self._queue.put_nowait(
                (
                    "rsc_flags",
                    dismissed_flag_to_olap_row(
                        audit_id=audit_id,
                        flag_id=flag_id,
                        level=level,
                        address=address,
                    ),
                )
            )
        except queue.Full:
            pass

    def sync_message(self, msg: ChatMessage) -> None:
        """Enqueue a PII-free message activity fact for ClickHouse replication."""
        if not self.is_sql_active or self._stop_event.is_set():
            return
        try:
            self._queue.put_nowait(("rsc_messages", message_to_olap_row(msg)))
        except queue.Full:
            pass

    def flush(self, timeout_s: float = 5.0) -> bool:
        if not self.is_sql_active or self._stop_event.is_set():
            return True
        self._flush_done.clear()
        self._flush_event.set()
        return self._flush_done.wait(timeout=timeout_s)

    def close(self, timeout_s: float = 3.0) -> None:
        if self._stop_event.is_set():
            return
        self._stop_event.set()
        if self._thread is not None:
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

    def _flush_buckets(self, buckets: dict[str, list[list[Any]]]) -> None:
        if not any(buckets.values()):
            return
        try:
            if self._client is None:
                self._client = self._build_client()
            self._ensure_tables(self._client)
            col_map = {
                "rsc_audits": _AUDITS_COLUMNS,
                "rsc_flags": _FLAGS_COLUMNS,
                "rsc_messages": _MESSAGES_COLUMNS,
            }
            for table, rows in buckets.items():
                if not rows:
                    continue
                self._client.insert(table, rows, column_names=col_map[table])
                if table == "rsc_audits":
                    self.audits_synced += len(rows)
                elif table == "rsc_flags":
                    self.flags_synced += len(rows)
                elif table == "rsc_messages":
                    self.messages_synced += len(rows)
            self.last_sync_at = _utc_iso()
            self.last_error = None
        except Exception as exc:
            self.last_error = mask_pii(str(exc))[:240]
            logger.warning("ClickHouse OLAP sync flush failed: %s", self.last_error)
            self._client = None

    def _run(self) -> None:
        buckets: dict[str, list[list[Any]]] = {
            "rsc_audits": [],
            "rsc_flags": [],
            "rsc_messages": [],
        }
        last_flush = time.monotonic()

        def _total_rows() -> int:
            return sum(len(v) for v in buckets.values())

        while True:
            timeout = max(0.05, self._flush_interval_s - (time.monotonic() - last_flush))
            try:
                item = self._queue.get(timeout=min(timeout, 0.25))
                if item is None:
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
                while _total_rows() < self._batch_size * 4:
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

    def status(self) -> dict[str, Any]:
        return {
            "sql_configured": self.is_sql_active,
            "sql_host": self._cfg.sql_host,
            "sql_database": self._cfg.sql_database if self.is_sql_active else None,
            "tables": ["rsc_audits", "rsc_flags", "rsc_messages", "rsc_events", "rsc_ai_metrics"],
            "queued_rows": self._queue.qsize(),
            "audits_synced": self.audits_synced,
            "flags_synced": self.flags_synced,
            "messages_synced": self.messages_synced,
            "last_sync_at": self.last_sync_at,
            "last_error": self.last_error,
        }

    def backfill_from_sqlite(self, store: SQLiteStore) -> dict[str, Any]:
        """Backfill all SQLite installations, risk flags, and message facts into ClickHouse Cloud."""
        audits = store.list_all_installations_detailed()
        messages = store.list_all_messages()
        flag_count = sum(len(a.flags) for a in audits)

        if not self.is_sql_active:
            return {
                "ok": False,
                "sql_configured": False,
                "reason": "CLICKHOUSE_SQL_HOST is not configured. Set CLICKHOUSE_SQL_HOST and CLICKHOUSE_SQL_PASSWORD in .env to enable ClickHouse SQL sync.",
                "sqlite_counts": {
                    "audits": len(audits),
                    "flags": flag_count,
                    "messages": len(messages),
                },
                "status": self.status(),
            }

        for audit in audits:
            self.sync_audit(audit)
        for msg in messages:
            self.sync_message(msg)
        flushed = self.flush(timeout_s=10.0)
        return {
            "ok": bool(flushed and self.last_error is None),
            "sql_configured": True,
            "backfilled": {
                "audits": len(audits),
                "flags": flag_count,
                "messages": len(messages),
            },
            "status": self.status(),
        }

    def _query_clickhouse_fleet(self) -> dict[str, Any] | None:
        if not self.is_sql_active:
            return None
        try:
            client = self._build_client()
            try:
                self._ensure_tables(client)
                summary_rows = client.query(
                    """
                    SELECT
                        count() AS total_audits,
                        countIf(status = 'approved') AS approved_audits,
                        countIf(status = 'submitted') AS ready_for_review,
                        countIf(status IN ('in_progress', 'more_requested', 'pending_contact')) AS active_audits,
                        countIf(needs_site_visit = 1) AS site_visit_flagged,
                        round(sum(estimated_pv_kwp), 2) AS total_pv_kwp,
                        round(sum(estimated_annual_kwh) / 1000.0, 2) AS total_annual_mwh,
                        round(avgIf(completed_points / nullIf(total_points, 0), total_points > 0) * 100, 1) AS avg_completion_pct,
                        sum(pending_retakes) AS total_retakes,
                        sum(high_flags) AS total_high_flags,
                        sum(medium_flags) AS total_medium_flags,
                        sum(low_flags) AS total_low_flags
                    FROM rsc_audits FINAL
                    """
                ).result_rows

                status_rows = client.query(
                    "SELECT status, count() AS cnt FROM rsc_audits FINAL GROUP BY status ORDER BY cnt DESC"
                ).result_rows
                mode_rows = client.query(
                    "SELECT mode, count() AS cnt FROM rsc_audits FINAL GROUP BY mode ORDER BY cnt DESC"
                ).result_rows
                city_rows = client.query(
                    """
                    SELECT
                        if(city = '', 'Unknown', city) AS city_name,
                        count() AS audits,
                        round(sum(estimated_pv_kwp), 1) AS pv_kwp,
                        countIf(needs_site_visit = 1) AS site_visits
                    FROM rsc_audits FINAL
                    GROUP BY city_name
                    ORDER BY audits DESC
                    LIMIT 8
                    """
                ).result_rows
                flag_rows = client.query(
                    """
                    SELECT flag_id, level, count() AS cnt, countIf(needs_site_visit = 1) AS visit_cnt
                    FROM rsc_flags FINAL
                    WHERE is_active = 1
                    GROUP BY flag_id, level
                    ORDER BY cnt DESC
                    LIMIT 10
                    """
                ).result_rows
                msg_rows = client.query(
                    """
                    SELECT
                        uniqExact(message_id) AS total_messages,
                        uniqExactIf(message_id, has_image = 1) AS photo_messages,
                        uniqExactIf(message_id, has_audio = 1) AS voice_messages
                    FROM rsc_messages
                    """
                ).result_rows
            finally:
                client.close()

            s = summary_rows[0] if summary_rows else (0,) * 12
            m = msg_rows[0] if msg_rows else (0, 0, 0)
            total_audits = int(s[0] or 0)
            return {
                "generated_at": _utc_iso(),
                "source": "clickhouse_sql",
                "sync_status": self.status(),
                "totals": {
                    "total_audits": total_audits,
                    "approved_audits": int(s[1] or 0),
                    "ready_for_review": int(s[2] or 0),
                    "active_audits": int(s[3] or 0),
                    "site_visit_flagged": int(s[4] or 0),
                    "total_pv_kwp": float(s[5] or 0.0),
                    "total_annual_mwh": float(s[6] or 0.0),
                    "avg_completion_pct": float(s[7] or 0.0),
                    "total_retakes": int(s[8] or 0),
                    "high_flags": int(s[9] or 0),
                    "medium_flags": int(s[10] or 0),
                    "low_flags": int(s[11] or 0),
                    "total_messages": int(m[0] or 0),
                    "photo_messages": int(m[1] or 0),
                    "voice_messages": int(m[2] or 0),
                },
                "by_status": {str(r[0]): int(r[1]) for r in status_rows},
                "by_mode": {str(r[0]): int(r[1]) for r in mode_rows},
                "top_cities": [
                    {
                        "city": str(r[0]),
                        "audits": int(r[1]),
                        "pv_kwp": float(r[2] or 0.0),
                        "site_visits": int(r[3]),
                    }
                    for r in city_rows
                ],
                "top_flags": [
                    {
                        "flag_id": str(r[0]),
                        "level": str(r[1]),
                        "count": int(r[2]),
                        "site_visits": int(r[3]),
                    }
                    for r in flag_rows
                ],
            }
        except Exception as exc:
            logger.debug("ClickHouse SQL fleet analytics query failed: %s", exc)
            return None

    def query_fleet_analytics(self, store: SQLiteStore) -> dict[str, Any]:
        """Query real-time fleet analytics from ClickHouse SQL (falling back to SQLite when SQL host is unset)."""
        ch_result = self._query_clickhouse_fleet()
        if ch_result is not None and ch_result["totals"]["total_audits"] > 0:
            return ch_result

        audits = store.list_all_installations_detailed()
        messages = store.list_all_messages()

        by_status: Counter[str] = Counter()
        by_mode: Counter[str] = Counter()
        city_stats: dict[str, dict[str, Any]] = {}
        flag_stats: dict[tuple[str, str], dict[str, int]] = {}

        total_pv_kwp = 0.0
        total_annual_kwh = 0.0
        completion_ratios: list[float] = []
        total_retakes = 0
        high_flags = 0
        medium_flags = 0
        low_flags = 0
        site_visit_flagged = 0

        for audit in audits:
            by_status[str(audit.status)] += 1
            by_mode[str(audit.mode)] += 1
            summary = audit.session.checklist_summary
            if summary.total_points > 0:
                completion_ratios.append(summary.completed_points / float(summary.total_points))
            total_retakes += summary.pending_retakes

            fsum = compute_flags_summary(audit.flags)
            high_flags += fsum.high
            medium_flags += fsum.medium
            low_flags += fsum.low
            if fsum.needs_site_visit:
                site_visit_flagged += 1

            pv_kwp = float(audit.property_metadata.roof.estimated_pv_capacity_kwp or 0.0) if (audit.property_metadata and audit.property_metadata.roof) else 0.0
            ann_kwh = float(audit.property_metadata.solar.estimated_annual_generation_kwh or 0.0) if (audit.property_metadata and audit.property_metadata.solar) else 0.0
            total_pv_kwp += pv_kwp
            total_annual_kwh += ann_kwh

            _postal, city = _extract_postal_and_city(audit.address)
            city_key = city or "Unknown"
            entry = city_stats.setdefault(
                city_key, {"city": city_key, "audits": 0, "pv_kwp": 0.0, "site_visits": 0}
            )
            entry["audits"] += 1
            entry["pv_kwp"] = round(entry["pv_kwp"] + pv_kwp, 1)
            if fsum.needs_site_visit:
                entry["site_visits"] += 1

            for fl in audit.flags:
                fkey = (str(fl.flag_id), str(fl.level))
                fentry = flag_stats.setdefault(fkey, {"count": 0, "site_visits": 0})
                fentry["count"] += 1
                if fl.needs_site_visit:
                    fentry["site_visits"] += 1

        photo_messages = sum(1 for m in messages if any(a.kind == "image" for a in m.attachments))
        voice_messages = sum(1 for m in messages if any(a.kind == "audio" for a in m.attachments))

        top_cities = sorted(city_stats.values(), key=lambda x: (-x["audits"], -x["pv_kwp"]))[:8]
        top_flags = [
            {"flag_id": fid, "level": lvl, "count": st["count"], "site_visits": st["site_visits"]}
            for (fid, lvl), st in sorted(flag_stats.items(), key=lambda kv: -kv[1]["count"])[:10]
        ]

        return {
            "generated_at": _utc_iso(),
            "source": "clickhouse_sql_empty_fallback" if ch_result is not None else "sqlite_fallback",
            "sync_status": self.status(),
            "totals": {
                "total_audits": len(audits),
                "approved_audits": by_status.get("approved", 0),
                "ready_for_review": by_status.get("submitted", 0),
                "active_audits": (
                    by_status.get("in_progress", 0)
                    + by_status.get("more_requested", 0)
                    + by_status.get("pending_contact", 0)
                ),
                "site_visit_flagged": site_visit_flagged,
                "total_pv_kwp": round(total_pv_kwp, 2),
                "total_annual_mwh": round(total_annual_kwh / 1000.0, 2),
                "avg_completion_pct": round(
                    (sum(completion_ratios) / len(completion_ratios)) * 100.0, 1
                )
                if completion_ratios
                else 0.0,
                "total_retakes": total_retakes,
                "high_flags": high_flags,
                "medium_flags": medium_flags,
                "low_flags": low_flags,
                "total_messages": len(messages),
                "photo_messages": photo_messages,
                "voice_messages": voice_messages,
            },
            "by_status": dict(by_status),
            "by_mode": dict(by_mode),
            "top_cities": top_cities,
            "top_flags": top_flags,
        }
