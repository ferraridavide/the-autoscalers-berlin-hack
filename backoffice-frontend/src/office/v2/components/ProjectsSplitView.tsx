import { useCallback, useEffect, useMemo, useState } from 'react'
import type { AuditSummary } from '../../../api/contracts'
import type {
  GeoPoint,
  MapBounds,
  ProjectFilters,
  ProjectNavigationIntent,
} from '../types'
import {
  geocodeAddressAsync,
  resolveAuditCoordinates,
} from '../utils/geocoding'
import { FilterToolbar } from './projects/FilterToolbar'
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
  loading?: boolean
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
}: ProjectsSplitViewProps) {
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

  const visibleProjects = useMemo(() => {
    if (!filterByMapBounds || !mapBounds) {
      return mappedProjects
    }
    return mappedProjects.filter((p) => isPointWithinBounds(p.point, mapBounds))
  }, [mappedProjects, filterByMapBounds, mapBounds])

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

  // Keyboard J/K navigation across visible map pins (guarded against inputs & open modals)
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
        setFocusRequest((prev) => ({
          auditId: nextAuditId,
          seq: (prev?.seq ?? 0) + 1,
        }))
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [visibleProjects, selectedPinId, hoveredAuditId])

  const handleBoundsChange = useCallback((bounds: MapBounds) => {
    setMapBounds(bounds)
  }, [])

  const handleToggleFilterByMapBounds = useCallback(() => {
    setFilterByMapBounds((prev) => !prev)
  }, [])

  return (
    <section className="flex h-full min-h-0 flex-1 flex-col bg-slate-50">
      {/* Top Filter Control Bar */}
      <FilterToolbar
        audits={audits}
        visibleCount={visibleProjects.length}
        totalFilteredCount={mappedProjects.length}
        filters={filters}
        mapBoundsActive={filterByMapBounds}
        onChangeFilters={onChangeFilters}
        onResetFilters={onResetFilters}
        onCreateNewAudit={onCreateNewAudit}
        onClearMapBoundsFilter={() => setFilterByMapBounds(false)}
      />

      {/* Full-Width Interactive Clustered Map */}
      <div className="relative min-h-[280px] flex-1">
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
    </section>
  )
}
