/**
 * ClickHouse observability, security telemetry, and live eval report client.
 */

import { getStoredAuthToken, notifyUnauthorized } from './authClient'
import type { ApiMode } from './contracts'
import type { EvalResults } from '../types'
import { fixtureEvalLatest } from '../lib/fixtures'

export interface ClickHouseBatchStats {
  queued_rows: number
  rows_written: number
  batches_written: number
  dropped_rows: number
  last_error: string | null
}

export interface TelemetryConnectionStatus {
  enabled: boolean
  initialized: boolean
  service_name: string
  service_version?: string
  environment?: string
  otlp_enabled: boolean
  otlp_endpoint: string | null
  otlp_auth_configured: boolean
  signals: string[]
  sql_enabled: boolean
  sql_host: string | null
  sql_database?: string | null
  sql_batch_stats?: ClickHouseBatchStats | null
  disabled_reason: string | null
}

export interface TelemetryEventRow {
  ts: string
  event_type: string
  category: string
  audit_id: string
  point_id: string | null
  latency_ms: number | null
  outcome: string | null
  payload_preview: string
}

export interface TelemetryEvalRun {
  generated_at: string
  total_point_cases: number
  verdict_accuracy: number
  missing_recall: number
  retake_precision: number
  flag_recall: number
  decision_accuracy: number
  median_turn_seconds: number
  simulated_runs: number
}

export interface TelemetryMetricsSnapshot {
  started_at: string
  llm: {
    calls_total: number
    errors_total: number
    error_rate?: number
    input_tokens_total: number
    output_tokens_total: number
    estimated_cost_eur?: number
    p50_ms: number | null
    p95_ms: number | null
    by_model: Record<string, number>
    by_operation: Record<string, number>
  }
  vision: {
    inspections_total: number
    cache_hits: number
    cache_hit_rate: number
    clear_rate: number
    on_target_rate: number
    short_circuits?: number
    fallbacks?: number
    issues_by_type?: Record<string, number>
    p50_ms: number | null
    p95_ms: number | null
  }
  voice: {
    stt_total: number
    stt_errors: number
    stt_audio_seconds_total?: number
    stt_p50_ms: number | null
    stt_p95_ms: number | null
    tts_total: number
    tts_cached: number
    tts_errors: number
    tts_p50_ms: number | null
    tts_p95_ms: number | null
    estimated_cost_eur?: number
  }
  property_intel?: {
    enrich_total: number
    by_status: Record<string, number>
    sources_hit: Record<string, number>
    source_errors: Record<string, number>
    p50_ms: number | null
    p95_ms: number | null
  }
  scene3d?: {
    events: Record<string, number>
    by_mode: Record<string, number>
    p50_ms: number | null
    p95_ms: number | null
  }
  verify?: {
    calls_total: number
    errors_total: number
    by_operation: Record<string, number>
    p50_ms: number | null
    p95_ms: number | null
  }
  operations?: {
    audits_created: number
    decisions_by_choice: Record<string, number>
    decision_reverts: number
    flags_dismissed: number
    flags_dismissed_by_id: Record<string, number>
    item_overrides: number
    request_more_total: number
    nudges_total: number
    exports_total: number
    exports_by_channel: Record<string, number>
    media_uploads_by_kind: Record<string, number>
    media_bytes_total: number
    decision_age_p50_s: number | null
    ws_active_homeowners: number
    ws_connections_total: number
  }
  turns: {
    samples: number
    p50_ms: number | null
    p95_ms: number | null
    events_by_type: Record<string, number>
  }
  security: {
    events_total: number
    by_event: Record<string, number>
    by_outcome: Record<string, number>
    pii_redactions_total: number
    pii_redactions_by_type: Record<string, number>
  }
  eval_runs: TelemetryEvalRun[]
  recent_events: TelemetryEventRow[]
}

export interface ClickHouseAiSubsystem24h {
  calls: number
  errors: number
  cache_hits: number
  input_tokens: number
  output_tokens: number
  estimated_cost_eur: number
  p50_ms: number | null
  p95_ms: number | null
}

export interface ClickHouseSql24hSummary {
  window: string
  total_events: number
  non_test_events?: number
  security_events: number
  p50_ms: number | null
  p95_ms: number | null
  events_by_type: Record<string, number>
  ai_metrics_by_subsystem?: Record<string, ClickHouseAiSubsystem24h>
  recent_events: TelemetryEventRow[]
}

export interface TelemetryOverviewResponse {
  generated_at: string
  data_source: 'clickhouse_sql_and_otlp' | 'clickhouse_sql' | 'clickhouse_otlp_live' | 'local_mirror' | 'mock'
  connection: TelemetryConnectionStatus
  metrics: TelemetryMetricsSnapshot
  clickhouse_sql_24h: ClickHouseSql24hSummary | null
}

export interface ClickHouseOlapSyncStatus {
  sql_configured: boolean
  sql_host: string | null
  sql_database: string | null
  tables: string[]
  queued_rows: number
  audits_synced: number
  flags_synced: number
  messages_synced: number
  last_sync_at: string | null
  last_error: string | null
}

export interface FleetAnalyticsResponse {
  generated_at: string
  source: 'clickhouse_sql' | 'clickhouse_sql_empty_fallback' | 'sqlite_fallback' | 'mock'
  sync_status: ClickHouseOlapSyncStatus
  totals: {
    total_audits: number
    approved_audits: number
    ready_for_review: number
    active_audits: number
    site_visit_flagged: number
    total_pv_kwp: number
    total_annual_mwh: number
    avg_completion_pct: number
    total_retakes: number
    high_flags: number
    medium_flags: number
    low_flags: number
    total_messages: number
    photo_messages: number
    voice_messages: number
  }
  by_status: Record<string, number>
  by_mode: Record<string, number>
  top_cities: Array<{
    city: string
    audits: number
    pv_kwp: number
    site_visits: number
  }>
  top_flags: Array<{
    flag_id: string
    level: string
    count: number
    site_visits: number
  }>
}

export interface BackfillClickHouseResponse {
  ok: boolean
  sql_configured: boolean
  reason?: string
  backfilled?: { audits: number; flags: number; messages: number }
  sqlite_counts?: { audits: number; flags: number; messages: number }
  status: ClickHouseOlapSyncStatus
}

function getApiBaseUrl(): string {
  return ((import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '').replace(/\/$/, '')
}

function authHeaders(): Record<string, string> {
  const token = getStoredAuthToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

function buildMockOverview(): TelemetryOverviewResponse {
  const now = new Date().toISOString()
  return {
    generated_at: now,
    data_source: 'mock',
    connection: {
      enabled: true,
      initialized: true,
      service_name: 'remote-site-check-backend',
      service_version: '0.2.0',
      environment: 'hackathon',
      otlp_enabled: true,
      otlp_endpoint: 'https://clickstack.aws.clickhouse.cloud:4318',
      otlp_auth_configured: true,
      signals: ['traces', 'logs', 'metrics'],
      sql_enabled: false,
      sql_host: null,
      sql_database: null,
      sql_batch_stats: null,
      disabled_reason: null,
    },
    metrics: {
      started_at: now,
      llm: {
        calls_total: 42,
        errors_total: 0,
        input_tokens_total: 68420,
        output_tokens_total: 9130,
        p50_ms: 812.4,
        p95_ms: 1740.2,
        by_model: { 'gemini-3.8-flash': 42 },
        by_operation: { gemini_vision: 18, PointExtractionOut: 24 },
      },
      vision: {
        inspections_total: 26,
        cache_hits: 8,
        cache_hit_rate: 0.308,
        clear_rate: 0.846,
        on_target_rate: 0.885,
        p50_ms: 690.0,
        p95_ms: 1580.5,
      },
      voice: {
        stt_total: 14,
        stt_errors: 0,
        stt_p50_ms: 620.0,
        stt_p95_ms: 1180.0,
        tts_total: 19,
        tts_cached: 7,
        tts_errors: 0,
        tts_p50_ms: 410.0,
        tts_p95_ms: 890.0,
      },
      turns: {
        samples: 24,
        p50_ms: 1420.0,
        p95_ms: 2680.0,
        events_by_type: {
          turn_advanced: 18,
          retake_requested: 4,
          bulk_visit_processed: 2,
          'auth.otp_verify_success': 3,
        },
      },
      security: {
        events_total: 6,
        by_event: {
          'auth.otp_started': 3,
          'auth.otp_verify_success': 2,
          'flag.high_severity': 1,
        },
        by_outcome: { ok: 5, flagged: 1 },
        pii_redactions_total: 19,
        pii_redactions_by_type: { phone: 11, meter: 4, email: 2, dob: 1, iban: 1 },
      },
      eval_runs: [],
      recent_events: [
        {
          ts: now,
          event_type: 'auth.otp_verify_success',
          category: 'security',
          audit_id: 'system',
          point_id: null,
          latency_ms: null,
          outcome: 'ok',
          payload_preview: '{"outcome": "ok", "actor": "[REDACTED_PHONE]", "user_id": "usr_demo"}',
        },
        {
          ts: now,
          event_type: 'flag.high_severity',
          category: 'security',
          audit_id: 'aud_demo_becker',
          point_id: null,
          latency_ms: null,
          outcome: 'flagged',
          payload_preview: '{"flag_id": "flag_old_meter_cabinet", "detail": "Meter cabinet replacement likely (VDE-AR-N 4100)"}',
        },
        {
          ts: now,
          event_type: 'turn_advanced',
          category: 'analytics',
          audit_id: 'aud_demo_becker',
          point_id: 'pv_meter_cabinet',
          latency_ms: 1280.4,
          outcome: null,
          payload_preview: '{"verdict": "complete", "note": "Meter [REDACTED_METER] verified via photo"}',
        },
      ],
    },
    clickhouse_sql_24h: null,
  }
}

export async function fetchTelemetryOverview(mode: ApiMode): Promise<TelemetryOverviewResponse> {
  if (mode === 'mock') {
    return buildMockOverview()
  }
  const res = await fetch(`${getApiBaseUrl()}/api/v1/telemetry/overview`, {
    headers: authHeaders(),
  })
  if (res.status === 401) {
    notifyUnauthorized()
    throw new Error('Session expired. Please sign in again.')
  }
  if (!res.ok) {
    throw new Error(`Failed to fetch ClickHouse telemetry (${res.status})`)
  }
  return (await res.json()) as TelemetryOverviewResponse
}

export async function flushTelemetryNow(mode: ApiMode): Promise<{ ok: boolean }> {
  if (mode === 'mock') {
    return { ok: true }
  }
  const res = await fetch(`${getApiBaseUrl()}/api/v1/telemetry/flush`, {
    method: 'POST',
    headers: authHeaders(),
  })
  if (res.status === 401) {
    notifyUnauthorized()
    throw new Error('Session expired. Please sign in again.')
  }
  if (!res.ok) {
    throw new Error(`Telemetry flush failed (${res.status})`)
  }
  return (await res.json()) as { ok: boolean }
}

export async function fetchLatestEvalReport(mode: ApiMode): Promise<EvalResults> {
  if (mode === 'mock') {
    return fixtureEvalLatest
  }
  try {
    const res = await fetch(`${getApiBaseUrl()}/api/v1/eval/latest`, {
      headers: authHeaders(),
    })
    if (res.status === 401) {
      notifyUnauthorized()
      return fixtureEvalLatest
    }
    if (!res.ok) return fixtureEvalLatest
    return (await res.json()) as EvalResults
  } catch {
    return fixtureEvalLatest
  }
}

function buildMockFleetAnalytics(): FleetAnalyticsResponse {
  const now = new Date().toISOString()
  return {
    generated_at: now,
    source: 'mock',
    sync_status: {
      sql_configured: false,
      sql_host: null,
      sql_database: null,
      tables: ['rsc_audits', 'rsc_flags', 'rsc_messages', 'rsc_events'],
      queued_rows: 0,
      audits_synced: 15,
      flags_synced: 21,
      messages_synced: 72,
      last_sync_at: now,
      last_error: null,
    },
    totals: {
      total_audits: 15,
      approved_audits: 4,
      ready_for_review: 5,
      active_audits: 4,
      site_visit_flagged: 3,
      total_pv_kwp: 164.8,
      total_annual_mwh: 161.5,
      avg_completion_pct: 84.2,
      total_retakes: 5,
      high_flags: 6,
      medium_flags: 11,
      low_flags: 4,
      total_messages: 72,
      photo_messages: 29,
      voice_messages: 14,
    },
    by_status: { submitted: 5, approved: 4, in_progress: 4, visit: 2 },
    by_mode: { homeowner: 10, bulk_upload: 5 },
    top_cities: [
      { city: 'Berlin', audits: 11, pv_kwp: 124.2, site_visits: 2 },
      { city: 'Potsdam', audits: 4, pv_kwp: 40.6, site_visits: 1 },
    ],
    top_flags: [
      { flag_id: 'flag_old_meter_cabinet', level: 'high', count: 5, site_visits: 0 },
      { flag_id: 'flag_asbestos_roof', level: 'high', count: 2, site_visits: 2 },
      { flag_id: 'flag_no_hot_water_tank', level: 'medium', count: 4, site_visits: 0 },
    ],
  }
}

export async function fetchFleetAnalytics(mode: ApiMode): Promise<FleetAnalyticsResponse> {
  if (mode === 'mock') {
    return buildMockFleetAnalytics()
  }
  const res = await fetch(`${getApiBaseUrl()}/api/v1/telemetry/fleet`, {
    headers: authHeaders(),
  })
  if (res.status === 401) {
    notifyUnauthorized()
    throw new Error('Session expired. Please sign in again.')
  }
  if (!res.ok) {
    throw new Error(`Failed to fetch fleet analytics (${res.status})`)
  }
  return (await res.json()) as FleetAnalyticsResponse
}

export async function triggerClickHouseBackfill(
  mode: ApiMode
): Promise<BackfillClickHouseResponse> {
  if (mode === 'mock') {
    const snap = buildMockFleetAnalytics()
    return {
      ok: true,
      sql_configured: true,
      backfilled: { audits: 15, flags: 21, messages: 72 },
      status: snap.sync_status,
    }
  }
  const res = await fetch(`${getApiBaseUrl()}/api/v1/telemetry/backfill`, {
    method: 'POST',
    headers: authHeaders(),
  })
  if (res.status === 401) {
    notifyUnauthorized()
    throw new Error('Session expired. Please sign in again.')
  }
  if (!res.ok) {
    throw new Error(`ClickHouse backfill failed (${res.status})`)
  }
  return (await res.json()) as BackfillClickHouseResponse
}
