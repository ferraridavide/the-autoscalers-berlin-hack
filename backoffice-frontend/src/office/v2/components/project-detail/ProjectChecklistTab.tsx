import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  Camera,
  Check,
  CheckCircle2,
  ChevronRight,
  Code2,
  Download,
  ImagePlus,
  Loader2,
  MessageSquare,
  Mic,
  MinusCircle,
  Upload,
  XCircle,
} from 'lucide-react'
import type {
  AuditDetail,
  FilledItem,
  ItemStatus,
  PatchItemRequest,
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
  onPatchItem?: (itemId: string, req: PatchItemRequest) => Promise<void>
  onUploadItemPhoto?: (itemId: string, file: File) => Promise<void>
  onRequestMore?: (pointIds: string[], note?: string) => Promise<void>
  allStepsComplete?: boolean
  onExportCompleteJson?: () => Promise<void>
  onOpenJsonModal?: () => void
}

const POINT_VERDICT_BADGE: Record<PointVerdict, string> = {
  complete: 'bg-emerald-100 text-emerald-800',
  needs_more: 'bg-amber-100 text-amber-800',
  conflict: 'bg-rose-100 text-rose-800',
  skipped: 'bg-slate-100 text-slate-600',
}

const ITEM_STATUS_DOT: Record<ItemStatus, string> = {
  complete: 'bg-emerald-100',
  needs_more: 'bg-amber-100',
  conflict: 'bg-rose-100',
  installer_todo: 'bg-rose-100',
  not_applicable: 'bg-slate-100',
  hidden: 'bg-slate-100',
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

function isItemMissingOrFlagged(item: FilledItem): boolean {
  return (
    item.status === 'needs_more' ||
    item.status === 'conflict' ||
    item.status === 'installer_todo'
  )
}

function isItemPhotoRelated(item: FilledItem): boolean {
  if (Array.isArray(item.value)) return true
  const idLow = item.item_id.toLowerCase()
  const titleLow = item.title.toLowerCase()
  return (
    idLow.includes('photo') ||
    idLow.includes('penetration') ||
    titleLow.includes('photo')
  )
}

function isInstallerDependentItem(point: PointCheck, item: FilledItem): boolean {
  return point.point_id.endsWith('_installer') || item.status === 'installer_todo'
}

function getInitialInstallerNote(item: FilledItem): string {
  const note = (item.note ?? '').trim()
  if (note && !note.startsWith('Installer-only field')) {
    return note
  }
  if (!isItemPhotoRelated(item) && item.display_value && item.display_value !== '—') {
    return item.display_value
  }
  if (
    !isItemPhotoRelated(item) &&
    typeof item.value === 'string' &&
    item.value.trim().length > 0
  ) {
    return item.value.trim()
  }
  return ''
}

function canRequestFromHomeowner(point: PointCheck, item: FilledItem): boolean {
  if (item.status === 'needs_more' || item.status === 'conflict') return true
  // Allow requesting homeowner follow-up on skipped/retake-capped items,
  // but never on installer-only safety points (`*_installer`).
  if (item.status === 'installer_todo' && !point.point_id.endsWith('_installer')) {
    return true
  }
  return false
}

export function ProjectChecklistTab({
  audit,
  focusedPointId,
  onClearFocus,
  onPatchItem,
  onUploadItemPhoto,
  onRequestMore,
  allStepsComplete = false,
  onExportCompleteJson,
  onOpenJsonModal,
}: ProjectChecklistTabProps) {
  const isBulkUpload = audit.mode === 'bulk_upload'
  const [openPoints, setOpenPoints] = useState<Record<string, boolean>>({})
  const [highlightedPointId, setHighlightedPointId] = useState<string | null>(null)
  const [actionPanelOpen, setActionPanelOpen] = useState(true)
  const [uploadingItemIds, setUploadingItemIds] = useState<Record<string, boolean>>({})
  const [uploadErrors, setUploadErrors] = useState<Record<string, string>>({})
  const [requestingItemIds, setRequestingItemIds] = useState<Record<string, boolean>>({})
  const [requestedItemIds, setRequestedItemIds] = useState<Record<string, boolean>>({})
  const [installerDrafts, setInstallerDrafts] = useState<Record<string, string>>({})
  const [savingItemIds, setSavingItemIds] = useState<Record<string, boolean>>({})
  const [savedItemIds, setSavedItemIds] = useState<Record<string, boolean>>({})
  const [exportingJson, setExportingJson] = useState(false)
  const listRef = useRef<HTMLDivElement | null>(null)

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

  // When switching projects, auto-open points that need attention on bulk uploads so
  // missing items and their photo upload buttons are immediately visible on site.
  useEffect(() => {
    if (isBulkUpload) {
      const initialOpen: Record<string, boolean> = {}
      for (const pt of Object.values(audit.checklist.points)) {
        const hasMissing = Object.values(pt.items).some(isItemMissingOrFlagged)
        if (hasMissing || pt.verdict === 'needs_more' || pt.verdict === 'conflict') {
          initialOpen[pt.point_id] = true
        }
      }
      setOpenPoints(initialOpen)
    } else {
      setOpenPoints({})
    }
    setHighlightedPointId(null)
    setActionPanelOpen(true)
    setUploadErrors({})
    setRequestedItemIds({})
    setInstallerDrafts({})
    setSavedItemIds({})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [audit.audit_id, isBulkUpload])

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

  // On-Site Action Points with direct photo upload are strictly for bulk uploads.
  const bulkActionItems = useMemo(() => {
    if (!isBulkUpload) return []
    const entries: Array<{
      point: PointCheck
      item: FilledItem
      hasExistingPhoto: boolean
    }> = []
    for (const point of orderedPoints) {
      for (const item of Object.values(point.items)) {
        if (!isItemMissingOrFlagged(item)) continue
        const hasExistingPhoto =
          (Array.isArray(item.value) && item.value.length > 0) ||
          item.evidence.some((ev) => ev.type === 'photo' && Boolean(ev.file))
        entries.push({ point, item, hasExistingPhoto })
      }
    }
    return entries
  }, [isBulkUpload, orderedPoints])

  const handleJumpToPoint = (pointId: string) => {
    setOpenPoints((prev) => ({ ...prev, [pointId]: true }))
    setHighlightedPointId(pointId)
    window.requestAnimationFrame(() => {
      const target = listRef.current?.querySelector<HTMLElement>(
        `[data-point-id="${CSS.escape(pointId)}"]`
      )
      target?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    })
    window.setTimeout(() => {
      setHighlightedPointId((curr) => (curr === pointId ? null : curr))
    }, 2200)
  }

  const handleUploadPhoto = async (
    itemId: string,
    pointId: string,
    file: File | null,
    allowAnyMode = false
  ) => {
    if ((!isBulkUpload && !allowAnyMode) || !file || !onUploadItemPhoto) return
    setUploadingItemIds((prev) => ({ ...prev, [itemId]: true }))
    setUploadErrors((prev) => {
      const next = { ...prev }
      delete next[itemId]
      return next
    })
    setOpenPoints((prev) => ({ ...prev, [pointId]: true }))
    try {
      await onUploadItemPhoto(itemId, file)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not upload photo'
      setUploadErrors((prev) => ({ ...prev, [itemId]: msg }))
    } finally {
      setUploadingItemIds((prev) => ({ ...prev, [itemId]: false }))
    }
  }

  const handleUploadInstallerImages = async (
    itemId: string,
    pointId: string,
    files: FileList | null
  ) => {
    if (!files || files.length === 0 || !onUploadItemPhoto) return
    const list = Array.from(files)
    setUploadingItemIds((prev) => ({ ...prev, [itemId]: true }))
    setUploadErrors((prev) => {
      const next = { ...prev }
      delete next[itemId]
      return next
    })
    setOpenPoints((prev) => ({ ...prev, [pointId]: true }))
    try {
      for (const file of list) {
        await onUploadItemPhoto(itemId, file)
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not upload image'
      setUploadErrors((prev) => ({ ...prev, [itemId]: msg }))
    } finally {
      setUploadingItemIds((prev) => ({ ...prev, [itemId]: false }))
    }
  }

  const handleSaveInstallerNote = async (item: FilledItem, existingPhotoFiles: string[]) => {
    if (!onPatchItem) return
    const draft = (installerDrafts[item.item_id] ?? getInitialInstallerNote(item)).trim()
    if (!draft && existingPhotoFiles.length === 0) return

    setSavingItemIds((prev) => ({ ...prev, [item.item_id]: true }))
    setUploadErrors((prev) => {
      const next = { ...prev }
      delete next[item.item_id]
      return next
    })
    try {
      const isPhoto = isItemPhotoRelated(item)
      const value =
        isPhoto && existingPhotoFiles.length > 0
          ? existingPhotoFiles
          : draft || existingPhotoFiles
      const displayValue =
        isPhoto && existingPhotoFiles.length > 0
          ? existingPhotoFiles.join(', ')
          : draft
      await onPatchItem(item.item_id, {
        value,
        display_value: displayValue,
        status: 'complete',
        note: draft || null,
      })
      setSavedItemIds((prev) => ({ ...prev, [item.item_id]: true }))
      window.setTimeout(() => {
        setSavedItemIds((prev) => {
          const next = { ...prev }
          delete next[item.item_id]
          return next
        })
      }, 2000)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not save installer note'
      setUploadErrors((prev) => ({ ...prev, [item.item_id]: msg }))
    } finally {
      setSavingItemIds((prev) => ({ ...prev, [item.item_id]: false }))
    }
  }

  const handleRequestViaChat = async (
    point: PointCheck,
    item: FilledItem,
    hasExistingPhoto: boolean
  ) => {
    if (isBulkUpload || !onRequestMore) return
    setRequestingItemIds((prev) => ({ ...prev, [item.item_id]: true }))
    setUploadErrors((prev) => {
      const next = { ...prev }
      delete next[item.item_id]
      return next
    })
    const isPhoto = isItemPhotoRelated(item)
    const note = isPhoto
      ? hasExistingPhoto
        ? `Please resubmit a clearer photograph for "${item.title}".`
        : `Please submit a clear photograph for "${item.title}".`
      : `Please resubmit a clear photograph or missing information for "${item.title}".`
    try {
      await onRequestMore([point.point_id], note)
      setRequestedItemIds((prev) => ({ ...prev, [item.item_id]: true }))
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not send chat request'
      setUploadErrors((prev) => ({ ...prev, [item.item_id]: msg }))
    } finally {
      setRequestingItemIds((prev) => ({ ...prev, [item.item_id]: false }))
    }
  }

  const renderPhotoUploadButton = (
    itemId: string,
    pointId: string,
    hasExistingPhoto: boolean,
    compact = false
  ) => {
    if (!isBulkUpload || !onUploadItemPhoto) return null
    const busy = Boolean(uploadingItemIds[itemId])
    return (
      <label
        className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg border font-semibold transition-colors ${
          compact ? 'px-2.5 py-1 text-[11px]' : 'px-2.5 py-1.5 text-xs'
        } ${
          busy
            ? 'cursor-wait border-slate-200 bg-slate-100 text-slate-500'
            : 'cursor-pointer border-slate-300 bg-white text-slate-800 shadow-2xs hover:border-slate-900 hover:bg-slate-900 hover:text-white'
        }`}
      >
        <input
          type="file"
          accept="image/*"
          capture="environment"
          disabled={busy}
          className="sr-only"
          onChange={(e) => {
            const file = e.target.files?.[0] ?? null
            e.target.value = ''
            void handleUploadPhoto(itemId, pointId, file)
          }}
        />
        {busy ? (
          <>
            <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
            <span>Analyzing…</span>
          </>
        ) : (
          <>
            <Upload className="h-3.5 w-3.5 shrink-0" />
            <span>{hasExistingPhoto ? 'Replace photo' : 'Upload photo'}</span>
          </>
        )}
      </label>
    )
  }

  const renderRequestViaChatButton = (
    point: PointCheck,
    item: FilledItem,
    hasExistingPhoto: boolean
  ) => {
    if (isBulkUpload || !onRequestMore) return null
    const busy = Boolean(requestingItemIds[item.item_id])
    const alreadyRequested = Boolean(requestedItemIds[item.item_id])
    const isPhoto = isItemPhotoRelated(item)
    const label = isPhoto
      ? hasExistingPhoto
        ? 'Ask to resubmit photo'
        : 'Request photo in chat'
      : 'Request via chat'

    return (
      <button
        type="button"
        disabled={busy}
        onClick={() => void handleRequestViaChat(point, item, hasExistingPhoto)}
        className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold shadow-2xs transition-colors ${
          busy
            ? 'cursor-wait border-slate-200 bg-slate-100 text-slate-500'
            : alreadyRequested
              ? 'cursor-pointer border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
              : 'cursor-pointer border-sky-200 bg-sky-50 text-sky-800 hover:border-sky-600 hover:bg-sky-600 hover:text-white'
        }`}
      >
        {busy ? (
          <>
            <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
            <span>Sending…</span>
          </>
        ) : alreadyRequested ? (
          <>
            <Check className="h-3.5 w-3.5 shrink-0" />
            <span>Requested in chat</span>
          </>
        ) : (
          <>
            <MessageSquare className="h-3.5 w-3.5 shrink-0" />
            <span>{label}</span>
          </>
        )}
      </button>
    )
  }

  const allOpen =
    orderedPoints.length > 0 && orderedPoints.every((p) => Boolean(openPoints[p.point_id]))

  const handleExportComplete = async () => {
    if (!onExportCompleteJson || exportingJson) return
    setExportingJson(true)
    try {
      await onExportCompleteJson()
    } finally {
      setExportingJson(false)
    }
  }

  return (
    <section className="space-y-3 pb-6">
      {/* Audit Complete -> Export Complete JSON Banner (Self-Guided & Bulk Upload) */}
      {allStepsComplete && (onExportCompleteJson || onOpenJsonModal) && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200/90 bg-emerald-50/60 px-4 py-3 shadow-2xs">
          <div className="flex min-w-0 items-start gap-2.5">
            <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-emerald-700">
              <CheckCircle2 className="h-4 w-4" />
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-semibold text-slate-900">
                  All audit steps complete
                </h3>
                <span className="rounded-full bg-white px-2 py-0.5 text-[10.5px] font-semibold text-emerald-800 ring-1 ring-inset ring-emerald-200">
                  {isBulkUpload ? 'Bulk upload' : 'Self-guided'}
                </span>
              </div>
              <p className="mt-0.5 text-xs text-slate-600">
                Export the complete audit dataset as JSON, including checklist answers, photos &amp; quality checks, transcripts, property/solar analysis, flags, and 3D scene metadata.
              </p>
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {onOpenJsonModal && (
              <button
                type="button"
                onClick={onOpenJsonModal}
                className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:border-slate-300 hover:bg-slate-50 cursor-pointer"
              >
                <Code2 className="h-3.5 w-3.5 text-slate-500" />
                Preview JSON
              </button>
            )}
            {onExportCompleteJson && (
              <button
                type="button"
                disabled={exportingJson}
                onClick={() => void handleExportComplete()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white shadow-2xs transition-colors hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
              >
                {exportingJson ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                {exportingJson ? 'Exporting…' : 'Export Complete JSON'}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Immediate On-Site Action Points — Bulk Upload Only */}
      {isBulkUpload && bulkActionItems.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-amber-200/90 bg-amber-50/40 shadow-2xs">
          <button
            type="button"
            onClick={() => setActionPanelOpen((prev) => !prev)}
            aria-expanded={actionPanelOpen}
            className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-amber-50/80"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-amber-100 text-amber-800">
                <AlertCircle className="h-4 w-4" />
              </span>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-semibold text-slate-900">
                    On-Site Action Points
                  </h3>
                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-900">
                    {bulkActionItems.length} missing
                  </span>
                </div>
                <p className="mt-0.5 text-xs text-slate-600">
                  Missing photos or details from the bulk upload. Upload individual correction photos below to resolve immediately.
                </p>
              </div>
            </div>
            <ChevronRight
              className={`h-4 w-4 shrink-0 text-slate-500 transition-transform ${
                actionPanelOpen ? 'rotate-90' : ''
              }`}
            />
          </button>

          {actionPanelOpen && (
            <div className="divide-y divide-amber-100 border-t border-amber-200/70 bg-white">
              {bulkActionItems.map(({ point, item, hasExistingPhoto }) => (
                <div
                  key={`${point.point_id}:${item.item_id}`}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5"
                >
                  <button
                    type="button"
                    onClick={() => handleJumpToPoint(point.point_id)}
                    className="group min-w-0 flex-1 text-left"
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`inline-block h-2 w-2 shrink-0 rounded-full ${
                          ITEM_STATUS_DOT[item.status]
                        }`}
                      />
                      <span className="text-xs font-semibold text-slate-900 group-hover:underline">
                        {item.title}
                      </span>
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600">
                        {point.title || point.point_id}
                      </span>
                    </div>
                    {item.note && (
                      <p className="mt-0.5 pl-3.5 text-[11px] text-amber-800">{item.note}</p>
                    )}
                    {uploadErrors[item.item_id] && (
                      <p className="mt-0.5 pl-3.5 text-[11px] font-medium text-rose-700">
                        {uploadErrors[item.item_id]}
                      </p>
                    )}
                  </button>

                  {renderPhotoUploadButton(item.item_id, point.point_id, hasExistingPhoto, true)}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {orderedPoints.length > 0 && (
        <div className="flex items-center justify-end">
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
        </div>
      )}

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
            const missingItemsCount = items.filter((it) =>
              isBulkUpload
                ? isItemMissingOrFlagged(it)
                : isItemMissingOrFlagged(it) || canRequestFromHomeowner(point, it)
            ).length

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
                  isHighlighted ? 'ring-2 ring-inset ring-slate-900/40 bg-slate-50/60' : ''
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
                  <div className="flex items-center gap-2">
                    {missingItemsCount > 0 && (
                      <span
                        className={`text-xs font-semibold tabular-nums ${
                          hasRequiresVisit || point.verdict === 'conflict'
                            ? 'text-rose-800'
                            : point.verdict === 'skipped'
                              ? 'text-slate-600'
                              : point.verdict === 'complete'
                                ? 'text-emerald-800'
                                : 'text-amber-800'
                        }`}
                      >
                        {missingItemsCount}
                      </span>
                    )}
                    <ChevronRight
                      className={`h-4 w-4 text-slate-400 transition-transform ${
                        isPointOpen ? 'rotate-90' : ''
                      }`}
                    />
                  </div>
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

                        const needsCorrection = isItemMissingOrFlagged(item)
                        const isInstallerField = isInstallerDependentItem(point, item)
                        const noteDraft =
                          installerDrafts[item.item_id] ?? getInitialInstallerNote(item)
                        const isSavingNote = Boolean(savingItemIds[item.item_id])
                        const isSavedNote = Boolean(savedItemIds[item.item_id])
                        const isUploadingInstallerImg = Boolean(uploadingItemIds[item.item_id])
                        const isBoilerplateInstallerNote =
                          Boolean(item.note) &&
                          item.note!.startsWith('Installer-only field')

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
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex min-w-0 items-center gap-2">
                                <span
                                  className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${
                                    !hasRequiresVisit && point.verdict === 'skipped'
                                      ? 'bg-slate-100'
                                      : ITEM_STATUS_DOT[item.status]
                                  }`}
                                  title={formatStatusLabel(item.status)}
                                  aria-label={formatStatusLabel(item.status)}
                                />
                                <span className="text-sm font-semibold text-slate-900">
                                  {item.title}
                                </span>
                              </div>

                              {isBulkUpload
                                ? needsCorrection &&
                                  !isInstallerField &&
                                  renderPhotoUploadButton(
                                    item.item_id,
                                    point.point_id,
                                    photoFiles.length > 0
                                  )
                                : canRequestFromHomeowner(point, item) &&
                                  renderRequestViaChatButton(
                                    point,
                                    item,
                                    photoFiles.length > 0
                                  )}
                            </div>

                            {uploadErrors[item.item_id] && (
                              <p className="rounded-lg bg-rose-50 px-2.5 py-1.5 text-xs font-medium text-rose-700">
                                {uploadErrors[item.item_id]}
                              </p>
                            )}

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

                            {item.note && !(isInstallerField && item.status === 'complete' && isBoilerplateInstallerNote) && (
                              <p className="rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900">
                                {item.note}
                              </p>
                            )}

                            {/* Installer input controls (notes text field + add images button) */}
                            {isInstallerField && (onPatchItem || onUploadItemPhoto) && (
                              <div className="space-y-2 rounded-xl border border-slate-200/90 bg-slate-50/70 p-3">
                                <textarea
                                  rows={2}
                                  value={noteDraft}
                                  disabled={isSavingNote}
                                  onChange={(e) =>
                                    setInstallerDrafts((prev) => ({
                                      ...prev,
                                      [item.item_id]: e.target.value,
                                    }))
                                  }
                                  placeholder="Add installer notes, measurements, or technical answer..."
                                  className="w-full resize-y rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                                />
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  {onUploadItemPhoto ? (
                                    <label
                                      className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                                        isUploadingInstallerImg
                                          ? 'cursor-wait border-slate-200 bg-slate-100 text-slate-500'
                                          : 'cursor-pointer border-slate-300 bg-white text-slate-700 hover:border-slate-900 hover:bg-slate-900 hover:text-white'
                                      }`}
                                    >
                                      <input
                                        type="file"
                                        accept="image/*"
                                        multiple
                                        disabled={isUploadingInstallerImg}
                                        className="sr-only"
                                        onChange={(e) => {
                                          const files = e.target.files
                                          void handleUploadInstallerImages(
                                            item.item_id,
                                            point.point_id,
                                            files
                                          )
                                          e.target.value = ''
                                        }}
                                      />
                                      {isUploadingInstallerImg ? (
                                        <>
                                          <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
                                          <span>Uploading…</span>
                                        </>
                                      ) : (
                                        <>
                                          <ImagePlus className="h-3.5 w-3.5 shrink-0" />
                                          <span>
                                            {photoFiles.length > 0 ? 'Add more images' : 'Add images'}
                                          </span>
                                        </>
                                      )}
                                    </label>
                                  ) : (
                                    <span />
                                  )}

                                  {onPatchItem && (
                                    <button
                                      type="button"
                                      disabled={
                                        isSavingNote ||
                                        (!noteDraft.trim() && photoFiles.length === 0)
                                      }
                                      onClick={() =>
                                        void handleSaveInstallerNote(item, photoFiles)
                                      }
                                      className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                                        isSavedNote
                                          ? 'bg-emerald-600 text-white'
                                          : 'bg-slate-900 text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400'
                                      } cursor-pointer`}
                                    >
                                      {isSavingNote ? (
                                        <>
                                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                          <span>Saving…</span>
                                        </>
                                      ) : isSavedNote ? (
                                        <>
                                          <Check className="h-3.5 w-3.5" />
                                          <span>Saved</span>
                                        </>
                                      ) : (
                                        <>
                                          <Check className="h-3.5 w-3.5" />
                                          <span>
                                            {item.status === 'complete' ? 'Update note' : 'Save answer'}
                                          </span>
                                        </>
                                      )}
                                    </button>
                                  )}
                                </div>
                              </div>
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
