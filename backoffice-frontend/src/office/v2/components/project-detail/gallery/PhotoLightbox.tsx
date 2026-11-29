import { useEffect, useRef, useState } from 'react'
import {
  AlertCircle,
  AlertTriangle,
  ArrowUpRight,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  ImageOff,
  Loader2,
  MessageSquare,
  MinusCircle,
  RotateCcw,
  Send,
  ShieldAlert,
  Sparkles,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import type { ProjectNavigationIntent } from '../../../types'
import {
  buildDefaultRetakeReason,
  formatIssueLabel,
  formatPhotoRoleMeta,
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

type ZoomLevel = 1 | 1.5 | 2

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
  const [displayedIndex, setDisplayedIndex] = useState(currentIndex)
  const photo = photos[displayedIndex] ?? photos[currentIndex] ?? photos[0]
  const total = photos.length

  const [zoom, setZoom] = useState<ZoomLevel>(1)
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 })
  const [isDragging, setIsDragging] = useState(false)
  const dragStartRef = useRef<{ x: number; y: number; panX: number; panY: number } | null>(null)
  const [failedUrls, setFailedUrls] = useState<Record<string, boolean>>({})

  const [retakeReason, setRetakeReason] = useState('')
  const [retakeBusy, setRetakeBusy] = useState(false)
  const [retakeSentForId, setRetakeSentForId] = useState<string | null>(null)
  const [retakeError, setRetakeError] = useState<string | null>(null)
  const retakeTextareaRef = useRef<HTMLTextAreaElement | null>(null)

  useEffect(() => {
    setZoom(1)
    setPan({ x: 0, y: 0 })
    if (displayedIndex === currentIndex) return
    const timer = window.setTimeout(() => {
      setDisplayedIndex(currentIndex)
    }, 320)
    return () => window.clearTimeout(timer)
  }, [currentIndex, displayedIndex])

  useEffect(() => {
    const el = retakeTextareaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight}px`
  }, [retakeReason, photo?.id])

  useEffect(() => {
    if (!photo) return
    setRetakeReason(buildDefaultRetakeReason(photo))
    setRetakeError(null)
  }, [photo?.id])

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

  if (!photo) return null

  const pc = photo.photoCheck
  const roleMeta = formatPhotoRoleMeta(photo.role)
  const imageBroken = !photo.fullUrl || Boolean(failedUrls[photo.fullUrl])
  const targetPointId = photo.pointId ?? fallbackPointId

  const width = pc?.quality.width ?? photo.width ?? null
  const height = pc?.quality.height ?? photo.height ?? null
  const diagnosticMessages = pc
    ? Array.from(
        new Set([
          ...(pc.what_is_wrong ? [pc.what_is_wrong] : []),
          ...photo.retakeReasons,
          ...pc.quality.spoken_reasons,
        ])
      )
    : photo.retakeReasons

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
      className="fixed inset-0 z-50 flex flex-row bg-slate-950/90 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label={`Photo Viewer — ${photo.pointTitle}`}
    >
      {/* LEFT: Dark Header + Photo Canvas + Filmstrip */}
      <div className="relative flex min-w-0 flex-1 flex-col bg-slate-950">
        {/* Top Control Bar (photo area only) */}
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-white/10 bg-slate-950/95 px-4 py-2 text-white">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="rounded-md border border-white/15 bg-white/10 px-2 py-0.5 font-mono text-xs font-semibold tabular-nums text-slate-200">
              {currentIndex + 1} / {total}
            </span>
            <span className="truncate font-mono text-xs text-slate-400">{photo.file}</span>
          </div>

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
        </header>

        <div
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
          className={`relative flex min-h-0 flex-1 overflow-hidden select-none ${
            zoom > 1 ? (isDragging ? 'cursor-grabbing' : 'cursor-grab') : 'cursor-default'
          }`}
        >
          <div
            onTransitionEnd={(e) => {
              if (e.target === e.currentTarget && e.propertyName === 'transform') {
                setDisplayedIndex(currentIndex)
              }
            }}
            className="flex h-full w-full transition-transform duration-300 ease-out"
            style={{ transform: `translate3d(-${currentIndex * 100}%, 0, 0)` }}
          >
            {photos.map((item, idx) => {
              const isCurrent = idx === currentIndex
              const broken = !item.fullUrl || Boolean(failedUrls[item.fullUrl])
              return (
                <div
                  key={item.id}
                  className="flex h-full w-full shrink-0 items-center justify-center p-6"
                >
                  {broken ? (
                    <div className="flex max-w-sm flex-col items-center rounded-2xl border border-white/10 bg-slate-900/90 px-8 py-10 text-center text-slate-300">
                      <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl border border-white/10 bg-slate-800">
                        <ImageOff className="h-6 w-6 text-slate-400" />
                      </div>
                      <p className="text-sm font-semibold text-white">Image preview unavailable</p>
                      <p className="mt-1 font-mono text-xs text-slate-400">{item.file}</p>
                    </div>
                  ) : (
                    <div
                      className="flex h-full w-full items-center justify-center transition-transform duration-150 ease-out"
                      style={
                        isCurrent
                          ? { transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})` }
                          : undefined
                      }
                    >
                      <img
                        src={item.fullUrl}
                        alt={`${item.pointTitle} — ${item.file}`}
                        draggable={false}
                        onError={() =>
                          setFailedUrls((prev) => ({
                            ...prev,
                            [item.fullUrl]: true,
                          }))
                        }
                        className="max-h-full max-w-full rounded-lg object-contain shadow-2xl"
                      />
                    </div>
                  )}
                </div>
              )
            })}
          </div>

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
                    className={`relative h-12 w-16 shrink-0 overflow-hidden rounded-lg border transition-all ${
                      active
                        ? 'border-white ring-2 ring-white/40'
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
                    {!item.isVerifiedClear && (item.isOffTarget || item.needsRetakeOrIssues) && (
                      <span
                        className={`absolute right-1 bottom-1 h-2 w-2 rounded-full ring-1 ring-slate-950 ${
                          item.isOffTarget ? 'bg-rose-400' : 'bg-amber-400'
                        }`}
                      />
                    )}
                  </button>
                )
              })}
            </div>
          )}
        </div>

        {/* RIGHT: Decluttered Info Panel (full height) */}
        <aside className="flex w-[320px] shrink-0 flex-col border-l border-slate-200 bg-white text-slate-900 md:w-[360px] lg:w-[380px] xl:w-[400px]">
          <div className="rsc-scrollbar flex-1 space-y-5 overflow-y-auto p-5">
            {/* Title, Status, Close & Metadata */}
            <section className="space-y-2 border-b border-slate-100 pb-4">
              <div className="flex items-start justify-between gap-2">
                <h4 className="min-w-0 flex-1 text-base font-semibold tracking-tight text-slate-900">
                  {photo.pointTitle}
                </h4>
                <div className="flex shrink-0 items-center gap-1.5">
                  {pc && !photo.isVerifiedClear ? (
                    <span
                      className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                        photo.isOffTarget
                          ? 'border-rose-200 bg-rose-50 text-rose-700'
                          : 'border-amber-200 bg-amber-50 text-amber-700'
                      }`}
                    >
                      <AlertTriangle className="h-3.5 w-3.5" />
                      {photo.isOffTarget ? 'Off-Target' : 'Issue'}
                    </span>
                  ) : !pc ? (
                    <span
                      className={`inline-flex shrink-0 items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${roleMeta.badgeClass}`}
                    >
                      {roleMeta.label}
                    </span>
                  ) : null}
                  <button
                    type="button"
                    onClick={onClose}
                    className="rounded-lg p-1 text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700"
                    title="Close viewer (Esc)"
                    aria-label="Close"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500">
                <span>{photo.senderName || 'Homeowner'}</span>
                <span>·</span>
                <span>{formatTimestamp(photo.capturedAt)}</span>
                {width && height && (
                  <>
                    <span>·</span>
                    <span className="font-mono tabular-nums">
                      {width}×{height}
                    </span>
                  </>
                )}
              </div>
            </section>

            {/* Warnings (High/Medium Flags) */}
            {photo.linkedFlags.length > 0 && (
              <section className="space-y-1.5">
                {photo.linkedFlags.map((flag) => (
                  <div
                    key={flag.flag_id}
                    className={`flex items-center gap-2.5 rounded-xl border px-3 py-2 text-xs ${
                      flag.level === 'high'
                        ? 'border-rose-200 bg-rose-50 text-rose-900'
                        : 'border-amber-200 bg-amber-50 text-amber-900'
                    }`}
                  >
                    <ShieldAlert className="h-4 w-4 shrink-0" />
                    <div className="min-w-0">
                      <p className="text-[10px] font-semibold uppercase tracking-wide">
                        Warning
                        {flag.needs_site_visit ? ' · Site Visit Recommended' : ''}
                      </p>
                      <p className="mt-0.5 leading-snug">{flag.text}</p>
                    </div>
                  </div>
                ))}
              </section>
            )}

            {/* Issues & Diagnostics (only when present) */}
            {((pc && pc.quality.issues.length > 0) || diagnosticMessages.length > 0) && (
              <section className="space-y-2 rounded-xl border border-amber-200/90 bg-amber-50/70 p-3">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-amber-800">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" />
                  <span>
                    {pc && pc.quality.issues.length > 0
                      ? pc.quality.issues.map(formatIssueLabel).join(' · ')
                      : 'Issues & Diagnostics'}
                  </span>
                </div>
                {diagnosticMessages.length > 0 && (
                  <ul className="space-y-1 text-xs leading-relaxed text-amber-950">
                    {diagnosticMessages.map((msg, idx) => (
                      <li key={idx} className="flex items-start gap-1.5">
                        <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-amber-600" />
                        <span>{msg}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )}

            {/* Observations */}
            {photo.observations.length > 0 && (
              <section className="space-y-2">
                <div className="flex items-center gap-1.5">
                  <Sparkles className="h-3.5 w-3.5 text-slate-500" />
                  <h5 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                    Observations
                  </h5>
                </div>
                <div className="divide-y divide-slate-100">
                  {photo.observations.map((obs) => (
                    <div
                      key={obs.id}
                      className="flex items-center justify-between gap-3 py-1.5 text-xs"
                    >
                      <span className="truncate text-slate-500">{obs.keyLabel}</span>
                      <span className="truncate font-semibold text-slate-900">
                        {obs.valueLabel}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {/* Linked Evidence Items */}
            {photo.linkedItems.length > 0 && (
              <section className="space-y-2">
                <div className="flex items-center gap-1.5">
                  <ClipboardList className="h-3.5 w-3.5 text-slate-500" />
                  <h5 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                    Linked Checklist Items
                  </h5>
                </div>
                <div className="space-y-1.5">
                  {photo.linkedItems.map((item) => {
                    const iconBadge = item.superseded
                      ? {
                          cls: 'bg-slate-100 text-slate-600',
                          icon: <MinusCircle className="h-3 w-3" />,
                          label: 'Superseded',
                        }
                      : item.status === 'complete'
                        ? {
                            cls: 'bg-emerald-100 text-emerald-800',
                            icon: <CheckCircle2 className="h-3 w-3" />,
                            label: 'Complete',
                          }
                        : item.status === 'conflict'
                          ? {
                              cls: 'bg-rose-100 text-rose-800',
                              icon: <AlertCircle className="h-3 w-3" />,
                              label: 'Conflict',
                            }
                          : {
                              cls: 'bg-amber-100 text-amber-800',
                              icon: <AlertCircle className="h-3 w-3" />,
                              label: item.status.replace(/_/g, ' '),
                            }

                    return (
                      <button
                        key={item.itemId}
                        type="button"
                        disabled={!targetPointId}
                        onClick={() => {
                          if (!targetPointId) return
                          onClose()
                          onNavigateIntent({ tab: 'checklist', pointId: targetPointId })
                        }}
                        className="group flex w-full items-center justify-between gap-2 rounded-lg border border-slate-200/80 bg-slate-50/60 px-3 py-2 text-left text-xs transition hover:border-slate-300 hover:bg-slate-100/70 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        <div className="flex min-w-0 items-center gap-2">
                          <span
                            title={iconBadge.label}
                            aria-label={iconBadge.label}
                            className={`inline-flex shrink-0 items-center justify-center rounded-full p-0.5 ${iconBadge.cls}`}
                          >
                            {iconBadge.icon}
                          </span>
                          <span className="truncate font-medium text-slate-700 group-hover:text-slate-900">
                            {item.title}
                          </span>
                        </div>
                        <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-slate-400 transition group-hover:text-slate-700" />
                      </button>
                    )
                  })}
                </div>
              </section>
            )}

            {/* Request Photo Retake */}
            {!photo.isReference && (
              <section className="space-y-2">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5">
                    <RotateCcw className="h-3.5 w-3.5 text-slate-500" />
                    <h5 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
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

                <div className="flex flex-col gap-1.5 rounded-xl border border-slate-200 bg-slate-50/70 p-2.5">
                  <textarea
                    ref={retakeTextareaRef}
                    rows={1}
                    value={retakeReason}
                    onChange={(e) => setRetakeReason(e.target.value)}
                    placeholder="Specify what should be clearer in the retake..."
                    className="block w-full resize-none overflow-hidden rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs leading-relaxed text-slate-800 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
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
                    <span>Send</span>
                  </button>
                </div>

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
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
                >
                  <MessageSquare className="h-3.5 w-3.5 text-slate-500" />
                  <span>Locate in Chat</span>
                </button>
              </section>
            )}

            {photo.isReference && (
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
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
              >
                <MessageSquare className="h-3.5 w-3.5 text-slate-500" />
                <span>Locate in Chat</span>
              </button>
            )}
          </div>
        </aside>
    </div>
  )
}
