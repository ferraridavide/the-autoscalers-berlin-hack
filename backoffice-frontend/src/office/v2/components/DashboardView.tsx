import { useMemo, useState } from 'react'
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  Flag,
  PhoneCall,
  Plus,
  Search,
  Sparkles,
  X,
} from 'lucide-react'
import type { AuditStatus, AuditSummary, OnlinePhone } from '../../../api/contracts'
import { normalizePhoneNumber } from '../../../api/contracts'
import type { ProjectFilters, ProjectNavigationIntent } from '../types'
import {
  extractCityOrStreet,
  formatRelativeTime,
  getEffectiveChecklistTotal,
} from '../utils/formatters'

export interface DashboardViewProps {
  audits: AuditSummary[]
  onlinePhones: OnlinePhone[]
  loading: boolean
  onOpenProject: (auditId: string, intent?: ProjectNavigationIntent) => void
  onNavigateProjects: (presetFilters?: Partial<ProjectFilters>) => void
  onCreateNewAudit: () => void
  onNudgeAudit?: (auditId: string) => Promise<void>
}

const STATUS_META_LIST: Array<{
  key: AuditStatus
  label: string
  dotClass: string
  pillClass: string
  sortPriority: number
}> = [
  {
    key: 'in_progress',
    label: 'In progress',
    dotClass: 'bg-sky-500',
    pillClass: 'bg-sky-50 text-sky-700 ring-1 ring-inset ring-sky-600/20',
    sortPriority: 50,
  },
  {
    key: 'submitted',
    label: 'Awaits approval',
    dotClass: 'bg-teal-500',
    pillClass: 'bg-teal-50 text-teal-700 ring-1 ring-inset ring-teal-600/20',
    sortPriority: 100,
  },
  {
    key: 'more_requested',
    label: 'Requires attention',
    dotClass: 'bg-orange-500',
    pillClass: 'bg-orange-50 text-orange-700 ring-1 ring-inset ring-orange-600/20',
    sortPriority: 90,
  },
  {
    key: 'pending_contact',
    label: 'Pending contact',
    dotClass: 'bg-slate-400',
    pillClass: 'bg-slate-100 text-slate-600 ring-1 ring-inset ring-slate-500/20',
    sortPriority: 40,
  },
  {
    key: 'approved',
    label: 'Approved',
    dotClass: 'bg-emerald-500',
    pillClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
    sortPriority: 20,
  },
  {
    key: 'call',
    label: 'Call scheduled',
    dotClass: 'bg-indigo-500',
    pillClass: 'bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-600/20',
    sortPriority: 75,
  },
  {
    key: 'call_confirmed',
    label: 'Call accepted',
    dotClass: 'bg-emerald-500',
    pillClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
    sortPriority: 70,
  },
  {
    key: 'call_rejected',
    label: 'Call rejected',
    dotClass: 'bg-rose-500',
    pillClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20',
    sortPriority: 105,
  },
  {
    key: 'visit',
    label: 'Site visit',
    dotClass: 'bg-rose-500',
    pillClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20',
    sortPriority: 85,
  },
]

const STATUS_META_BY_KEY = new Map(STATUS_META_LIST.map((s) => [s.key, s]))

function getOpenIntent(audit: AuditSummary): ProjectNavigationIntent {
  if (
    audit.status === 'call' ||
    audit.status === 'call_confirmed' ||
    audit.status === 'call_rejected'
  ) {
    return { tab: 'conversation' }
  }
  const isClosed = audit.status === 'approved' || audit.status === 'visit'
  if (
    !isClosed &&
    (audit.flags_summary.needs_site_visit || audit.flags_summary.high > 0)
  ) {
    return { tab: 'flags' }
  }
  if (audit.status === 'in_progress' || audit.status === 'more_requested') {
    return { tab: 'conversation' }
  }
  return { tab: 'overview' }
}

function matchesQuery(audit: AuditSummary, q: string): boolean {
  if (!q) return true
  const needle = q.toLowerCase()
  return (
    audit.address.toLowerCase().includes(needle) ||
    (audit.homeowner_name ?? '').toLowerCase().includes(needle) ||
    audit.homeowner_phone.toLowerCase().includes(needle)
  )
}

export function DashboardView({
  audits,
  onlinePhones,
  loading,
  onOpenProject,
  onCreateNewAudit,
}: DashboardViewProps) {
  const [selectedStatuses, setSelectedStatuses] = useState<Set<AuditStatus>>(() => new Set())
  const [searchQuery, setSearchQuery] = useState('')

  const onlinePhoneSet = useMemo(
    () => new Set(onlinePhones.map((p) => normalizePhoneNumber(p.phone_number))),
    [onlinePhones]
  )

  const isHomeownerOnline = (audit: AuditSummary): boolean =>
    audit.session_state.homeowner_online ||
    onlinePhoneSet.has(normalizePhoneNumber(audit.homeowner_phone))

  const statusCounts = useMemo(() => {
    const counts = new Map<AuditStatus, number>()
    for (const a of audits) {
      counts.set(a.status, (counts.get(a.status) ?? 0) + 1)
    }
    return counts
  }, [audits])

  const { visibleProjects, waitingOnHomeowners, recentlyApproved } = useMemo(() => {
    const q = searchQuery.trim()
    const queryFiltered = audits.filter((a) => matchesQuery(a, q))

    const filtered =
      selectedStatuses.size === 0
        ? [...queryFiltered]
        : queryFiltered.filter((a) => selectedStatuses.has(a.status))

    filtered.sort((a, b) => {
      const pa = STATUS_META_BY_KEY.get(a.status)?.sortPriority ?? 0
      const pb = STATUS_META_BY_KEY.get(b.status)?.sortPriority ?? 0
      if (pb !== pa) return pb - pa
      return (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0)
    })

    const waiting = queryFiltered.filter(
      (a) =>
        a.status === 'in_progress' ||
        a.status === 'more_requested' ||
        a.status === 'pending_contact'
    )
    waiting.sort((a, b) => {
      const aOnline =
        a.session_state.homeowner_online ||
        onlinePhoneSet.has(normalizePhoneNumber(a.homeowner_phone))
          ? 1
          : 0
      const bOnline =
        b.session_state.homeowner_online ||
        onlinePhoneSet.has(normalizePhoneNumber(b.homeowner_phone))
          ? 1
          : 0
      if (bOnline !== aOnline) return bOnline - aOnline
      const ta = Date.parse(a.session_state.last_activity_at ?? a.updated_at) || 0
      const tb = Date.parse(b.session_state.last_activity_at ?? b.updated_at) || 0
      return tb - ta
    })

    const approved = queryFiltered
      .filter((a) => a.status === 'approved')
      .sort((a, b) => (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0))
      .slice(0, 4)

    return {
      visibleProjects: filtered,
      waitingOnHomeowners: waiting,
      recentlyApproved: approved,
    }
  }, [audits, selectedStatuses, searchQuery, onlinePhoneSet])

  const awaitsApprovalCount = statusCounts.get('submitted') ?? 0
  const requiresAttentionCount = statusCounts.get('more_requested') ?? 0
  const callScheduledCount = statusCounts.get('call') ?? 0
  const inProgressCount = statusCounts.get('in_progress') ?? 0

  const isAllSelected = selectedStatuses.size === 0

  const toggleStatusFilter = (target: AuditStatus) => {
    setSelectedStatuses((prev) => {
      const next = new Set(prev)
      if (next.has(target)) {
        next.delete(target)
      } else {
        next.add(target)
      }
      return next
    })
  }

  return (
    <div className="rsc-fade-in mx-auto w-full max-w-[1360px] space-y-5 px-4 py-6 sm:px-6 lg:px-8">
      {/* 1. Clean Single-Row Header */}
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold tracking-tight text-slate-900">Dashboard</h1>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative w-56 sm:w-64">
            <Search className="pointer-events-none absolute top-1/2 left-3 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search address or homeowner…"
              className="w-full rounded-xl border border-slate-200 bg-white py-2 pr-7 pl-8 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/15"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                aria-label="Clear search"
                className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-slate-700 cursor-pointer"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>

          <button
            type="button"
            onClick={onCreateNewAudit}
            className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white shadow-2xs transition-colors hover:bg-slate-800 cursor-pointer"
          >
            <Plus className="h-3.5 w-3.5" />
            New Project
          </button>
        </div>
      </header>

      {/* Empty workspace state */}
      {!loading && audits.length === 0 ? (
        <section className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-16 text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-emerald-50 text-emerald-600 ring-1 ring-inset ring-emerald-600/15">
            <Sparkles className="h-5 w-5" />
          </div>
          <h2 className="mt-4 text-base font-semibold text-slate-900">No projects yet</h2>
          <p className="mt-1 max-w-sm text-xs leading-relaxed text-slate-500">
            Create a project to send an AI-guided pre-install checklist to a homeowner.
          </p>
          <button
            type="button"
            onClick={onCreateNewAudit}
            className="mt-5 inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 cursor-pointer"
          >
            <Plus className="h-3.5 w-3.5" />
            New Project
          </button>
        </section>
      ) : (
        <>
          {/* 2. Compact 4-Stat Strip (aligned with sidebar statuses) */}
          <section
            aria-label="Project summary"
            className="grid grid-cols-2 gap-3 lg:grid-cols-4"
          >
            <button
              type="button"
              onClick={() => toggleStatusFilter('submitted')}
              className={`flex items-center justify-between rounded-xl border bg-white px-4 py-3.5 text-left transition-all cursor-pointer ${
                selectedStatuses.has('submitted')
                  ? 'border-teal-400 ring-2 ring-teal-500/15'
                  : 'border-slate-200/90 hover:border-slate-300'
              }`}
            >
              <div>
                <p className="text-xs font-medium text-slate-500">Awaits approval</p>
                <p className="rsc-num mt-1 text-2xl font-semibold tracking-tight text-slate-900">
                  {awaitsApprovalCount}
                </p>
              </div>
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-teal-50 text-teal-600">
                <ClipboardCheck className="h-4.5 w-4.5" />
              </div>
            </button>

            <button
              type="button"
              onClick={() => toggleStatusFilter('more_requested')}
              className={`flex items-center justify-between rounded-xl border bg-white px-4 py-3.5 text-left transition-all cursor-pointer ${
                selectedStatuses.has('more_requested')
                  ? 'border-orange-400 ring-2 ring-orange-500/15'
                  : 'border-slate-200/90 hover:border-slate-300'
              }`}
            >
              <div>
                <p className="text-xs font-medium text-slate-500">Requires attention</p>
                <p className="rsc-num mt-1 text-2xl font-semibold tracking-tight text-slate-900">
                  {requiresAttentionCount}
                </p>
              </div>
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-orange-50 text-orange-600">
                <AlertCircle className="h-4.5 w-4.5" />
              </div>
            </button>

            <button
              type="button"
              onClick={() => toggleStatusFilter('call')}
              className={`flex items-center justify-between rounded-xl border bg-white px-4 py-3.5 text-left transition-all cursor-pointer ${
                selectedStatuses.has('call')
                  ? 'border-indigo-400 ring-2 ring-indigo-500/15'
                  : 'border-slate-200/90 hover:border-slate-300'
              }`}
            >
              <div>
                <p className="text-xs font-medium text-slate-500">Call scheduled</p>
                <p className="rsc-num mt-1 text-2xl font-semibold tracking-tight text-slate-900">
                  {callScheduledCount}
                </p>
              </div>
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
                <PhoneCall className="h-4.5 w-4.5" />
              </div>
            </button>

            <button
              type="button"
              onClick={() => toggleStatusFilter('in_progress')}
              className={`flex items-center justify-between rounded-xl border bg-white px-4 py-3.5 text-left transition-all cursor-pointer ${
                selectedStatuses.has('in_progress')
                  ? 'border-sky-400 ring-2 ring-sky-500/15'
                  : 'border-slate-200/90 hover:border-slate-300'
              }`}
            >
              <div>
                <p className="text-xs font-medium text-slate-500">In progress</p>
                <p className="rsc-num mt-1 text-2xl font-semibold tracking-tight text-slate-900">
                  {inProgressCount}
                </p>
              </div>
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-50 text-sky-600">
                <Clock className="h-4.5 w-4.5" />
              </div>
            </button>
          </section>

          {/* 3. Main 2-Column Workspace */}
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
            {/* Primary Column: Projects Queue with Sidebar-Aligned Filter Pills */}
            <section className="flex flex-col rounded-2xl border border-slate-200/90 bg-white xl:col-span-8">
              <div className="space-y-2.5 border-b border-slate-100 px-5 py-3.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <h2 className="text-sm font-semibold text-slate-900">Projects</h2>
                    <span className="rsc-num rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600">
                      {visibleProjects.length}
                    </span>
                  </div>
                </div>

                {/* Exact Sidebar Status Filter Pills (Multiselect) */}
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={() => setSelectedStatuses(new Set())}
                    className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer ${
                      isAllSelected
                        ? 'bg-slate-900 text-white'
                        : 'bg-slate-100 text-slate-600 hover:bg-slate-200/70'
                    }`}
                  >
                    <span>All</span>
                    <span className="rsc-num opacity-75">{audits.length}</span>
                  </button>

                  {STATUS_META_LIST.map((opt) => {
                    const count = statusCounts.get(opt.key) ?? 0
                    if (count === 0 && opt.key !== 'approved') return null
                    const active = selectedStatuses.has(opt.key)
                    return (
                      <button
                        key={opt.key}
                        type="button"
                        onClick={() => toggleStatusFilter(opt.key)}
                        aria-pressed={active}
                        className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer ${
                          active
                            ? 'bg-slate-900 text-white'
                            : 'bg-slate-100 text-slate-600 hover:bg-slate-200/70'
                        }`}
                      >
                        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${opt.dotClass}`} />
                        <span>{opt.label}</span>
                        <span className="rsc-num opacity-75">{count}</span>
                      </button>
                    )
                  })}
                </div>
              </div>

              <div className="divide-y divide-slate-100">
                {loading && audits.length === 0 ? (
                  <div className="space-y-2.5 p-5">
                    {Array.from({ length: 4 }).map((_, idx) => (
                      <div key={idx} className="h-14 animate-pulse rounded-xl bg-slate-50" />
                    ))}
                  </div>
                ) : visibleProjects.length === 0 ? (
                  <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
                    <div className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-50 text-emerald-600">
                      <CheckCircle2 className="h-5 w-5" />
                    </div>
                    <p className="mt-3 text-sm font-semibold text-slate-900">
                      No matching projects
                    </p>
                    <p className="mt-1 text-xs text-slate-500">
                      Try clearing your search or switching back to All.
                    </p>
                  </div>
                ) : (
                  visibleProjects.map((audit) => {
                    const parsed = extractCityOrStreet(audit.address)
                    const meta = STATUS_META_BY_KEY.get(audit.status)
                    const { completed_points } = audit.checklist_summary
                    const total_points = getEffectiveChecklistTotal(audit.checklist_summary)
                    const pct =
                      total_points > 0 ? Math.round((completed_points / total_points) * 100) : 0
                    const online = isHomeownerOnline(audit)
                    const flagCount = audit.flags_summary.high + audit.flags_summary.medium

                    return (
                      <button
                        key={audit.audit_id}
                        type="button"
                        onClick={() => onOpenProject(audit.audit_id, getOpenIntent(audit))}
                        className="group flex w-full items-center justify-between gap-4 px-5 py-3.5 text-left transition-colors hover:bg-slate-50/80 cursor-pointer"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="truncate text-sm font-semibold text-slate-900 group-hover:text-emerald-700">
                              {parsed.shortLabel}
                            </span>
                            {meta && (
                              <span
                                className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${meta.pillClass}`}
                              >
                                <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
                                {meta.label}
                              </span>
                            )}
                            {flagCount > 0 && (
                              <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-rose-50 px-2 py-0.5 text-[10.5px] font-semibold text-rose-700 ring-1 ring-inset ring-rose-600/20">
                                <Flag className="h-2.5 w-2.5" />
                                {flagCount}
                              </span>
                            )}
                          </div>

                          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-slate-500">
                            <span className="inline-flex items-center gap-1.5">
                              {online && (
                                <span
                                  className="h-1.5 w-1.5 rounded-full bg-emerald-500"
                                  title="Homeowner online"
                                />
                              )}
                              <span className="font-medium text-slate-700">
                                {audit.homeowner_name || 'Homeowner'}
                              </span>
                            </span>
                            <span className="text-slate-300">·</span>
                            <span className="font-mono text-[11px] text-slate-400">
                              {audit.homeowner_phone}
                            </span>
                          </div>
                        </div>

                        <div className="flex shrink-0 items-center gap-4">
                          {/* Compact checklist progress */}
                          <div className="hidden w-24 sm:block">
                            <div className="flex items-center justify-between text-[11px]">
                              <span className="text-slate-400">Checklist</span>
                              <span className="rsc-num font-semibold text-slate-700">
                                {completed_points}/{total_points}
                              </span>
                            </div>
                            <div className="relative mt-1 h-1.5 w-full overflow-hidden rounded-full">
                              <div
                                className={`absolute inset-0 opacity-25 ${meta?.dotClass ?? 'bg-slate-400'}`}
                              />
                              <div
                                className={`relative h-full rounded-full ${meta?.dotClass ?? 'bg-slate-400'}`}
                                style={{ width: `${Math.min(100, pct)}%` }}
                              />
                            </div>
                          </div>

                          <span className="rsc-num w-14 text-right text-[11px] text-slate-400">
                            {formatRelativeTime(audit.updated_at)}
                          </span>

                          <ArrowRight className="h-4 w-4 text-slate-300 transition-transform group-hover:translate-x-0.5 group-hover:text-slate-700" />
                        </div>
                      </button>
                    )
                  })
                )}
              </div>
            </section>

            {/* Secondary Column: Waiting on Homeowners + Recently Approved */}
            <div className="space-y-5 xl:col-span-4">
              <section className="flex flex-col rounded-2xl border border-slate-200/90 bg-white">
                <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
                  <div className="flex items-center gap-2">
                    <h2 className="text-sm font-semibold text-slate-900">
                      Waiting on Homeowners
                    </h2>
                    <span className="rsc-num rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600">
                      {waitingOnHomeowners.length}
                    </span>
                  </div>
                </div>

                <div className="divide-y divide-slate-100">
                  {waitingOnHomeowners.length === 0 ? (
                    <div className="px-5 py-8 text-center text-xs text-slate-400">
                      No projects currently waiting on homeowner replies.
                    </div>
                  ) : (
                    waitingOnHomeowners.slice(0, 7).map((audit) => {
                      const parsed = extractCityOrStreet(audit.address)
                      const { completed_points } = audit.checklist_summary
                    const total_points = getEffectiveChecklistTotal(audit.checklist_summary)
                      const pct =
                        total_points > 0 ? Math.round((completed_points / total_points) * 100) : 0
                      const online = isHomeownerOnline(audit)

                      return (
                        <button
                          key={audit.audit_id}
                          type="button"
                          onClick={() => onOpenProject(audit.audit_id, { tab: 'conversation' })}
                          className="group flex w-full flex-col gap-2 px-5 py-3 text-left transition-colors hover:bg-slate-50/80 cursor-pointer"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <p className="truncate text-xs font-semibold text-slate-900 group-hover:text-emerald-700">
                                {parsed.shortLabel}
                              </p>
                              <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-slate-500">
                                {online && (
                                  <span
                                    className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500"
                                    title="Online now"
                                  />
                                )}
                                <span className="truncate">
                                  {audit.homeowner_name || audit.homeowner_phone}
                                </span>
                              </div>
                            </div>
                            <span className="rsc-num shrink-0 text-[11px] text-slate-400">
                              {formatRelativeTime(
                                audit.session_state.last_activity_at ?? audit.updated_at
                              )}
                            </span>
                          </div>

                          <div className="flex items-center gap-2">
                            <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-100">
                              <div
                                className="h-full rounded-full bg-sky-500"
                                style={{ width: `${Math.min(100, pct)}%` }}
                              />
                            </div>
                            <span className="rsc-num text-[11px] font-medium text-slate-500">
                              {completed_points}/{total_points}
                            </span>
                          </div>
                        </button>
                      )
                    })
                  )}
                </div>

                {waitingOnHomeowners.length > 7 && (
                  <button
                    type="button"
                    onClick={() => setSelectedStatuses(new Set(['in_progress']))}
                    className="border-t border-slate-100 px-5 py-2.5 text-center text-xs font-semibold text-slate-600 transition-colors hover:bg-slate-50 hover:text-slate-900 cursor-pointer"
                  >
                    View all {waitingOnHomeowners.length} waiting
                  </button>
                )}
              </section>

              {recentlyApproved.length > 0 && (
                <section className="flex flex-col rounded-2xl border border-slate-200/90 bg-white">
                  <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
                    <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                      Recently Approved
                    </h2>
                    <button
                      type="button"
                      onClick={() => setSelectedStatuses(new Set(['approved']))}
                      className="text-[11px] font-semibold text-emerald-700 hover:underline cursor-pointer"
                    >
                      View all
                    </button>
                  </div>
                  <div className="divide-y divide-slate-100">
                    {recentlyApproved.map((audit) => {
                      const parsed = extractCityOrStreet(audit.address)
                      return (
                        <button
                          key={audit.audit_id}
                          type="button"
                          onClick={() => onOpenProject(audit.audit_id, { tab: 'overview' })}
                          className="flex w-full items-center justify-between gap-2 px-5 py-2.5 text-left transition-colors hover:bg-slate-50/80 cursor-pointer"
                        >
                          <div className="min-w-0">
                            <p className="truncate text-xs font-medium text-slate-800">
                              {parsed.shortLabel}
                            </p>
                            <p className="truncate text-[11px] text-slate-400">
                              {audit.homeowner_name || audit.homeowner_phone}
                            </p>
                          </div>
                          <span className="rsc-num shrink-0 text-[11px] text-slate-400">
                            {formatRelativeTime(audit.updated_at)}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                </section>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
