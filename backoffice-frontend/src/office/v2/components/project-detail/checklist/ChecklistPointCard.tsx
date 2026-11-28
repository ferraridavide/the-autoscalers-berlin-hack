import { useEffect, useRef, useState } from 'react'
import {
  AlertOctagon,
  AlertTriangle,
  ArrowUpRight,
  Camera,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  MessageSquare,
  RotateCcw,
  Send,
} from 'lucide-react'
import type {
  ChatAttachment,
  PatchItemRequest,
  PhotoCheck,
} from '../../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../../types'
import { ChecklistItemRow } from './ChecklistItemRow'
import {
  VERDICT_META,
  collectPointPhotos,
  getVisibleItems,
  resolveChecklistPhotoSrc,
  type ChecklistPointEntry,
} from './checklistUtils'

interface ChecklistPointCardProps {
  entry: ChecklistPointEntry
  isExpanded: boolean
  onToggleExpand: () => void
  isSelectedForBatch: boolean
  onToggleBatchSelect: () => void
  isCurrentlyActive: boolean
  isFollowupRequested: boolean
  isFocused: boolean
  attachmentsByKey: Map<string, ChatAttachment>
  onPatchItem: (itemId: string, req: PatchItemRequest) => Promise<void>
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
}

function PhotoThumbCard({
  file,
  src,
  check,
  retakeReason,
  onClick,
}: {
  file: string
  src: string
  check?: PhotoCheck
  retakeReason?: string
  onClick: () => void
}) {
  const [imgFailed, setImgFailed] = useState(false)
  const isRejected = Boolean(retakeReason) || (check ? !check.clear || !check.on_target : false)
  const obsCount = check?.observations.length ?? 0

  return (
    <button
      type="button"
      onClick={onClick}
      className={`group relative flex w-40 shrink-0 flex-col overflow-hidden rounded-xl border text-left transition-all hover:-translate-y-0.5 hover:shadow-sm ${
        isRejected
          ? 'border-rose-200 bg-rose-50/40 hover:border-rose-300'
          : 'border-slate-200 bg-white hover:border-emerald-300'
      }`}
      title={
        retakeReason
          ? `Retake needed: ${retakeReason}`
          : check?.what_is_wrong
            ? check.what_is_wrong
            : `Open ${file} in Photo Gallery`
      }
    >
      <div className="relative h-24 w-full overflow-hidden bg-slate-100">
        {!imgFailed ? (
          <img
            src={src}
            alt={file}
            onError={() => setImgFailed(true)}
            className="h-full w-full object-cover transition-transform duration-200 group-hover:scale-105"
          />
        ) : (
          <div className="flex h-full w-full flex-col items-center justify-center gap-1 bg-slate-100 text-slate-400">
            <Camera className="h-5 w-5" />
            <span className="max-w-[120px] truncate px-2 font-mono text-[10px]">{file}</span>
          </div>
        )}

        {/* Status Pill Overlay */}
        <span
          className={`absolute top-1.5 left-1.5 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold shadow-xs backdrop-blur-xs ${
            isRejected
              ? 'bg-rose-600/90 text-white'
              : 'bg-emerald-600/90 text-white'
          }`}
        >
          {isRejected ? (
            <>
              <RotateCcw className="h-2.5 w-2.5" />
              Retake
            </>
          ) : (
            <>
              <CheckCircle2 className="h-2.5 w-2.5" />
              Clear
            </>
          )}
        </span>

        {obsCount > 0 && (
          <span className="absolute right-1.5 bottom-1.5 rounded-md bg-slate-900/75 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-white backdrop-blur-xs">
            {obsCount} obs
          </span>
        )}
      </div>

      <div className="flex items-center justify-between gap-1 px-2 py-1.5">
        <span className="truncate font-mono text-[10.5px] text-slate-600 group-hover:text-slate-900">
          {file}
        </span>
        <ArrowUpRight className="h-3 w-3 shrink-0 text-slate-400 group-hover:text-slate-700" />
      </div>
    </button>
  )
}

export function ChecklistPointCard({
  entry,
  isExpanded,
  onToggleExpand,
  isSelectedForBatch,
  onToggleBatchSelect,
  isCurrentlyActive,
  isFollowupRequested,
  isFocused,
  attachmentsByKey,
  onPatchItem,
  onNavigateIntent,
}: ChecklistPointCardProps) {
  const cardRef = useRef<HTMLDivElement | null>(null)
  const [highlightActive, setHighlightActive] = useState(false)

  useEffect(() => {
    if (!isFocused) return
    setHighlightActive(true)
    cardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    const timer = window.setTimeout(() => setHighlightActive(false), 2600)
    return () => window.clearTimeout(timer)
  }, [isFocused])

  const point = entry.point
  const verdictMeta = point ? VERDICT_META[point.verdict] : null
  const items = point ? getVisibleItems(point) : []
  const photos = point ? collectPointPhotos(point) : []
  const photoChecksByFile = new Map<string, PhotoCheck>(
    (point?.photo_checks ?? []).map((pc) => [pc.file, pc])
  )

  const stepLabel = String(entry.stepNumber).padStart(2, '0')
  const missingCount = point?.missing.length ?? 0
  const retakeCount = point?.retake.length ?? 0
  const conflictCount = point?.conflicts.length ?? 0

  return (
    <article
      ref={cardRef}
      id={`checklist-point-${entry.pointId}`}
      className={`overflow-hidden rounded-2xl border border-l-[3px] bg-white transition-all duration-200 ${
        verdictMeta ? verdictMeta.borderAccent : 'border-l-slate-200'
      } ${
        highlightActive
          ? 'border-emerald-400 ring-2 ring-emerald-400/40 shadow-md'
          : isSelectedForBatch
            ? 'border-slate-900/40 ring-1 ring-slate-900/20 shadow-xs'
            : 'border-slate-200/90 hover:border-slate-300/90'
      }`}
    >
      {/* Card Header */}
      <div className="flex items-center gap-2.5 px-3.5 py-3 select-none">
        {/* Batch Select Checkbox */}
        <label
          className="flex shrink-0 cursor-pointer items-center justify-center p-0.5"
          title="Select point for follow-up request"
          onClick={(e) => e.stopPropagation()}
        >
          <input
            type="checkbox"
            checked={isSelectedForBatch}
            onChange={onToggleBatchSelect}
            aria-label={`Select ${entry.title} for follow-up request`}
            className="h-4 w-4 cursor-pointer rounded border-slate-300 text-slate-900 accent-slate-900 focus:ring-2 focus:ring-slate-900/20"
          />
        </label>

        {/* Main Header Clickable Area to Toggle Expand */}
        <button
          type="button"
          onClick={onToggleExpand}
          aria-expanded={isExpanded}
          className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-2 text-left"
        >
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {/* Step Number */}
            <span className="inline-flex h-6 min-w-6 items-center justify-center rounded-md bg-slate-100 px-1.5 font-mono text-[11px] font-semibold tabular-nums text-slate-600">
              {stepLabel}
            </span>

            {/* Point Title */}
            <h3 className="truncate text-sm font-semibold text-slate-900">
              {entry.title}
            </h3>

            {/* Verdict Pill */}
            {verdictMeta ? (
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${verdictMeta.badgeClass}`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${verdictMeta.dotClass}`} />
                {verdictMeta.label}
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-500 ring-1 ring-inset ring-slate-200">
                <Clock className="h-3 w-3" />
                Pending
              </span>
            )}

            {/* Currently Active Pulse Badge */}
            {isCurrentlyActive && (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-sky-50 px-2 py-0.5 text-[11px] font-semibold text-sky-700 ring-1 ring-inset ring-sky-200">
                <span className="relative flex h-2 w-2">
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sky-400 opacity-75" />
                  <span className="relative inline-flex h-2 w-2 rounded-full bg-sky-500" />
                </span>
                Currently Active
              </span>
            )}

            {/* Follow-up Requested Badge */}
            {isFollowupRequested && (
              <span className="inline-flex items-center gap-1 rounded-full bg-orange-50 px-2 py-0.5 text-[11px] font-semibold text-orange-700 ring-1 ring-inset ring-orange-200">
                <Send className="h-2.5 w-2.5" />
                Follow-up Requested
              </span>
            )}
          </div>

          {/* Right Telemetry & Alert Badges */}
          <div className="flex shrink-0 flex-wrap items-center gap-2 text-xs text-slate-500">
            {conflictCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded-md bg-rose-50 px-1.5 py-0.5 text-[11px] font-semibold text-rose-700 ring-1 ring-inset ring-rose-200/80">
                <AlertOctagon className="h-3 w-3" />
                {conflictCount} {conflictCount === 1 ? 'conflict' : 'conflicts'}
              </span>
            )}
            {retakeCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded-md bg-orange-50 px-1.5 py-0.5 text-[11px] font-semibold text-orange-700 ring-1 ring-inset ring-orange-200/80">
                <RotateCcw className="h-3 w-3" />
                {retakeCount} {retakeCount === 1 ? 'retake' : 'retakes'}
              </span>
            )}
            {missingCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded-md bg-amber-50 px-1.5 py-0.5 text-[11px] font-semibold text-amber-800 ring-1 ring-inset ring-amber-200/80">
                <AlertTriangle className="h-3 w-3" />
                {missingCount} missing
              </span>
            )}

            {point && (
              <div className="hidden items-center gap-2.5 text-[11px] font-medium tabular-nums text-slate-400 sm:flex">
                <span className="inline-flex items-center gap-1" title="Linked photos">
                  <Camera className="h-3 w-3" />
                  {photos.length}
                </span>
                <span title="Agent turns / attempts">
                  {point.attempts} {point.attempts === 1 ? 'attempt' : 'attempts'}
                </span>
              </div>
            )}

            <span className="inline-flex h-6 w-6 items-center justify-center rounded-md text-slate-400 hover:bg-slate-100 hover:text-slate-700">
              {isExpanded ? (
                <ChevronDown className="h-4 w-4" />
              ) : (
                <ChevronRight className="h-4 w-4" />
              )}
            </span>
          </div>
        </button>
      </div>

      {/* Expanded Body */}
      {isExpanded && (
        <div className="border-t border-slate-100">
          {!point ? (
            <div className="px-4 py-5 text-xs text-slate-500">
              This checklist step has not been reached by the AI site assistant yet. You can check
              the box above to include it in a follow-up request.
            </div>
          ) : (
            <>
              {/* Alert Callouts: Conflicts, Retakes, Missing */}
              {(conflictCount > 0 || retakeCount > 0 || missingCount > 0) && (
                <div className="space-y-2 border-b border-slate-100 bg-slate-50/50 px-4 py-3">
                  {point.conflicts.length > 0 && (
                    <div className="rounded-xl border border-rose-200 bg-rose-50/90 px-3 py-2.5 text-xs text-rose-900">
                      <div className="mb-1 flex items-center gap-1.5 font-semibold text-rose-800">
                        <AlertOctagon className="h-3.5 w-3.5 shrink-0 text-rose-600" />
                        <span>Conflicting Information Detected</span>
                      </div>
                      <ul className="space-y-1 pl-5 list-disc text-rose-800">
                        {point.conflicts.map((conflict, idx) => (
                          <li key={idx}>{conflict}</li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {point.retake.length > 0 && (
                    <div className="rounded-xl border border-orange-200 bg-orange-50/90 px-3 py-2.5 text-xs text-orange-950">
                      <div className="mb-1.5 flex items-center gap-1.5 font-semibold text-orange-800">
                        <RotateCcw className="h-3.5 w-3.5 shrink-0 text-orange-600" />
                        <span>Photo Retake Requested</span>
                      </div>
                      <div className="space-y-1.5">
                        {point.retake.map((rt, idx) => (
                          <div
                            key={`${rt.file}-${idx}`}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-orange-200/80 bg-white/70 px-2.5 py-1.5"
                          >
                            <span className="text-orange-900">{rt.reason}</span>
                            <button
                              type="button"
                              onClick={() =>
                                onNavigateIntent({ tab: 'photos', photoFile: rt.file })
                              }
                              className="inline-flex shrink-0 items-center gap-1 rounded-md border border-orange-300 bg-white px-2 py-0.5 font-mono text-[11px] font-medium text-orange-800 transition-colors hover:bg-orange-100"
                            >
                              <Camera className="h-3 w-3" />
                              Inspect {rt.file}
                              <ArrowUpRight className="h-3 w-3" />
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {point.missing.length > 0 && (
                    <div className="rounded-xl border border-amber-200/90 bg-amber-50/80 px-3 py-2 text-xs text-amber-900">
                      <div className="mb-1 flex items-center gap-1.5 font-semibold text-amber-800">
                        <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" />
                        <span>Missing Information</span>
                      </div>
                      <ul className="space-y-0.5 pl-5 list-disc text-amber-900/90">
                        {point.missing.map((m, idx) => (
                          <li key={idx}>{m}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}

              {/* Filled Items List */}
              {items.length > 0 ? (
                <div className="divide-y divide-slate-100">
                  {items.map((item) => (
                    <ChecklistItemRow
                      key={item.item_id}
                      pointId={point.point_id}
                      item={item}
                      photoChecksByFile={photoChecksByFile}
                      onPatchItem={onPatchItem}
                      onNavigateIntent={onNavigateIntent}
                    />
                  ))}
                </div>
              ) : (
                <div className="px-4 py-4 text-xs text-slate-400">
                  No structured items captured for this point yet.
                </div>
              )}

              {/* Linked Photo Thumbnails Strip */}
              {photos.length > 0 && (
                <div className="border-t border-slate-100 bg-slate-50/40 px-4 py-3">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                      <Camera className="h-3.5 w-3.5 text-slate-400" />
                      Linked Photos ({photos.length})
                    </span>
                    <button
                      type="button"
                      onClick={() =>
                        onNavigateIntent({ tab: 'photos', photoFile: photos[0]?.file })
                      }
                      className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-500 hover:text-slate-900"
                    >
                      Open in Gallery
                      <ArrowUpRight className="h-3 w-3" />
                    </button>
                  </div>
                  <div className="flex gap-2.5 overflow-x-auto pb-1">
                    {photos.map(({ file, check, retakeReason }) => (
                      <PhotoThumbCard
                        key={file}
                        file={file}
                        src={resolveChecklistPhotoSrc(file, attachmentsByKey)}
                        check={check}
                        retakeReason={retakeReason}
                        onClick={() => onNavigateIntent({ tab: 'photos', photoFile: file })}
                      />
                    ))}
                  </div>
                </div>
              )}

              {/* Agent Reply Snippet & Conversation Jump Footer */}
              {point.reply_text && (
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 bg-slate-50/70 px-4 py-2 text-[11.5px] text-slate-500">
                  <p className="min-w-0 flex-1 truncate">
                    <span className="font-semibold text-slate-600">Last AI reply: </span>
                    <span className="italic">“{point.reply_text}”</span>
                  </p>
                  <button
                    type="button"
                    onClick={() =>
                      onNavigateIntent({ tab: 'conversation', pointId: point.point_id })
                    }
                    className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium text-slate-600 transition-colors hover:bg-slate-200/70 hover:text-slate-900"
                  >
                    <MessageSquare className="h-3 w-3" />
                    View Conversation
                    <ArrowUpRight className="h-3 w-3" />
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </article>
  )
}
