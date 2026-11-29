import { useMemo, useState } from 'react'
import {
  AlertOctagon,
  AlertTriangle,
  Camera,
  Car,
  CheckCircle2,
  ChevronRight,
  Code2,
  Download,
  ExternalLink,
  FileText,
  Flag as FlagIcon,
  Info,
  Loader2,
  MessageSquare,
  Mic,
  RotateCcw,
  ShieldAlert,
  X,
} from 'lucide-react'
import type { AuditDetail, Flag, FlagLevel } from '../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../types'
import {
  formatDateShort,
  formatRelativeTime,
  isAuditClosed,
} from '../../utils/formatters'

export interface ProjectFlagsTabProps {
  audit: AuditDetail
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
  onOpenJsonModal: () => void
  onExportCompleteJson?: () => Promise<void>
  allStepsComplete?: boolean
  unansweredItemsCount?: number
  onRevertDecision?: () => Promise<void>
  onDismissFlag?: (flagId: string) => Promise<void>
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
  onExportCompleteJson,
  allStepsComplete = false,
  unansweredItemsCount = 0,
  onRevertDecision,
  onDismissFlag,
}: ProjectFlagsTabProps) {
  const [filter, setFilter] = useState<FlagFilter>('all')
  const [dismissedIds, setDismissedIds] = useState<Record<string, boolean>>({})
  const [confirmDismissId, setConfirmDismissId] = useState<string | null>(null)
  const [dismissingId, setDismissingId] = useState<string | null>(null)
  const [expandedProofIds, setExpandedProofIds] = useState<Record<string, boolean>>({})
  const [reverting, setReverting] = useState(false)
  const [exporting, setExporting] = useState(false)

  const visibleFlags = useMemo(
    () => audit.flags.filter((flag) => !dismissedIds[flag.flag_id]),
    [audit.flags, dismissedIds]
  )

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
    for (const f of visibleFlags) {
      if (f.level === 'high') high += 1
      else if (f.level === 'medium') medium += 1
      else low += 1
      if (f.needs_site_visit) siteVisit += 1
    }
    return { total: visibleFlags.length, high, medium, low, siteVisit }
  }, [visibleFlags])

  const filteredFlags = useMemo(() => {
    return visibleFlags.filter((flag) => {
      if (filter === 'all') return true
      if (filter === 'site_visit') return flag.needs_site_visit
      return flag.level === filter
    })
  }, [visibleFlags, filter])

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

  return (
    <div className="space-y-5">
      {/* Top Flag Telemetry & Filter Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-slate-200/90 bg-white px-3 py-2 shadow-2xs">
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
            const isRoseHighlight =
              (pill.key === 'high' || pill.key === 'site_visit') && pill.count > 0 && !active
            const isAmberHighlight = pill.key === 'medium' && pill.count > 0 && !active
            return (
              <button
                key={pill.key}
                type="button"
                onClick={() => setFilter(pill.key)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors cursor-pointer ${
                  active
                    ? 'bg-slate-900 text-white shadow-xs'
                    : isRoseHighlight
                      ? 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200 hover:bg-rose-100/80'
                      : isAmberHighlight
                        ? 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200 hover:bg-amber-100/80'
                        : 'bg-slate-100/80 text-slate-600 hover:bg-slate-200/70 hover:text-slate-900'
                }`}
              >
                {pill.key === 'all' && <FlagIcon className="h-3 w-3 opacity-80" />}
                {pill.key === 'high' && <AlertOctagon className="h-3 w-3 opacity-85" />}
                {pill.key === 'medium' && <AlertTriangle className="h-3 w-3 opacity-85" />}
                {pill.key === 'low' && <Info className="h-3 w-3 opacity-80" />}
                {pill.key === 'site_visit' && <Car className="h-3 w-3 opacity-85" />}
                <span>{pill.label}</span>
                <span
                  className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] font-semibold tabular-nums ${
                    active
                      ? 'bg-white/20 text-white'
                      : isRoseHighlight
                        ? 'bg-rose-200/75 text-rose-900'
                        : isAmberHighlight
                          ? 'bg-amber-200/75 text-amber-900'
                          : 'bg-white text-slate-700'
                  }`}
                >
                  {pill.count}
                </span>
              </button>
            )
          })}
        </div>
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
                        className={`relative rounded-xl border p-4 shadow-2xs ${meta.cardClass}`}
                      >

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

                          <div className="relative flex items-center">
                            <button
                              type="button"
                              onClick={() =>
                                setConfirmDismissId((prev) =>
                                  prev === flag.flag_id ? null : flag.flag_id
                                )
                              }
                              aria-expanded={confirmDismissId === flag.flag_id}
                              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600 transition-colors hover:border-slate-300 hover:bg-slate-100 hover:text-slate-900"
                            >
                              <X className="h-3 w-3" />
                              Dismiss
                            </button>

                            {confirmDismissId === flag.flag_id && (
                              <div
                                role="dialog"
                                aria-label="Confirm dismiss flag"
                                className="absolute top-full right-0 z-30 mt-1.5 w-52 rounded-xl border border-slate-200 bg-white p-2.5 shadow-lg"
                              >
                                <p className="text-[11px] font-medium text-slate-700">
                                  Dismiss this flag?
                                </p>
                                <div className="mt-2 flex items-center justify-end gap-1.5">
                                  <button
                                    type="button"
                                    onClick={() => setConfirmDismissId(null)}
                                    className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
                                  >
                                    Cancel
                                  </button>
                                  <button
                                    type="button"
                                    disabled={dismissingId === flag.flag_id}
                                    onClick={async () => {
                                      setDismissingId(flag.flag_id)
                                      try {
                                        if (onDismissFlag) {
                                          await onDismissFlag(flag.flag_id)
                                        } else {
                                          setDismissedIds((prev) => ({
                                            ...prev,
                                            [flag.flag_id]: true,
                                          }))
                                        }
                                        setConfirmDismissId(null)
                                      } finally {
                                        setDismissingId(null)
                                      }
                                    }}
                                    className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-rose-700 disabled:opacity-60"
                                  >
                                    {dismissingId === flag.flag_id && (
                                      <Loader2 className="h-3 w-3 animate-spin" />
                                    )}
                                    Dismiss
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        </div>

                        <p className="mt-2.5 text-sm leading-relaxed font-medium text-slate-900">
                          {flag.text}
                          {flag.guidance_url && (
                            <>
                              {' '}
                              <a
                                href={flag.guidance_url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex items-center gap-1 align-baseline text-xs font-semibold text-slate-600 underline decoration-slate-300 underline-offset-2 transition-colors hover:text-slate-900 hover:decoration-slate-500"
                              >
                                Guidance
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            </>
                          )}
                        </p>

                        {/* Checklist Item Pills */}
                        {flag.item_ids.length > 0 && (
                          <div className="mt-3 flex flex-wrap items-center gap-1.5">
                            <span className="text-[11px] font-medium text-slate-400">
                              Checklist items:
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
                                  className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-700 transition-colors hover:border-slate-400 hover:bg-slate-100 hover:text-slate-900"
                                >
                                  <span>{resolved?.itemTitle ?? itemId}</span>
                                </button>
                              )
                            })}
                          </div>
                        )}

                        {/* Collapsible Proof Chips (folded by default) */}
                        {flag.evidence.length > 0 && (
                          <div className="mt-2.5 space-y-2">
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedProofIds((prev) => ({
                                  ...prev,
                                  [flag.flag_id]: !prev[flag.flag_id],
                                }))
                              }
                              aria-expanded={Boolean(expandedProofIds[flag.flag_id])}
                              className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-400 transition-colors hover:text-slate-700"
                            >
                              <ChevronRight
                                className={`h-3 w-3 transition-transform ${
                                  expandedProofIds[flag.flag_id] ? 'rotate-90' : ''
                                }`}
                              />
                              <span>Proof ({flag.evidence.length})</span>
                            </button>

                            {expandedProofIds[flag.flag_id] && (
                              <div className="flex flex-wrap items-center gap-1.5">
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
                                        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 transition-colors hover:border-slate-400 hover:bg-slate-100 hover:text-slate-900"
                                      >
                                        <Camera className="h-3 w-3 text-slate-500" />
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
                                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 transition-colors hover:border-slate-400 hover:bg-slate-100 hover:text-slate-900"
                                    >
                                      {ev.type === 'voice' ? (
                                        <Mic className="h-3 w-3 text-slate-500" />
                                      ) : (
                                        <MessageSquare className="h-3 w-3 text-slate-500" />
                                      )}
                                      <span className="max-w-[240px] truncate">
                                        {ev.quote ? `“${ev.quote}”` : ev.type.replace(/_/g, ' ')}
                                      </span>
                                    </button>
                                  )
                                })}
                              </div>
                            )}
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
        {/* Decision History */}
        <section className="rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-slate-400" />
              <h3 className="text-sm font-semibold text-slate-900">
                Decision History
              </h3>
            </div>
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
              No final decision recorded yet.
            </div>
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

          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3.5">
            <span className="inline-flex items-center gap-1.5 text-[11px] text-slate-500">
              <FlagIcon className="h-3.5 w-3.5 text-slate-400" />
              {allStepsComplete
                ? 'All audit steps complete · Ready for full JSON export'
                : `${unansweredItemsCount} checklist question${unansweredItemsCount === 1 ? '' : 's'} remaining before full JSON export`}
            </span>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={onOpenJsonModal}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-50 cursor-pointer"
              >
                <Code2 className="h-3.5 w-3.5" />
                Inspect Raw JSON
              </button>
              {onExportCompleteJson && (
                <button
                  type="button"
                  disabled={!allStepsComplete || exporting}
                  title={
                    allStepsComplete
                      ? 'Download complete audit data as JSON'
                      : `Answer all remaining checklist questions (${unansweredItemsCount} left, including installer fields) to enable JSON export`
                  }
                  onClick={async () => {
                    setExporting(true)
                    try {
                      await onExportCompleteJson()
                    } finally {
                      setExporting(false)
                    }
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition-colors ${
                    allStepsComplete
                      ? 'bg-slate-900 text-white hover:bg-slate-800 disabled:opacity-50 cursor-pointer'
                      : 'border border-slate-200 bg-slate-100 text-slate-400 cursor-not-allowed'
                  }`}
                >
                  {exporting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Download className="h-3.5 w-3.5" />
                  )}
                  Export Complete JSON
                </button>
              )}
            </div>
          </div>
        </section>
      </div>
    </div>
  )
}
