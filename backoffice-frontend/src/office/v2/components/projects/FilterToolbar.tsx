import {
  ArrowUpDown,
  Plus,
  RotateCcw,
  Search,
  X,
} from 'lucide-react'
import type { AuditSummary } from '../../../../api/contracts'
import {
  DEFAULT_PROJECT_FILTERS,
  type ProjectFilters,
  type ProjectSort,
  type ProjectStatusFilter,
} from '../../types'

export interface FilterToolbarProps {
  audits: AuditSummary[]
  visibleCount: number
  totalFilteredCount: number
  filters: ProjectFilters
  mapBoundsActive: boolean
  onChangeFilters: (patch: Partial<ProjectFilters>) => void
  onResetFilters: () => void
  onCreateNewAudit: () => void
  onClearMapBoundsFilter?: () => void
}

export function FilterToolbar({
  filters,
  mapBoundsActive,
  onChangeFilters,
  onResetFilters,
  onCreateNewAudit,
  onClearMapBoundsFilter,
}: FilterToolbarProps) {
  const hasActiveFilters =
    filters.search.trim() !== DEFAULT_PROJECT_FILTERS.search ||
    filters.status !== DEFAULT_PROJECT_FILTERS.status ||
    filters.onlineOnly !== DEFAULT_PROJECT_FILTERS.onlineOnly ||
    filters.flaggedOnly !== DEFAULT_PROJECT_FILTERS.flaggedOnly ||
    filters.sort !== DEFAULT_PROJECT_FILTERS.sort ||
    mapBoundsActive

  return (
    <div className="shrink-0 border-b border-slate-200/90 bg-white">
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
            <option value="more_requested">Requires more data</option>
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
            <option value="updated_desc">Sort: Recently Updated</option>
            <option value="created_desc">Sort: Recently Created</option>
          </select>
        </div>

        {/* Active preset filter chips (e.g. from Dashboard drill-downs) */}
        {filters.flaggedOnly && (
          <button
            type="button"
            onClick={() => onChangeFilters({ flaggedOnly: false })}
            className="inline-flex h-7 items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2.5 text-[11px] font-medium text-rose-700 hover:bg-rose-100"
          >
            <span>Flagged only</span>
            <X className="h-3 w-3" />
          </button>
        )}
        {filters.onlineOnly && (
          <button
            type="button"
            onClick={() => onChangeFilters({ onlineOnly: false })}
            className="inline-flex h-7 items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 text-[11px] font-medium text-emerald-700 hover:bg-emerald-100"
          >
            <span>Online only</span>
            <X className="h-3 w-3" />
          </button>
        )}

        {hasActiveFilters && (
          <button
            type="button"
            onClick={() => {
              onResetFilters()
              onClearMapBoundsFilter?.()
            }}
            className="inline-flex h-8.5 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-600 transition-colors hover:border-slate-300 hover:bg-slate-100 hover:text-slate-900"
          >
            <RotateCcw className="h-3 w-3" />
            <span>Reset</span>
          </button>
        )}

        <div className="ml-auto flex items-center gap-2">
          {/* Primary CTA: + New Audit */}
          <button
            type="button"
            onClick={onCreateNewAudit}
            className="inline-flex h-8.5 items-center gap-1.5 rounded-lg bg-slate-900 px-3 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-slate-800 active:bg-slate-950"
          >
            <Plus className="h-3.5 w-3.5 stroke-[2.5]" />
            <span>New Audit</span>
          </button>
        </div>
      </div>
    </div>
  )
}
