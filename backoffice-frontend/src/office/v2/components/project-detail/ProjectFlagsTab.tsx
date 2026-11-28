import { useMemo, useState } from 'react'
import {
  AlertOctagon,
  AlertTriangle,
  Camera,
  Car,
  CheckCircle2,
  ChevronRight,
  Code2,
  ExternalLink,
  FileText,
  Flag as FlagIcon,
  Info,
  Loader2,
  MessageSquare,
  Mic,
  RotateCcw,
  ShieldAlert,
} from 'lucide-react'
import type { AuditDetail, Flag, FlagLevel } from '../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../types'
import {
  formatDateShort,
  formatRelativeTime,
  getRiskTier,
  isAuditClosed,
} from '../../utils/formatters'

export interface ProjectFlagsTabProps {
  audit: AuditDetail
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
  onOpenJsonModal: () => void
  onRevertDecision?: () => Promise<void>
}

type FlagFilter = 'all' | FlagLevel | 'site_visit'

const SEVERITY_META: Record<
  FlagLevel,
  {
    title: string
    badgeClass: string
    cardClass: string
    stripeClass: string
    icon: typeof AlertOctagon
  }
> = {
  high: {
    title: 'High Severity',
    badgeClass: 'bg-rose-100 text-rose-800 ring-1 ring-inset ring-rose-200',
    cardClass: 'border-rose-200/90 bg-white',
    stripeClass: 'bg-rose-500',
    icon: AlertOctagon,
  },
  medium: {
    title: 'Medium Severity',
    badgeClass: 'bg-amber-100 text-amber-800 ring-1 ring-inset ring-amber-200',
    cardClass: 'border-amber-200/90 bg-white',
    stripeClass: 'bg-amber-500',
    icon: AlertTriangle,
  },
  low: {
    title: 'Low Severity',
    badgeClass: 'bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200',
    cardClass: 'border-slate-200/90 bg-white',
    stripeClass: 'bg-slate-400',
    icon: Info,
  },
}

export function ProjectFlagsTab({
  audit,
  onNavigateIntent,
  onOpenJsonModal,
  onRevertDecision,
}: ProjectFlagsTabProps) {
  const [filter, setFilter] = useState<FlagFilter>('all')
  const [reverting, setReverting] = useState(false)

  const itemLookup = useMemo(() => {
    const map = new Map<string, { pointId: string; pointTitle: string; itemTitle: string }>()
    for (const pt of Object.values(audit.checklist.points)) {
      for (const item of Object.values(pt.items)) {
        map.set(item.item_id, {
          pointId: pt.point_id,
          pointTitle: pt.title || pt.point_id,
          itemTitle: item.title,
        })
      }
    }
    return map
  }, [audit.checklist.points])

  const counts = useMemo(() => {
    let high = 0
    let medium = 0
    let low = 0
    let siteVisit = 0
    for (const f of audit.flags) {
      if (f.level === 'high') high += 1
      else if (f.level === 'medium') medium += 1
      else low += 1
      if (f.needs_site_visit) siteVisit += 1
    }
    return { total: audit.flags.length, high, medium, low, siteVisit }
  }, [audit.flags])

  const filteredFlags = useMemo(() => {
    return audit.flags.filter((flag) => {
      if (filter === 'all') return true
      if (filter === 'site_visit') return flag.needs_site_visit
      return flag.level === filter
    })
  }, [audit.flags, filter])

  const groupedFlags = useMemo(() => {
    const groups: Array<{ level: FlagLevel; items: Flag[] }> = [
      { level: 'high', items: [] },
      { level: 'medium', items: [] },
      { level: 'low', items: [] },
    ]
    for (const flag of filteredFlags) {
      const target = groups.find((g) => g.level === flag.level)
      target?.items.push(flag)
    }
    return groups.filter((g) => g.items.length > 0)
  }, [filteredFlags])

  const riskTier = getRiskTier(audit.mismatch.score)

  return (
    <div className="space-y-5">
      {/* Top Flag Telemetry & Filter Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200/90 bg-white px-4 py-3 shadow-2xs">
        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              { key: 'all', label: 'All Flags', count: counts.total },
              { key: 'high', label: 'High', count: counts.high },
              { key: 'medium', label: 'Medium', count: counts.medium },
              { key: 'low', label: 'Low', count: counts.low },
              { key: 'site_visit', label: 'Needs Site Visit', count: counts.siteVisit },
            ] as const
          ).map((pill) => {
            const active = filter === pill.key
            return (
              <button
                key={pill.key}
                type="button"
                onClick={() => setFilter(pill.key)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-slate-900 text-white'
                    : 'bg-slate-50 text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                <span>{pill.label}</span>
                <span
                  className={`rounded-full px-1.5 py-0.2 font-mono text-[10px] tabular-nums ${
                    active
                      ? 'bg-white/20 text-white'
                      : pill.key === 'high' && pill.count > 0
                        ? 'bg-rose-100 text-rose-700'
                        : 'bg-slate-200/80 text-slate-600'
                  }`}
                >
                  {pill.count}
                </span>
              </button>
            )
          })}
        </div>

        {counts.siteVisit > 0 && (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-200 bg-rose-50 px-3 py-1 text-xs font-semibold text-rose-700">
            <Car className="h-3.5 w-3.5" />
            Site Visit Flagged ({counts.siteVisit})
          </span>
        )}
      </div>

      {/* Severity-Grouped Flag Cards */}
      {groupedFlags.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-white px-6 py-12 text-center">
          <CheckCircle2 className="h-8 w-8 text-emerald-500" />
          <p className="mt-2.5 text-sm font-semibold text-slate-900">
            {audit.flags.length === 0
              ? 'No audit flags raised for this property'
              : 'No flags match this filter'}
          </p>
          <p className="mt-1 max-w-md text-xs text-slate-500">
            {audit.flags.length === 0
              ? 'All automated safety, electrical, and roof checks passed without raising issues.'
              : 'Switch back to All Flags to inspect every recorded finding.'}
          </p>
        </div>
      ) : (
        <div className="space-y-5">
          {groupedFlags.map((group) => {
            const meta = SEVERITY_META[group.level]
            const GroupIcon = meta.icon
            return (
              <section key={group.level} className="space-y-2.5">
                <div className="flex items-center gap-2">
                  <GroupIcon
                    className={`h-4 w-4 ${
                      group.level === 'high'
                        ? 'text-rose-600'
                        : group.level === 'medium'
                          ? 'text-amber-600'
                          : 'text-slate-500'
                    }`}
                  />
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600">
                    {meta.title} ({group.items.length})
                  </h3>
                </div>

                <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                  {group.items.map((flag) => {
                    const firstPointId = flag.item_ids
                      .map((id) => itemLookup.get(id)?.pointId)
                      .find(Boolean)

                    return (
                      <article
                        key={flag.flag_id}
                        className={`relative overflow-hidden rounded-xl border p-4 pl-5 shadow-2xs transition-colors hover:border-slate-300 ${meta.cardClass}`}
                      >
                        <span
                          className={`absolute inset-y-0 left-0 w-1 ${meta.stripeClass}`}
                          aria-hidden="true"
                        />

                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span
                              className={`inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${meta.badgeClass}`}
                            >
                              {flag.level}
                            </span>
                            {flag.needs_site_visit && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-rose-600 px-2 py-0.5 text-[10px] font-semibold text-white">
                                <Car className="h-3 w-3" />
                                Needs Site Visit
                              </span>
                            )}
                          </div>

                          {flag.guidance_url && (
                            <a
                              href={flag.guidance_url}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-700 transition-colors hover:border-slate-300 hover:bg-slate-100 hover:text-slate-900"
                            >
                              Guidance
                              <ExternalLink className="h-3 w-3" />
                            </a>
                          )}
                        </div>

                        <p className="mt-2.5 text-sm leading-relaxed font-medium text-slate-900">
                          {flag.text}
                        </p>

                        {/* Affected Item Pills */}
                        {flag.item_ids.length > 0 && (
                          <div className="mt-3 flex flex-wrap items-center gap-1.5">
                            <span className="text-[11px] font-medium text-slate-400">
                              Affected items:
                            </span>
                            {flag.item_ids.map((itemId) => {
                              const resolved = itemLookup.get(itemId)
                              return (
                                <button
                                  key={itemId}
                                  type="button"
                                  onClick={() =>
                                    onNavigateIntent({
                                      tab: 'checklist',
                                      pointId: resolved?.pointId,
                                    })
                                  }
                                  className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-700 transition-colors hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-800"
                                >
                                  <span>{resolved?.itemTitle ?? itemId}</span>
                                </button>
                              )
                            })}
                          </div>
                        )}

                        {/* Clickable Evidence Chips */}
                        {flag.evidence.length > 0 && (
                          <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-slate-100 pt-2.5">
                            <span className="text-[11px] font-medium text-slate-400">
                              Evidence:
                            </span>
                            {flag.evidence.map((ev, idx) => {
                              if (ev.type === 'photo' && ev.file) {
                                return (
                                  <button
                                    key={`${ev.file}-${idx}`}
                                    type="button"
                                    onClick={() =>
                                      onNavigateIntent({
                                        tab: 'photos',
                                        photoFile: ev.file ?? undefined,
                                      })
                                    }
                                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 transition-colors hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-800"
                                  >
                                    <Camera className="h-3 w-3 text-emerald-600" />
                                    <span className="max-w-[180px] truncate font-mono">
                                      {ev.file}
                                    </span>
                                  </button>
                                )
                              }
                              return (
                                <button
                                  key={`${ev.turn_id ?? ev.quote ?? idx}`}
                                  type="button"
                                  onClick={() =>
                                    onNavigateIntent({
                                      tab: 'conversation',
                                      turnId: ev.turn_id ?? undefined,
                                      pointId: firstPointId,
                                    })
                                  }
                                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 transition-colors hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-800"
                                >
                                  {ev.type === 'voice' ? (
                                    <Mic className="h-3 w-3 text-indigo-500" />
                                  ) : (
                                    <MessageSquare className="h-3 w-3 text-indigo-500" />
                                  )}
                                  <span className="max-w-[240px] truncate">
                                    {ev.quote ? `“${ev.quote}”` : ev.type.replace(/_/g, ' ')}
                                  </span>
                                </button>
                              )
                            })}
                          </div>
                        )}
                      </article>
                    )
                  })}
                </div>
              </section>
            )
          })}
        </div>
      )}

      {/* Bottom Audit Trail & Raw Context JSON */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* Decision History & Mismatch Audit */}
        <section className="rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-slate-400" />
              <h3 className="text-sm font-semibold text-slate-900">
                Decision History &amp; Mismatch Audit
              </h3>
            </div>
            <span
              className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold tabular-nums ${riskTier.badgeClass}`}
            >
              Score {audit.mismatch.score.toFixed(1)}
            </span>
          </div>

          {audit.decision ? (
            <div className="mt-3.5 rounded-lg border border-slate-200 bg-slate-50/80 p-3.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="rounded-md bg-slate-900 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-white">
                    {audit.decision.choice}
                  </span>
                  <span className="font-semibold text-slate-900">{audit.decision.by}</span>
                </div>
                <span className="text-[11px] text-slate-500 tabular-nums">
                  {formatDateShort(audit.decision.at)} ({formatRelativeTime(audit.decision.at)})
                </span>
              </div>
              {audit.decision.note && (
                <p className="mt-2 rounded-md bg-white px-2.5 py-1.5 text-slate-700 ring-1 ring-inset ring-slate-200/80">
                  {audit.decision.note}
                </p>
              )}
              {isAuditClosed(audit.status) && onRevertDecision && (
                <div className="mt-3 flex justify-end">
                  <button
                    type="button"
                    disabled={reverting}
                    onClick={async () => {
                      setReverting(true)
                      try {
                        await onRevertDecision()
                      } finally {
                        setReverting(false)
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                  >
                    {reverting ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <RotateCcw className="h-3 w-3" />
                    )}
                    Revert Decision
                  </button>
                </div>
              )}
            </div>
          ) : (
            <div className="mt-3.5 rounded-lg border border-dashed border-slate-200 bg-slate-50/60 px-3.5 py-4 text-xs text-slate-500">
              No final decision recorded yet. Current AI recommendation:{' '}
              <strong className="text-slate-800">
                {audit.mismatch.suggestion === 'visit'
                  ? 'Site Visit'
                  : audit.mismatch.suggestion === 'call'
                    ? 'Schedule Call'
                    : audit.checklist.total_points > 0 &&
                        audit.checklist.completed_points >= audit.checklist.total_points
                      ? 'Approve'
                      : 'Collect remaining checklist items'}
              </strong>
              .
            </div>
          )}

          {audit.mismatch.reasons.length > 0 && (
            <details className="group mt-3.5 rounded-lg border border-slate-200/80 bg-slate-50/50 px-3.5 py-2.5">
              <summary className="flex cursor-pointer list-none items-center gap-1.5 text-xs font-medium text-slate-700 hover:text-slate-900">
                <ChevronRight className="h-3.5 w-3.5 text-slate-400 transition-transform group-open:rotate-90" />
                Mismatch reasons ({audit.mismatch.reasons.length})
              </summary>
              <ul className="mt-2 space-y-1.5 border-t border-slate-200/70 pt-2 text-xs text-slate-600">
                {audit.mismatch.reasons.map((r, idx) => (
                  <li key={idx} className="flex items-start justify-between gap-2">
                    <span>• {r.text}</span>
                    <span className="shrink-0 font-mono text-[11px] font-semibold text-rose-700 tabular-nums">
                      +{r.weight.toFixed(1)}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </section>

        {/* Raw Context JSON & Audit Metadata */}
        <section className="flex flex-col justify-between rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
          <div>
            <div className="flex items-center gap-2">
              <FileText className="h-4 w-4 text-slate-400" />
              <h3 className="text-sm font-semibold text-slate-900">
                Audit Context &amp; Structured Output
              </h3>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              Inspect the canonical checklist output payload or full audit state snapshot for
              downstream CRM/ERP sync and debugging.
            </p>

            <dl className="mt-4 grid grid-cols-2 gap-2.5 text-xs">
              <div className="rounded-lg bg-slate-50/80 px-3 py-2">
                <dt className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                  Audit ID
                </dt>
                <dd className="mt-0.5 truncate font-mono text-[11px] text-slate-800">
                  {audit.audit_id}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50/80 px-3 py-2">
                <dt className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                  Checklist Template
                </dt>
                <dd className="mt-0.5 truncate font-mono text-[11px] text-slate-800">
                  {audit.checklist.template_id}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50/80 px-3 py-2">
                <dt className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                  Session Version
                </dt>
                <dd className="mt-0.5 font-mono text-[11px] text-slate-800 tabular-nums">
                  v{audit.session.version}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50/80 px-3 py-2">
                <dt className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                  Last Activity
                </dt>
                <dd className="mt-0.5 text-[11px] font-medium text-slate-800 tabular-nums">
                  {formatDateShort(audit.updated_at)}
                </dd>
              </div>
            </dl>
          </div>

          <div className="mt-4 flex items-center justify-between gap-2 border-t border-slate-100 pt-3.5">
            <span className="inline-flex items-center gap-1.5 text-[11px] text-slate-500">
              <FlagIcon className="h-3.5 w-3.5 text-slate-400" />
              Checklist Output + Full Audit JSON
            </span>
            <button
              type="button"
              onClick={onOpenJsonModal}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white transition-colors hover:bg-slate-800"
            >
              <Code2 className="h-3.5 w-3.5" />
              Inspect Raw JSON
            </button>
          </div>
        </section>
      </div>
    </div>
  )
}
