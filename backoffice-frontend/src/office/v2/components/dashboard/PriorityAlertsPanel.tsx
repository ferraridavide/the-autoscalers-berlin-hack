import { useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Bell,
  Camera,
  Check,
  CheckCircle2,
  Clock,
  Flag,
  Loader2,
  ShieldAlert,
  Sparkles,
} from 'lucide-react'
import type {
  AlertSeverity,
  PriorityAlert,
  ProjectNavigationIntent,
} from '../../types'
import { extractCityOrStreet } from '../../utils/formatters'

export interface PriorityAlertsPanelProps {
  alerts: PriorityAlert[]
  loading: boolean
  onOpenProject: (auditId: string, intent?: ProjectNavigationIntent) => void
  onNudgeAudit: (auditId: string) => Promise<void>
}

type AlertFilter = 'all' | 'urgent' | 'ready'

const SEVERITY_STYLE: Record<
  AlertSeverity,
  {
    bar: string
    iconBg: string
    iconColor: string
    badge: string
    badgeLabel: string
  }
> = {
  critical: {
    bar: 'bg-rose-500',
    iconBg: 'bg-rose-50 ring-1 ring-inset ring-rose-600/15',
    iconColor: 'text-rose-600',
    badge: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20',
    badgeLabel: 'Critical',
  },
  high: {
    bar: 'bg-amber-500',
    iconBg: 'bg-amber-50 ring-1 ring-inset ring-amber-600/15',
    iconColor: 'text-amber-600',
    badge: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-600/20',
    badgeLabel: 'High',
  },
  medium: {
    bar: 'bg-indigo-500',
    iconBg: 'bg-indigo-50 ring-1 ring-inset ring-indigo-600/15',
    iconColor: 'text-indigo-600',
    badge: 'bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-600/20',
    badgeLabel: 'Action',
  },
  info: {
    bar: 'bg-emerald-500',
    iconBg: 'bg-emerald-50 ring-1 ring-inset ring-emerald-600/15',
    iconColor: 'text-emerald-600',
    badge: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
    badgeLabel: 'Ready',
  },
}

function AlertCategoryIcon({
  category,
  className,
}: {
  category: PriorityAlert['category']
  className?: string
}) {
  switch (category) {
    case 'overdue':
      return <Clock className={className} />
    case 'site_visit_flag':
      return <Flag className={className} />
    case 'ready_to_approve':
      return <CheckCircle2 className={className} />
    case 'retake_stall':
      return <Camera className={className} />
    case 'high_mismatch':
      return <ShieldAlert className={className} />
    default:
      return <AlertTriangle className={className} />
  }
}

export function PriorityAlertsPanel({
  alerts,
  loading,
  onOpenProject,
  onNudgeAudit,
}: PriorityAlertsPanelProps) {
  const [filter, setFilter] = useState<AlertFilter>('all')
  const [nudgingIds, setNudgingIds] = useState<Record<string, boolean>>({})
  const [nudgedIds, setNudgedIds] = useState<Record<string, boolean>>({})

  const urgentCount = useMemo(
    () =>
      alerts.filter((a) => a.severity === 'critical' || a.severity === 'high')
        .length,
    [alerts]
  )

  const readyCount = useMemo(
    () => alerts.filter((a) => a.category === 'ready_to_approve').length,
    [alerts]
  )

  const visibleAlerts = useMemo(() => {
    if (filter === 'urgent') {
      return alerts.filter(
        (a) => a.severity === 'critical' || a.severity === 'high'
      )
    }
    if (filter === 'ready') {
      return alerts.filter((a) => a.category === 'ready_to_approve')
    }
    return alerts
  }, [alerts, filter])

  async function handleNudgeClick(
    e: React.MouseEvent,
    alert: PriorityAlert
  ) {
    e.stopPropagation()
    if (nudgingIds[alert.auditId]) return
    setNudgingIds((prev) => ({ ...prev, [alert.auditId]: true }))
    try {
      await onNudgeAudit(alert.auditId)
      setNudgedIds((prev) => ({ ...prev, [alert.auditId]: true }))
      window.setTimeout(() => {
        setNudgedIds((prev) => {
          const next = { ...prev }
          delete next[alert.auditId]
          return next
        })
      }, 3500)
    } finally {
      setNudgingIds((prev) => {
        const next = { ...prev }
        delete next[alert.auditId]
        return next
      })
    }
  }

  function handlePrimaryAction(e: React.MouseEvent, alert: PriorityAlert) {
    if (alert.action === 'nudge') {
      void handleNudgeClick(e, alert)
      return
    }
    e.stopPropagation()
    const fallbackIntent: ProjectNavigationIntent | undefined =
      alert.action === 'flags'
        ? { tab: 'flags' }
        : alert.action === 'approve'
          ? { tab: 'overview' }
          : undefined
    onOpenProject(alert.auditId, alert.intent ?? fallbackIntent)
  }

  return (
    <section className="flex flex-col rounded-2xl border border-slate-200/90 bg-white">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-slate-900 text-white">
            <Sparkles className="h-3.5 w-3.5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-semibold text-slate-900">
                Priority Queue &amp; Actions
              </h2>
              <span className="rsc-num rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600">
                {alerts.length}
              </span>
            </div>
            <p className="text-xs text-slate-500">
              Ranked by SLA urgency, site-visit risk, and review readiness
            </p>
          </div>
        </div>

        {alerts.length > 0 && (
          <div className="inline-flex items-center rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-xs">
            {(
              [
                { id: 'all', label: 'All', count: alerts.length },
                { id: 'urgent', label: 'Urgent', count: urgentCount },
                { id: 'ready', label: 'Ready', count: readyCount },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setFilter(tab.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  filter === tab.id
                    ? 'bg-white text-slate-900 shadow-xs'
                    : 'text-slate-500 hover:text-slate-800'
                }`}
              >
                <span>{tab.label}</span>
                <span className="rsc-num text-[10px] text-slate-400">
                  {tab.count}
                </span>
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Body */}
      <div className="divide-y divide-slate-100">
        {loading && alerts.length === 0 ? (
          <div className="space-y-3 p-5">
            {Array.from({ length: 3 }).map((_, i) => (
              <div
                key={i}
                className="h-16 animate-pulse rounded-xl bg-slate-50"
              />
            ))}
          </div>
        ) : visibleAlerts.length === 0 ? (
          <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
            <div className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-50 text-emerald-600">
              <CheckCircle2 className="h-5 w-5" />
            </div>
            <p className="mt-3 text-sm font-semibold text-slate-900">
              {filter === 'all'
                ? 'Queue is clear'
                : 'No matching alerts in this view'}
            </p>
            <p className="mt-1 max-w-xs text-xs text-slate-500">
              {filter === 'all'
                ? 'All active audits are progressing on schedule with no urgent flags or pending sign-offs.'
                : 'Switch back to All to inspect other recommended actions.'}
            </p>
          </div>
        ) : (
          visibleAlerts.slice(0, 8).map((alert) => {
            const style = SEVERITY_STYLE[alert.severity]
            const parsed = extractCityOrStreet(alert.address)
            const isNudging = Boolean(nudgingIds[alert.auditId])
            const isNudged = Boolean(nudgedIds[alert.auditId])

            return (
              <div
                key={alert.id}
                role="button"
                tabIndex={0}
                onClick={() => onOpenProject(alert.auditId, alert.intent)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    onOpenProject(alert.auditId, alert.intent)
                  }
                }}
                className="group relative flex flex-col gap-3 px-5 py-3.5 transition-colors hover:bg-slate-50/80 focus:bg-slate-50 focus:outline-none sm:flex-row sm:items-center sm:justify-between"
              >
                {/* Left severity accent rail */}
                <span
                  aria-hidden="true"
                  className={`absolute top-3 bottom-3 left-0 w-0.5 rounded-r-full ${style.bar}`}
                />

                <div className="flex min-w-0 items-start gap-3">
                  <div
                    className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${style.iconBg}`}
                  >
                    <AlertCategoryIcon
                      category={alert.category}
                      className={`h-4 w-4 ${style.iconColor}`}
                    />
                  </div>

                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-sm font-semibold text-slate-900">
                        {alert.title}
                      </span>
                      <span
                        className={`rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${style.badge}`}
                      >
                        {style.badgeLabel}
                      </span>
                    </div>

                    <p className="mt-0.5 line-clamp-1 text-xs text-slate-600">
                      {alert.subtitle}
                    </p>

                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-400">
                      <span className="truncate font-medium text-slate-500">
                        {parsed.shortLabel}
                      </span>
                      {alert.homeownerName && (
                        <>
                          <span>·</span>
                          <span className="truncate">{alert.homeownerName}</span>
                        </>
                      )}
                    </div>
                  </div>
                </div>

                {/* Direct 1-click CTA */}
                <div className="flex shrink-0 items-center gap-2 pl-11 sm:pl-2">
                  {alert.action === 'nudge' ? (
                    <>
                      <button
                        type="button"
                        disabled={isNudging}
                        onClick={(e) => handlePrimaryAction(e, alert)}
                        className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all ${
                          isNudged
                            ? 'border border-emerald-200 bg-emerald-50 text-emerald-700'
                            : 'border border-slate-200 bg-white text-slate-800 shadow-2xs hover:border-slate-300 hover:bg-slate-50'
                        } disabled:opacity-60`}
                      >
                        {isNudging ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-500" />
                        ) : isNudged ? (
                          <Check className="h-3.5 w-3.5 text-emerald-600" />
                        ) : (
                          <Bell className="h-3.5 w-3.5 text-amber-600" />
                        )}
                        {isNudged ? 'Nudged' : alert.ctaLabel}
                      </button>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          onOpenProject(alert.auditId, alert.intent)
                        }}
                        title="Inspect project"
                        className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-transparent text-slate-400 transition-colors hover:border-slate-200 hover:bg-white hover:text-slate-700"
                      >
                        <ArrowRight className="h-3.5 w-3.5" />
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      onClick={(e) => handlePrimaryAction(e, alert)}
                      className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all ${
                        alert.action === 'approve'
                          ? 'bg-emerald-600 text-white hover:bg-emerald-700'
                          : alert.action === 'flags'
                            ? 'border border-rose-200 bg-rose-50 text-rose-700 hover:bg-rose-100'
                            : 'border border-slate-200 bg-white text-slate-800 shadow-2xs hover:border-slate-300 hover:bg-slate-50'
                      }`}
                    >
                      <span>{alert.ctaLabel}</span>
                      <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
                    </button>
                  )}
                </div>
              </div>
            )
          })
        )}
      </div>

      {visibleAlerts.length > 8 && (
        <div className="border-t border-slate-100 px-5 py-2.5 text-center text-[11px] text-slate-400">
          Showing top 8 of{' '}
          <span className="rsc-num font-semibold text-slate-600">
            {visibleAlerts.length}
          </span>{' '}
          prioritized items
        </div>
      )}
    </section>
  )
}
