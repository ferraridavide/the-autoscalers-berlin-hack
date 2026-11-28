import { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Eye,
  EyeOff,
  ImageOff,
  Loader2,
  MessageSquare,
  RotateCcw,
  Send,
  ShieldAlert,
  Sparkles,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import type { ProjectNavigationIntent } from '../../../types'
import { LightboxAnnotationHUD } from './AnnotationOverlay'
import { QualityMeters } from './QualityMeters'
import {
  buildDefaultRetakeReason,
  formatPhotoRoleMeta,
  formatSlotLabel,
  type GalleryPhoto,
} from './photoAggregation'

interface PhotoLightboxProps {
  photos: GalleryPhoto[]
  currentIndex: number
  fallbackPointId: string | null
  onChangeIndex: (nextIndex: number) => void
  onClose: () => void
  onRequestMore: (pointIds: string[], note?: string) => Promise<void>
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
}

const ZOOM_LEVELS = [1, 1.5, 2] as const
type ZoomLevel = (typeof ZOOM_LEVELS)[number]

function formatTimestamp(iso?: string | null): string {
  if (!iso) return 'Recorded during audit'
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return iso
  return dt.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function PhotoLightbox({
  photos,
  currentIndex,
  fallbackPointId,
  onChangeIndex,
  onClose,
  onRequestMore,
  onNavigateIntent,
}: PhotoLightboxProps) {
  const photo = photos[currentIndex] ?? photos[0]
  const total = photos.length

  const [zoom, setZoom] = useState<ZoomLevel>(1)
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 })
  const [isDragging, setIsDragging] = useState(false)
  const dragStartRef = useRef<{ x: number; y: number; panX: number; panY: number } | null>(null)

  const [hudEnabled, setHudEnabled] = useState(true)
  const [selectedObsId, setSelectedObsId] = useState<string | null>(null)
  const [failedUrls, setFailedUrls] = useState<Record<string, boolean>>({})

  const [retakeReason, setRetakeReason] = useState('')
  const [retakeBusy, setRetakeBusy] = useState(false)
  const [retakeSentForId, setRetakeSentForId] = useState<string | null>(null)
  const [retakeError, setRetakeError] = useState<string | null>(null)

  const obsRefs = useRef<Record<string, HTMLButtonElement | null>>({})

  // Reset per-photo viewport state & retake pre-fill when photo changes
  useEffect(() => {
    if (!photo) return
    setZoom(1)
    setPan({ x: 0, y: 0 })
    setSelectedObsId(null)
    setRetakeReason(buildDefaultRetakeReason(photo))
    setRetakeError(null)
  }, [photo?.id])

  // Keyboard navigation: Left/Right/Esc + H for HUD + 0/+/- for zoom
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      const isTyping =
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)

      if (e.key === 'Escape') {
        e.preventDefault()
        onClose()
        return
      }
      if (isTyping) return

      if (e.key === 'ArrowLeft' && total > 1) {
        e.preventDefault()
        onChangeIndex((currentIndex - 1 + total) % total)
      } else if (e.key === 'ArrowRight' && total > 1) {
        e.preventDefault()
        onChangeIndex((currentIndex + 1) % total)
      } else if (e.key === 'h' || e.key === 'H') {
        e.preventDefault()
        setHudEnabled((prev) => !prev)
      } else if (e.key === '0') {
        e.preventDefault()
        setZoom(1)
        setPan({ x: 0, y: 0 })
      } else if (e.key === '+' || e.key === '=') {
        e.preventDefault()
        setZoom((prev) => (prev === 1 ? 1.5 : 2))
      } else if (e.key === '-') {
        e.preventDefault()
        setZoom((prev) => {
          const next = prev === 2 ? 1.5 : 1
          if (next === 1) setPan({ x: 0, y: 0 })
          return next
        })
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [currentIndex, total, onChangeIndex, onClose])

  // Scroll highlighted observation into view in sidebar
  useEffect(() => {
    if (!selectedObsId) return
    const el = obsRefs.current[selectedObsId]
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }, [selectedObsId])

  if (!photo) return null

  const pc = photo.photoCheck
  const roleMeta = formatPhotoRoleMeta(photo.role)
  const imageBroken = !photo.fullUrl || Boolean(failedUrls[photo.fullUrl])
  const targetPointId = photo.pointId ?? fallbackPointId

  const handleSetZoom = (level: ZoomLevel) => {
    setZoom(level)
    if (level === 1) {
      setPan({ x: 0, y: 0 })
    }
  }

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (zoom <= 1) return
    if ((e.target as HTMLElement).closest('button')) return
    e.currentTarget.setPointerCapture(e.pointerId)
    setIsDragging(true)
    dragStartRef.current = {
      x: e.clientX,
      y: e.clientY,
      panX: pan.x,
      panY: pan.y,
    }
  }

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDragging || !dragStartRef.current) return
    const dx = e.clientX - dragStartRef.current.x
    const dy = e.clientY - dragStartRef.current.y
    setPan({
      x: Math.max(-420, Math.min(420, dragStartRef.current.panX + dx)),
      y: Math.max(-320, Math.min(320, dragStartRef.current.panY + dy)),
    })
  }

  const handlePointerUp = () => {
    setIsDragging(false)
    dragStartRef.current = null
  }

  const handleRequestRetake = async () => {
    if (!targetPointId) return
    setRetakeBusy(true)
    setRetakeError(null)
    try {
      await onRequestMore([targetPointId], retakeReason.trim() || undefined)
      setRetakeSentForId(photo.id)
    } catch (err) {
      setRetakeError(err instanceof Error ? err.message : 'Failed to request photo retake')
    } finally {
      setRetakeBusy(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex flex-col bg-slate-950/90 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label={`Photo Inspector — ${photo.pointTitle}`}
    >
      {/* Top Control Header */}
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-white/10 bg-slate-950/95 px-4 py-2.5 text-white">
        <div className="flex min-w-0 items-center gap-3">
          <span className="rounded-md border border-white/15 bg-white/10 px-2 py-0.5 font-mono text-xs font-semibold tabular-nums text-slate-200">
            {currentIndex + 1} / {total}
          </span>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h3 className="truncate text-sm font-semibold text-white">
                {photo.pointTitle}
              </h3>
              <span
                className={`hidden rounded-full border px-2 py-0.5 text-[10px] font-semibold sm:inline-flex ${roleMeta.darkBadgeClass}`}
              >
                {roleMeta.label}
              </span>
            </div>
            <p className="truncate font-mono text-[11px] text-slate-400">
              {photo.file}
              {pc?.slot_part_id ? ` · ${formatSlotLabel(pc.slot_part_id)}` : ''}
            </p>
          </div>
        </div>

        {/* Center/Right Controls: Zoom, HUD Toggle, Prev/Next, Close */}
        <div className="flex items-center gap-2">
          {/* Zoom Pill Group */}
          <div className="flex items-center rounded-lg border border-white/15 bg-white/5 p-0.5">
            <button
              type="button"
              onClick={() => handleSetZoom(zoom === 2 ? 1.5 : 1)}
              disabled={zoom === 1}
              className="rounded-md p-1.5 text-slate-300 hover:bg-white/10 hover:text-white disabled:opacity-35"
              title="Zoom out (-)"
              aria-label="Zoom out"
            >
              <ZoomOut className="h-3.5 w-3.5" />
            </button>
            {ZOOM_LEVELS.map((level) => (
              <button
                key={level}
                type="button"
                onClick={() => handleSetZoom(level)}
                className={`rounded-md px-2 py-1 font-mono text-[11px] font-semibold tabular-nums transition-colors ${
                  zoom === level
                    ? 'bg-white text-slate-950'
                    : 'text-slate-300 hover:bg-white/10 hover:text-white'
                }`}
              >
                {level}x
              </button>
            ))}
            <button
              type="button"
              onClick={() => handleSetZoom(zoom === 1 ? 1.5 : 2)}
              disabled={zoom === 2}
              className="rounded-md p-1.5 text-slate-300 hover:bg-white/10 hover:text-white disabled:opacity-35"
              title="Zoom in (+)"
              aria-label="Zoom in"
            >
              <ZoomIn className="h-3.5 w-3.5" />
            </button>
            {zoom > 1 && (
              <button
                type="button"
                onClick={() => handleSetZoom(1)}
                className="ml-0.5 rounded-md border-l border-white/10 px-2 py-1 text-[11px] font-medium text-slate-300 hover:bg-white/10 hover:text-white"
                title="Reset zoom (0)"
              >
                Reset
              </button>
            )}
          </div>

          {/* AI Annotations HUD Toggle */}
          <button
            type="button"
            onClick={() => setHudEnabled((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
              hudEnabled
                ? 'border-emerald-400/50 bg-emerald-500/20 text-emerald-200 hover:bg-emerald-500/30'
                : 'border-white/15 bg-white/5 text-slate-300 hover:bg-white/10 hover:text-white'
            }`}
            title="Toggle AI Annotations HUD (H)"
          >
            {hudEnabled ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
            <span className="hidden sm:inline">AI Annotations HUD</span>
          </button>

          {/* Prev / Next */}
          {total > 1 && (
            <div className="flex items-center gap-1 border-l border-white/10 pl-2">
              <button
                type="button"
                onClick={() => onChangeIndex((currentIndex - 1 + total) % total)}
                className="rounded-lg border border-white/15 bg-white/5 p-1.5 text-slate-200 hover:bg-white/15"
                title="Previous photo (←)"
                aria-label="Previous photo"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={() => onChangeIndex((currentIndex + 1) % total)}
                className="rounded-lg border border-white/15 bg-white/5 p-1.5 text-slate-200 hover:bg-white/15"
                title="Next photo (→)"
                aria-label="Next photo"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
          )}

          {/* Close */}
          <button
            type="button"
            onClick={onClose}
            className="ml-1 inline-flex items-center gap-1 rounded-lg border border-white/15 bg-white/10 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-white/20"
            title="Close inspector (Esc)"
          >
            <X className="h-4 w-4" />
            <span className="hidden md:inline">Close</span>
          </button>
        </div>
      </header>

      {/* Split Inspector Body */}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* LEFT / MAIN ANNOTATED CANVAS */}
        <div className="relative flex min-h-[340px] flex-1 flex-col bg-slate-950">
          <div
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerUp}
            className={`relative flex min-h-0 flex-1 items-center justify-center overflow-hidden select-none ${
              zoom > 1 ? (isDragging ? 'cursor-grabbing' : 'cursor-grab') : 'cursor-default'
            }`}
          >
            {/* Subtle technical dot grid backdrop */}
            <div
              className="pointer-events-none absolute inset-0 opacity-20"
              style={{
                backgroundImage:
                  'radial-gradient(circle at 1px 1px, rgba(148,163,184,0.35) 1px, transparent 0)',
                backgroundSize: '24px 24px',
              }}
            />

            {imageBroken ? (
              <div className="relative z-0 flex max-w-md flex-col items-center rounded-2xl border border-white/10 bg-slate-900/90 px-8 py-10 text-center text-slate-300 shadow-2xl">
                <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-2xl border border-white/10 bg-slate-800">
                  <ImageOff className="h-7 w-7 text-slate-400" />
                </div>
                <p className="text-sm font-semibold text-white">Image preview unavailable</p>
                <p className="mt-1 font-mono text-xs text-slate-400">{photo.file}</p>
                <p className="mt-3 text-xs leading-relaxed text-slate-400">
                  Source file could not be loaded from storage. All AI Vision telemetry, quality
                  scores, and extracted observations remain available in the inspector.
                </p>
                {(photo.width || photo.height) && (
                  <span className="mt-4 rounded-full border border-white/10 bg-white/5 px-3 py-1 font-mono text-[11px] tabular-nums text-slate-300">
                    {photo.width ?? '?'} × {photo.height ?? '?'} px
                  </span>
                )}
              </div>
            ) : (
              <div
                className="relative flex h-full w-full items-center justify-center p-6 transition-transform duration-150 ease-out"
                style={{
                  transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})`,
                }}
              >
                <img
                  src={photo.fullUrl}
                  alt={`${photo.pointTitle} — ${photo.file}`}
                  draggable={false}
                  onError={() =>
                    setFailedUrls((prev) => ({
                      ...prev,
                      [photo.fullUrl]: true,
                    }))
                  }
                  className="max-h-full max-w-full rounded-lg object-contain shadow-2xl ring-1 ring-white/10"
                />
              </div>
            )}

            {/* Non-Destructive AI Annotations HUD */}
            {hudEnabled && (
              <LightboxAnnotationHUD
                photo={photo}
                selectedObservationId={selectedObsId}
                onSelectObservation={(obsId) =>
                  setSelectedObsId((prev) => (prev === obsId ? null : obsId))
                }
              />
            )}

            {/* Floating Left/Right Side Arrows on hover */}
            {total > 1 && (
              <>
                <button
                  type="button"
                  onClick={() => onChangeIndex((currentIndex - 1 + total) % total)}
                  className="absolute top-1/2 left-3 z-20 -translate-y-1/2 rounded-full border border-white/15 bg-slate-950/65 p-2.5 text-white opacity-70 backdrop-blur-md transition hover:bg-slate-900 hover:opacity-100"
                  aria-label="Previous photo"
                >
                  <ChevronLeft className="h-5 w-5" />
                </button>
                <button
                  type="button"
                  onClick={() => onChangeIndex((currentIndex + 1) % total)}
                  className="absolute top-1/2 right-3 z-20 -translate-y-1/2 rounded-full border border-white/15 bg-slate-950/65 p-2.5 text-white opacity-70 backdrop-blur-md transition hover:bg-slate-900 hover:opacity-100"
                  aria-label="Next photo"
                >
                  <ChevronRight className="h-5 w-5" />
                </button>
              </>
            )}
          </div>

          {/* Bottom Filmstrip Selector */}
          {total > 1 && (
            <div className="rsc-scrollbar flex shrink-0 items-center gap-2 overflow-x-auto border-t border-white/10 bg-slate-950/95 px-4 py-2.5">
              {photos.map((item, idx) => {
                const active = idx === currentIndex
                const broken = !item.thumbnailUrl || Boolean(failedUrls[item.thumbnailUrl])
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => onChangeIndex(idx)}
                    className={`group relative h-12 w-16 shrink-0 overflow-hidden rounded-lg border transition-all ${
                      active
                        ? 'border-emerald-400 ring-2 ring-emerald-400/40'
                        : 'border-white/15 opacity-60 hover:opacity-100'
                    }`}
                    title={`${item.pointTitle} (${item.file})`}
                  >
                    {broken ? (
                      <div className="flex h-full w-full items-center justify-center bg-slate-800 text-slate-400">
                        <ImageOff className="h-4 w-4" />
                      </div>
                    ) : (
                      <img
                        src={item.thumbnailUrl}
                        alt={item.pointTitle}
                        className="h-full w-full object-cover"
                        onError={() =>
                          setFailedUrls((prev) => ({
                            ...prev,
                            [item.thumbnailUrl]: true,
                          }))
                        }
                      />
                    )}
                    <span
                      className={`absolute right-1 bottom-1 h-2 w-2 rounded-full ring-1 ring-slate-950 ${
                        item.isVerifiedClear
                          ? 'bg-emerald-400'
                          : item.isOffTarget
                            ? 'bg-rose-400'
                            : item.needsRetakeOrIssues
                              ? 'bg-amber-400'
                              : 'bg-slate-400'
                      }`}
                    />
                  </button>
                )
              })}
            </div>
          )}
        </div>

        {/* RIGHT TECHNICAL TELEMETRY SIDEBAR */}
        <aside className="flex w-full shrink-0 flex-col border-t border-slate-200 bg-white text-slate-900 lg:w-[390px] lg:border-t-0 lg:border-l xl:w-[420px]">
          <div className="rsc-scrollbar flex-1 space-y-5 overflow-y-auto p-5">
            {/* Metadata & Target Status Summary */}
            <section className="space-y-2.5 border-b border-slate-100 pb-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                    Checklist Point
                  </p>
                  <h4 className="text-base font-semibold tracking-tight text-slate-900">
                    {photo.pointTitle}
                  </h4>
                </div>
                {pc ? (
                  <span
                    className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                      photo.isVerifiedClear
                        ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                        : photo.isOffTarget
                          ? 'border-rose-200 bg-rose-50 text-rose-700'
                          : 'border-amber-200 bg-amber-50 text-amber-700'
                    }`}
                  >
                    {photo.isVerifiedClear ? (
                      <CheckCircle2 className="h-3.5 w-3.5" />
                    ) : (
                      <AlertTriangle className="h-3.5 w-3.5" />
                    )}
                    {photo.isVerifiedClear
                      ? 'Verified Clear'
                      : photo.isOffTarget
                        ? 'Off-Target'
                        : 'Needs Retake'}
                  </span>
                ) : (
                  <span
                    className={`inline-flex shrink-0 items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${roleMeta.badgeClass}`}
                  >
                    {roleMeta.label}
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
                <span>{photo.senderName || 'Homeowner'}</span>
                <span>·</span>
                <span>{formatTimestamp(photo.capturedAt)}</span>
                {pc?.slot_part_id && (
                  <>
                    <span>·</span>
                    <span className="font-medium text-slate-700">
                      {formatSlotLabel(pc.slot_part_id)} ({Math.round(pc.slot_confidence * 100)}%)
                    </span>
                  </>
                )}
              </div>

              {/* Linked Safety Flags */}
              {photo.linkedFlags.length > 0 && (
                <div className="space-y-1.5 pt-1">
                  {photo.linkedFlags.map((flag) => (
                    <div
                      key={flag.flag_id}
                      className={`flex items-start gap-2 rounded-xl border px-3 py-2 text-xs ${
                        flag.level === 'high'
                          ? 'border-rose-200 bg-rose-50 text-rose-900'
                          : 'border-amber-200 bg-amber-50 text-amber-900'
                      }`}
                    >
                      <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <div className="min-w-0">
                        <p className="font-semibold uppercase tracking-wide text-[10px]">
                          {flag.level} Risk Flag
                          {flag.needs_site_visit ? ' · Site Visit Recommended' : ''}
                        </p>
                        <p className="mt-0.5 leading-snug">{flag.text}</p>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* AI Vision Quality Gauges */}
            <section className="space-y-2.5">
              <div className="flex items-center justify-between">
                <h5 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  AI Vision Quality Telemetry
                </h5>
                {pc && (
                  <span className="font-mono text-[10px] text-slate-400">
                    SHA {pc.sha.slice(0, 8)}
                  </span>
                )}
              </div>
              {pc ? (
                <QualityMeters photoCheck={pc} retakeReasons={photo.retakeReasons} />
              ) : (
                <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 p-3.5 text-xs text-slate-600">
                  {photo.isReference
                    ? 'Reference example image shared to guide the homeowner.'
                    : photo.isAnnotatedRetake
                      ? 'Annotated retake guidance image highlighting areas that need a clearer shot.'
                      : 'No automated CV quality telemetry recorded for this attachment yet.'}
                  {photo.retakeReasons.length > 0 && (
                    <p className="mt-2 font-medium text-amber-800">{photo.retakeReasons[0]}</p>
                  )}
                </div>
              )}
            </section>

            {/* Extracted AI Observations List */}
            <section className="space-y-2.5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-1.5">
                  <Sparkles className="h-3.5 w-3.5 text-emerald-600" />
                  <h5 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                    Extracted Observations ({photo.observations.length})
                  </h5>
                </div>
                {photo.observations.length > 0 && hudEnabled && (
                  <span className="text-[10px] text-slate-400">Click to highlight</span>
                )}
              </div>

              {photo.observations.length === 0 ? (
                <div className="rounded-xl border border-slate-200/80 bg-slate-50/60 px-3.5 py-3 text-xs text-slate-500">
                  No structured observations extracted from this photo.
                </div>
              ) : (
                <div className="space-y-2">
                  {photo.observations.map((obs) => {
                    const confPct = Math.round(obs.confidence * 100)
                    const isSelected = selectedObsId === obs.id
                    const barColor =
                      confPct >= 85
                        ? 'bg-emerald-500'
                        : confPct >= 65
                          ? 'bg-amber-500'
                          : 'bg-rose-500'
                    return (
                      <button
                        key={obs.id}
                        ref={(el) => {
                          obsRefs.current[obs.id] = el
                        }}
                        type="button"
                        onClick={() =>
                          setSelectedObsId((prev) => (prev === obs.id ? null : obs.id))
                        }
                        className={`w-full rounded-xl border p-3 text-left transition-all ${
                          isSelected
                            ? 'border-emerald-400 bg-emerald-50/70 ring-2 ring-emerald-500/20'
                            : 'border-slate-200/80 bg-white hover:border-slate-300 hover:bg-slate-50/70'
                        }`}
                      >
                        <div className="flex items-baseline justify-between gap-2">
                          <span className="text-xs font-medium text-slate-500">
                            {obs.keyLabel}
                          </span>
                          <span className="font-mono text-xs font-semibold tabular-nums text-slate-700">
                            {confPct}%
                          </span>
                        </div>
                        <p className="mt-0.5 text-sm font-semibold text-slate-900">
                          {obs.valueLabel}
                        </p>
                        <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                          <div
                            className={`h-full rounded-full ${barColor}`}
                            style={{ width: `${Math.max(4, Math.min(100, confPct))}%` }}
                          />
                        </div>
                      </button>
                    )
                  })}
                </div>
              )}
            </section>

            {/* Linked Checklist Items (if any) */}
            {photo.linkedItems.length > 0 && (
              <section className="space-y-2">
                <h5 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Linked Evidence Items
                </h5>
                <div className="space-y-1.5">
                  {photo.linkedItems.map((item) => (
                    <div
                      key={item.itemId}
                      className="flex items-center justify-between gap-2 rounded-lg border border-slate-200/80 bg-slate-50/60 px-3 py-2 text-xs"
                    >
                      <span className="truncate font-medium text-slate-700">{item.title}</span>
                      <span
                        className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${
                          item.superseded
                            ? 'bg-slate-200 text-slate-600'
                            : item.status === 'complete'
                              ? 'bg-emerald-100 text-emerald-700'
                              : item.status === 'conflict'
                                ? 'bg-rose-100 text-rose-700'
                                : 'bg-amber-100 text-amber-700'
                        }`}
                      >
                        {item.superseded ? 'Superseded' : item.status.replace(/_/g, ' ')}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {/* 1-Click Request Photo Retake */}
            {!photo.isReference && (
              <section className="space-y-2.5 rounded-xl border border-slate-200 bg-slate-50/80 p-3.5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5">
                    <RotateCcw className="h-3.5 w-3.5 text-amber-600" />
                    <h5 className="text-xs font-semibold text-slate-900">
                      Request Photo Retake
                    </h5>
                  </div>
                  {retakeSentForId === photo.id && (
                    <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-700">
                      <Check className="h-3.5 w-3.5" />
                      Sent
                    </span>
                  )}
                </div>

                <textarea
                  rows={2}
                  value={retakeReason}
                  onChange={(e) => setRetakeReason(e.target.value)}
                  placeholder="Specify what should be clearer in the retake..."
                  className="w-full resize-none rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-800 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none"
                />

                {retakeError && (
                  <p className="text-xs font-medium text-rose-600">{retakeError}</p>
                )}

                <button
                  type="button"
                  disabled={!targetPointId || retakeBusy}
                  onClick={() => void handleRequestRetake()}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {retakeBusy ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Send className="h-3.5 w-3.5" />
                  )}
                  <span>
                    {retakeSentForId === photo.id
                      ? 'Send Another Retake Request'
                      : 'Request Photo Retake'}
                  </span>
                </button>
              </section>
            )}
          </div>

          {/* Sticky Bottom Cross-Tab Navigation Footer */}
          <footer className="grid shrink-0 grid-cols-2 gap-2 border-t border-slate-200 bg-slate-50/90 p-3.5">
            <button
              type="button"
              disabled={!targetPointId}
              onClick={() => {
                if (!targetPointId) return
                onClose()
                onNavigateIntent({ tab: 'checklist', pointId: targetPointId })
              }}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:opacity-45"
            >
              <ClipboardList className="h-3.5 w-3.5 text-slate-500" />
              <span>Checklist Point</span>
            </button>
            <button
              type="button"
              onClick={() => {
                onClose()
                onNavigateIntent({
                  tab: 'conversation',
                  pointId: targetPointId ?? undefined,
                  messageId: photo.messageId ?? undefined,
                })
              }}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
            >
              <MessageSquare className="h-3.5 w-3.5 text-slate-500" />
              <span>Conversation</span>
            </button>
          </footer>
        </aside>
      </div>
    </div>
  )
}
