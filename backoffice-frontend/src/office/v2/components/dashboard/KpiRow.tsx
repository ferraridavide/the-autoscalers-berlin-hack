import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  Sun,
} from 'lucide-react'
import type { DashboardMetrics, ProjectFilters } from '../../types'

export interface KpiRowProps {
  metrics: DashboardMetrics
  loading: boolean
  onNavigateProjects: (presetFilters?: Partial<ProjectFilters>) => void
}

function ReadinessArc({ score }: { score: number }) {
  const clamped = Math.max(0, Math.min(100, score))
  const radius = 15
  const circumference = 2 * Math.PI * radius
  const dashOffset = circumference - (clamped / 100) * circumference
  const strokeColor =
    clamped >= 75 ? '#059669' : clamped >= 50 ? '#d97706' : '#e11d48'

  return (
    <div className="relative flex h-10 w-10 shrink-0 items-center justify-center">
      <svg className="h-10 w-10 -rotate-90" viewBox="0 0 38 38" aria-hidden="true">
        <circle
          cx="19"
          cy="19"
          r={radius}
          fill="none"
          stroke="#e2e8f0"
          strokeWidth="3.5"
        />
        <circle
          cx="19"
          cy="19"
          r={radius}
          fill="none"
          stroke={strokeColor}
          strokeWidth="3.5"
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={dashOffset}
          className="transition-all duration-500"
        />
      </svg>
      <span className="rsc-num absolute text-[11px] font-bold text-slate-900">
        {clamped}
      </span>
    </div>
  )
}

export function KpiRow({ metrics, loading, onNavigateProjects }: KpiRowProps) {
  if (loading && metrics.total === 0) {
    return (
      <section
        aria-label="Key operational metrics"
        className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4"
      >
        {Array.from({ length: 4 }).map((_, idx) => (
          <div
            key={idx}
            className="h-[132px] animate-pulse rounded-2xl border border-slate-200/90 bg-white p-5"
          >
            <div className="h-3 w-24 rounded bg-slate-100" />
            <div className="mt-4 h-8 w-16 rounded bg-slate-100" />
            <div className="mt-4 h-3 w-36 rounded bg-slate-100" />
          </div>
        ))}
      </section>
    )
  }

  const slaAttentionCount = metrics.overdue + metrics.due24h
  const hasOverdue = metrics.overdue > 0
  const hasCriticalSoon = !hasOverdue && metrics.due24h > 0
  const hasSolarTelemetry =
    metrics.propertiesWithSolarCount > 0 && metrics.totalEstimatedKwp > 0

  return (
    <section
      aria-label="Key operational metrics"
      className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4"
    >
      {/* Card 1: Active Audits */}
      <button
        type="button"
        onClick={() => onNavigateProjects({ status: 'open', deadline: 'all' })}
        className="group relative flex flex-col justify-between rounded-2xl border border-slate-200/90 bg-white p-5 text-left transition-all hover:border-slate-300 hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <Activity className="h-3.5 w-3.5 text-sky-600" />
            Active Audits
          </span>
          <ArrowUpRight className="h-3.5 w-3.5 text-slate-300 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-slate-600" />
        </div>

        <div className="mt-3 flex items-baseline gap-2">
          <span className="rsc-num text-3xl font-semibold tracking-tight text-slate-900">
            {metrics.active}
          </span>
          <span className="rsc-num text-xs font-medium text-slate-400">
            of {metrics.total} total
          </span>
        </div>

        <div className="mt-3.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-sky-500" />
            <span className="rsc-num font-semibold text-slate-700">
              {metrics.inProgress}
            </span>{' '}
            in progress
          </span>
          <span className="text-slate-300">·</span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
            <span className="rsc-num font-semibold text-slate-700">
              {metrics.readyForReview}
            </span>{' '}
            awaiting review
          </span>
        </div>
      </button>

      {/* Card 2: SLA Attention Needed */}
      <button
        type="button"
        onClick={() =>
          onNavigateProjects({
            status: 'open',
            deadline: hasOverdue ? 'overdue' : slaAttentionCount > 0 ? 'due_24h' : 'all',
            sort: 'deadline_asc',
          })
        }
        className={`group relative flex flex-col justify-between rounded-2xl border bg-white p-5 text-left transition-all hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40 ${
          hasOverdue
            ? 'border-rose-200/90 hover:border-rose-300'
            : hasCriticalSoon
              ? 'border-amber-200/90 hover:border-amber-300'
              : 'border-slate-200/90 hover:border-slate-300'
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500">
            {hasOverdue ? (
              <AlertTriangle className="h-3.5 w-3.5 text-rose-600" />
            ) : (
              <Clock className="h-3.5 w-3.5 text-amber-600" />
            )}
            SLA Attention Needed
          </span>
          <ArrowUpRight className="h-3.5 w-3.5 text-slate-300 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-slate-600" />
        </div>

        <div className="mt-3 flex items-baseline gap-2.5">
          <span
            className={`rsc-num text-3xl font-semibold tracking-tight ${
              hasOverdue
                ? 'text-rose-700'
                : hasCriticalSoon
                  ? 'text-amber-700'
                  : 'text-slate-900'
            }`}
          >
            {slaAttentionCount}
          </span>
          {slaAttentionCount === 0 ? (
            <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-inset ring-emerald-600/20">
              All on schedule
            </span>
          ) : (
            <span className="text-xs font-medium text-slate-400">
              within 24h SLA
            </span>
          )}
        </div>

        <div className="mt-3.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-1">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                metrics.overdue > 0 ? 'bg-rose-500' : 'bg-slate-300'
              }`}
            />
            <span
              className={`rsc-num font-semibold ${
                metrics.overdue > 0 ? 'text-rose-700' : 'text-slate-700'
              }`}
            >
              {metrics.overdue}
            </span>{' '}
            overdue
          </span>
          <span className="text-slate-300">·</span>
          <span className="inline-flex items-center gap-1">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                metrics.due24h > 0 ? 'bg-amber-500' : 'bg-slate-300'
              }`}
            />
            <span className="rsc-num font-semibold text-slate-700">
              {metrics.due24h}
            </span>{' '}
            due &lt;24h
          </span>
        </div>
      </button>

      {/* Card 3: Ready for Decision */}
      <button
        type="button"
        onClick={() =>
          onNavigateProjects({
            status: 'submitted',
            deadline: 'all',
            sort: 'deadline_asc',
          })
        }
        className="group relative flex flex-col justify-between rounded-2xl border border-slate-200/90 bg-white p-5 text-left transition-all hover:border-emerald-300/80 hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
            Ready for Decision
          </span>
          <ArrowUpRight className="h-3.5 w-3.5 text-slate-300 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-slate-600" />
        </div>

        <div className="mt-3 flex items-baseline gap-2">
          <span className="rsc-num text-3xl font-semibold tracking-tight text-slate-900">
            {metrics.readyForReview}
          </span>
          <span className="text-xs font-medium text-slate-400">
            awaiting sign-off
          </span>
        </div>

        <div className="mt-3.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
            <span className="rsc-num font-semibold text-slate-700">
              {metrics.decided}
            </span>{' '}
            decided
          </span>
          <span className="text-slate-300">·</span>
          <span className="inline-flex items-center gap-1">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                metrics.needsSiteVisitCount > 0 ? 'bg-rose-500' : 'bg-slate-300'
              }`}
            />
            <span className="rsc-num font-semibold text-slate-700">
              {metrics.needsSiteVisitCount}
            </span>{' '}
            visit flags
          </span>
        </div>
      </button>

      {/* Card 4: Pipeline Solar Potential & Install Readiness */}
      <button
        type="button"
        onClick={() =>
          onNavigateProjects({
            status: 'all',
            sort: 'readiness_asc',
          })
        }
        className="group relative flex flex-col justify-between rounded-2xl border border-slate-200/90 bg-white p-5 text-left transition-all hover:border-slate-300 hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <Sun className="h-3.5 w-3.5 text-amber-500" />
            Pipeline Solar &amp; Readiness
          </span>
          <ArrowUpRight className="h-3.5 w-3.5 text-slate-300 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-slate-600" />
        </div>

        <div className="mt-2.5 flex items-center justify-between gap-3">
          <div className="min-w-0">
            {hasSolarTelemetry ? (
              <>
                <div className="flex items-baseline gap-1.5">
                  <span className="rsc-num text-2xl font-semibold tracking-tight text-slate-900">
                    {metrics.totalEstimatedKwp.toFixed(1)}
                  </span>
                  <span className="text-xs font-semibold text-emerald-700">kWp</span>
                </div>
                <p className="rsc-num mt-0.5 truncate text-[11px] font-medium text-slate-500">
                  {metrics.totalAnnualMwh.toFixed(1)} MWh/yr ·{' '}
                  {metrics.propertiesWithSolarCount}{' '}
                  {metrics.propertiesWithSolarCount === 1 ? 'roof' : 'roofs'}
                </p>
              </>
            ) : (
              <>
                <div className="flex items-baseline gap-1.5">
                  <span className="rsc-num text-2xl font-semibold tracking-tight text-slate-900">
                    {metrics.avgReadinessScore}
                    <span className="text-sm font-medium text-slate-400">/100</span>
                  </span>
                </div>
                <p className="mt-0.5 truncate text-[11px] text-slate-400">
                  Roof telemetry pending
                </p>
              </>
            )}
          </div>

          <div className="flex flex-col items-end">
            <ReadinessArc score={metrics.avgReadinessScore} />
          </div>
        </div>

        <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
          <span>Avg Install Readiness</span>
          <span className="rsc-num font-semibold text-slate-700">
            {metrics.avgReadinessScore}%
            {metrics.pendingRetakesTotal > 0 && (
              <span className="ml-1.5 font-normal text-amber-700">
                ({metrics.pendingRetakesTotal} retakes)
              </span>
            )}
          </span>
        </div>
      </button>
    </section>
  )
}
