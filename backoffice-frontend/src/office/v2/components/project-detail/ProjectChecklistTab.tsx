import { useEffect, useMemo, useState } from 'react'
import { CheckCircle2, ClipboardList, SearchX } from 'lucide-react'
import type { AuditDetail, PatchItemRequest } from '../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../types'
import { BatchRequestBar } from './checklist/BatchRequestBar'
import { ChecklistPointCard } from './checklist/ChecklistPointCard'
import {
  ChecklistSummaryBar,
  type ChecklistFilterCounts,
} from './checklist/ChecklistSummaryBar'
import {
  buildImageAttachmentIndex,
  buildOrderedPointEntries,
  entryMatchesFilter,
  entryMatchesSearch,
  pointNeedsAttention,
  type ChecklistFilter,
} from './checklist/checklistUtils'

export interface ProjectChecklistTabProps {
  audit: AuditDetail
  focusedPointId?: string | null
  onClearFocus?: () => void
  onPatchItem: (itemId: string, req: PatchItemRequest) => Promise<void>
  onRequestMore: (pointIds: string[], note?: string) => Promise<void>
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
}

export function ProjectChecklistTab({
  audit,
  focusedPointId,
  onClearFocus,
  onPatchItem,
  onRequestMore,
  onNavigateIntent,
}: ProjectChecklistTabProps) {
  const [filter, setFilter] = useState<ChecklistFilter>('all')
  const [search, setSearch] = useState('')
  const [selectedPointIds, setSelectedPointIds] = useState<Set<string>>(() => new Set())
  const [followupBanner, setFollowupBanner] = useState<string | null>(null)

  const orderedEntries = useMemo(() => buildOrderedPointEntries(audit), [audit])
  const attachmentsByKey = useMemo(() => buildImageAttachmentIndex(audit), [audit])
  const requestedSet = useMemo(
    () => new Set(audit.requested_point_ids),
    [audit.requested_point_ids]
  )

  // Default expanded: points needing attention, currently active, or all if <= 6 recorded points
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => {
    const initial = new Set<string>()
    const recorded = orderedEntries.filter((e) => e.point !== null)
    const expandAllByDefault = recorded.length <= 6
    for (const entry of orderedEntries) {
      if (
        expandAllByDefault ||
        pointNeedsAttention(entry.point) ||
        entry.pointId === audit.session.agent.current_point_id ||
        requestedSet.has(entry.pointId)
      ) {
        initial.add(entry.pointId)
      }
    }
    return initial
  })

  // Reset per-audit ephemeral selection/expansion cleanly when switching projects
  useEffect(() => {
    setSelectedPointIds(new Set())
    setSearch('')
    setFilter('all')
    setFollowupBanner(null)
    const nextExpanded = new Set<string>()
    const recorded = orderedEntries.filter((e) => e.point !== null)
    const expandAllByDefault = recorded.length <= 6
    for (const entry of orderedEntries) {
      if (
        expandAllByDefault ||
        pointNeedsAttention(entry.point) ||
        entry.pointId === audit.session.agent.current_point_id ||
        audit.requested_point_ids.includes(entry.pointId)
      ) {
        nextExpanded.add(entry.pointId)
      }
    }
    setExpandedIds(nextExpanded)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [audit.audit_id])

  // Auto-expand and clear conflicting filters when focusedPointId arrives via cross-tab navigation
  useEffect(() => {
    if (!focusedPointId) return
    setFilter('all')
    setSearch('')
    setExpandedIds((prev) => {
      if (prev.has(focusedPointId)) return prev
      const next = new Set(prev)
      next.add(focusedPointId)
      return next
    })
    if (onClearFocus) {
      const timer = window.setTimeout(() => onClearFocus(), 3000)
      return () => window.clearTimeout(timer)
    }
  }, [focusedPointId, onClearFocus])

  useEffect(() => {
    if (!followupBanner) return
    const timer = window.setTimeout(() => setFollowupBanner(null), 4000)
    return () => window.clearTimeout(timer)
  }, [followupBanner])

  const filterCounts = useMemo<ChecklistFilterCounts>(() => {
    let needsAttention = 0
    let complete = 0
    let installerTodo = 0
    let requested = 0
    for (const entry of orderedEntries) {
      if (entryMatchesFilter(entry, 'needs_attention', requestedSet)) needsAttention += 1
      if (entryMatchesFilter(entry, 'complete', requestedSet)) complete += 1
      if (entryMatchesFilter(entry, 'installer_todo', requestedSet)) installerTodo += 1
      if (entryMatchesFilter(entry, 'requested', requestedSet)) requested += 1
    }
    return {
      all: orderedEntries.length,
      needs_attention: needsAttention,
      complete,
      installer_todo: installerTodo,
      requested,
    }
  }, [orderedEntries, requestedSet])

  const filteredEntries = useMemo(() => {
    return orderedEntries.filter(
      (entry) =>
        entryMatchesFilter(entry, filter, requestedSet) &&
        entryMatchesSearch(entry, search)
    )
  }, [orderedEntries, filter, requestedSet, search])

  const attentionSelectableIds = useMemo(
    () =>
      orderedEntries
        .filter((e) => pointNeedsAttention(e.point) || e.point?.verdict === 'skipped')
        .map((e) => e.pointId),
    [orderedEntries]
  )

  const allExpanded =
    filteredEntries.length > 0 &&
    filteredEntries.every((entry) => expandedIds.has(entry.pointId))

  function handleToggleExpandAll() {
    if (allExpanded) {
      setExpandedIds(new Set())
    } else {
      setExpandedIds(new Set(orderedEntries.map((e) => e.pointId)))
    }
  }

  function handleTogglePointExpand(pointId: string) {
    setExpandedIds((prev) => {
      const next = new Set(prev)
      if (next.has(pointId)) next.delete(pointId)
      else next.add(pointId)
      return next
    })
  }

  function handleToggleBatchSelect(pointId: string) {
    setSelectedPointIds((prev) => {
      const next = new Set(prev)
      if (next.has(pointId)) next.delete(pointId)
      else next.add(pointId)
      return next
    })
  }

  const selectedPointObjects = useMemo(() => {
    const entryById = new Map(orderedEntries.map((e) => [e.pointId, e]))
    return Array.from(selectedPointIds).map((id) => ({
      pointId: id,
      title: entryById.get(id)?.title ?? id,
    }))
  }, [orderedEntries, selectedPointIds])

  async function handleBatchRequestMore(pointIds: string[], note?: string) {
    await onRequestMore(pointIds, note)
    setFollowupBanner(
      `Follow-up requested for ${pointIds.length} ${pointIds.length === 1 ? 'point' : 'points'}.`
    )
  }

  const activePointId = audit.session.agent.current_point_id

  return (
    <div className="relative space-y-4 pb-6">
      {/* Summary & Filter Controls */}
      <ChecklistSummaryBar
        summary={audit.session.checklist_summary}
        filter={filter}
        onFilterChange={setFilter}
        counts={filterCounts}
        search={search}
        onSearchChange={setSearch}
        allExpanded={allExpanded}
        onToggleExpandAll={handleToggleExpandAll}
        attentionSelectableCount={attentionSelectableIds.length}
        selectedCount={selectedPointIds.size}
        onSelectAllAttention={() => setSelectedPointIds(new Set(attentionSelectableIds))}
        onClearSelection={() => setSelectedPointIds(new Set())}
      />

      {/* Follow-up Confirmation Banner */}
      {followupBanner && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-medium text-emerald-800"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
          <span>{followupBanner}</span>
        </div>
      )}

      {/* Checklist Point Cards */}
      {orderedEntries.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-white px-6 py-14 text-center">
          <ClipboardList className="mb-3 h-9 w-9 text-slate-300" />
          <p className="text-sm font-semibold text-slate-700">No checklist points recorded yet</p>
          <p className="mt-1 max-w-sm text-xs text-slate-500">
            Checklist points and AI-verified findings will appear here as soon as the homeowner
            starts the remote site check.
          </p>
        </div>
      ) : filteredEntries.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-white px-6 py-12 text-center">
          <SearchX className="mb-2.5 h-8 w-8 text-slate-300" />
          <p className="text-sm font-semibold text-slate-700">No matching checklist points</p>
          <p className="mt-1 text-xs text-slate-500">
            Try switching filters or clearing your search query.
          </p>
          <button
            type="button"
            onClick={() => {
              setFilter('all')
              setSearch('')
            }}
            className="mt-3 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Reset Filters
          </button>
        </div>
      ) : (
        <div className="space-y-3">
          {filteredEntries.map((entry) => (
            <ChecklistPointCard
              key={entry.pointId}
              entry={entry}
              isExpanded={expandedIds.has(entry.pointId)}
              onToggleExpand={() => handleTogglePointExpand(entry.pointId)}
              isSelectedForBatch={selectedPointIds.has(entry.pointId)}
              onToggleBatchSelect={() => handleToggleBatchSelect(entry.pointId)}
              isCurrentlyActive={activePointId === entry.pointId}
              isFollowupRequested={requestedSet.has(entry.pointId)}
              isFocused={focusedPointId === entry.pointId}
              attachmentsByKey={attachmentsByKey}
              onPatchItem={onPatchItem}
              onNavigateIntent={onNavigateIntent}
            />
          ))}
        </div>
      )}

      {/* Floating Batch Follow-up Action Bar */}
      <BatchRequestBar
        selectedPoints={selectedPointObjects}
        onClear={() => setSelectedPointIds(new Set())}
        onSubmit={handleBatchRequestMore}
      />
    </div>
  )
}
