import { RotateCcw, X } from 'lucide-react'
import type { AuditSummary } from '../../../../api/contracts'
import type { ProjectFilters } from '../../types'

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
  onChangeFilters,
  onResetFilters,
  onClearMapBoundsFilter,
}: FilterToolbarProps) {
  if (!filters.flaggedOnly && !filters.onlineOnly) {
    return null
  }

  return (
    <div className="shrink-0 border-b border-slate-200/90 bg-white">
      <div className="flex flex-wrap items-center gap-2 px-4 py-2 lg:px-5">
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

        <button
          type="button"
          onClick={() => {
            onResetFilters()
            onClearMapBoundsFilter?.()
          }}
          className="inline-flex h-7 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-600 transition-colors hover:border-slate-300 hover:bg-slate-100 hover:text-slate-900"
        >
          <RotateCcw className="h-3 w-3" />
          <span>Reset</span>
        </button>
      </div>
    </div>
  )
}
