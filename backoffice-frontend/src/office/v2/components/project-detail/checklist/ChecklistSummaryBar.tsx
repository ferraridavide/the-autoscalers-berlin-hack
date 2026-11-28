import {
  AlertOctagon,
  AlertTriangle,
  Camera,
  CheckCircle2,
  ChevronsDownUp,
  ChevronsUpDown,
  Clock,
  Search,
  Send,
  Wrench,
  X,
} from 'lucide-react'
import type { ChecklistSummary } from '../../../../../api/contracts'
import type { ChecklistFilter } from './checklistUtils'

export interface ChecklistFilterCounts {
  all: number
  needs_attention: number
  complete: number
  installer_todo: number
  requested: number
}

interface ChecklistSummaryBarProps {
  summary: ChecklistSummary
  filter: ChecklistFilter
  onFilterChange: (next: ChecklistFilter) => void
  counts: ChecklistFilterCounts
  search: string
  onSearchChange: (next: string) => void
  allExpanded: boolean
  onToggleExpandAll: () => void
  attentionSelectableCount: number
  selectedCount: number
  onSelectAllAttention: () => void
  onClearSelection: () => void
}

const FILTER_OPTIONS: Array<{ id: ChecklistFilter; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'needs_attention', label: 'Needs Attention' },
  { id: 'complete', label: 'Complete' },
  { id: 'installer_todo', label: 'Installer To-Do' },
  { id: 'requested', label: 'Requested' },
]

export function ChecklistSummaryBar({
  summary,
  filter,
  onFilterChange,
  counts,
  search,
  onSearchChange,
  allExpanded,
  onToggleExpandAll,
  attentionSelectableCount,
  selectedCount,
  onSelectAllAttention,
  onClearSelection,
}: ChecklistSummaryBarProps) {
  const total = Math.max(summary.total_points, 1)
  const completedPct = Math.min(100, Math.round((summary.completed_points / total) * 100))
  const needsMorePct = Math.min(100 - completedPct, Math.round((summary.needs_more_points / total) * 100))
  const conflictPct = Math.min(
    100 - completedPct - needsMorePct,
    Math.round((summary.conflict_points / total) * 100)
  )
  const skippedPct = Math.min(
    100 - completedPct - needsMorePct - conflictPct,
    Math.round((summary.skipped_points / total) * 100)
  )

  return (
    <div className="rounded-2xl border border-slate-200/90 bg-white shadow-xs">
      {/* Top Breakdown Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-4 py-3">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-6 w-6 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600">
              <CheckCircle2 className="h-3.5 w-3.5" />
            </span>
            <div>
              <p className="text-[11px] font-medium text-slate-500">Completed</p>
              <p className="text-sm font-semibold tabular-nums text-slate-900">
                {summary.completed_points}
                <span className="text-xs font-normal text-slate-400">/{summary.total_points}</span>
              </p>
            </div>
          </div>

          <div className="h-7 w-px bg-slate-100" />

          <div className="flex items-center gap-2">
            <span
              className={`inline-flex h-6 w-6 items-center justify-center rounded-lg ${
                summary.needs_more_points > 0
                  ? 'bg-amber-50 text-amber-600'
                  : 'bg-slate-50 text-slate-400'
              }`}
            >
              <AlertTriangle className="h-3.5 w-3.5" />
            </span>
            <div>
              <p className="text-[11px] font-medium text-slate-500">Needs More</p>
              <p
                className={`text-sm font-semibold tabular-nums ${
                  summary.needs_more_points > 0 ? 'text-amber-700' : 'text-slate-700'
                }`}
              >
                {summary.needs_more_points}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span
              className={`inline-flex h-6 w-6 items-center justify-center rounded-lg ${
                summary.conflict_points > 0
                  ? 'bg-rose-50 text-rose-600'
                  : 'bg-slate-50 text-slate-400'
              }`}
            >
              <AlertOctagon className="h-3.5 w-3.5" />
            </span>
            <div>
              <p className="text-[11px] font-medium text-slate-500">Conflicts</p>
              <p
                className={`text-sm font-semibold tabular-nums ${
                  summary.conflict_points > 0 ? 'text-rose-700' : 'text-slate-700'
                }`}
              >
                {summary.conflict_points}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span className="inline-flex h-6 w-6 items-center justify-center rounded-lg bg-slate-100 text-slate-500">
              <Clock className="h-3.5 w-3.5" />
            </span>
            <div>
              <p className="text-[11px] font-medium text-slate-500">Skipped</p>
              <p className="text-sm font-semibold tabular-nums text-slate-700">
                {summary.skipped_points}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span
              className={`inline-flex h-6 w-6 items-center justify-center rounded-lg ${
                summary.pending_retakes > 0
                  ? 'bg-orange-50 text-orange-600'
                  : 'bg-slate-50 text-slate-400'
              }`}
            >
              <Camera className="h-3.5 w-3.5" />
            </span>
            <div>
              <p className="text-[11px] font-medium text-slate-500">Pending Retakes</p>
              <p
                className={`text-sm font-semibold tabular-nums ${
                  summary.pending_retakes > 0 ? 'text-orange-700' : 'text-slate-700'
                }`}
              >
                {summary.pending_retakes}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span
              className={`inline-flex h-6 w-6 items-center justify-center rounded-lg ${
                summary.installer_todo_items > 0
                  ? 'bg-indigo-50 text-indigo-600'
                  : 'bg-slate-50 text-slate-400'
              }`}
            >
              <Wrench className="h-3.5 w-3.5" />
            </span>
            <div>
              <p className="text-[11px] font-medium text-slate-500">Installer To-Do</p>
              <p
                className={`text-sm font-semibold tabular-nums ${
                  summary.installer_todo_items > 0 ? 'text-indigo-700' : 'text-slate-700'
                }`}
              >
                {summary.installer_todo_items}
              </p>
            </div>
          </div>
        </div>

        {/* Segmented Completion Progress */}
        <div className="flex min-w-[160px] flex-col items-end gap-1">
          <span className="text-xs font-semibold tabular-nums text-slate-700">
            {completedPct}% verified
          </span>
          <div className="flex h-1.5 w-40 overflow-hidden rounded-full bg-slate-100">
            {completedPct > 0 && (
              <div
                className="h-full bg-emerald-500 transition-all duration-300"
                style={{ width: `${completedPct}%` }}
                title={`Completed: ${summary.completed_points}`}
              />
            )}
            {needsMorePct > 0 && (
              <div
                className="h-full bg-amber-400 transition-all duration-300"
                style={{ width: `${needsMorePct}%` }}
                title={`Needs more: ${summary.needs_more_points}`}
              />
            )}
            {conflictPct > 0 && (
              <div
                className="h-full bg-rose-500 transition-all duration-300"
                style={{ width: `${conflictPct}%` }}
                title={`Conflicts: ${summary.conflict_points}`}
              />
            )}
            {skippedPct > 0 && (
              <div
                className="h-full bg-slate-300 transition-all duration-300"
                style={{ width: `${skippedPct}%` }}
                title={`Skipped: ${summary.skipped_points}`}
              />
            )}
          </div>
        </div>
      </div>

      {/* Filter Pills + Search + Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Checklist filters">
          {FILTER_OPTIONS.map((opt) => {
            const active = filter === opt.id
            const count = counts[opt.id]
            const isAlertFilter = opt.id === 'needs_attention' && count > 0
            return (
              <button
                key={opt.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => onFilterChange(opt.id)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-slate-900 text-white shadow-xs'
                    : 'bg-slate-50 text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                <span>{opt.label}</span>
                <span
                  className={`rounded-md px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${
                    active
                      ? 'bg-white/15 text-white'
                      : isAlertFilter
                        ? 'bg-amber-100 text-amber-800'
                        : 'bg-slate-200/70 text-slate-600'
                  }`}
                >
                  {count}
                </span>
              </button>
            )
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Quick search */}
          <div className="relative w-52 sm:w-60">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder="Search items, values, quotes..."
              className="w-full rounded-lg border border-slate-200 bg-slate-50/70 py-1.5 pr-7 pl-8 text-xs text-slate-900 placeholder:text-slate-400 transition-colors focus:border-slate-400 focus:bg-white focus:outline-none"
            />
            {search && (
              <button
                type="button"
                onClick={() => onSearchChange('')}
                aria-label="Clear checklist search"
                className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>

          {/* Batch select helper */}
          {selectedCount > 0 ? (
            <button
              type="button"
              onClick={onClearSelection}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <X className="h-3.5 w-3.5 text-slate-400" />
              Clear ({selectedCount})
            </button>
          ) : attentionSelectableCount > 0 ? (
            <button
              type="button"
              onClick={onSelectAllAttention}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-200 bg-amber-50/70 px-2.5 py-1.5 text-xs font-medium text-amber-800 hover:bg-amber-100/80"
              title="Select all checklist points needing follow-up or retake"
            >
              <Send className="h-3 w-3" />
              Select Issues ({attentionSelectableCount})
            </button>
          ) : null}

          {/* Expand / Collapse all */}
          <button
            type="button"
            onClick={onToggleExpandAll}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
          >
            {allExpanded ? (
              <>
                <ChevronsDownUp className="h-3.5 w-3.5 text-slate-400" />
                Collapse All
              </>
            ) : (
              <>
                <ChevronsUpDown className="h-3.5 w-3.5 text-slate-400" />
                Expand All
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  )
}
