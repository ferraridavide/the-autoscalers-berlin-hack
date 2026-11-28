import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Crosshair,
  Eye,
  EyeOff,
  Filter,
  ImageOff,
  Layers,
  MessageSquare,
  RotateCcw,
  Scan,
  Sparkles,
} from 'lucide-react'
import type { AuditDetail } from '../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../types'
import { CardAnnotationOverlay } from './gallery/AnnotationOverlay'
import { PhotoLightbox } from './gallery/PhotoLightbox'
import {
  aggregateAuditPhotos,
  formatPhotoRoleMeta,
  formatSlotLabel,
  matchesPhotoFocus,
  type GalleryFilterKey,
  type GalleryPhoto,
} from './gallery/photoAggregation'

export interface ProjectPhotoGalleryTabProps {
  audit: AuditDetail
  focusedPhotoFile?: string | null
  onClearFocus?: () => void
  onRequestMore: (pointIds: string[], note?: string) => Promise<void>
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
}

const FILTER_OPTIONS: Array<{ key: GalleryFilterKey; label: string }> = [
  { key: 'all', label: 'All' },
  { key: 'needs_retake', label: 'Needs Retake / Issues' },
  { key: 'verified_clear', label: 'Verified Clear' },
  { key: 'off_target', label: 'Off-Target' },
  { key: 'annotated_retake', label: 'Annotated Retakes' },
]

export function ProjectPhotoGalleryTab({
  audit,
  focusedPhotoFile,
  onClearFocus,
  onRequestMore,
  onNavigateIntent,
}: ProjectPhotoGalleryTabProps) {
  const allPhotos = useMemo(() => aggregateAuditPhotos(audit), [audit])

  const [activeFilter, setActiveFilter] = useState<GalleryFilterKey>('all')
  const [selectedPointId, setSelectedPointId] = useState<string>('all')
  const [showCardAnnotations, setShowCardAnnotations] = useState(true)
  const [brokenCardUrls, setBrokenCardUrls] = useState<Record<string, boolean>>({})

  // Lightbox state stores the selected photo ID so list updates keep focus stable
  const [activeLightboxPhotoId, setActiveLightboxPhotoId] = useState<string | null>(null)
  const lastAppliedFocusRef = useRef<string | null>(null)

  // Summary KPIs
  const stats = useMemo(() => {
    let verifiedClear = 0
    let needsRetake = 0
    let offTarget = 0
    let annotatedRetakes = 0
    let totalObservations = 0

    for (const p of allPhotos) {
      if (p.isVerifiedClear) verifiedClear += 1
      if (p.needsRetakeOrIssues) needsRetake += 1
      if (p.isOffTarget) offTarget += 1
      if (p.isAnnotatedRetake) annotatedRetakes += 1
      totalObservations += p.observations.length
    }

    return {
      total: allPhotos.length,
      verifiedClear,
      needsRetake,
      offTarget,
      annotatedRetakes,
      totalObservations,
    }
  }, [allPhotos])

  // Checklist points dropdown options (preserving checklist order)
  const pointOptions = useMemo(() => {
    const map = new Map<string, { pointId: string; title: string; count: number }>()
    for (const pid of audit.checklist.ordered_point_ids) {
      const pt = audit.checklist.points[pid]
      if (pt) {
        map.set(pid, { pointId: pid, title: pt.title || pid, count: 0 })
      }
    }
    for (const photo of allPhotos) {
      if (!photo.pointId) continue
      const existing = map.get(photo.pointId)
      if (existing) {
        existing.count += 1
      } else {
        map.set(photo.pointId, {
          pointId: photo.pointId,
          title: photo.pointTitle,
          count: 1,
        })
      }
    }
    return Array.from(map.values()).filter((opt) => opt.count > 0)
  }, [audit.checklist.ordered_point_ids, audit.checklist.points, allPhotos])

  // Filtered photo list
  const filteredPhotos = useMemo(() => {
    return allPhotos.filter((photo) => {
      if (selectedPointId !== 'all' && photo.pointId !== selectedPointId) {
        return false
      }
      switch (activeFilter) {
        case 'needs_retake':
          return photo.needsRetakeOrIssues
        case 'verified_clear':
          return photo.isVerifiedClear
        case 'off_target':
          return photo.isOffTarget
        case 'annotated_retake':
          return photo.isAnnotatedRetake
        case 'all':
        default:
          return true
      }
    })
  }, [allPhotos, activeFilter, selectedPointId])

  // Open Lightbox automatically when cross-tab focusedPhotoFile is passed
  useEffect(() => {
    if (!focusedPhotoFile) {
      lastAppliedFocusRef.current = null
      return
    }
    const focusKey = `${audit.audit_id}::${focusedPhotoFile}`
    if (lastAppliedFocusRef.current === focusKey) return
    const matched = allPhotos.find((photo) => matchesPhotoFocus(photo, focusedPhotoFile))
    if (matched) {
      lastAppliedFocusRef.current = focusKey
      // Ensure the photo isn't hidden by active filters
      setActiveFilter('all')
      setSelectedPointId('all')
      setActiveLightboxPhotoId(matched.id)
    }
  }, [audit.audit_id, focusedPhotoFile, allPhotos])

  // Resolve lightbox navigation list & index
  const lightboxPhotos = useMemo<GalleryPhoto[]>(() => {
    if (!activeLightboxPhotoId) return []
    const inFiltered = filteredPhotos.some((p) => p.id === activeLightboxPhotoId)
    return inFiltered ? filteredPhotos : allPhotos
  }, [activeLightboxPhotoId, filteredPhotos, allPhotos])

  const lightboxIndex = useMemo(() => {
    if (!activeLightboxPhotoId) return -1
    return lightboxPhotos.findIndex((p) => p.id === activeLightboxPhotoId)
  }, [activeLightboxPhotoId, lightboxPhotos])

  const fallbackPointId =
    audit.session.agent.current_point_id ??
    audit.checklist.ordered_point_ids[0] ??
    Object.keys(audit.checklist.points)[0] ??
    null

  const handleCloseLightbox = () => {
    setActiveLightboxPhotoId(null)
    if (focusedPhotoFile) {
      onClearFocus?.()
    }
  }

  const filterCountFor = (key: GalleryFilterKey): number => {
    switch (key) {
      case 'all':
        return stats.total
      case 'needs_retake':
        return stats.needsRetake
      case 'verified_clear':
        return stats.verifiedClear
      case 'off_target':
        return stats.offTarget
      case 'annotated_retake':
        return stats.annotatedRetakes
    }
  }

  return (
    <div className="space-y-5">
      {/* 1. Summary Stats Strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200/90 bg-white p-3.5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Total Photos</span>
            <Camera className="h-4 w-4 text-slate-400" />
          </div>
          <p className="mt-1.5 font-mono text-2xl font-semibold tracking-tight tabular-nums text-slate-900">
            {stats.total}
          </p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            Across {pointOptions.length} checklist {pointOptions.length === 1 ? 'point' : 'points'}
          </p>
        </div>

        <div className="rounded-xl border border-slate-200/90 bg-white p-3.5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Verified Clear</span>
            <CheckCircle2 className="h-4 w-4 text-emerald-500" />
          </div>
          <p className="mt-1.5 font-mono text-2xl font-semibold tracking-tight tabular-nums text-emerald-700">
            {stats.verifiedClear}
          </p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            On-target &amp; passed quality checks
          </p>
        </div>

        <div className="rounded-xl border border-slate-200/90 bg-white p-3.5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>Needs Retake / Issues</span>
            <AlertTriangle
              className={`h-4 w-4 ${stats.needsRetake > 0 ? 'text-amber-500' : 'text-slate-300'}`}
            />
          </div>
          <p
            className={`mt-1.5 font-mono text-2xl font-semibold tracking-tight tabular-nums ${
              stats.needsRetake > 0 ? 'text-amber-700' : 'text-slate-900'
            }`}
          >
            {stats.needsRetake}
          </p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            {stats.offTarget > 0 ? `${stats.offTarget} off-target` : 'Clarity or framing flags'}
          </p>
        </div>

        <div className="rounded-xl border border-slate-200/90 bg-white p-3.5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>AI Observations</span>
            <Sparkles className="h-4 w-4 text-indigo-500" />
          </div>
          <p className="mt-1.5 font-mono text-2xl font-semibold tracking-tight tabular-nums text-slate-900">
            {stats.totalObservations}
          </p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            Structured technical facts extracted
          </p>
        </div>
      </div>

      {/* 2. Smart Gallery Filter & View Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200/90 bg-white px-3.5 py-2.5">
        {/* Filter Pills */}
        <div className="flex flex-wrap items-center gap-1.5">
          {FILTER_OPTIONS.map((opt) => {
            const count = filterCountFor(opt.key)
            const active = activeFilter === opt.key
            const isWarnHighlight = opt.key === 'needs_retake' && count > 0 && !active
            return (
              <button
                key={opt.key}
                type="button"
                onClick={() => setActiveFilter(opt.key)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-slate-900 text-white shadow-xs'
                    : isWarnHighlight
                      ? 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200 hover:bg-amber-100/80'
                      : 'bg-slate-100/80 text-slate-600 hover:bg-slate-200/70 hover:text-slate-900'
                }`}
              >
                <span>{opt.label}</span>
                <span
                  className={`rounded-full px-1.5 py-0.2 font-mono text-[10px] font-semibold tabular-nums ${
                    active
                      ? 'bg-white/20 text-white'
                      : isWarnHighlight
                        ? 'bg-amber-200/70 text-amber-900'
                        : 'bg-white text-slate-600'
                  }`}
                >
                  {count}
                </span>
              </button>
            )
          })}
        </div>

        {/* Right Controls: Checklist Point Select + Card Annotations Toggle */}
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative flex items-center">
            <Filter className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-slate-400" />
            <select
              aria-label="Filter by Checklist Point"
              value={selectedPointId}
              onChange={(e) => setSelectedPointId(e.target.value)}
              className="rounded-lg border border-slate-200 bg-slate-50 py-1.5 pr-7 pl-8 text-xs font-medium text-slate-700 focus:border-emerald-500 focus:bg-white focus:outline-none"
            >
              <option value="all">All Checklist Points ({allPhotos.length})</option>
              {pointOptions.map((pt) => (
                <option key={pt.pointId} value={pt.pointId}>
                  {pt.title} ({pt.count})
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            role="switch"
            aria-checked={showCardAnnotations}
            onClick={() => setShowCardAnnotations((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
              showCardAnnotations
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800 hover:bg-emerald-100/70'
                : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
            }`}
          >
            {showCardAnnotations ? (
              <Eye className="h-3.5 w-3.5 text-emerald-600" />
            ) : (
              <EyeOff className="h-3.5 w-3.5 text-slate-400" />
            )}
            <span>Show Annotations on Cards</span>
          </button>
        </div>
      </div>

      {/* 3. Gallery Grid or Empty States */}
      {allPhotos.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-16 text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
            <Camera className="h-6 w-6" />
          </div>
          <h3 className="text-sm font-semibold text-slate-900">No project photos uploaded yet</h3>
          <p className="mt-1 max-w-sm text-xs leading-relaxed text-slate-500">
            As the homeowner submits site photos in chat, AI Vision quality telemetry and
            annotations will automatically populate here.
          </p>
          <button
            type="button"
            onClick={() => onNavigateIntent({ tab: 'conversation' })}
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            <MessageSquare className="h-3.5 w-3.5" />
            <span>Open Agent Conversation</span>
          </button>
        </div>
      ) : filteredPhotos.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-white px-6 py-12 text-center">
          <Layers className="mb-2.5 h-8 w-8 text-slate-300" />
          <p className="text-sm font-semibold text-slate-800">No photos match the current filters</p>
          <p className="mt-1 text-xs text-slate-500">
            Try switching back to All photos or clearing the checklist point filter.
          </p>
          <button
            type="button"
            onClick={() => {
              setActiveFilter('all')
              setSelectedPointId('all')
            }}
            className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>Reset Filters</span>
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {filteredPhotos.map((photo) => {
            const pc = photo.photoCheck
            const roleMeta = formatPhotoRoleMeta(photo.role)
            const imgBroken = !photo.thumbnailUrl || Boolean(brokenCardUrls[photo.thumbnailUrl])

            return (
              <article
                key={photo.id}
                onClick={() => setActiveLightboxPhotoId(photo.id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    setActiveLightboxPhotoId(photo.id)
                  }
                }}
                role="button"
                tabIndex={0}
                className="group flex cursor-pointer flex-col overflow-hidden rounded-2xl border border-slate-200/90 bg-white shadow-xs transition-all hover:-translate-y-0.5 hover:border-slate-300 hover:shadow-md focus:ring-2 focus:ring-emerald-500/40 focus:outline-none"
              >
                {/* Photo Viewport Frame */}
                <div className="relative aspect-[16/11] w-full overflow-hidden bg-slate-900">
                  {imgBroken ? (
                    <div className="flex h-full w-full flex-col items-center justify-center bg-gradient-to-br from-slate-800 to-slate-900 p-4 text-center">
                      <ImageOff className="mb-2 h-7 w-7 text-slate-500" />
                      <p className="max-w-[200px] truncate font-mono text-[11px] font-medium text-slate-300">
                        {photo.file}
                      </p>
                      <p className="mt-0.5 text-[10px] text-slate-400">
                        {pc?.slot_part_id
                          ? formatSlotLabel(pc.slot_part_id)
                          : roleMeta.label}
                        {photo.width && photo.height ? ` · ${photo.width}×${photo.height}` : ''}
                      </p>
                    </div>
                  ) : (
                    <img
                      src={photo.thumbnailUrl}
                      alt={`${photo.pointTitle} — ${photo.file}`}
                      loading="lazy"
                      onError={() =>
                        setBrokenCardUrls((prev) => ({
                          ...prev,
                          [photo.thumbnailUrl]: true,
                        }))
                      }
                      className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
                    />
                  )}

                  {/* Subtle dark vignette for legibility when HUD is enabled */}
                  {showCardAnnotations && !imgBroken && (
                    <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-slate-950/45 via-transparent to-slate-950/70" />
                  )}

                  {/* Minimal Card Annotations HUD */}
                  {showCardAnnotations && <CardAnnotationOverlay photo={photo} />}

                  {/* Hover Inspect Pill */}
                  <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-slate-950/0 transition-colors group-hover:bg-slate-950/15">
                    <span className="inline-flex translate-y-1 items-center gap-1.5 rounded-full border border-white/25 bg-slate-950/85 px-3 py-1.5 text-[11px] font-semibold text-white opacity-0 shadow-lg backdrop-blur-md transition-all group-hover:translate-y-0 group-hover:opacity-100">
                      <Scan className="h-3.5 w-3.5 text-emerald-400" />
                      <span>Inspect HUD</span>
                    </span>
                  </div>
                </div>

                {/* Card Metadata Footer */}
                <div className="flex flex-1 flex-col justify-between gap-2.5 p-3.5">
                  <div className="space-y-1">
                    <div className="flex items-start justify-between gap-2">
                      <h4 className="truncate text-sm font-semibold text-slate-900">
                        {photo.pointTitle}
                      </h4>
                      <span
                        className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${roleMeta.badgeClass}`}
                      >
                        {roleMeta.shortLabel}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-500">
                      <span className="max-w-[160px] truncate font-mono">{photo.file}</span>
                      {photo.width && photo.height && (
                        <>
                          <span>·</span>
                          <span className="font-mono tabular-nums">
                            {photo.width}×{photo.height}
                          </span>
                        </>
                      )}
                    </div>
                  </div>

                  {/* Mini Telemetry & Counts Row */}
                  <div className="flex items-center justify-between border-t border-slate-100 pt-2.5 text-[11px]">
                    <div className="flex items-center gap-2.5 text-slate-600">
                      {pc ? (
                        <>
                          <span
                            className="inline-flex items-center gap-1 font-mono tabular-nums"
                            title="Sharpness (Laplacian variance)"
                          >
                            <Crosshair className="h-3 w-3 text-slate-400" />
                            {Math.round(pc.quality.blur)}
                          </span>
                          <span
                            className="inline-flex items-center gap-1 font-mono tabular-nums"
                            title="Mean luminance (0–255)"
                          >
                            Lum {Math.round(pc.quality.brightness)}
                          </span>
                        </>
                      ) : (
                        <span className="text-slate-400">Attachment</span>
                      )}
                    </div>

                    <div className="flex items-center gap-1.5">
                      {photo.observations.length > 0 && (
                        <span className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold tabular-nums text-slate-700">
                          <Sparkles className="h-2.5 w-2.5 text-indigo-500" />
                          {photo.observations.length}
                        </span>
                      )}
                      {photo.needsRetakeOrIssues && (
                        <span className="inline-flex items-center gap-1 rounded-md bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700">
                          <AlertTriangle className="h-2.5 w-2.5" />
                          Action
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              </article>
            )
          })}
        </div>
      )}

      {/* 4. Interactive Annotated Lightbox / Split Inspector */}
      {activeLightboxPhotoId && lightboxIndex >= 0 && (
        <PhotoLightbox
          photos={lightboxPhotos}
          currentIndex={lightboxIndex}
          fallbackPointId={fallbackPointId}
          onChangeIndex={(nextIdx) => {
            const nextPhoto = lightboxPhotos[nextIdx]
            if (nextPhoto) setActiveLightboxPhotoId(nextPhoto.id)
          }}
          onClose={handleCloseLightbox}
          onRequestMore={onRequestMore}
          onNavigateIntent={onNavigateIntent}
        />
      )}
    </div>
  )
}
