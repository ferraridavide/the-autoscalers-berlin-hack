import { useCallback, useEffect, useMemo, useState } from 'react'
import { FolderSearch, MapPinOff, Plus, RotateCcw } from 'lucide-react'
import type { AuditSummary } from '../../../api/contracts'
import type {
  GeoPoint,
  MapBounds,
  ProjectFilters,
  ProjectNavigationIntent,
  ProjectsViewMode,
} from '../types'
import {
  geocodeAddressAsync,
  resolveAuditCoordinates,
} from '../utils/geocoding'
import { FilterToolbar } from './projects/FilterToolbar'
import { ProjectListCard } from './projects/ProjectListCard'
import { ProjectMap, type MappedProject } from './projects/ProjectMap'

export interface ProjectsSplitViewProps {
  audits: AuditSummary[]
  filteredAudits: AuditSummary[]
  filters: ProjectFilters
  onChangeFilters: (patch: Partial<ProjectFilters>) => void
  onResetFilters: () => void
  onSelectProject: (auditId: string, intent?: ProjectNavigationIntent) => void
  onCreateNewAudit: () => void
  onNudgeAudit: (auditId: string) => Promise<void>
  loading: boolean
}

function isPointWithinBounds(point: GeoPoint, bounds: MapBounds): boolean {
  return (
    point.lat >= bounds.south &&
    point.lat <= bounds.north &&
    point.lng >= bounds.west &&
    point.lng <= bounds.east
  )
}

export function ProjectsSplitView({
  audits,
  filteredAudits,
  filters,
  onChangeFilters,
  onResetFilters,
  onSelectProject,
  onCreateNewAudit,
  onNudgeAudit,
  loading,
}: ProjectsSplitViewProps) {
  const [viewMode, setViewMode] = useState<ProjectsViewMode>('split')
  const [hoveredAuditId, setHoveredAuditId] = useState<string | null>(null)
  const [selectedPinId, setSelectedPinId] = useState<string | null>(null)
  const [focusRequest, setFocusRequest] = useState<{
    auditId: string
    seq: number
  } | null>(null)
  const [filterByMapBounds, setFilterByMapBounds] = useState(false)
  const [mapBounds, setMapBounds] = useState<MapBounds | null>(null)
  const [geocodedOverrides, setGeocodedOverrides] = useState<
    Record<string, GeoPoint>
  >({})

  // Synchronously resolve instant deterministic coordinates + apply any async refinements
  const mappedProjects = useMemo<MappedProject[]>(() => {
    return filteredAudits.map((audit) => {
      const refined = geocodedOverrides[audit.audit_id]
      const point =
        refined ?? resolveAuditCoordinates(audit.audit_id, audit.address)
      return { audit, point }
    })
  }, [filteredAudits, geocodedOverrides])

  // Optional gentle background geocoding refinement for derived-only addresses
  useEffect(() => {
    let cancelled = false
    const candidates = mappedProjects
      .filter((p) => p.point.source === 'derived')
      .slice(0, 6)

    if (candidates.length === 0) return

    void (async () => {
      for (const candidate of candidates) {
        if (cancelled) return
        const resolved = await geocodeAddressAsync(candidate.audit.address)
        if (cancelled || !resolved) continue
        setGeocodedOverrides((prev) => {
          if (prev[candidate.audit.audit_id]) return prev
          return { ...prev, [candidate.audit.audit_id]: resolved }
        })
      }
    })()

    return () => {
      cancelled = true
    }
  }, [mappedProjects])

  // Filter left list by map viewport bounds when enabled
  const visibleProjects = useMemo(() => {
    if (!filterByMapBounds || !mapBounds || viewMode === 'list') {
      return mappedProjects
    }
    return mappedProjects.filter((p) => isPointWithinBounds(p.point, mapBounds))
  }, [mappedProjects, filterByMapBounds, mapBounds, viewMode])

  // Clear stale selected pin if it's filtered out
  useEffect(() => {
    if (!selectedPinId) return
    const exists = mappedProjects.some(
      (p) => p.audit.audit_id === selectedPinId
    )
    if (!exists) {
      setSelectedPinId(null)
    }
  }, [mappedProjects, selectedPinId])

  // Keyboard J/K navigation across visible project list (guarded against inputs & open modals)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) {
        return
      }
      const target = e.target as HTMLElement | null
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return

      if (e.key === 'Escape' && selectedPinId) {
        setSelectedPinId(null)
        return
      }

      if (visibleProjects.length === 0) return

      if (e.key === 'j' || e.key === 'J' || e.key === 'k' || e.key === 'K') {
        const delta = e.key === 'j' || e.key === 'J' ? 1 : -1
        const currentId = selectedPinId ?? hoveredAuditId
        const idx = currentId
          ? visibleProjects.findIndex((p) => p.audit.audit_id === currentId)
          : -1
        const nextIdx =
          idx === -1
            ? delta > 0
              ? 0
              : visibleProjects.length - 1
            : (idx + delta + visibleProjects.length) % visibleProjects.length
        const nextAuditId = visibleProjects[nextIdx].audit.audit_id
        setSelectedPinId(nextAuditId)
        setHoveredAuditId(nextAuditId)
        if (viewMode !== 'list') {
          setFocusRequest((prev) => ({
            auditId: nextAuditId,
            seq: (prev?.seq ?? 0) + 1,
          }))
        }
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [visibleProjects, selectedPinId, hoveredAuditId, viewMode])

  const handleFocusOnMap = useCallback((auditId: string) => {
    setSelectedPinId(auditId)
    setFocusRequest((prev) => ({
      auditId,
      seq: (prev?.seq ?? 0) + 1,
    }))
  }, [])

  const handleBoundsChange = useCallback((bounds: MapBounds) => {
    setMapBounds(bounds)
  }, [])

  const handleToggleFilterByMapBounds = useCallback(() => {
    setFilterByMapBounds((prev) => !prev)
  }, [])

  const handleChangeViewMode = useCallback((mode: ProjectsViewMode) => {
    setViewMode(mode)
    if (mode === 'list') {
      setFilterByMapBounds(false)
    }
  }, [])

  const showList = viewMode === 'split' || viewMode === 'list'
  const showMap = viewMode === 'split' || viewMode === 'map'

  return (
    <section className="flex h-full min-h-0 flex-1 flex-col bg-slate-50">
      {/* Top Filter & Deadline Control Bar */}
      <FilterToolbar
        audits={audits}
        visibleCount={visibleProjects.length}
        totalFilteredCount={mappedProjects.length}
        filters={filters}
        viewMode={viewMode}
        mapBoundsActive={filterByMapBounds}
        onChangeFilters={onChangeFilters}
        onResetFilters={onResetFilters}
        onChangeViewMode={handleChangeViewMode}
        onCreateNewAudit={onCreateNewAudit}
        onClearMapBoundsFilter={() => setFilterByMapBounds(false)}
      />

      {/* Synchronized Split / List / Map Body */}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Left Pane — Project Cards List */}
        {showList && (
          <div
            className={`rsc-scrollbar flex min-h-0 flex-col overflow-y-auto bg-slate-50/70 ${
              viewMode === 'split'
                ? 'h-1/2 border-b border-slate-200/90 lg:h-full lg:w-[440px] xl:w-[480px] lg:shrink-0 lg:border-r lg:border-b-0'
                : 'flex-1'
            }`}
          >
            {/* Active map-bounds banner when filtering by viewport */}
            {filterByMapBounds && viewMode === 'split' && (
              <div className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b border-emerald-200/80 bg-emerald-50/95 px-4 py-2 text-xs text-emerald-900 backdrop-blur">
                <span className="rsc-num font-medium">
                  Showing{' '}
                  <strong>
                    {visibleProjects.length} of {mappedProjects.length}
                  </strong>{' '}
                  projects in map view
                </span>
                <button
                  type="button"
                  onClick={() => setFilterByMapBounds(false)}
                  className="font-semibold text-emerald-700 underline-offset-2 hover:underline"
                >
                  Show all
                </button>
              </div>
            )}

            <div
              className={
                viewMode === 'list'
                  ? 'mx-auto grid w-full max-w-6xl grid-cols-1 gap-3 p-4 md:grid-cols-2 xl:grid-cols-3 lg:p-5'
                  : 'space-y-2.5 p-3.5'
              }
            >
              {loading && audits.length === 0 ? (
                Array.from({ length: viewMode === 'list' ? 6 : 4 }).map(
                  (_, idx) => (
                    <div
                      key={idx}
                      className="h-32 animate-pulse rounded-xl border border-slate-200/80 bg-white p-3.5"
                    >
                      <div className="flex justify-between">
                        <div className="h-4 w-44 rounded bg-slate-200/80" />
                        <div className="h-4 w-20 rounded-full bg-slate-200/70" />
                      </div>
                      <div className="mt-2 h-3 w-32 rounded bg-slate-100" />
                      <div className="mt-4 h-1.5 w-full rounded-full bg-slate-100" />
                      <div className="mt-4 flex gap-2">
                        <div className="h-5 w-20 rounded bg-slate-100" />
                        <div className="h-5 w-16 rounded bg-slate-100" />
                      </div>
                    </div>
                  )
                )
              ) : visibleProjects.length === 0 ? (
                <div
                  className={`flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center ${
                    viewMode === 'list' ? 'col-span-full' : ''
                  }`}
                >
                  {filterByMapBounds && mappedProjects.length > 0 ? (
                    <>
                      <MapPinOff className="mb-3 h-8 w-8 text-slate-300" />
                      <h3 className="text-sm font-semibold text-slate-800">
                        No projects in this map area
                      </h3>
                      <p className="mt-1 max-w-xs text-xs text-slate-500">
                        Pan or zoom out on the map, or turn off map-area
                        filtering to see all {mappedProjects.length} matching
                        projects.
                      </p>
                      <button
                        type="button"
                        onClick={() => setFilterByMapBounds(false)}
                        className="mt-4 inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                      >
                        Show All {mappedProjects.length} Projects
                      </button>
                    </>
                  ) : audits.length === 0 ? (
                    <>
                      <FolderSearch className="mb-3 h-8 w-8 text-slate-300" />
                      <h3 className="text-sm font-semibold text-slate-800">
                        No site audits yet
                      </h3>
                      <p className="mt-1 max-w-xs text-xs text-slate-500">
                        Create your first pre-installation audit to begin
                        collecting photos and measurements from homeowners.
                      </p>
                      <button
                        type="button"
                        onClick={onCreateNewAudit}
                        className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
                      >
                        <Plus className="h-3.5 w-3.5" />
                        New Audit
                      </button>
                    </>
                  ) : (
                    <>
                      <FolderSearch className="mb-3 h-8 w-8 text-slate-300" />
                      <h3 className="text-sm font-semibold text-slate-800">
                        No matching projects
                      </h3>
                      <p className="mt-1 max-w-xs text-xs text-slate-500">
                        Try clearing one of your active filters or broadening
                        your deadline range.
                      </p>
                      <button
                        type="button"
                        onClick={() => {
                          onResetFilters()
                          setFilterByMapBounds(false)
                        }}
                        className="mt-4 inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        Reset Filters
                      </button>
                    </>
                  )}
                </div>
              ) : (
                visibleProjects.map(({ audit }) => (
                  <ProjectListCard
                    key={audit.audit_id}
                    audit={audit}
                    isHovered={hoveredAuditId === audit.audit_id}
                    isFocused={selectedPinId === audit.audit_id}
                    showMapLocate={viewMode === 'split'}
                    onHover={setHoveredAuditId}
                    onFocusOnMap={handleFocusOnMap}
                    onSelectProject={onSelectProject}
                    onNudgeAudit={onNudgeAudit}
                  />
                ))
              )}
            </div>
          </div>
        )}

        {/* Right Pane — Interactive Clustered Map */}
        {showMap && (
          <div
            className={`relative min-h-[280px] flex-1 ${
              viewMode === 'split' ? 'h-1/2 lg:h-full' : 'h-full'
            }`}
          >
            <ProjectMap
              projects={mappedProjects}
              hoveredAuditId={hoveredAuditId}
              selectedAuditId={selectedPinId}
              focusRequest={focusRequest}
              filterByMapBounds={filterByMapBounds}
              visibleInBoundsCount={visibleProjects.length}
              onHoverAudit={setHoveredAuditId}
              onSelectPin={setSelectedPinId}
              onSelectProject={onSelectProject}
              onNudgeAudit={onNudgeAudit}
              onToggleFilterByMapBounds={handleToggleFilterByMapBounds}
              onBoundsChange={handleBoundsChange}
            />
          </div>
        )}
      </div>
    </section>
  )
}
