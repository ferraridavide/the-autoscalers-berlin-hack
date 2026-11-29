import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Flag,
  Sun,
} from 'lucide-react'
import type { DashboardMetrics, ProjectFilters } from '../../types'

export interface KpiRowProps {
  metrics: DashboardMetrics
  loading: boolean
  onNavigateProjects: (presetFilters?: Partial<ProjectFilters>) => void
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

  const hasHighFlags = metrics.highFlagsCount > 0 || metrics.needsSiteVisitCount > 0
  const hasFlags = metrics.totalFlagsCount > 0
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
        onClick={() => onNavigateProjects({ status: 'open' })}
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

      {/* Card 2: Flags Review */}
      <button
        type="button"
        onClick={() =>
          onNavigateProjects({
            status: 'open',
            flaggedOnly: hasFlags,
            sort: 'updated_desc',
          })
        }
        className={`group relative flex flex-col justify-between rounded-2xl border bg-white p-5 text-left transition-all hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40 ${
          hasHighFlags
            ? 'border-rose-200/90 hover:border-rose-300'
            : hasFlags
              ? 'border-amber-200/90 hover:border-amber-300'
              : 'border-slate-200/90 hover:border-slate-300'
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500">
            {hasHighFlags ? (
              <AlertTriangle className="h-3.5 w-3.5 text-rose-600" />
            ) : (
              <Flag className="h-3.5 w-3.5 text-amber-600" />
            )}
            Flags Review
          </span>
          <ArrowUpRight className="h-3.5 w-3.5 text-slate-300 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-slate-600" />
        </div>

        <div className="mt-3 flex items-baseline gap-2.5">
          <span
            className={`rsc-num text-3xl font-semibold tracking-tight ${
              hasHighFlags
                ? 'text-rose-700'
                : hasFlags
                  ? 'text-amber-700'
                  : 'text-slate-900'
            }`}
          >
            {metrics.totalFlagsCount}
          </span>
          {metrics.totalFlagsCount === 0 ? (
            <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-inset ring-emerald-600/20">
              No active flags
            </span>
          ) : (
            <span className="text-xs font-medium text-slate-400">
              detected flags
            </span>
          )}
        </div>

        <div className="mt-3.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-1">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                metrics.highFlagsCount > 0 ? 'bg-rose-500' : 'bg-slate-300'
              }`}
            />
            <span
              className={`rsc-num font-semibold ${
                metrics.highFlagsCount > 0 ? 'text-rose-700' : 'text-slate-700'
              }`}
            >
              {metrics.highFlagsCount}
            </span>{' '}
            high severity
          </span>
          <span className="text-slate-300">·</span>
          <span className="inline-flex items-center gap-1">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                metrics.needsSiteVisitCount > 0 ? 'bg-amber-500' : 'bg-slate-300'
              }`}
            />
            <span className="rsc-num font-semibold text-slate-700">
              {metrics.needsSiteVisitCount}
            </span>{' '}
            site visits
          </span>
        </div>
      </button>

      {/* Card 3: Ready for Decision */}
      <button
        type="button"
        onClick={() =>
          onNavigateProjects({
            status: 'submitted',
            sort: 'updated_desc',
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

      {/* Card 4: Pipeline Solar Potential */}
      <button
        type="button"
        onClick={() =>
          onNavigateProjects({
            status: 'all',
            sort: 'updated_desc',
          })
        }
        className="group relative flex flex-col justify-between rounded-2xl border border-slate-200/90 bg-white p-5 text-left transition-all hover:border-slate-300 hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <Sun className="h-3.5 w-3.5 text-amber-500" />
            Pipeline Solar Capacity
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
                    {metrics.propertiesWithSolarCount}
                  </span>
                  <span className="text-xs font-medium text-slate-400">roofs</span>
                </div>
                <p className="mt-0.5 truncate text-[11px] text-slate-400">
                  Roof telemetry pending
                </p>
              </>
            )}
          </div>
        </div>

        <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
          <span>Pending Retakes</span>
          <span className="rsc-num font-semibold text-slate-700">
            {metrics.pendingRetakesTotal}
          </span>
        </div>
      </button>
    </section>
  )
}
