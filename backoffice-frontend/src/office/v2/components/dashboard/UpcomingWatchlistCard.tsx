import { useMemo } from 'react'
import { ArrowRight, CalendarClock, Flag, Sun } from 'lucide-react'
import type { AuditSummary } from '../../../../api/contracts'
import type { ProjectFilters, ProjectNavigationIntent } from '../../types'
import {
  computeReadinessScore,
  extractCityOrStreet,
  formatDeadlineCountdown,
  getStatusMeta,
  isAuditClosed,
} from '../../utils/formatters'

export interface UpcomingWatchlistCardProps {
  audits: AuditSummary[]
  loading: boolean
  onOpenProject: (auditId: string, intent?: ProjectNavigationIntent) => void
  onNavigateProjects: (presetFilters?: Partial<ProjectFilters>) => void
}

const URGENCY_PILL = {
  overdue:
    'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20',
  critical:
    'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-600/20',
  soon: 'bg-orange-50 text-orange-800 ring-1 ring-inset ring-orange-600/20',
  normal: 'bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-500/15',
} as const

export function UpcomingWatchlistCard({
  audits,
  loading,
  onOpenProject,
  onNavigateProjects,
}: UpcomingWatchlistCardProps) {
  const { urgentList, totalOpen } = useMemo(() => {
    const open = audits.filter((a) => !isAuditClosed(a.status))
    const sorted = [...open].sort((a, b) => {
      const ta = Date.parse(a.deadline_at)
      const tb = Date.parse(b.deadline_at)
      const safeA = Number.isNaN(ta) ? Number.POSITIVE_INFINITY : ta
      const safeB = Number.isNaN(tb) ? Number.POSITIVE_INFINITY : tb
      return safeA - safeB
    })
    return { urgentList: sorted.slice(0, 5), totalOpen: open.length }
  }, [audits])

  return (
    <section className="flex flex-col rounded-2xl border border-slate-200/90 bg-white">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-5 py-4">
        <div className="flex items-center gap-2">
          <CalendarClock className="h-4 w-4 text-slate-400" />
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              Upcoming Deadlines Watchlist
            </h2>
            <p className="text-xs text-slate-500">
              Next 5 most urgent open site checks sorted by SLA deadline
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() =>
            onNavigateProjects({ status: 'open', sort: 'deadline_asc' })
          }
          className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900"
        >
          View all {totalOpen} open
          <ArrowRight className="h-3.5 w-3.5" />
        </button>
      </div>

      {loading && audits.length === 0 ? (
        <div className="space-y-2.5 p-5">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="h-11 animate-pulse rounded-xl bg-slate-50" />
          ))}
        </div>
      ) : urgentList.length === 0 ? (
        <div className="px-5 py-10 text-center text-xs text-slate-500">
          No open deadlines in the queue.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse text-left">
            <thead>
              <tr className="border-b border-slate-100 bg-slate-50/60 text-[11px] font-medium uppercase tracking-wider text-slate-400">
                <th className="py-2.5 pr-3 pl-5">Property &amp; Homeowner</th>
                <th className="px-3 py-2.5">Stage</th>
                <th className="px-3 py-2.5">Install Readiness</th>
                <th className="px-3 py-2.5">SLA Countdown</th>
                <th className="py-2.5 pr-5 pl-3 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-xs">
              {urgentList.map((audit) => {
                const parsed = extractCityOrStreet(audit.address)
                const statusMeta = getStatusMeta(audit.status, audit.is_overdue)
                const countdown = formatDeadlineCountdown(
                  audit.deadline_at,
                  audit.is_overdue
                )
                const readiness = computeReadinessScore(audit)
                const totalFlags =
                  audit.flags_summary.high +
                  audit.flags_summary.medium +
                  audit.flags_summary.low
                const kwp =
                  audit.property_metadata?.roof?.estimated_pv_capacity_kwp

                const readinessBarColor =
                  readiness >= 75
                    ? 'bg-emerald-500'
                    : readiness >= 50
                      ? 'bg-amber-500'
                      : 'bg-rose-500'

                return (
                  <tr
                    key={audit.audit_id}
                    onClick={() => onOpenProject(audit.audit_id)}
                    className="group cursor-pointer transition-colors hover:bg-slate-50/80"
                  >
                    <td className="py-3 pr-3 pl-5">
                      <div className="flex items-center gap-2">
                        {audit.session_state.homeowner_online && (
                          <span
                            title="Homeowner online now"
                            className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-emerald-500"
                          />
                        )}
                        <div className="min-w-0">
                          <p className="truncate font-semibold text-slate-900">
                            {parsed.street}
                          </p>
                          <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11px] text-slate-500">
                            <span className="truncate">
                              {audit.homeowner_name || audit.homeowner_phone}
                            </span>
                            {parsed.city && (
                              <>
                                <span className="text-slate-300">·</span>
                                <span>{parsed.city}</span>
                              </>
                            )}
                            {typeof kwp === 'number' && kwp > 0 && (
                              <>
                                <span className="text-slate-300">·</span>
                                <span className="rsc-num inline-flex items-center gap-0.5 font-medium text-emerald-700">
                                  <Sun className="h-2.5 w-2.5" />
                                  {kwp.toFixed(1)} kWp
                                </span>
                              </>
                            )}
                          </div>
                        </div>
                      </div>
                    </td>

                    <td className="px-3 py-3">
                      <div className="flex flex-col items-start gap-1">
                        <span
                          className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-medium ${statusMeta.badgeClass}`}
                        >
                          <span
                            className={`h-1.5 w-1.5 rounded-full ${statusMeta.dotClass}`}
                          />
                          {statusMeta.label}
                        </span>
                        {totalFlags > 0 && (
                          <span className="rsc-num inline-flex items-center gap-1 text-[10px] font-medium text-rose-700">
                            <Flag className="h-2.5 w-2.5" />
                            {totalFlags} {totalFlags === 1 ? 'flag' : 'flags'}
                            {audit.flags_summary.needs_site_visit
                              ? ' · Visit'
                              : ''}
                          </span>
                        )}
                      </div>
                    </td>

                    <td className="px-3 py-3">
                      <div className="w-36">
                        <div className="flex items-center justify-between text-[11px]">
                          <span className="rsc-num font-semibold text-slate-800">
                            {readiness}%
                          </span>
                          <span className="rsc-num text-slate-400">
                            {audit.checklist_summary.completed_points}/
                            {audit.checklist_summary.total_points} pts
                          </span>
                        </div>
                        <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                          <div
                            className={`h-full rounded-full transition-all ${readinessBarColor}`}
                            style={{ width: `${Math.max(4, readiness)}%` }}
                          />
                        </div>
                      </div>
                    </td>

                    <td className="px-3 py-3">
                      <span
                        className={`rsc-num inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${URGENCY_PILL[countdown.urgency]}`}
                      >
                        {countdown.label}
                      </span>
                    </td>

                    <td className="py-3 pr-5 pl-3 text-right">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          onOpenProject(audit.audit_id)
                        }}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition-colors group-hover:border-slate-300 group-hover:text-slate-950"
                      >
                        Inspect
                        <ArrowRight className="h-3 w-3 transition-transform group-hover:translate-x-0.5" />
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
