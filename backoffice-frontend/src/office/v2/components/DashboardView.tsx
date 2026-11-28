import { useMemo } from 'react'
import { ArrowRight, MapPin, Plus, Sparkles } from 'lucide-react'
import type { AuditSummary, OnlinePhone } from '../../../api/contracts'
import type { ProjectFilters, ProjectNavigationIntent } from '../types'
import { buildPriorityAlerts, computeDashboardMetrics } from '../utils/analytics'
import { KpiRow } from './dashboard/KpiRow'
import { LiveSessionsCard } from './dashboard/LiveSessionsCard'
import { PipelineFunnelCard } from './dashboard/PipelineFunnelCard'
import { PriorityAlertsPanel } from './dashboard/PriorityAlertsPanel'
import { SlaHorizonCard } from './dashboard/SlaHorizonCard'
import { UpcomingWatchlistCard } from './dashboard/UpcomingWatchlistCard'

export interface DashboardViewProps {
  audits: AuditSummary[]
  onlinePhones: OnlinePhone[]
  loading: boolean
  onOpenProject: (auditId: string, intent?: ProjectNavigationIntent) => void
  onNavigateProjects: (presetFilters?: Partial<ProjectFilters>) => void
  onCreateNewAudit: () => void
  onNudgeAudit: (auditId: string) => Promise<void>
}

function getOperationalGreeting(): string {
  const hour = new Date().getHours()
  if (hour < 12) return 'Good morning'
  if (hour < 18) return 'Good afternoon'
  return 'Good evening'
}

function formatTodayLabel(): string {
  return new Intl.DateTimeFormat('en-US', {
    weekday: 'long',
    month: 'short',
    day: 'numeric',
  }).format(new Date())
}

export function DashboardView({
  audits,
  onlinePhones,
  loading,
  onOpenProject,
  onNavigateProjects,
  onCreateNewAudit,
  onNudgeAudit,
}: DashboardViewProps) {
  const metrics = useMemo(
    () => computeDashboardMetrics(audits, onlinePhones),
    [audits, onlinePhones]
  )

  const alerts = useMemo(() => buildPriorityAlerts(audits), [audits])

  const greeting = useMemo(() => getOperationalGreeting(), [])
  const todayLabel = useMemo(() => formatTodayLabel(), [])

  const operationalSummary = useMemo(() => {
    if (loading && audits.length === 0) {
      return 'Syncing live remote site checks and telemetry...'
    }
    if (metrics.total === 0) {
      return 'Launch your first remote solar pre-install audit to begin tracking.'
    }
    const parts: string[] = []
    if (metrics.overdue > 0) {
      parts.push(
        `${metrics.overdue} overdue SLA ${metrics.overdue === 1 ? 'audit' : 'audits'}`
      )
    }
    if (metrics.readyForReview > 0) {
      parts.push(`${metrics.readyForReview} ready for sign-off`)
    }
    if (parts.length === 0) {
      return `${metrics.active} active site ${metrics.active === 1 ? 'check' : 'checks'} running on schedule across your pipeline.`
    }
    return `${parts.join(' · ')} across ${metrics.active} active site ${metrics.active === 1 ? 'check' : 'checks'}.`
  }, [audits.length, loading, metrics.active, metrics.overdue, metrics.readyForReview, metrics.total])

  return (
    <div className="rsc-fade-in mx-auto w-full max-w-[1440px] space-y-6 px-4 py-6 sm:px-6 lg:px-8">
      {/* Header Greeting & Quick Actions Strip */}
      <header className="flex flex-col gap-4 border-b border-slate-200/80 pb-5 lg:flex-row lg:items-end lg:justify-between">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              {todayLabel}
            </span>
            <span className="text-slate-300">·</span>
            <button
              type="button"
              onClick={() =>
                onNavigateProjects({
                  onlineOnly: metrics.onlineHomeownersCount > 0,
                  status: 'open',
                })
              }
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                metrics.onlineHomeownersCount > 0
                  ? 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20 hover:bg-emerald-100/80'
                  : 'bg-slate-100 text-slate-500 hover:bg-slate-200/70'
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  metrics.onlineHomeownersCount > 0
                    ? 'animate-pulse bg-emerald-500'
                    : 'bg-slate-400'
                }`}
              />
              <span className="rsc-num font-semibold">
                {metrics.onlineHomeownersCount}
              </span>
              <span>
                {metrics.onlineHomeownersCount === 1
                  ? 'homeowner online'
                  : 'homeowners online'}
              </span>
            </button>
          </div>

          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            Operations Overview
          </h1>
          <p className="text-sm text-slate-500">
            {greeting} — {operationalSummary}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={() => onNavigateProjects()}
            className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 shadow-2xs transition-all hover:border-slate-300 hover:bg-slate-50 hover:text-slate-950"
          >
            <MapPin className="h-3.5 w-3.5 text-slate-500" />
            Open Map Explorer
            <ArrowRight className="h-3.5 w-3.5 text-slate-400" />
          </button>

          <button
            type="button"
            onClick={onCreateNewAudit}
            className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white shadow-2xs transition-all hover:bg-slate-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-900/30"
          >
            <Plus className="h-3.5 w-3.5" />
            New Audit
          </button>
        </div>
      </header>

      {/* Empty state if workspace has zero audits after loading */}
      {!loading && audits.length === 0 ? (
        <section className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-16 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-50 text-emerald-600 ring-1 ring-inset ring-emerald-600/15">
            <Sparkles className="h-5 w-5" />
          </div>
          <h2 className="mt-4 text-base font-semibold text-slate-900">
            No site audits in your pipeline yet
          </h2>
          <p className="mt-1.5 max-w-md text-xs leading-relaxed text-slate-500">
            Start a remote solar &amp; heat-pump pre-install audit to send an AI-guided checklist
            to a homeowner and track readiness, roof PV capacity, and safety flags in real time.
          </p>
          <button
            type="button"
            onClick={onCreateNewAudit}
            className="mt-5 inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-700"
          >
            <Plus className="h-3.5 w-3.5" />
            Start First Audit
          </button>
        </section>
      ) : (
        <>
          {/* Executive KPI Row */}
          <KpiRow
            metrics={metrics}
            loading={loading}
            onNavigateProjects={onNavigateProjects}
          />

          {/* Main Operational Grid */}
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
            {/* Primary Column: Priority Alerts + Upcoming Deadlines Watchlist */}
            <div className="space-y-6 xl:col-span-7">
              <PriorityAlertsPanel
                alerts={alerts}
                loading={loading}
                onOpenProject={onOpenProject}
                onNudgeAudit={onNudgeAudit}
              />

              <UpcomingWatchlistCard
                audits={audits}
                loading={loading}
                onOpenProject={onOpenProject}
                onNavigateProjects={onNavigateProjects}
              />
            </div>

            {/* Secondary Column: SLA Horizon + Live Sessions + Pipeline Funnel */}
            <div className="space-y-6 xl:col-span-5">
              <SlaHorizonCard
                breakdown={metrics.deadlineBreakdown}
                activeCount={metrics.active}
                onNavigateProjects={onNavigateProjects}
              />

              <LiveSessionsCard
                audits={audits}
                onlinePhones={onlinePhones}
                onOpenProject={onOpenProject}
              />

              <PipelineFunnelCard
                funnel={metrics.statusFunnel}
                suggestions={metrics.suggestionBreakdown}
                totalAudits={metrics.total}
                onNavigateProjects={onNavigateProjects}
              />
            </div>
          </div>
        </>
      )}
    </div>
  )
}
