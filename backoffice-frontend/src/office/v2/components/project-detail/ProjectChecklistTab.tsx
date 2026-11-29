import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  Camera,
  CheckCircle2,
  ChevronRight,
  ClipboardList,
  Mic,
  MinusCircle,
  XCircle,
} from 'lucide-react'
import type {
  AuditDetail,
  ItemStatus,
  PhotoCheck,
  PointCheck,
  PointVerdict,
} from '../../../../api/contracts'
import { formatObservationLabel } from '../../../observationLabels'
import {
  buildImageAttachmentIndex,
  resolveChecklistPhotoSrc,
} from './checklist/checklistUtils'

export interface ProjectChecklistTabProps {
  audit: AuditDetail
  focusedPointId?: string | null
  onClearFocus?: () => void
}

const POINT_VERDICT_BADGE: Record<PointVerdict, string> = {
  complete: 'bg-emerald-100 text-emerald-800',
  needs_more: 'bg-amber-100 text-amber-800',
  conflict: 'bg-rose-100 text-rose-800',
  skipped: 'bg-slate-100 text-slate-600',
}

const ITEM_STATUS_DOT: Record<ItemStatus, string> = {
  complete: 'bg-emerald-500',
  needs_more: 'bg-amber-500',
  conflict: 'bg-rose-500',
  installer_todo: 'bg-rose-500',
  not_applicable: 'bg-slate-400',
  hidden: 'bg-slate-300',
}

function formatStatusLabel(status: string): string {
  if (status === 'needs_more') return 'requires data'
  if (status === 'visit') return 'require visit'
  return status.replace(/_/g, ' ')
}

function formatItemValue(value: unknown, displayValue?: string | null): string {
  if (displayValue) return displayValue
  if (value === null || value === undefined || value === '') return '—'
  if (Array.isArray(value)) return value.length > 0 ? value.join(', ') : '—'
  return String(value)
}

export function ProjectChecklistTab({
  audit,
  focusedPointId,
  onClearFocus,
}: ProjectChecklistTabProps) {
  const [openPoints, setOpenPoints] = useState<Record<string, boolean>>({})
  const [highlightedPointId, setHighlightedPointId] = useState<string | null>(null)
  const listRef = useRef<HTMLDivElement | null>(null)

  // Default all accordions to closed when switching projects
  useEffect(() => {
    setOpenPoints({})
    setHighlightedPointId(null)
  }, [audit.audit_id])

  // Open, highlight, and scroll to focused point when navigating from another tab
  useEffect(() => {
    if (!focusedPointId) return
    setOpenPoints((prev) => ({ ...prev, [focusedPointId]: true }))
    setHighlightedPointId(focusedPointId)

    const raf = window.requestAnimationFrame(() => {
      const target = listRef.current?.querySelector<HTMLElement>(
        `[data-point-id="${CSS.escape(focusedPointId)}"]`
      )
      target?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    })

    const timer = window.setTimeout(() => {
      setHighlightedPointId((curr) => (curr === focusedPointId ? null : curr))
      onClearFocus?.()
    }, 3000)

    return () => {
      window.cancelAnimationFrame(raf)
      window.clearTimeout(timer)
    }
  }, [focusedPointId, onClearFocus])

  const attachmentsByKey = useMemo(() => buildImageAttachmentIndex(audit), [audit])

  const orderedPoints = useMemo<PointCheck[]>(() => {
    const { ordered_point_ids, points } = audit.checklist
    const seen = new Set<string>()
    const list: PointCheck[] = []
    for (const id of ordered_point_ids) {
      if (points[id]) {
        seen.add(id)
        list.push(points[id])
      }
    }
    for (const [id, pt] of Object.entries(points)) {
      if (!seen.has(id)) list.push(pt)
    }
    return list
  }, [audit.checklist])

  const nonSkippedCount = orderedPoints.filter((p) => p.verdict !== 'skipped').length
  const allOpen =
    orderedPoints.length > 0 && orderedPoints.every((p) => Boolean(openPoints[p.point_id]))

  return (
    <section className="space-y-3 pb-6">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ClipboardList className="h-4 w-4 text-slate-500" />
          <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Checklist ({nonSkippedCount})
          </h3>
        </div>
        {orderedPoints.length > 0 && (
          <button
            type="button"
            onClick={() => {
              const next: Record<string, boolean> = {}
              for (const p of orderedPoints) next[p.point_id] = !allOpen
              setOpenPoints(next)
            }}
            className="text-xs font-medium text-slate-600 hover:text-slate-900"
          >
            {allOpen ? 'Fold all' : 'Unfold all'}
          </button>
        )}
      </div>

      {orderedPoints.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs text-slate-500">
          No checklist items recorded yet.
        </div>
      ) : (
        <div
          ref={listRef}
          className="divide-y divide-slate-200 overflow-hidden rounded-xl border border-slate-200 bg-white"
        >
          {orderedPoints.map((point) => {
            const items = Object.values(point.items).filter((it) => it.status !== 'hidden')
            const isPointOpen = Boolean(openPoints[point.point_id])
            const isHighlighted = highlightedPointId === point.point_id
            const hasRequiresVisit = items.some((it) => it.status === 'installer_todo')

            const matchedChecks = new Map<string, PhotoCheck>(
              point.photo_checks.map((pc) => [pc.file, pc])
            )
            const assignedPhotos = new Set<string>()
            const itemPhotoLists = items.map((item) => {
              const valueFiles = Array.isArray(item.value)
                ? item.value.filter(
                    (v): v is string =>
                      typeof v === 'string' && /\.(jpe?g|png|webp|gif|svg)$/i.test(v)
                  )
                : []
              const evFiles = item.evidence
                .filter((ev) => ev.type === 'photo' && ev.file)
                .map((ev) => ev.file as string)
              return {
                item,
                valueFiles,
                candidates: Array.from(new Set([...valueFiles, ...evFiles])),
              }
            })

            for (const entry of itemPhotoLists) {
              for (const f of entry.valueFiles) assignedPhotos.add(f)
            }
            const claimedByOtherItem = new Set<string>()

            return (
              <div
                key={point.point_id}
                data-point-id={point.point_id}
                className={`bg-white transition-colors ${
                  isHighlighted ? 'ring-2 ring-inset ring-emerald-500/60' : ''
                }`}
              >
                <button
                  type="button"
                  onClick={() =>
                    setOpenPoints((prev) => ({
                      ...prev,
                      [point.point_id]: !prev[point.point_id],
                    }))
                  }
                  aria-expanded={isPointOpen}
                  className={`flex w-full flex-wrap items-center justify-between gap-2 bg-slate-50/70 px-4 py-2.5 text-left hover:bg-slate-100/70 ${
                    isPointOpen ? 'border-b border-slate-100' : ''
                  }`}
                >
                  <div className="flex items-center gap-2">
                    {hasRequiresVisit ? (
                      <span
                        title="requires visit"
                        aria-label="requires visit"
                        className="inline-flex items-center justify-center rounded-full bg-rose-100 p-1 text-rose-800"
                      >
                        <XCircle className="h-3.5 w-3.5" />
                      </span>
                    ) : (
                      <span
                        title={formatStatusLabel(point.verdict)}
                        aria-label={formatStatusLabel(point.verdict)}
                        className={`inline-flex items-center justify-center rounded-full p-1 ${
                          POINT_VERDICT_BADGE[point.verdict]
                        }`}
                      >
                        {point.verdict === 'complete' ? (
                          <CheckCircle2 className="h-3.5 w-3.5" />
                        ) : point.verdict === 'skipped' ? (
                          <MinusCircle className="h-3.5 w-3.5" />
                        ) : (
                          <AlertCircle className="h-3.5 w-3.5" />
                        )}
                      </span>
                    )}
                    <span className="text-sm font-bold text-slate-900">
                      {point.title || point.point_id}
                    </span>
                  </div>
                  <ChevronRight
                    className={`h-4 w-4 text-slate-400 transition-transform ${
                      isPointOpen ? 'rotate-90' : ''
                    }`}
                  />
                </button>

                {isPointOpen && (
                  <>
                    {point.conflicts.length > 0 && (
                      <div className="border-b border-rose-100 bg-rose-50 px-4 py-2 text-xs text-rose-800">
                        {point.conflicts.join(' · ')}
                      </div>
                    )}

                    <div className="divide-y divide-slate-100">
                      {itemPhotoLists.map(({ item, valueFiles, candidates }) => {
                        const photoFiles = candidates.filter((file) => {
                          if (valueFiles.includes(file)) {
                            if (claimedByOtherItem.has(file)) return false
                            claimedByOtherItem.add(file)
                            return true
                          }
                          if (assignedPhotos.has(file) || claimedByOtherItem.has(file)) return false
                          claimedByOtherItem.add(file)
                          return true
                        })

                        const isPhotoOnlyValue =
                          valueFiles.length > 0 &&
                          Array.isArray(item.value) &&
                          valueFiles.length === item.value.length

                        const visibleEvidence = item.evidence.filter(
                          (ev) => Boolean(ev.quote) || ev.type !== 'photo'
                        )

                        const photoWarnings: string[] = []
                        const factPills: Array<{
                          id: string
                          keyLabel: string
                          valueLabel: string
                        }> = []
                        const seenFacts = new Set<string>()
                        for (const file of photoFiles) {
                          const pc = matchedChecks.get(file)
                          if (!pc) continue
                          if (pc.what_is_wrong && !photoWarnings.includes(pc.what_is_wrong)) {
                            photoWarnings.push(pc.what_is_wrong)
                          }
                          for (const obs of pc.observations) {
                            const formatted = formatObservationLabel(obs)
                            if (!formatted) continue
                            const factKey = `${formatted.keyLabel}:${formatted.valueLabel}`
                            if (seenFacts.has(factKey)) continue
                            seenFacts.add(factKey)
                            factPills.push({ id: factKey, ...formatted })
                          }
                        }

                        return (
                          <div key={item.item_id} className="space-y-2 px-4 py-3">
                            <div className="flex items-center gap-2">
                              {item.status === 'not_applicable' ? (
                                <MinusCircle
                                  className="h-3.5 w-3.5 shrink-0 text-slate-400"
                                  aria-label={formatStatusLabel(item.status)}
                                />
                              ) : (
                                <span
                                  className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${
                                    ITEM_STATUS_DOT[item.status]
                                  }`}
                                  title={formatStatusLabel(item.status)}
                                  aria-label={formatStatusLabel(item.status)}
                                />
                              )}
                              <span className="text-sm font-semibold text-slate-900">
                                {item.title}
                              </span>
                            </div>

                            {!isPhotoOnlyValue && (
                              <p className="text-sm text-slate-700">
                                {formatItemValue(item.value, item.display_value)}
                              </p>
                            )}

                            {photoFiles.length > 0 && (
                              <div className="grid grid-cols-1 gap-3 pt-1 sm:grid-cols-2 lg:grid-cols-3">
                                {photoFiles.map((file) => (
                                  <div
                                    key={file}
                                    className="aspect-video overflow-hidden rounded-xl border border-slate-200 bg-slate-100"
                                  >
                                    <img
                                      src={resolveChecklistPhotoSrc(file, attachmentsByKey)}
                                      alt={item.title}
                                      className="h-full w-full object-cover"
                                      onError={(e) => {
                                        e.currentTarget.style.display = 'none'
                                      }}
                                    />
                                  </div>
                                ))}
                              </div>
                            )}

                            {(photoWarnings.length > 0 || factPills.length > 0) && (
                              <div className="space-y-1.5 pt-0.5">
                                {photoWarnings.map((warning) => (
                                  <p key={warning} className="text-xs text-amber-800">
                                    {warning}
                                  </p>
                                ))}
                                {factPills.length > 0 && (
                                  <div className="flex flex-wrap gap-1.5">
                                    {factPills.map((fact) => (
                                      <span
                                        key={fact.id}
                                        className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs text-slate-700"
                                      >
                                        <span className="font-medium text-slate-500">
                                          {fact.keyLabel}:
                                        </span>
                                        <span>{fact.valueLabel}</span>
                                      </span>
                                    ))}
                                  </div>
                                )}
                              </div>
                            )}

                            {item.note && (
                              <p className="rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900">
                                {item.note}
                              </p>
                            )}

                            {visibleEvidence.length > 0 && (
                              <details className="group pt-1">
                                <summary className="inline-flex cursor-pointer list-none items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-700">
                                  <ChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" />
                                  Proofs ({visibleEvidence.length})
                                </summary>
                                <div className="mt-2 flex flex-wrap gap-2">
                                  {visibleEvidence.map((ev, idx) => (
                                    <span
                                      key={idx}
                                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-700"
                                    >
                                      {ev.type === 'voice' ? (
                                        <Mic className="h-3 w-3 text-slate-500" />
                                      ) : (
                                        <Camera className="h-3 w-3 text-slate-500" />
                                      )}
                                      <span className="font-semibold text-slate-500">
                                        {ev.type === 'voice'
                                          ? 'User input'
                                          : ev.type === 'photo'
                                            ? 'Photo'
                                            : formatStatusLabel(ev.type)}
                                      </span>
                                      {ev.quote && <span className="italic">“{ev.quote}”</span>}
                                    </span>
                                  ))}
                                </div>
                              </details>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </>
                )}
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
