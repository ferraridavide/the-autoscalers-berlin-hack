import { useMemo } from 'react'
import {
  AlertTriangle,
  ArrowUpDown,
  Clock,
  Columns2,
  Flag,
  List,
  Map as MapIcon,
  Plus,
  RotateCcw,
  Search,
  X,
} from 'lucide-react'
import type { AuditSummary } from '../../../../api/contracts'
import {
  DEFAULT_PROJECT_FILTERS,
  type DeadlineBucket,
  type ProjectFilters,
  type ProjectSort,
  type ProjectStatusFilter,
  type ProjectsViewMode,
  type RiskFilter,
} from '../../types'
import { matchesDeadlineBucket } from '../../utils/formatters'

export interface FilterToolbarProps {
  audits: AuditSummary[]
  visibleCount: number
  totalFilteredCount: number
  filters: ProjectFilters
  viewMode: ProjectsViewMode
  mapBoundsActive: boolean
  onChangeFilters: (patch: Partial<ProjectFilters>) => void
  onResetFilters: () => void
  onChangeViewMode: (mode: ProjectsViewMode) => void
  onCreateNewAudit: () => void
  onClearMapBoundsFilter?: () => void
}

interface DeadlinePillSpec {
  bucket: DeadlineBucket
  label: string
  activeClass: string
  countClass: string
}

const DEADLINE_PILLS: DeadlinePillSpec[] = [
  {
    bucket: 'all',
    label: 'All',
    activeClass: 'bg-slate-900 text-white border-slate-900 shadow-xs',
    countClass: 'bg-slate-200/80 text-slate-700',
  },
  {
    bucket: 'overdue',
    label: 'Overdue',
    activeClass: 'bg-rose-600 text-white border-rose-600 shadow-xs',
    countClass: 'bg-rose-100 text-rose-700',
  },
  {
    bucket: 'due_24h',
    label: 'Due <24h',
    activeClass: 'bg-amber-600 text-white border-amber-600 shadow-xs',
    countClass: 'bg-amber-100 text-amber-800',
  },
  {
    bucket: 'due_48h',
    label: 'Due <48h',
    activeClass: 'bg-sky-600 text-white border-sky-600 shadow-xs',
    countClass: 'bg-sky-100 text-sky-700',
  },
  {
    bucket: 'due_7d',
    label: 'This Week',
    activeClass: 'bg-slate-800 text-white border-slate-800 shadow-xs',
    countClass: 'bg-slate-100 text-slate-600',
  },
]

const RISK_OPTIONS: Array<{
  value: Exclude<RiskFilter, 'all'>
  label: string
  dotClass: string
  activeClass: string
}> = [
  {
    value: 'high',
    label: 'High Risk',
    dotClass: 'bg-rose-500',
    activeClass: 'border-rose-300 bg-rose-50 text-rose-800',
  },
  {
    value: 'medium',
    label: 'Medium',
    dotClass: 'bg-amber-500',
    activeClass: 'border-amber-300 bg-amber-50 text-amber-800',
  },
  {
    value: 'low',
    label: 'Low',
    dotClass: 'bg-emerald-500',
    activeClass: 'border-emerald-300 bg-emerald-50 text-emerald-800',
  },
]

const VIEW_MODES: Array<{
  mode: ProjectsViewMode
  label: string
  Icon: typeof Columns2
}> = [
  { mode: 'split', label: 'Split', Icon: Columns2 },
  { mode: 'list', label: 'List', Icon: List },
  { mode: 'map', label: 'Map', Icon: MapIcon },
]

export function FilterToolbar({
  audits,
  visibleCount,
  totalFilteredCount,
  filters,
  viewMode,
  mapBoundsActive,
  onChangeFilters,
  onResetFilters,
  onChangeViewMode,
  onCreateNewAudit,
  onClearMapBoundsFilter,
}: FilterToolbarProps) {
  const bucketCounts = useMemo(() => {
    const counts: Record<DeadlineBucket, number> = {
      all: audits.length,
      overdue: 0,
      due_24h: 0,
      due_48h: 0,
      due_7d: 0,
    }
    let onlineCount = 0
    let flaggedCount = 0

    for (const audit of audits) {
      if (matchesDeadlineBucket(audit, 'overdue')) counts.overdue += 1
      if (matchesDeadlineBucket(audit, 'due_24h')) counts.due_24h += 1
      if (matchesDeadlineBucket(audit, 'due_48h')) counts.due_48h += 1
      if (matchesDeadlineBucket(audit, 'due_7d')) counts.due_7d += 1
      if (audit.session_state.homeowner_online) onlineCount += 1
      const flags =
        audit.flags_summary.high + audit.flags_summary.medium + audit.flags_summary.low
      if (flags > 0 || audit.flags_summary.needs_site_visit) flaggedCount += 1
    }

    return { counts, onlineCount, flaggedCount }
  }, [audits])

  const hasActiveFilters =
    filters.search.trim() !== DEFAULT_PROJECT_FILTERS.search ||
    filters.status !== DEFAULT_PROJECT_FILTERS.status ||
    filters.deadline !== DEFAULT_PROJECT_FILTERS.deadline ||
    filters.risk !== DEFAULT_PROJECT_FILTERS.risk ||
    filters.onlineOnly !== DEFAULT_PROJECT_FILTERS.onlineOnly ||
    filters.flaggedOnly !== DEFAULT_PROJECT_FILTERS.flaggedOnly ||
    filters.sort !== DEFAULT_PROJECT_FILTERS.sort ||
    mapBoundsActive

  return (
    <div className="shrink-0 border-b border-slate-200/90 bg-white">
      {/* Row 1: Search, Status, Sort, Layout Switcher, Primary CTA */}
      <div className="flex flex-wrap items-center gap-2.5 px-4 py-2.5 lg:px-5">
        {/* Instant Search */}
        <div className="relative min-w-[220px] flex-1 max-w-md">
          <Search className="pointer-events-none absolute top-1/2 left-3 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
          <input
            type="text"
            value={filters.search}
            onChange={(e) => onChangeFilters({ search: e.target.value })}
            placeholder="Search address, homeowner, phone, ID..."
            aria-label="Search projects"
            className="h-8.5 w-full rounded-lg border border-slate-200 bg-slate-50/80 pr-8 pl-8.5 text-xs text-slate-900 placeholder:text-slate-400 transition-colors focus:border-emerald-500 focus:bg-white focus:ring-2 focus:ring-emerald-500/15 focus:outline-none"
          />
          {filters.search && (
            <button
              type="button"
              onClick={() => onChangeFilters({ search: '' })}
              aria-label="Clear search"
              className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Status Dropdown */}
        <div className="flex items-center">
          <label htmlFor="rsc-status-filter" className="sr-only">
            Filter by status
          </label>
          <select
            id="rsc-status-filter"
            value={filters.status}
            onChange={(e) =>
              onChangeFilters({ status: e.target.value as ProjectStatusFilter })
            }
            className="h-8.5 rounded-lg border border-slate-200 bg-white px-2.5 pr-7 text-xs font-medium text-slate-700 transition-colors hover:border-slate-300 focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/15 focus:outline-none"
          >
            <option value="all">Status: All</option>
            <option value="open">Open Audits</option>
            <option value="in_progress">In Progress</option>
            <option value="submitted">Ready for Review</option>
            <option value="more_requested">More Requested</option>
            <option value="pending_contact">Pending Contact</option>
            <option value="closed">Decided (All)</option>
            <optgroup label="Decided Outcomes">
              <option value="approved">Approved</option>
              <option value="call">Call Scheduled</option>
              <option value="visit">Site Visit</option>
            </optgroup>
          </select>
        </div>

        {/* Sort Dropdown */}
        <div className="relative flex items-center">
          <ArrowUpDown className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-slate-400" />
          <label htmlFor="rsc-sort-filter" className="sr-only">
            Sort projects
          </label>
          <select
            id="rsc-sort-filter"
            value={filters.sort}
            onChange={(e) =>
              onChangeFilters({ sort: e.target.value as ProjectSort })
            }
            className="h-8.5 rounded-lg border border-slate-200 bg-white py-0 pr-7 pl-7.5 text-xs font-medium text-slate-700 transition-colors hover:border-slate-300 focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/15 focus:outline-none"
          >
            <option value="deadline_asc">Sort: Urgent Deadline</option>
            <option value="mismatch_desc">Sort: Highest Mismatch</option>
            <option value="readiness_asc">Sort: Lowest Readiness</option>
            <option value="updated_desc">Sort: Recently Updated</option>
          </select>
        </div>

        <div className="ml-auto flex items-center gap-2">
          {/* View Layout Switcher */}
          <div
            role="group"
            aria-label="Project view layout"
            className="inline-flex items-center rounded-lg border border-slate-200 bg-slate-100/80 p-0.5"
          >
            {VIEW_MODES.map(({ mode, label, Icon }) => {
              const active = viewMode === mode
              return (
                <button
                  key={mode}
                  type="button"
                  onClick={() => onChangeViewMode(mode)}
                  aria-pressed={active}
                  className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-all ${
                    active
                      ? 'bg-white text-slate-900 shadow-xs ring-1 ring-slate-200/80'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">{label}</span>
                </button>
              )
            })}
          </div>

          {/* Primary CTA: + New Audit */}
          <button
            type="button"
            onClick={onCreateNewAudit}
            className="inline-flex h-8.5 items-center gap-1.5 rounded-lg bg-emerald-600 px-3 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-emerald-700 active:bg-emerald-800"
          >
            <Plus className="h-3.5 w-3.5 stroke-[2.5]" />
            <span>New Audit</span>
          </button>
        </div>
      </div>

      {/* Row 2: Dedicated Deadline Pills + Risk Pills + Quick Toggles + Reset */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 bg-slate-50/60 px-4 py-2 lg:px-5">
        {/* Left: Deadline Filter Pills with live counts */}
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="mr-0.5 inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            <Clock className="h-3 w-3" />
            SLA
          </span>
          {DEADLINE_PILLS.map((pill) => {
            const active = filters.deadline === pill.bucket
            const count = bucketCounts.counts[pill.bucket]
            const isOverdueAlert = pill.bucket === 'overdue' && count > 0 && !active
            return (
              <button
                key={pill.bucket}
                type="button"
                onClick={() => onChangeFilters({ deadline: pill.bucket })}
                aria-pressed={active}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-all ${
                  active
                    ? pill.activeClass
                    : isOverdueAlert
                      ? 'border-rose-200 bg-rose-50/70 text-rose-700 hover:border-rose-300 hover:bg-rose-50'
                      : 'border-slate-200/90 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-900'
                }`}
              >
                <span>{pill.label}</span>
                <span
                  className={`rsc-num inline-flex min-w-[18px] items-center justify-center rounded-full px-1.5 py-0.25 text-[10px] font-semibold leading-tight ${
                    active ? 'bg-white/20 text-white' : pill.countClass
                  }`}
                >
                  {count}
                </span>
              </button>
            )
          })}
        </div>

        {/* Right: Risk Tier Pills + Online Now + Flagged + Reset */}
        <div className="flex flex-wrap items-center gap-1.5">
          {/* Risk Tier Pills */}
          <div className="inline-flex items-center gap-1 border-r border-slate-200/90 pr-2">
            <AlertTriangle className="h-3 w-3 text-slate-400" />
            {RISK_OPTIONS.map((opt) => {
              const active = filters.risk === opt.value
              return (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() =>
                    onChangeFilters({ risk: active ? 'all' : opt.value })
                  }
                  aria-pressed={active}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium transition-colors ${
                    active
                      ? opt.activeClass
                      : 'border-slate-200/90 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-900'
                  }`}
                >
                  <span className={`h-1.5 w-1.5 rounded-full ${opt.dotClass}`} />
                  <span>{opt.label}</span>
                </button>
              )
            })}
          </div>

          {/* Online Now Toggle */}
          <button
            type="button"
            onClick={() => onChangeFilters({ onlineOnly: !filters.onlineOnly })}
            aria-pressed={filters.onlineOnly}
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
              filters.onlineOnly
                ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                : 'border-slate-200/90 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-900'
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                bucketCounts.onlineCount > 0
                  ? 'bg-emerald-500 animate-pulse'
                  : 'bg-slate-300'
              }`}
            />
            <span>Online Now</span>
            <span className="rsc-num text-[10px] font-semibold opacity-75">
              {bucketCounts.onlineCount}
            </span>
          </button>

          {/* Flagged Toggle */}
          <button
            type="button"
            onClick={() => onChangeFilters({ flaggedOnly: !filters.flaggedOnly })}
            aria-pressed={filters.flaggedOnly}
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
              filters.flaggedOnly
                ? 'border-rose-300 bg-rose-50 text-rose-800'
                : 'border-slate-200/90 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-900'
            }`}
          >
            <Flag className="h-3 w-3 text-rose-500" />
            <span>Flagged</span>
            <span className="rsc-num text-[10px] font-semibold opacity-75">
              {bucketCounts.flaggedCount}
            </span>
          </button>

          {/* Reset Filters */}
          {hasActiveFilters && (
            <button
              type="button"
              onClick={() => {
                onResetFilters()
                onClearMapBoundsFilter?.()
              }}
              className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-600 transition-colors hover:border-slate-300 hover:bg-slate-100 hover:text-slate-900"
            >
              <RotateCcw className="h-3 w-3" />
              <span>Reset</span>
            </button>
          )}

          {/* Subtle result counter */}
          <span className="rsc-num hidden pl-1 text-[11px] font-medium text-slate-500 xl:inline">
            {mapBoundsActive && visibleCount !== totalFilteredCount
              ? `${visibleCount} in map · ${totalFilteredCount} matched`
              : `${visibleCount} of ${audits.length}`}
          </span>
        </div>
      </div>
    </div>
  )
}
