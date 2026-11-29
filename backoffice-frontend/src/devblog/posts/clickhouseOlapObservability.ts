import type { DevBlogPost } from '../types'

export const clickhouseOlapObservabilityPost: DevBlogPost = {
  slug: 'hybrid-oltp-clickhouse-olap-and-live-observability',
  title: 'Hybrid SQLite → ClickHouse OLAP Replication, Security Telemetry & Live Eval Panel',
  date: '2026-11-29',
  summary:
    'Replicating PII-free audit, flag, and message snapshots from SQLite into ClickHouse Cloud ReplacingMergeTree tables, emitting HttpOnly auth security telemetry, and streaming live fleet analytics into /office/eval.',
  tags: ['observability', 'clickhouse', 'security'],
  readingTimeMinutes: 6,
  coverScreenshot: {
    src: '/devblog/screenshots/eval-clickhouse-telemetry.png',
    alt: 'Live ClickHouse Telemetry Panel and AI Quality Evaluations dashboard',
    caption:
      'The upgraded /office/eval view embedding ClickHouseTelemetryPanel with real-time observability metrics, fleet solar/risk analytics, OTLP flush, and SQL backfill controls.',
    routeHint: '/office/eval',
  },
  relatedFiles: [
    'backend/app/services/clickhouse_olap.py',
    'backend/app/routes/telemetry.py',
    'backend/app/routes/auth.py',
    'backend/app/telemetry.py',
    'backoffice-frontend/src/office/ClickHouseTelemetryPanel.tsx',
    'backoffice-frontend/src/api/telemetryClient.ts',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'The first telemetry pass exported OpenTelemetry spans over OTLP/HTTP while leaving ClickHouse SQL analytics inactive and serving static build-time fixtures in `EvalPage.tsx`. That gave trace-level visibility into individual LLM calls, but engineers still could not answer fleet-level operational questions: total estimated PV capacity across cities, high-severity flag distribution, token spend, or auth rate-limit spikes.',
      },
      {
        type: 'paragraph',
        text: 'At the same time, keeping transactional site-check state in SQLite (`state/app.db`) is ideal for fast local writes and session locks, whereas querying wide aggregations over JSON blobs in SQLite does not scale. Separately, auth sessions previously relied solely on `localStorage` bearer tokens, which forced WebSocket and media URLs to pass `?token=` query strings and left failed OTP verifications invisible to security monitoring.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'Commits `a8c35df` and `b4b0249` chose a **Hybrid OLTP → OLAP ("Option A")** architecture instead of migrating transactional state away from SQLite. SQLite remains the low-latency source of truth for auth, sessions, and live chat, while `ClickHouseOLAPSync` (`backend/app/services/clickhouse_olap.py`) continuously replicates strictly PII-free rows into ClickHouse Cloud on a background daemon thread.',
      },
      {
        type: 'bullets',
        items: [
          '**ReplacingMergeTree for mutable domain state:** Audits and flags mutate as homeowners answer steps or installers dismiss flags. Modeling `rsc_audits` (`ORDER BY audit_id`) and `rsc_flags` (`ORDER BY (audit_id, flag_id)`) with `ReplacingMergeTree(updated_at)` allows idempotent append-only upserts and clean full backfills (`POST /api/v1/telemetry/backfill`) without `ALTER TABLE UPDATE` overhead, while immutable message metadata lands in monthly-partitioned `MergeTree` (`rsc_messages`).',
          '**Structural PII stripping before enqueue:** Rather than relying only on regex scrubbing, `audit_to_olap_row` never copies street addresses, house numbers, homeowner names, or phone numbers — `_extract_postal_and_city` retains only 5-digit postal code and city, and `message_to_olap_row` records only `sender_role`, `point_id`, attachment booleans, and `len(msg.text)`.',
          '**Non-blocking bounded queue:** `sync_audit` and `sync_message` use `queue.Queue(maxsize=8192)` with `put_nowait`, dropping analytics rows under extreme backpressure rather than ever stalling a live homeowner turn.',
          '**Auth cookie upgrade + security telemetry:** In the same release, `backend/app/routes/auth.py` added `_set_session_cookie` (`HttpOnly`, `SameSite=Lax`, `Secure` on HTTPS), auto-upgrades legacy Bearer sessions inside `/api/v1/auth/me`, and emits `emit_security_event` records (`auth.otp_started`, `auth.otp_rate_limited`, `auth.otp_verify_failed`, `auth.otp_verify_success`, `auth.logout`).',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'hybrid-olap-flow',
          title: 'Hybrid SQLite OLTP → ClickHouse Cloud OLAP & Auth Telemetry Flow',
          caption:
            'Transactional writes commit to SQLite while PII-stripped audit/flag/message facts and HttpOnly auth security events stream asynchronously to ClickHouse Cloud and hydrate /office/eval.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'oltp',
              label: 'SQLite OLTP Store',
              sublabel: 'audits, auth, messages',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'strip',
              label: 'PII-Free Projection',
              sublabel: 'postal+city / mask_pii()',
              col: 1,
              row: 0,
              tone: 'rose',
            },
            {
              id: 'queue',
              label: 'Daemon Batch Queue',
              sublabel: 'ClickHouseOLAPSync (8192)',
              col: 2,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'tables',
              label: 'ClickHouse OLAP',
              sublabel: 'rsc_audits / flags / msgs',
              col: 3,
              row: 0,
              tone: 'emerald',
            },
            {
              id: 'auth',
              label: 'Auth + HttpOnly Cookie',
              sublabel: '_set_session_cookie()',
              col: 0,
              row: 1,
              tone: 'indigo',
            },
            {
              id: 'sec',
              label: 'Security & OTel Spans',
              sublabel: 'emit_security_event()',
              col: 2,
              row: 1,
              tone: 'amber',
            },
            {
              id: 'api',
              label: '/api/v1/telemetry/*',
              sublabel: 'overview, fleet, backfill',
              col: 3,
              row: 1,
              tone: 'sky',
            },
            {
              id: 'panel',
              label: 'ClickHouseTelemetryPanel',
              sublabel: '/office/eval (15s poll)',
              col: 3,
              row: 2,
              tone: 'emerald',
              shape: 'pill',
            },
          ],
          edges: [
            { from: 'oltp', to: 'strip', tone: 'slate' },
            { from: 'strip', to: 'queue', tone: 'rose' },
            { from: 'queue', to: 'tables', label: '2s / 50 rows', tone: 'emerald' },
            { from: 'auth', to: 'sec', tone: 'indigo' },
            { from: 'sec', to: 'tables', label: 'OTLP + SQL', tone: 'amber' },
            { from: 'tables', to: 'api', tone: 'emerald' },
            { from: 'api', to: 'panel', tone: 'emerald' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'Schema initialization in `backend/app/services/clickhouse_olap.py` lazily creates three ClickHouse tables on first connection (`_ensure_tables`), pairing `LowCardinality(String)` columns for enum/city fields with `ReplacingMergeTree(updated_at)` for deduplicated latest-state fleet queries:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/services/clickhouse_olap.py',
          code: `def sync_audit(self, audit: AuditDetail) -> None:
    """Enqueue a PII-masked audit snapshot + its risk flags for ClickHouse replication."""
    if not self.is_sql_active or self._stop_event.is_set():
        return
    try:
        self._queue.put_nowait(("rsc_audits", audit_to_olap_row(audit)))
        for frow in audit_to_flag_rows(audit):
            self._queue.put_nowait(("rsc_flags", frow))
    except queue.Full:
        pass`,
        },
      },
      {
        type: 'paragraph',
        text: 'Four new authenticated endpoints in `backend/app/routes/telemetry.py` expose the pipeline to the backoffice: `GET /api/v1/telemetry/overview` (latencies, token totals, security counters), `GET /api/v1/telemetry/fleet` (ClickHouse OLAP aggregations with automatic local fallback), `POST /api/v1/telemetry/backfill` (bulk SQLite-to-ClickHouse sync, also runnable via `backend/scripts/backfill_clickhouse.py`), `POST /api/v1/telemetry/flush`, and `GET /api/v1/eval/latest` (serving `eval/results/latest.json` live instead of only bundled fixtures).',
      },
      {
        type: 'paragraph',
        text: 'On the frontend, `ClickHouseTelemetryPanel.tsx` polls `fetchTelemetryOverview` and `fetchFleetAnalytics` every 15 seconds inside `EvalPage.tsx`, exposing one-click **Flush** and **Backfill** actions alongside connection status badges (`ClickHouse SQL + OTLP Live`, `ClickHouse Cloud OTLP Live`, or `Mock Telemetry Snapshot`). Meanwhile, `backend/app/routes/auth.py` issues an `HttpOnly; SameSite=Lax` cookie on OTP verification and `/me` refresh:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/routes/auth.py',
          code: `def _set_session_cookie(
    response: Response,
    request: Request,
    raw_token: str,
    max_age_seconds: int,
) -> None:
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=raw_token,
        max_age=max(60, max_age_seconds),
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )`,
        },
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/eval-clickhouse-telemetry.png',
          alt: 'ClickHouseTelemetryPanel live observability card rendered above evaluation KPIs on /office/eval',
          caption:
            'ClickHouseTelemetryPanel inside /office/eval showing live observability metrics, fleet PV/risk rollups, and manual Flush/Backfill triggers.',
          routeHint: '/office/eval',
        },
      },
      {
        type: 'callout',
        tone: 'info',
        title: 'Limitations & Next Steps',
        text: 'Because `ClickHouseOLAPSync` buffers rows in an in-process queue, an abrupt process crash before `close()` flushes can drop up to 2 seconds of OLAP deltas until the next backfill runs. Replacing in-memory queuing with a SQLite outbox watermark table would guarantee at-least-once OLAP delivery across restarts.',
      },
    ],
  },
}
