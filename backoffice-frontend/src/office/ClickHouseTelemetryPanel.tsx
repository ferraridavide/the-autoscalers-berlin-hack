import { useCallback, useEffect, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Database,
  Eye,
  Lock,
  MapPin,
  Mic,
  RefreshCw,
  Send,
  ShieldCheck,
  Sun,
  UploadCloud,
} from 'lucide-react'
import {
  fetchFleetAnalytics,
  fetchTelemetryOverview,
  flushTelemetryNow,
  triggerClickHouseBackfill,
  type FleetAnalyticsResponse,
  type TelemetryOverviewResponse,
} from '../api/telemetryClient'
import { useBackofficeAuth } from '../auth/AuthContext'

function fmtMs(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—'
  if (val >= 1000) return `${(val / 1000).toFixed(2)}s`
  return `${Math.round(val)} ms`
}

function fmtPct(val: number): string {
  return `${Math.round(val * 100)}%`
}

function fmtEur(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '€0.00'
  if (val > 0 && val < 0.01) return `€${val.toFixed(4)}`
  return `€${val.toFixed(2)}`
}

function fmtBytes(val: number | null | undefined): string {
  if (!val || val <= 0) return '0 B'
  if (val >= 1_048_576) return `${(val / 1_048_576).toFixed(1)} MB`
  if (val >= 1_024) return `${(val / 1_024).toFixed(0)} KB`
  return `${val} B`
}

function fmtCompact(val: number): string {
  if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(1)}M`
  if (val >= 1_000) return `${(val / 1_000).toFixed(1)}k`
  return String(val)
}

function formatSourceLabel(source: TelemetryOverviewResponse['data_source']): string {
  switch (source) {
    case 'clickhouse_sql_and_otlp':
      return 'ClickHouse SQL + OTLP Live'
    case 'clickhouse_sql':
      return 'ClickHouse SQL Live'
    case 'clickhouse_otlp_live':
      return 'ClickHouse Cloud OTLP Live'
    case 'mock':
      return 'Mock Telemetry Snapshot'
    default:
      return 'Local In-Memory Mirror'
  }
}

export function ClickHouseTelemetryPanel() {
  const { apiMode } = useBackofficeAuth()
  const [data, setData] = useState<TelemetryOverviewResponse | null>(null)
  const [fleet, setFleet] = useState<FleetAnalyticsResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [flushing, setFlushing] = useState(false)
  const [backfilling, setBackfilling] = useState(false)
  const [flushMsg, setFlushMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [ov, fl] = await Promise.all([
        fetchTelemetryOverview(apiMode),
        fetchFleetAnalytics(apiMode).catch(() => null),
      ])
      setData(ov)
      if (fl) setFleet(fl)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load ClickHouse telemetry')
    } finally {
      setLoading(false)
    }
  }, [apiMode])

  useEffect(() => {
    void load()
    const id = window.setInterval(() => {
      void load()
    }, 15_000)
    return () => window.clearInterval(id)
  }, [load])

  const handleFlush = async () => {
    setFlushing(true)
    setFlushMsg(null)
    try {
      const res = await flushTelemetryNow(apiMode)
      setFlushMsg(res.ok ? 'Flushed spans, logs & metrics to ClickHouse' : 'Flush completed with warnings')
      await load()
    } catch (err) {
      setFlushMsg(err instanceof Error ? err.message : 'Flush failed')
    } finally {
      setFlushing(false)
    }
  }

  const handleBackfill = async () => {
    setBackfilling(true)
    setFlushMsg(null)
    try {
      const res = await triggerClickHouseBackfill(apiMode)
      if (res.ok && res.backfilled) {
        setFlushMsg(
          `Synced ${res.backfilled.audits} audits, ${res.backfilled.flags} flags & ${res.backfilled.messages} messages to ClickHouse`
        )
      } else {
        setFlushMsg(res.reason ?? 'Set CLICKHOUSE_SQL_HOST & CLICKHOUSE_SQL_PASSWORD to backfill SQL tables')
      }
      await load()
    } catch (err) {
      setFlushMsg(err instanceof Error ? err.message : 'Backfill failed')
    } finally {
      setBackfilling(false)
    }
  }

  if (loading && !data) {
    return (
      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="flex items-center gap-2 text-xs text-slate-500">
          <RefreshCw className="h-3.5 w-3.5 animate-spin" />
          <span>Loading ClickHouse Cloud observability &amp; security telemetry…</span>
        </div>
      </section>
    )
  }

  if (error && !data) {
    return (
      <section className="rounded-2xl border border-amber-200 bg-amber-50/70 p-4 text-xs text-amber-900">
        <div className="flex items-center justify-between gap-3">
          <span>ClickHouse telemetry unavailable: {error}</span>
          <button
            type="button"
            onClick={() => void load()}
            className="rounded-lg border border-amber-300 bg-white px-2.5 py-1 font-semibold hover:bg-amber-100 cursor-pointer"
          >
            Retry
          </button>
        </div>
      </section>
    )
  }

  if (!data) return null

  const { connection, metrics, clickhouse_sql_24h } = data
  const totalTokens = metrics.llm.input_tokens_total + metrics.llm.output_tokens_total
  const recentEvents =
    clickhouse_sql_24h && clickhouse_sql_24h.recent_events.length > 0
      ? clickhouse_sql_24h.recent_events
      : metrics.recent_events
  const piiBreakdown = Object.entries(metrics.security.pii_redactions_by_type)
  const securityBreakdown = Object.entries(metrics.security.by_event)

  return (
    <section className="space-y-4">
      {/* ClickHouse Connection Banner */}
      <div className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-400/20 text-amber-700 ring-1 ring-inset ring-amber-400/40">
              <Database className="h-4.5 w-4.5" />
            </span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-sm font-bold tracking-tight text-slate-900">
                  ClickHouse Real-Time AI Observability &amp; Security
                </h2>
                <span
                  className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                    connection.enabled
                      ? 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20'
                      : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  <CheckCircle2 className="h-3 w-3" />
                  {formatSourceLabel(data.data_source)}
                </span>
              </div>
              <p className="mt-0.5 text-xs text-slate-500">
                Service <code className="font-mono text-slate-700">{connection.service_name}</code>
                {connection.otlp_endpoint && (
                  <>
                    {' '}
                    · OTLP{' '}
                    <span className="font-mono text-slate-700">
                      {connection.signals.join(' / ') || 'configured'}
                    </span>
                  </>
                )}
                {connection.sql_enabled && connection.sql_batch_stats && (
                  <>
                    {' '}
                    · SQL batches: <strong>{connection.sql_batch_stats.rows_written}</strong> rows
                  </>
                )}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {flushMsg && (
              <span className="text-[11px] font-medium text-emerald-700">{flushMsg}</span>
            )}
            <button
              type="button"
              onClick={() => void handleBackfill()}
              disabled={backfilling}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50 cursor-pointer"
              title="Backfill SQLite audits, risk flags & message facts into ClickHouse OLAP tables"
            >
              <UploadCloud className="h-3.5 w-3.5" />
              {backfilling ? 'Syncing…' : 'Sync SQLite → ClickHouse'}
            </button>
            <button
              type="button"
              onClick={() => void handleFlush()}
              disabled={flushing}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
            >
              <Send className="h-3.5 w-3.5" />
              {flushing ? 'Flushing…' : 'Flush to ClickHouse'}
            </button>
            <button
              type="button"
              onClick={() => void load()}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>
        </div>

        {/* 5 Real-time Telemetry KPI Cards */}
        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {/* Gemini LLM */}
          <div className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-3.5">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Gemini LLM</span>
              <Cpu className="h-3.5 w-3.5 text-indigo-500" />
            </div>
            <p className="mt-1.5 text-xl font-bold text-slate-900">
              {fmtMs(metrics.llm.p50_ms)}
              <span className="ml-1 text-xs font-medium text-slate-500">p50</span>
            </p>
            <p className="mt-1 text-[11px] text-slate-600">
              p95 {fmtMs(metrics.llm.p95_ms)} · {metrics.llm.calls_total} calls ·{' '}
              {fmtCompact(totalTokens)} tok
              {metrics.llm.estimated_cost_eur !== undefined && (
                <> · {fmtEur(metrics.llm.estimated_cost_eur)}</>
              )}
            </p>
          </div>

          {/* Vision */}
          <div className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-3.5">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Vision Inspector</span>
              <Eye className="h-3.5 w-3.5 text-sky-500" />
            </div>
            <p className="mt-1.5 text-xl font-bold text-slate-900">
              {fmtPct(metrics.vision.cache_hit_rate)}
              <span className="ml-1 text-xs font-medium text-slate-500">cache hit</span>
            </p>
            <p className="mt-1 text-[11px] text-slate-600">
              {metrics.vision.inspections_total} photos · {fmtPct(metrics.vision.clear_rate)} clear
              {(metrics.vision.short_circuits ?? 0) > 0
                ? ` · ${metrics.vision.short_circuits} fast-gate`
                : ` · p50 ${fmtMs(metrics.vision.p50_ms)}`}
            </p>
          </div>

          {/* Gradium Voice */}
          <div className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-3.5">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Gradium Voice</span>
              <Mic className="h-3.5 w-3.5 text-emerald-600" />
            </div>
            <p className="mt-1.5 text-xl font-bold text-slate-900">
              {fmtMs(metrics.voice.stt_p50_ms)}
              <span className="ml-1 text-xs font-medium text-slate-500">STT p50</span>
            </p>
            <p className="mt-1 text-[11px] text-slate-600">
              {metrics.voice.stt_total} STT · {metrics.voice.tts_total} TTS ({metrics.voice.tts_cached}{' '}
              cached)
              {metrics.voice.estimated_cost_eur !== undefined && metrics.voice.estimated_cost_eur > 0
                ? ` · ${fmtEur(metrics.voice.estimated_cost_eur)}`
                : ''}
            </p>
          </div>

          {/* PII Redaction Guard */}
          <div className="rounded-xl border border-emerald-200/90 bg-emerald-50/50 p-3.5">
            <div className="flex items-center justify-between text-xs text-emerald-800">
              <span>PII Redacted</span>
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
            </div>
            <p className="mt-1.5 text-xl font-bold text-emerald-950">
              {metrics.security.pii_redactions_total}
              <span className="ml-1 text-xs font-medium text-emerald-700">fields</span>
            </p>
            <p className="mt-1 truncate text-[11px] text-emerald-800">
              {piiBreakdown.length > 0
                ? piiBreakdown.map(([k, v]) => `${k}:${v}`).join(' · ')
                : 'IBAN / Meter / DOB / Phone masked'}
            </p>
          </div>

          {/* Security & 2FA Audit */}
          <div className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-3.5">
            <div className="flex items-center justify-between text-xs text-slate-500">
              <span>Security &amp; 2FA</span>
              <Lock className="h-3.5 w-3.5 text-rose-500" />
            </div>
            <p className="mt-1.5 text-xl font-bold text-slate-900">
              {metrics.security.events_total}
              <span className="ml-1 text-xs font-medium text-slate-500">events</span>
            </p>
            <p className="mt-1 truncate text-[11px] text-slate-600">
              {securityBreakdown.length > 0
                ? securityBreakdown
                    .slice(0, 2)
                    .map(([k, v]) => `${k.replace(/^auth\./, '')}:${v}`)
                    .join(' · ')
                : 'Vonage OTP + high-severity flags'}
            </p>
          </div>
        </div>

        {/* Extended Pipeline & Human-in-the-Loop Observability Strip */}
        {(metrics.property_intel || metrics.scene3d || metrics.verify || metrics.operations) && (
          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-200/80 bg-white p-3">
              <p className="text-[11px] font-medium text-slate-500">Property Intel (ALKIS / LoD2 / PVGIS)</p>
              <p className="mt-1 text-base font-bold text-slate-900">
                {metrics.property_intel?.enrich_total ?? 0}{' '}
                <span className="text-xs font-medium text-slate-500">
                  enrichments · p50 {fmtMs(metrics.property_intel?.p50_ms)}
                </span>
              </p>
              <p className="mt-0.5 truncate text-[11px] text-slate-500">
                {Object.keys(metrics.property_intel?.sources_hit ?? {}).length > 0
                  ? `${Object.keys(metrics.property_intel?.sources_hit ?? {}).length} sources active · ${Object.values(metrics.property_intel?.source_errors ?? {}).reduce((a, b) => a + b, 0)} errors`
                  : 'Nominatim · ALKIS · LoD2 · PVGIS'}
              </p>
            </div>

            <div className="rounded-xl border border-slate-200/80 bg-white p-3">
              <p className="text-[11px] font-medium text-slate-500">3DGS Reconstruction &amp; Vonage 2FA</p>
              <p className="mt-1 text-base font-bold text-slate-900">
                {metrics.scene3d?.events?.completed ?? 0}{' '}
                <span className="text-xs font-medium text-slate-500">
                  3D scenes · {metrics.verify?.calls_total ?? 0} OTP API calls
                </span>
              </p>
              <p className="mt-0.5 truncate text-[11px] text-slate-500">
                3D p50 {fmtMs(metrics.scene3d?.p50_ms)} · Verify p50 {fmtMs(metrics.verify?.p50_ms)} (
                {metrics.verify?.errors_total ?? 0} err)
              </p>
            </div>

            <div className="rounded-xl border border-slate-200/80 bg-white p-3">
              <p className="text-[11px] font-medium text-slate-500">Human-in-the-Loop &amp; Flag Quality</p>
              <p className="mt-1 text-base font-bold text-slate-900">
                {metrics.operations?.flags_dismissed ?? 0}{' '}
                <span className="text-xs font-medium text-slate-500">
                  flags dismissed · {metrics.operations?.item_overrides ?? 0} overrides
                </span>
              </p>
              <p className="mt-0.5 truncate text-[11px] text-slate-500">
                {Object.entries(metrics.operations?.decisions_by_choice ?? {})
                  .map(([k, v]) => `${k}:${v}`)
                  .join(' · ') || 'No final decisions yet'}
              </p>
            </div>

            <div className="rounded-xl border border-slate-200/80 bg-white p-3">
              <p className="text-[11px] font-medium text-slate-500">Exports, Media &amp; Live Presence</p>
              <p className="mt-1 text-base font-bold text-slate-900">
                {metrics.operations?.exports_total ?? 0}{' '}
                <span className="text-xs font-medium text-slate-500">
                  exports · {fmtBytes(metrics.operations?.media_bytes_total)} media
                </span>
              </p>
              <p className="mt-0.5 truncate text-[11px] text-slate-500">
                {metrics.operations?.ws_active_homeowners ?? 0} online now ·{' '}
                {metrics.operations?.request_more_total ?? 0} follow-ups ·{' '}
                {metrics.operations?.nudges_total ?? 0} nudges
              </p>
            </div>
          </div>
        )}

        {/* ClickHouse 24h Persistent AI Metrics Rollup (rsc_ai_metrics) */}
        {clickhouse_sql_24h?.ai_metrics_by_subsystem &&
          Object.keys(clickhouse_sql_24h.ai_metrics_by_subsystem).length > 0 && (
            <div className="mt-3 rounded-xl border border-indigo-200/70 bg-indigo-50/30 p-3.5">
              <div className="flex items-center justify-between gap-2 text-xs font-semibold text-indigo-950">
                <span>ClickHouse SQL 24h AI &amp; Pipeline Metrics (rsc_ai_metrics)</span>
                <span className="font-mono text-[11px] font-normal text-indigo-700">
                  p50 {fmtMs(clickhouse_sql_24h.p50_ms)} · p95 {fmtMs(clickhouse_sql_24h.p95_ms)}
                </span>
              </div>
              <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {Object.entries(clickhouse_sql_24h.ai_metrics_by_subsystem).map(([sub, row]) => (
                  <div key={sub} className="rounded-lg border border-indigo-100 bg-white px-3 py-2 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-semibold text-slate-800">{sub}</span>
                      <span className="text-[11px] text-slate-500">{row.calls} calls</span>
                    </div>
                    <p className="mt-0.5 text-[11px] text-slate-600">
                      p50 {fmtMs(row.p50_ms)} · {row.errors} err
                      {row.estimated_cost_eur > 0 ? ` · ${fmtEur(row.estimated_cost_eur)}` : ''}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          )}
      </div>

      {/* Hybrid SQLite -> ClickHouse OLAP Fleet & Risk Analytics */}
      {fleet && (
        <div className="rounded-2xl border border-slate-200 bg-white p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Sun className="h-4 w-4 text-amber-500" />
              <h3 className="text-sm font-bold text-slate-900">
                Fleet Solar &amp; Risk Analytics (OLAP Tables: rsc_audits · rsc_flags · rsc_messages)
              </h3>
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                fleet.source === 'clickhouse_sql'
                  ? 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20'
                  : 'bg-slate-100 text-slate-600'
              }`}
            >
              {fleet.source === 'clickhouse_sql'
                ? 'Queried from ClickHouse SQL'
                : 'SQLite Live (set CLICKHOUSE_SQL_HOST for Cloud SQL)'}
            </span>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-3">
              <p className="text-[11px] text-slate-500">Portfolio Solar Capacity</p>
              <p className="mt-1 text-lg font-bold text-slate-900">
                {fleet.totals.total_pv_kwp.toFixed(1)} kWp
              </p>
              <p className="text-[11px] text-slate-500">
                {fleet.totals.total_annual_mwh.toFixed(1)} MWh/yr est.
              </p>
            </div>
            <div className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-3">
              <p className="text-[11px] text-slate-500">Audits Tracked</p>
              <p className="mt-1 text-lg font-bold text-slate-900">{fleet.totals.total_audits}</p>
              <p className="text-[11px] text-slate-500">
                {fleet.totals.approved_audits} approved · {fleet.totals.ready_for_review} in review
              </p>
            </div>
            <div className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-3">
              <p className="text-[11px] text-slate-500">Avg Checklist Completion</p>
              <p className="mt-1 text-lg font-bold text-slate-900">
                {fleet.totals.avg_completion_pct.toFixed(1)}%
              </p>
              <p className="text-[11px] text-slate-500">
                {fleet.totals.photo_messages} photo · {fleet.totals.voice_messages} voice msgs
              </p>
            </div>
            <div className="rounded-xl border border-rose-200/80 bg-rose-50/40 p-3">
              <p className="text-[11px] text-rose-700">Safety &amp; Site-Visit Flags</p>
              <p className="mt-1 text-lg font-bold text-rose-950">
                {fleet.totals.high_flags} high
              </p>
              <p className="text-[11px] text-rose-700">
                {fleet.totals.site_visit_flagged} audits require physical visit
              </p>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* Top Risk Flags */}
            <div className="rounded-xl border border-slate-200/80 p-3.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />
                <span>Top Risk Flags Across Fleet</span>
              </div>
              {fleet.top_flags.length === 0 ? (
                <p className="mt-2 text-xs text-slate-400">No risk flags recorded yet.</p>
              ) : (
                <div className="mt-2 space-y-1.5">
                  {fleet.top_flags.slice(0, 6).map((fl) => (
                    <div
                      key={`${fl.flag_id}-${fl.level}`}
                      className="flex items-center justify-between text-xs"
                    >
                      <span className="font-mono text-slate-700 truncate">{fl.flag_id}</span>
                      <div className="flex items-center gap-2 shrink-0">
                        <span
                          className={`rounded-full px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                            fl.level === 'high'
                              ? 'bg-rose-100 text-rose-800'
                              : fl.level === 'medium'
                                ? 'bg-amber-100 text-amber-800'
                                : 'bg-slate-100 text-slate-600'
                          }`}
                        >
                          {fl.level}
                        </span>
                        <span className="font-mono font-semibold text-slate-900">{fl.count}</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Top Cities */}
            <div className="rounded-xl border border-slate-200/80 p-3.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                <MapPin className="h-3.5 w-3.5 text-sky-500" />
                <span>Portfolio by City (PII-Free Coarse Geo)</span>
              </div>
              {fleet.top_cities.length === 0 ? (
                <p className="mt-2 text-xs text-slate-400">No city data recorded yet.</p>
              ) : (
                <div className="mt-2 space-y-1.5">
                  {fleet.top_cities.slice(0, 6).map((c) => (
                    <div key={c.city} className="flex items-center justify-between text-xs">
                      <span className="font-medium text-slate-800">{c.city}</span>
                      <span className="font-mono text-[11px] text-slate-600">
                        {c.audits} audits · {c.pv_kwp.toFixed(1)} kWp
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Recent PII-Masked ClickHouse Event Stream */}
      <div className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Activity className="h-4 w-4 text-slate-700" />
            <h3 className="text-sm font-bold text-slate-900">
              Live PII-Masked Telemetry Stream (Exported to ClickHouse)
            </h3>
          </div>
          <span className="text-xs text-slate-500">
            {clickhouse_sql_24h
              ? `${clickhouse_sql_24h.total_events} SQL events (24h)`
              : `${recentEvents.length} recent events`}
          </span>
        </div>

        {recentEvents.length === 0 ? (
          <p className="mt-3 rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-center text-xs text-slate-500">
            No telemetry events recorded yet in this server session. Sign in via Vonage 2FA, upload
            a visit photo/voice memo, or run a site check turn to see live PII-masked events stream
            here and into ClickHouse Cloud.
          </p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 text-[11px] uppercase text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Event</th>
                  <th className="py-2 pr-3">Category</th>
                  <th className="py-2 pr-3">Audit / Point</th>
                  <th className="py-2 pr-3">Latency</th>
                  <th className="py-2">Masked Payload</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {recentEvents.slice(0, 12).map((ev, idx) => (
                  <tr key={`${ev.ts}-${ev.event_type}-${idx}`} className="align-top">
                    <td className="py-2 pr-3 font-mono font-semibold text-slate-800 whitespace-nowrap">
                      {ev.event_type}
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap">
                      <span
                        className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                          ev.category === 'security'
                            ? 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20'
                            : ev.category === 'eval'
                              ? 'bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-600/20'
                              : 'bg-slate-100 text-slate-700'
                        }`}
                      >
                        {ev.category}
                      </span>
                    </td>
                    <td className="py-2 pr-3 font-mono text-[11px] text-slate-600 whitespace-nowrap">
                      {ev.audit_id}
                      {ev.point_id ? ` · ${ev.point_id}` : ''}
                    </td>
                    <td className="py-2 pr-3 font-mono text-[11px] text-slate-600 whitespace-nowrap">
                      {fmtMs(ev.latency_ms)}
                    </td>
                    <td className="py-2 font-mono text-[11px] text-slate-500 max-w-md truncate">
                      {ev.payload_preview}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  )
}
